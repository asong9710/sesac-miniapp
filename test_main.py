"""실제 비밀 파일·외부 API 없이 청약 전용 서버를 검증한다."""
from concurrent.futures import ThreadPoolExecutor
import asyncio
import importlib
import os
import secrets
import threading

import httpx
import pytest
import requests
from fastapi.testclient import TestClient

pytestmark = pytest.mark.smoke
BODY = {"house_manage_no": "2027000001", "pblanc_no": "2027000002"}
ANALYZE = "/api/subscriptions/analyze"


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("SERVICE_API_KEY", secrets.token_urlsafe(32))
    monkeypatch.setenv("HOUSING_PIPELINE_DB_PATH", str(tmp_path / "housing.sqlite"))
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "30")
    monkeypatch.delenv("MAX_CONCURRENT_REQUESTS", raising=False)
    for name in ("SUPABASE_DB_URL", "UPSTAGE_API_KEY", "MYHOME_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    def blocked(*args, **kwargs):
        pytest.fail("테스트에서 외부 API에 접속했습니다.")
    monkeypatch.setattr(requests.sessions.Session, "request", blocked)


@pytest.fixture
def server():
    return importlib.import_module("main")


@pytest.fixture
def client(server):
    with TestClient(server.create_app(), raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def headers():
    return {"X-API-Key": os.environ["SERVICE_API_KEY"]}


def test_health_survives_missing_keys_without_database(client, monkeypatch, tmp_path):
    monkeypatch.delenv("SERVICE_API_KEY")
    assert client.get("/health").json() == {"status": "ok"}
    assert not (tmp_path / "housing.sqlite").exists()
    assert client.post(ANALYZE, json=BODY).status_code == 503


@pytest.mark.parametrize("header", [{}, {"X-API-Key": ""}, {"X-API-Key": "invalid"}])
def test_authentication_precedes_body_validation(client, header):
    response = client.post(ANALYZE, content=b"{", headers=header)
    assert response.status_code == 401
    assert set(response.json()) == {"error"}


@pytest.mark.parametrize("body", [{}, {**BODY, "house_manage_no": " "},
    {**BODY, "pblanc_no": "1" * 21}, {**BODY, "house_manage_no": True}, {**BODY, "messages": []}])
def test_invalid_input_does_not_call_external_services(client, headers, body):
    response = client.post(ANALYZE, json=body, headers=headers)
    assert response.status_code == 422
    assert "input" not in response.json()["error"]


def test_only_subscription_features_are_exposed(client, headers):
    for path in ("/api/rentals/search", "/api/rentals/compare", "/api/notices/quotes", "/api/neighborhood/analyze"):
        assert client.post(path, json={}, headers=headers).status_code == 404


def test_body_limit_applies_to_streamed_body(client, headers):
    response = client.post(ANALYZE, headers={**headers, "Content-Type": "application/json"},
        content=(part for part in [b'{"house_manage_no":"', b"1" * 65536, b'"}']))
    assert response.status_code == 413


def test_content_type_and_json_errors_are_consistent(client, headers):
    assert client.post(ANALYZE, content=b"{}", headers=headers).status_code == 415
    response = client.post(ANALYZE, content=b"{", headers={**headers, "Content-Type": "application/json"})
    assert response.status_code == 422
    assert set(response.json()) == {"error"}


def test_valid_response_is_private_and_no_cors(client, headers, server, monkeypatch):
    monkeypatch.setattr(server, "subscription_analyze", lambda body: {"notice_id": body.pblanc_no})
    response = client.post(ANALYZE, headers=headers, json=BODY)
    assert response.status_code == 200
    assert response.json()["data"]["notice_id"] == "2027000002"
    assert response.headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in response.headers


def test_rate_limit_is_shared_and_health_exempt(server, headers, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    now = [100.0]
    monkeypatch.setattr(server, "monotonic", lambda: now[0])
    monkeypatch.setattr(server, "subscription_analyze", lambda _: {})
    with TestClient(server.create_app()) as client:
        assert client.post(ANALYZE, headers=headers, json=BODY).status_code == 200
        denied = client.get("/api/subscriptions", headers=headers)
        assert denied.status_code == 429
        assert int(denied.headers["Retry-After"]) >= 1
        assert client.get("/health").status_code == 200
        now[0] += 61
        assert client.post(ANALYZE, headers=headers, json=BODY).status_code == 200


def test_default_concurrency_is_one_and_slot_recovers(server, headers, monkeypatch):
    started, release = threading.Event(), threading.Event()
    def slow(_):
        started.set()
        assert release.wait(5)
        return {}
    monkeypatch.setattr(server, "subscription_analyze", slow)
    with TestClient(server.create_app()) as client, ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(client.post, ANALYZE, headers=headers, json=BODY)
        try:
            assert started.wait(3)
            assert client.get("/health").status_code == 200
            assert client.post(ANALYZE, headers=headers, json=BODY).status_code == 429
        finally:
            release.set()
        assert running.result().status_code == 200
        assert client.post(ANALYZE, headers=headers, json=BODY).status_code == 200


@pytest.mark.parametrize("exc,status", [(requests.Timeout,504), (requests.ConnectionError,502), (RuntimeError,500)])
def test_external_failures_are_sanitized_and_slot_recovers(server, headers, monkeypatch, exc, status):
    marker = secrets.token_urlsafe(32)
    def fail(_):
        raise exc(marker)
    monkeypatch.setattr(server, "subscription_analyze", fail)
    with TestClient(server.create_app(), raise_server_exceptions=False) as client:
        response = client.post(ANALYZE, headers=headers, json=BODY)
        assert response.status_code == status
        assert marker not in response.text
        monkeypatch.setattr(server, "subscription_analyze", lambda _: {})
        assert client.post(ANALYZE, headers=headers, json=BODY).status_code == 200


def seed_analysis(tmp_path, *, publish=True, policy=None):
    from notice_contracts import NoticeKey, NoticeBundle
    from notice_repository import NoticeRepository
    from subscription_analysis import POLICY_VERSION
    key = NoticeKey("한국부동산원 청약홈", "2027000001:2027000002")
    repo = NoticeRepository(tmp_path / "housing.sqlite")
    repo.save_bundle(NoticeBundle(key, "v1", [], status="fetched", facts={
        "notice_id": key.source_id, "provider": key.provider, "region": "서울", "name": "시험 공고",
        "house_manage_no": "2027000001", "pblanc_no": "2027000002", "routes": []}))
    draft = {"analysis_id": "analysis-1", "key": {"provider": key.provider, "source_id": key.source_id},
             "bundle_version": "v1", "evidence_version": "e1", "policy_version": policy or POLICY_VERSION,
             "summary": "공식 근거를 확인한 분석", "facts": {"unit_plans": [{
                 "route": "일반공급", "unit_scope": "59A", "status": "verified", "payments": [
                     {"date": "2027-01-05", "amount_won": 1000},
                     {"date": "2027-02-05", "amount_won": 2000}], "costs": []}]}}
    repo.save_analysis(draft)
    if publish:
        decision = {k: draft[k] for k in ("analysis_id", "key", "bundle_version", "evidence_version", "policy_version")}
        decision.update(approved=True, issues=[])
        repo.save_review(decision)
        assert repo.publish_if_current(decision)
    repo.close()
    return key


def test_approved_analysis_is_hidden_after_revision(client, headers, tmp_path):
    from notice_contracts import NoticeBundle
    from notice_repository import NoticeRepository
    key = seed_analysis(tmp_path)
    path = "/api/subscriptions/2027000001/2027000002/analysis"
    response = client.get(path, headers=headers)
    assert response.status_code == 200
    assert response.json()["data"]["analysis"]["summary"] == "공식 근거를 확인한 분석"
    repo = NoticeRepository(tmp_path / "housing.sqlite")
    repo.save_bundle(NoticeBundle(key, "v2", [], status="fetched"))
    repo.close()
    revised = client.get(path, headers=headers)
    assert revised.status_code == 200
    assert revised.json()["data"]["analysis"] is None
    assert "공식 근거를 확인한 분석" not in revised.text


@pytest.mark.parametrize("options", [{"publish": False}, {"policy": "old-policy"}])
def test_unapproved_or_outdated_policy_is_not_exposed(client, headers, tmp_path, options):
    seed_analysis(tmp_path, **options)
    response = client.get("/api/subscriptions/2027000001/2027000002/analysis", headers=headers)
    assert response.status_code == 200
    assert response.json()["data"]["analysis"] is None


def test_cash_comparison_uses_verified_payments_without_saving_personal_input(client, headers, tmp_path):
    from notice_repository import NoticeRepository
    seed_analysis(tmp_path)
    body = {"house_manage_no": "2027000001", "pblanc_no": "2027000002", "unit_scope": "59A",
            "route": "일반공급", "available_cash_won": 1800,
            "loan_executions": [{"date": "2027-02-05", "amount_won": 500}]}
    response = client.post("/api/subscriptions/compare-cash", headers=headers, json=body)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["calculation"]["max_cash_need_won"] == 2500
    assert data["shortfall_won"] == 700
    repo = NoticeRepository(tmp_path / "housing.sqlite")
    assert repo.execute("SELECT COUNT(*) AS count FROM housing_records WHERE kind=?", ("analysis",)).fetchone()["count"] == 1
    assert {row["kind"] for row in repo.execute("SELECT kind FROM housing_records")} == {"analysis", "review"}
    repo.close()


def test_subscription_listing_filters_region_and_start_date(client, headers, monkeypatch):
    from datetime import timedelta
    import subscription_api
    from search import today
    monkeypatch.setenv("MYHOME_API_KEY", secrets.token_urlsafe(32))
    current = today()
    items = [{"notice_id": name, "name": name, "region": region, "routes": [
        {"kind": "general", "start": day.isoformat(), "end": (current + timedelta(days=20)).isoformat()}]}
        for name, region, day in [("future", "서울", current + timedelta(days=1)),
                                  ("started", "서울", current - timedelta(days=1)),
                                  ("other", "충남", current + timedelta(days=1))]]
    monkeypatch.setattr(subscription_api, "fetch_subscription_notices", lambda *_: items)
    response = client.get("/api/subscriptions", headers=headers)
    assert response.status_code == 200
    assert [item["notice_id"] for item in response.json()["data"]["items"]] == ["future"]


def test_no_key_does_not_mean_empty_subscription_results(client, headers):
    response = client.get("/api/subscriptions", headers=headers)
    assert response.status_code == 503


def test_analyze_endpoint_does_not_return_unapproved_draft(client, headers, tmp_path, monkeypatch):
    import subscription_api
    import notice_processing
    from notice_contracts import NoticeKey, NoticeBundle
    monkeypatch.setenv("MYHOME_API_KEY", secrets.token_urlsafe(32))
    monkeypatch.setenv("UPSTAGE_API_KEY", secrets.token_urlsafe(32))
    notice = {"provider": "한국부동산원 청약홈", "notice_id": "2027000001:2027000002", "region": "서울",
              "house_manage_no": "2027000001", "pblanc_no": "2027000002", "name": "시험 공고", "routes": []}
    monkeypatch.setattr(subscription_api, "fetch_subscription_notices", lambda *_: [notice])
    def process(value, repo, *, product):
        assert product == "subscription"
        key = NoticeKey(value["provider"], value["notice_id"])
        repo.save_bundle(NoticeBundle(key, "v1", [], status="fetched", facts=value))
        return {"status": "held", "draft": {"summary": "비공개 초안"}}
    monkeypatch.setattr(notice_processing, "process_notice", process)
    response = client.post("/api/subscriptions/analyze", headers=headers,
                           json={"house_manage_no": "2027000001", "pblanc_no": "2027000002"})
    assert response.status_code == 200
    assert response.json()["data"]["analysis"] is None
    assert response.json()["data"]["processing_status"] == "held"
    assert "비공개 초안" not in response.text


def test_cancelled_request_keeps_slot_until_actual_work_finishes(server, headers, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENT_REQUESTS", "1")
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    def slow(_):
        started.set()
        try:
            assert release.wait(5)
            return {}
        finally:
            finished.set()
    monkeypatch.setattr(server, "subscription_analyze", slow)

    async def scenario():
        application = server.create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(application), base_url="http://test") as client:
            first = asyncio.create_task(client.post(ANALYZE, headers=headers, json=BODY))
            try:
                assert await asyncio.to_thread(started.wait, 3)
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                assert not finished.is_set()
                second = await client.post(ANALYZE, headers=headers, json=BODY)
                assert second.status_code == 429
            finally:
                release.set()
                await asyncio.to_thread(finished.wait, 3)
            # 완료 콜백이 슬롯을 반환한 뒤 다음 요청을 받을 수 있어야 한다.
            for _ in range(100):
                await asyncio.sleep(.005)
                response = await client.post(ANALYZE, headers=headers, json=BODY)
                if response.status_code != 429:
                    break
            assert response.status_code == 200
    asyncio.run(scenario())
