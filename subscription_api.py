"""청약홈 분양정보 API 어댑터. 마이홈과 같은 MYHOME_API_KEY를 사용합니다."""
from __future__ import annotations

from datetime import date, timedelta
import os
from typing import Any

import requests

from web_retry import send

BASE = "https://api.odcloud.kr/api/ApplyhomeInfoDetailSvc/v1"
LIST_OPERATIONS = ("getAPTLttotPblancDetail", "getRemndrLttotPblancDetail")
PAGE_SIZE = 100
TIMEOUT = 20
SUPPORTED_SUBSCRIPTION_REGIONS = {"서울", "서울특별시", "경기", "경기도"}


class SubscriptionAPIError(RuntimeError):
    """청약홈 API 연결 또는 응답 오류."""


def configured() -> bool:
    return bool(os.getenv("MYHOME_API_KEY", "").strip())


def _rows(payload: Any) -> list[dict]:
    if not isinstance(payload, dict):
        raise SubscriptionAPIError("청약홈 응답 형식이 올바르지 않습니다.")
    rows = payload.get("data")
    if rows is None and isinstance(payload.get("response"), dict):
        rows = payload["response"].get("body", {}).get("items", {}).get("item", [])
    if isinstance(rows, dict):
        rows = [rows]
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise SubscriptionAPIError("청약홈 공고 목록 형식을 확인할 수 없습니다.")
    return [row for row in rows if isinstance(row, dict)]


def _call(operation: str, start: date, end: date, page: int) -> dict:
    key = os.getenv("MYHOME_API_KEY", "").strip()
    if not key:
        return {"data": []}
    params = {
        "serviceKey": key,
        "page": page,
        "perPage": PAGE_SIZE,
        "cond[RCRIT_PBLANC_DE::GTE]": start.isoformat(),
        "cond[RCRIT_PBLANC_DE::LTE]": end.isoformat(),
        "returnType": "JSON",
    }
    try:
        response = send(requests.get, f"{BASE}/{operation}", params=params, timeout=TIMEOUT)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise SubscriptionAPIError("청약홈 분양정보를 불러오지 못했습니다.") from exc
    if isinstance(payload, dict) and payload.get("errMsg"):
        raise SubscriptionAPIError("청약홈 API가 오류를 반환했습니다.")
    return payload


# 청약홈이 가르는 그대로입니다. kind 는 세대수·상세 조회에 쓰는 값이라 그대로 두고,
# 화면에서 나눠 보여 줄 이름만 group 으로 따로 답니다.
RESIDUAL_GROUPS = (("불법", "illegal", "불법행위 재공급"), ("임의", "arbitrary", "임의공급"))
RANK_ROUTES = (("rank1", "1순위", "GNRL_RNK1"), ("rank2", "2순위", "GNRL_RNK2"))
AREA_PARTS = ("CRSPAREA", "ETC_GG", "ETC_AREA")


def _rank_period(row: dict, prefix: str) -> tuple:
    """1·2순위 접수 기간입니다.

    해당지역·기타경기·기타지역이 하루씩 달라 날짜가 여섯 칸에 흩어져 있습니다.
    비어 있는 지역을 빼고 가장 이른 날과 늦은 날로 한 기간을 만듭니다."""
    dates = sorted(str(value) for part in AREA_PARTS for suffix in ("RCPTDE", "ENDDE")
                   if (value := row.get(f"{prefix}_{part}_{suffix}")))
    return (dates[0], dates[-1]) if dates else (None, None)


def _routes(row: dict, residual: bool) -> list[dict]:
    if residual:
        name = str(row.get("HOUSE_SECD_NM") or "").strip()
        group = next((key for mark, key, _ in RESIDUAL_GROUPS if mark in name), "residual")
        label = next((text for mark, _, text in RESIDUAL_GROUPS if mark in name), "무순위")
        return [{"kind": "residual", "group": group, "label": label,
                 "start": row.get("GNRL_RCEPT_BGNDE") or row.get("SUBSCRPT_RCEPT_BGNDE"),
                 "end": row.get("GNRL_RCEPT_ENDDE") or row.get("SUBSCRPT_RCEPT_ENDDE")}]
    routes = []
    if row.get("SPSPLY_RCEPT_BGNDE") or row.get("SPSPLY_RCEPT_ENDDE"):
        routes.append({"kind": "special", "group": "special", "label": "특별공급",
                       "start": row.get("SPSPLY_RCEPT_BGNDE"), "end": row.get("SPSPLY_RCEPT_ENDDE")})
    # 1순위와 2순위는 접수일이 따로 있습니다. 한 덩이로 묶으면 2순위까지 기다릴 수 있는
    # 공고와 1순위에서 끝나는 공고가 같아 보입니다.
    for group, label, prefix in RANK_ROUTES:
        start, end = _rank_period(row, prefix)
        if start:
            routes.append({"kind": "general", "group": group, "label": label,
                           "start": start, "end": end})
    # 순위별 날짜가 없는 공고는 예전처럼 일반공급 한 덩이로 둡니다.
    if not any(route["kind"] == "general" for route in routes) and (
            row.get("RCEPT_BGNDE") or row.get("RCEPT_ENDDE")):
        routes.append({"kind": "general", "group": "rank1", "label": "일반공급",
                       "start": row.get("RCEPT_BGNDE"), "end": row.get("RCEPT_ENDDE")})
    if not routes:
        routes.append({"kind": "general", "group": "rank1", "label": "일반공급",
                       "start": None, "end": None})
    return routes


