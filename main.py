"""청약 전용 API. 로컬 모델 없이 공식 원문과 Solar 분석·검토를 연결한다."""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from datetime import date, timedelta
import logging
from math import ceil
import os
from pathlib import Path
import re
import secrets
from threading import Lock
from time import monotonic
from typing import Annotated, Literal

from dotenv import load_dotenv
from fastapi import FastAPI, Query, Path as PathParameter
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints
import requests
from starlette.exceptions import HTTPException as StarletteHTTPException

ROOT = Path(__file__).resolve().parent
MAX_BODY_BYTES = 64 * 1024
LOGGER = logging.getLogger("salpyeojip.api")
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
NumberID = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")]
Money = Annotated[int, Field(strict=True, ge=0, le=10**13)]
SUBSCRIPTION_PROVIDER = "한국부동산원 청약홈"


def iso_date(value):
    if type(value) is date:
        return value
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("날짜는 YYYY-MM-DD 형식이어야 합니다.")
    return date.fromisoformat(value)


DateInput = Annotated[date, BeforeValidator(iso_date)]


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
        self.status, self.code, self.message = status, code, message
        self.retry_after = retry_after


def error_response(error: APIError) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if error.retry_after is not None:
        headers["Retry-After"] = str(error.retry_after)
    return JSONResponse({"error": {"code": error.code, "message": error.message}},
                        status_code=error.status, headers=headers)