def normalize_notice(row: dict, residual: bool = False) -> dict:
    """청약홈 필드명을 화면·분석에서 쓰는 공통 필드로 변환합니다."""
    house_id = str(row.get("HOUSE_MANAGE_NO") or "").strip()
    notice_id = str(row.get("PBLANC_NO") or "").strip()
    if not house_id or not notice_id:
        raise SubscriptionAPIError("공고 식별값이 없는 응답 행은 사용할 수 없습니다.")
    is_residual = residual and str(row.get("HOUSE_SECD") or "") in {"04", "06"}
    return {
        "notice_id": f"{house_id}:{notice_id}",
        "provider": "한국부동산원 청약홈",
        "house_manage_no": house_id,
        "pblanc_no": notice_id,
        "name": str(row.get("HOUSE_NM") or "공고명 확인 필요"),
        "region": str(row.get("SUBSCRPT_AREA_CODE_NM") or "지역 확인 필요"),
        "address": str(row.get("HSSPLY_ADRES") or "위치 확인 필요"),
        "published": row.get("RCRIT_PBLANC_DE"),
        "move_in": row.get("MVN_PREARNGE_YM"),
        "total_units": row.get("TOT_SUPLY_HSHLDCO"),
        "housing_code": row.get("HOUSE_SECD"),
        "housing_type": row.get("HOUSE_SECD_NM"),
        "regulation": {
            "overheated": row.get("SPECLT_RDN_EARTH_AT"),
            "adjustment": row.get("MDAT_TRGET_AREA_SECD"),
            "price_cap": row.get("PARCPRC_ULS_AT"),
        },
        "homepage": row.get("HMPG_ADRES") or "",
        "routes": _routes(row, is_residual),
        "raw": row,
    }


def _application_start(value: Any) -> date | None:
    """청약홈 접수 시작일을 날짜로 변환합니다. 확인할 수 없는 값은 제외할 수 있게 None을 돌려줍니다."""
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if len(text) == 8 and text.isdigit():
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    elif len(text) >= 10:
        text = text[:10].replace(".", "-").replace("/", "-")
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def filter_future_application_notices(notices: list[dict], today: date,
                                      within_days: int | None = None) -> list[dict]:
    """접수 기간이 아직 남아 있는 공급 유형만 남깁니다.

    within_days 를 주면 오늘부터 그만큼 사이에 접수가 열려 있는 것만 남깁니다.
    시작일만 보면 이미 접수 중인 공고가 빠집니다. 오늘 접수를 시작하는 것도,
    오늘 끝나는 것도, 어제 시작해 다음 주에 끝나는 것도 지금 신청할 수 있습니다.
    종료일을 못 읽으면 시작일 하루짜리로 봅니다."""
    last = today + timedelta(days=within_days) if within_days is not None else None
    upcoming = []
    for notice in notices:
        routes = []
        for route in notice.get("routes", []):
            start = _application_start(route.get("start"))
            if start is None:
                continue
            end = _application_start(route.get("end")) or start
            # 접수 기간이 오늘부터 상한까지와 한 날이라도 겹치면 남깁니다.
            if end >= today and (last is None or start <= last):
                routes.append(route)
        if routes:
            upcoming.append({**notice, "routes": routes})
    return upcoming


def filter_seoul_gyeonggi_notices(notices: list[dict]) -> list[dict]:
    """공급지역이 서울 또는 경기도인 청약홈 공고만 남깁니다."""
    return [notice for notice in notices
            if "".join(str(notice.get("region") or "").split()) in SUPPORTED_SUBSCRIPTION_REGIONS]


def fetch_subscription_notices(start: date, end: date) -> list[dict]:
    """일반 APT와 APT 잔여세대를 조회하고 중복 공고를 합칩니다."""
    if not configured():
        return []
    if end < start:
        raise ValueError("조회 종료일은 시작일보다 빠를 수 없습니다.")
    results: dict[str, dict] = {}
    for operation, residual in ((LIST_OPERATIONS[0], False), (LIST_OPERATIONS[1], True)):
        page = 1
        while True:
            payload = _call(operation, start, end, page)
            rows = _rows(payload)
            for row in rows:
                try:
                    notice = normalize_notice(row, residual=residual)
                except SubscriptionAPIError:
                    continue
                current = results.get(notice["notice_id"])
                if current:
                    current["routes"].extend(r for r in notice["routes"]
                                             if r["kind"] not in {old["kind"] for old in current["routes"]})
                    continue
                results[notice["notice_id"]] = notice
            total = payload.get("totalCount") or payload.get("matchCount")
            if len(rows) < PAGE_SIZE or (total is not None and page * PAGE_SIZE >= int(total)):
                break
            page += 1
    return sorted(results.values(), key=lambda n: (n.get("published") or "", n["name"]), reverse=True)


def fetch_house_types(notice: dict) -> list[dict]:
    """공고 식별자로 주택형·공급 금액·공급 세대를 조회합니다."""
    operation = "getRemndrLttotPblancMdl" if any(r["kind"] == "residual" for r in notice["routes"]) else "getAPTLttotPblancMdl"
    key = os.getenv("MYHOME_API_KEY", "").strip()
    if not key:
        return []
    params = {"serviceKey": key, "page": 1, "perPage": PAGE_SIZE,
              "cond[HOUSE_MANAGE_NO::EQ]": notice["house_manage_no"],
              "cond[PBLANC_NO::EQ]": notice["pblanc_no"], "returnType": "JSON"}
    try:
        response = send(requests.get, f"{BASE}/{operation}", params=params, timeout=TIMEOUT)
        response.raise_for_status()
        return _rows(response.json())
    except (requests.RequestException, ValueError) as exc:
        raise SubscriptionAPIError("주택형 상세 정보를 불러오지 못했습니다.") from exc