def positive_setting(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
        if not 1 <= value <= maximum:
            raise ValueError
        return value
    except ValueError:
        raise APIError(503, "invalid_configuration", "서버의 요청 제한 설정을 확인해 주세요.") from None


class RequestGuard:
    """단일 작업자 내 전체 기능 요청에 적용하는 인증·메모리·빈도·실행 제한."""
    def __init__(self, app):
        self.app = app
        self.lock = Lock()
        self.started = deque()
        self.active = 0
        self.running = set()

    def release(self):
        with self.lock:
            self.active -= 1

    def finish_detached(self, task):
        self.release()
        if not task.cancelled() and (error := task.exception()) is not None:
            LOGGER.warning("취소된 요청의 후속 처리 실패: %s", type(error).__name__)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def private_send(message):
            if message["type"] == "http.response.start":
                message = dict(message)
                message["headers"] = [(k, v) for k, v in message.get("headers", [])
                                      if k.lower() != b"cache-control"] + [(b"cache-control", b"no-store")]
            await send(message)

        if scope["path"] == "/health" and scope["method"] == "GET":
            return await self.app(scope, receive, private_send)

        acquired = False
        response_started = False

        async def tracked_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await private_send(message)

        try:
            expected = os.getenv("SERVICE_API_KEY", "")
            if not expected.strip():
                raise APIError(503, "service_not_configured", "서버 접근 인증 설정이 필요합니다.")
            supplied = [v for k, v in scope["headers"] if k.lower() == b"x-api-key"]
            if len(supplied) != 1 or not secrets.compare_digest(supplied[0], expected.encode("utf-8")):
                raise APIError(401, "unauthorized", "접근 인증을 확인해 주세요.")

            rate = positive_setting("RATE_LIMIT_PER_MINUTE", 30, 10000)
            concurrency = positive_setting("MAX_CONCURRENT_REQUESTS", 1, 16)
            with self.lock:
                now = monotonic()
                while self.started and self.started[0] <= now - 60:
                    self.started.popleft()
                if len(self.started) >= rate:
                    raise APIError(429, "rate_limited", "요청 횟수를 초과했습니다. 잠시 후 다시 시도해 주세요.",
                                   max(1, ceil(60 - (now - self.started[0]))))
                if self.active >= concurrency:
                    raise APIError(429, "server_busy", "현재 처리 중인 요청이 많습니다. 잠시 후 다시 시도해 주세요.", 1)
                self.started.append(now)
                self.active += 1
                acquired = True

            headers = dict(scope["headers"])
            try:
                length = int(headers.get(b"content-length", b"0"))
                if length < 0:
                    raise ValueError
            except ValueError:
                raise APIError(400, "invalid_request", "요청 크기 형식을 확인해 주세요.") from None
            if length > MAX_BODY_BYTES:
                raise APIError(413, "body_too_large", "요청 본문은 64KiB 이하여야 합니다.")
            if scope["method"] in {"POST", "PUT", "PATCH"}:
                content_type = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
                if content_type != b"application/json":
                    raise APIError(415, "unsupported_media_type", "JSON 형식으로 요청해 주세요.")

            body = bytearray()
            async with asyncio.timeout(10):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body.extend(message.get("body", b""))
                    if len(body) > MAX_BODY_BYTES:
                        raise APIError(413, "body_too_large", "요청 본문은 64KiB 이하여야 합니다.")
                    if not message.get("more_body", False):
                        break
            delivered = False

            async def replay():
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            # 호출자가 기다리기를 취소해도 동기 업무 스레드는 실제로 중단되지 않는다.
            # 내부 작업은 보호하고, 그 작업의 완료 콜백으로 슬롯 소유권을 넘긴다.
            task = asyncio.create_task(self.app(scope, replay, tracked_send))
            self.running.add(task)
            task.add_done_callback(self.running.discard)
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                task.add_done_callback(self.finish_detached)
                acquired = False
                raise
        except APIError as error:
            if not response_started:
                await error_response(error)(scope, receive, private_send)
        except (requests.Timeout, TimeoutError):
            if not response_started:
                await error_response(APIError(504, "timeout", "처리 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요."))(scope, receive, private_send)
        except requests.RequestException:
            if not response_started:
                await error_response(APIError(502, "upstream_error", "외부 서비스 응답을 확인할 수 없습니다."))(scope, receive, private_send)
        except Exception as error:
            LOGGER.warning("기능 요청 처리 실패: %s", type(error).__name__)
            if not response_started:
                await error_response(APIError(500, "internal_error", "요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요."))(scope, receive, private_send)
        finally:
            if acquired:
                self.release()


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class SubscriptionRef(InputModel):
    house_manage_no: NumberID
    pblanc_no: NumberID
    supply: Literal["general", "special", "residual"] = "general"


class CashEvent(InputModel):
    date: DateInput
    amount_won: Money


class CashInput(SubscriptionRef):
    unit_scope: Label
    route: Label
    available_cash_won: Money
    loan_executions: list[CashEvent] = Field(default_factory=list, max_length=50)
    existing_loan_repayments: list[CashEvent] = Field(default_factory=list, max_length=50)


def require_keys(*names):
    if any(not os.getenv(name, "").strip() for name in names):
        raise APIError(503, "feature_not_configured", "이 기능에 필요한 외부 서비스 설정이 없습니다.")


@contextmanager
def repository():
    from notice_repository import open_repository
    repo = None
    try:
        repo = open_repository()
    except Exception:
        raise APIError(503, "storage_unavailable", "공고 저장소에 연결할 수 없습니다.") from None
    try:
        yield repo
    finally:
        repo.close()


def public_value(value):
    """원시 응답·내부 문서와 연락처를 API 응답에서 제외한다."""
    value = jsonable_encoder(value)
    if isinstance(value, dict):
        return {key: public_value(item) for key, item in value.items()
                if not key.startswith("_") and key.lower() not in {
                    "raw", "pages", "base64", "authorization", "api_key", "servicekey", "phone", "email"
                }}
    if isinstance(value, list):
        return [public_value(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)([?&](?:servicekey|api_key|token|key)=)[^&#\s]*", r"\1[생략]", value)
        value = re.sub(r"(?<!\d)\d{2,4}[-)]\s*\d{3,4}-\d{4}(?!\d)", "[연락처 생략]", value)
        value = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[연락처 생략]", value)
        value = re.sub(r"(?:담당자|성명)\s*[:：]\s*[가-힣]{2,4}", "[개인정보 생략]", value)
    return value


def success(data):
    return {"data": public_value(data)}


def public_notice(notice):
    allowed = ("provider", "notice_id", "title", "name", "region", "regions", "address", "published",
               "begin_date", "end_date", "notice_url", "pdf", "pdf_sha256", "house_manage_no", "pblanc_no",
               "routes", "move_in", "housing_type", "regulation")
    return {key: notice[key] for key in allowed if key in notice}


def subscription_list(start: date | None, end: date | None, page: int, page_size: int, within_days: int):
    from subscription_api import fetch_subscription_notices, filter_seoul_gyeonggi_notices, SubscriptionAPIError
    from search import today, day
    now = today()
    start, end = start or now - timedelta(days=90), end or now
    if end < start or (end - start).days > 366 or end > now:
        raise APIError(422, "invalid_date_range", "공고일 조회 기간은 오늘까지 최대 366일이어야 합니다.")
    require_keys("MYHOME_API_KEY")
    try:
        notices = filter_seoul_gyeonggi_notices(fetch_subscription_notices(start, end))
    except SubscriptionAPIError:
        raise APIError(502, "upstream_error", "청약 공고를 불러오지 못했습니다.") from None
    upcoming = []
    for notice in notices:
        routes = [route for route in notice.get("routes", [])
                  if (begins := day(route.get("start"))) and now <= begins <= now + timedelta(days=within_days)]
        if routes:
            upcoming.append(public_notice({**notice, "routes": routes}))
    offset = (page - 1) * page_size
    return {"items": upcoming[offset:offset + page_size], "total": len(upcoming), "page": page,
            "page_size": page_size, "reference_date": now}


def subscription_key(body: SubscriptionRef):
    from notice_contracts import NoticeKey
    return NoticeKey(SUBSCRIPTION_PROVIDER, f"{body.house_manage_no}:{body.pblanc_no}")


def approved_analysis(repo, key):
    from subscription_analysis import POLICY_VERSION
    current = repo.current_state(key)
    analysis = repo.get_published(key)
    if not current or not analysis or analysis.get("policy_version") != POLICY_VERSION:
        return None
    review = repo.get_record("review", analysis.get("analysis_id")) or {}
    if not review.get("approved") or review.get("issues"):
        return None
    for field, current_field in (("bundle_version", "version"), ("evidence_version", "evidence_version")):
        if analysis.get(field) != current.get(current_field) or review.get(field) != analysis.get(field):
            return None
    if review.get("analysis_id") != analysis.get("analysis_id") or review.get("policy_version") != POLICY_VERSION:
        return None
    return analysis


def scoped_analysis(repo, body):
    key = subscription_key(body)
    base = approved_analysis(repo, key)
    if base is None or body.supply != "special":
        return base
    from subscription_api import fetch_house_types
    from subscription_special_analysis import special_result
    require_keys("MYHOME_API_KEY")
    bundle = repo.get_current_bundle(key)
    result = special_result(repo, base, fetch_house_types(bundle.facts))
    return result.get("analysis") if result and result.get("status") == "published" else None


def subscription_analysis(body: SubscriptionRef):
    with repository() as repo:
        key = subscription_key(body)
        current = repo.current_state(key)
        if not current:
            raise APIError(404, "notice_not_found", "저장된 청약 공고를 찾을 수 없습니다.")
        analysis = scoped_analysis(repo, body)
        # 분석을 읽는 동안 정정되었다면 결과를 공개하지 않는다.
        latest = repo.current_state(key)
        if latest != current:
            analysis = None
        return {"status": "published" if analysis else "needs_review", "version": latest.get("version") if latest else None,
                "analysis": analysis, "issues": [] if analysis else ["현재 원문·정책 버전의 승인 검토가 필요합니다."]}


def subscription_analyze(body: SubscriptionRef):
    from subscription_api import fetch_subscription_notices, filter_seoul_gyeonggi_notices, SubscriptionAPIError
    from notice_processing import process_notice
    from subscription_pipeline import SubscriptionProcessingError
    from search import today
    require_keys("MYHOME_API_KEY", "UPSTAGE_API_KEY")
    now = today()
    key = subscription_key(body)
    # 식별자에 해당하는 공식 API 자료를 매번 확인한다. 요청자가 원문 URL이나 본문을 주입할 수 없다.
    try:
        notices = filter_seoul_gyeonggi_notices(fetch_subscription_notices(now - timedelta(days=365), now))
    except SubscriptionAPIError:
        raise APIError(502, "upstream_error", "청약 공고를 불러오지 못했습니다.") from None
    notice = next((n for n in notices if n.get("house_manage_no") == body.house_manage_no
                   and n.get("pblanc_no") == body.pblanc_no), None)
    if not notice:
        raise APIError(404, "notice_not_found", "최근 1년의 서울·경기 공고에서 찾을 수 없습니다.")
    with repository() as repo:
        try:
            outcome = process_notice(notice, repo, product="subscription")
            if body.supply == "special" and (base := approved_analysis(repo, key)):
                from subscription_api import fetch_house_types
                from subscription_special_analysis import prepare_special_analysis
                prepare_special_analysis(repo, key, base, fetch_house_types(notice))
        except SubscriptionProcessingError:
            raise APIError(502, "processing_failed", "공식 원문 수집 또는 분석에 실패했습니다.") from None
    result = subscription_analysis(body)
    result["processing_status"] = outcome.get("status", "needs_review")
    return result


def subscription_cash(body: CashInput):
    from subscription_cash import calculate_cash
    with repository() as repo:
        key = subscription_key(body)
        current = repo.current_state(key)
        analysis = scoped_analysis(repo, body)
        if not analysis:
            raise APIError(409, "analysis_unavailable", "현재 버전에서 승인된 분석이 필요합니다.")
        units = [unit for unit in analysis.get("facts", {}).get("unit_plans", [])
                 if unit.get("unit_scope") == body.unit_scope and unit.get("route") == body.route
                 and unit.get("status") == "verified"]
        if len(units) != 1:
            raise APIError(422, "unit_unavailable", "검증된 공급 유형과 주택형을 선택해 주세요.")
        unit = units[0]
        result = calculate_cash(unit["payments"], [row.model_dump(mode="json") for row in body.loan_executions],
                                [row.model_dump(mode="json") for row in body.existing_loan_repayments], unit.get("costs", []))
        if repo.current_state(key) != current:
            raise APIError(409, "notice_changed", "공고가 변경되었습니다. 현재 승인 분석으로 다시 비교해 주세요.")
        peak = result.get("max_cash_need_won")
        return {"unit_scope": body.unit_scope, "route": body.route, "version": analysis["bundle_version"],
                "calculation": result, "shortfall_won": max(0, peak - body.available_cash_won) if peak is not None else None,
                "notes": ["입력한 대출 실행은 가정이며 실제 대출 가능 여부를 보장하지 않습니다.",
                          "세금·이자·등기비 등 원문에 없는 비용은 별도입니다."]}


@asynccontextmanager
async def lifespan(application):
    if not os.getenv("PYTHON_DOTENV_DISABLED"):
        load_dotenv(ROOT / ".env", override=False)
    yield


def create_app() -> FastAPI:
    application = FastAPI(title="살펴집 청약 API", lifespan=lifespan,
                          docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    application.add_middleware(RequestGuard)

    @application.exception_handler(APIError)
    async def api_error(_request, error):
        return error_response(error)

    @application.exception_handler(RequestValidationError)
    async def invalid_input(_request, _error):
        return error_response(APIError(422, "invalid_input", "입력 형식과 허용 범위를 확인해 주세요."))

    @application.exception_handler(StarletteHTTPException)
    async def http_error(_request, error):
        return error_response(APIError(error.status_code, "http_error", {
            404: "요청한 경로를 찾을 수 없습니다.", 405: "지원하지 않는 요청 방식입니다."
        }.get(error.status_code, "요청을 처리할 수 없습니다.")))

    @application.get("/health")
    async def health():
        return {"status": "ok"}

    @application.get("/api/subscriptions")
    def subscriptions(start: DateInput | None = None, end: DateInput | None = None,
                      page: Annotated[int, Query(ge=1, le=10000)] = 1,
                      page_size: Annotated[int, Query(ge=1, le=20)] = 8,
                      within_days: Annotated[int, Query(ge=1, le=366)] = 30):
        return success(subscription_list(start, end, page, page_size, within_days))

    @application.get("/api/subscriptions/{house_manage_no}/{pblanc_no}/analysis")
    def analysis(house_manage_no: Annotated[str, PathParameter(pattern=r"^[0-9]{1,20}$")],
                 pblanc_no: Annotated[str, PathParameter(pattern=r"^[0-9]{1,20}$")],
                 supply: Literal["general", "special", "residual"] = "general"):
        return success(subscription_analysis(SubscriptionRef(house_manage_no=house_manage_no,
                                                              pblanc_no=pblanc_no, supply=supply)))

    @application.post("/api/subscriptions/analyze")
    def analyze_subscription(body: SubscriptionRef):
        return success(subscription_analyze(body))

    @application.post("/api/subscriptions/compare-cash")
    def compare_cash(body: CashInput):
        return success(subscription_cash(body))

    return application


app = create_app()
