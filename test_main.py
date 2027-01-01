"""실제 비밀 파일·외부 API 없이 서버 경계를 확인한다."""
from concurrent.futures import ThreadPoolExecutor
import asyncio
import importlib
import secrets
import threading

import pytest
from fastapi.testclient import TestClient
import requests
import httpx

pytestmark = pytest.mark.smoke


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("SERVICE_API_KEY", secrets.token_urlsafe(32))
    monkeypatch.setenv("HOUSING_PIPELINE_DB_PATH", str(tmp_path / "housing.sqlite"))
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "30")
    monkeypatch.setenv("MAX_CONCURRENT_REQUESTS", "2")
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
def headers(monkeypatch):
    import os
    return {"X-API-Key": os.environ["SERVICE_API_KEY"]}


def test_health_survives_missing_keys_and_does_not_initialize_database(client, monkeypatch, tmp_path):
    monkeypatch.delenv("SERVICE_API_KEY")
    assert client.get("/health").json() == {"status": "ok"}
    assert not (tmp_path / "housing.sqlite").exists()
    assert client.post("/api/neighborhood/analyze", json={"address": "수원 KT 위즈파크"}).status_code == 503


@pytest.mark.parametrize("header", [{}, {"X-API-Key": ""}, {"X-API-Key": "일치하지 않음"}])
def test_authentication_precedes_body_validation(client, header):
    # HTTP 헤더는 ASCII만 허용하므로 비ASCII 값도 원시 바이트로 전달한다.
    header = {k: v.encode() for k, v in header.items()}
    response = client.post("/api/neighborhood/analyze", content=b"{", headers=header)
    assert response.status_code == 401
    assert set(response.json()) == {"error"}


def test_valid_request_returns_business_data(client, headers, server, monkeypatch):
    monkeypatch.setattr(server, "neighborhood_analysis", lambda body: {"address": body.address})
    response = client.post("/api/neighborhood/analyze", headers=headers, json={"address": "  수원 KT 위즈파크  "})
    assert response.status_code == 200
    assert response.json()["data"]["address"] == "수원 KT 위즈파크"
    assert response.headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("body", [{}, {"address": "   "}, {"address": "가" * 201}, {"address": "수원", "messages": []}])
def test_invalid_input_is_rejected_without_echoing_body(client, headers, body):
    response = client.post("/api/neighborhood/analyze", json=body, headers=headers)
    assert response.status_code == 422
    assert "input" not in response.json()["error"]
    assert "가" * 201 not in response.text


def test_body_limit_applies_to_streamed_body(client, headers):
    response = client.post("/api/neighborhood/analyze", headers={**headers, "Content-Type": "application/json"},
                           content=(chunk for chunk in [b'{"address":"', b"a" * 65536, b'"}']))
    assert response.status_code == 413


def test_content_type_and_json_errors_have_consistent_responses(client, headers):
    response = client.post("/api/neighborhood/analyze", content=b"{}", headers=headers)
    assert response.status_code == 415
    response = client.post("/api/neighborhood/analyze", content=b"{", headers={**headers, "Content-Type": "application/json"})
    assert response.status_code == 422
    assert set(response.json()) == {"error"}


def test_rate_limit_is_shared_between_routes_and_health_is_exempt(server, headers, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    now = [100.0]
    monkeypatch.setattr(server, "monotonic", lambda: now[0])
    monkeypatch.setattr(server, "neighborhood_analysis", lambda _: {})
    with TestClient(server.create_app()) as client:
        assert client.post("/api/neighborhood/analyze", headers=headers, json={"address": "수원"}).status_code == 200
        denied = client.get("/api/subscriptions", headers=headers)
        assert denied.status_code == 429
        assert int(denied.headers["Retry-After"]) >= 1
        assert client.get("/health").status_code == 200
        now[0] += 61
        assert client.post("/api/neighborhood/analyze", headers=headers, json={"address": "수원"}).status_code == 200


def test_concurrency_rejects_extra_request_and_releases_slot(server, headers, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENT_REQUESTS", "1")
    started, release = threading.Event(), threading.Event()
    def slow(body):
        started.set()
        assert release.wait(5)
        return {"address": body.address}
    monkeypatch.setattr(server, "neighborhood_analysis", slow)
    with TestClient(server.create_app()) as client, ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(client.post, "/api/neighborhood/analyze", headers=headers, json={"address": "수원"})
        try:
            assert started.wait(5)
            assert client.get("/health").status_code == 200
            assert client.post("/api/neighborhood/analyze", headers=headers, json={"address": "서울"}).status_code == 429
        finally:
            release.set()
        assert running.result().status_code == 200
        assert client.post("/api/neighborhood/analyze", headers=headers, json={"address": "서울"}).status_code == 200


@pytest.mark.parametrize("exc, status", [(requests.Timeout, 504), (requests.ConnectionError, 502), (RuntimeError, 500)])
def test_external_failures_are_sanitized_and_slot_is_released(server, headers, monkeypatch, exc, status):
    monkeypatch.setenv("MAX_CONCURRENT_REQUESTS", "1")
    marker = secrets.token_urlsafe(32)
    def fail(_):
        raise exc(marker)
    monkeypatch.setattr(server, "neighborhood_analysis", fail)
    with TestClient(server.create_app(), raise_server_exceptions=False) as client:
        response = client.post("/api/neighborhood/analyze", headers=headers, json={"address": "수원"})
        assert response.status_code == status
        assert marker not in response.text
        monkeypatch.setattr(server, "neighborhood_analysis", lambda _: {})
        assert client.post("/api/neighborhood/analyze", headers=headers, json={"address": "수원"}).status_code == 200


PROFILE = {"birth": "1997-01-01", "household": 1, "marriage": "미혼",
           "children": "없음", "monthly_income_man": 0}


@pytest.mark.parametrize("change", [{"birth": "2999-01-01"}, {"birth": 0}, {"household": True},
                                     {"monthly_income_man": -1}, {"national": "추측"}])
def test_rental_profile_rejects_invalid_values(client, headers, change):
    response = client.post("/api/rentals/search", headers=headers,
                           json={"regions": ["서울"], "profile": {**PROFILE, **change}})
    assert response.status_code == 422


def test_rental_search_returns_real_domain_result_and_does_not_store_profile(client, headers, monkeypatch, tmp_path):
    import housing
    row = dict(pblancNm="공공임대 모집", pblancId="100", suplyInsttNm="공공임대", brtcNm="서울특별시",
               fullAdres="서울특별시 동대문구 장안벚꽃로 317", signguNm="동대문구",
               beginDe="20200101", endDe="20990110", rentGtn=3000000, mtRntchrg=500000,
               url="https://www.myhome.go.kr")
    monkeypatch.setenv("MYHOME_API_KEY", secrets.token_urlsafe(32))
    monkeypatch.setattr(housing, "fetch_myhome_announcements", lambda _: (housing.group_announcements([row]), []))
    monkeypatch.setattr(housing, "fetch_notice_document", lambda _: ([], None, None))
    response = client.post("/api/rentals/search", headers=headers,
                           json={"regions": ["서울"], "profile": PROFILE})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["notice"]["notice_id"] == "공공임대:100"
    assert data["items"][0]["review"]["status"] in ("자동 판단 불가", "추가 입력 필요")
    assert "raw" not in data["items"][0]["notice"]
    from notice_repository import NoticeRepository
    repo = NoticeRepository(tmp_path / "housing.sqlite")
    try:
        encoded = " ".join(row["payload"] for row in repo.execute("SELECT payload FROM housing_records"))
        assert PROFILE["birth"] not in encoded
    finally:
        repo.close()


def test_unknown_or_cross_region_districts_are_rejected(client, headers):
    response = client.post("/api/rentals/search", headers=headers,
                           json={"regions": ["서울"], "districts": ["수원시"], "profile": PROFILE})
    assert response.status_code == 422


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


def test_additional_household_choice_is_normalized_for_rule_engine(server):
    from test_rental_result_view import _general_rules
    profile = server.normalized_profile(server.RentalProfile(**PROFILE))
    server.apply_answers(_general_rules(), profile, {"general_members": "3인"})
    assert profile["general_members"] == 3


def test_quote_endpoint_verifies_quotes_against_official_source(client, headers, server, monkeypatch):
    import eligibility
    import quote_source
    monkeypatch.setenv("UPSTAGE_API_KEY", secrets.token_urlsafe(32))
    notice = {"provider": "공공임대", "notice_id": "시험공고", "pages": ["신청자격 무주택세대구성원"],
              "title": "시험 공고", "pdf": "https://official.example/notice.pdf"}
    monkeypatch.setattr(server, "find_rental", lambda _: notice)
    monkeypatch.setattr(quote_source, "eligibility_source", lambda *_: ({1: notice["pages"][0]}, "앞쪽 발췌"))
    def model(messages, **settings):
        assert PROFILE["birth"] not in str(messages)
        return {"choices": [{"message": {"content": '{"items":[{"page":1,"quote":"신청자격 무주택세대구성원"},{"page":1,"quote":"입력에 없는 임의의 문장"}]}'}}]}
    monkeypatch.setattr(eligibility, "chat", model)
    response = client.post("/api/notices/quotes", headers=headers,
                           json={"provider": "공공임대", "notice_id": "시험공고"})
    assert response.status_code == 200
    assert response.json()["data"]["items"] == ["PDF 1쪽 · 신청자격 무주택세대구성원"]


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


def test_neighborhood_reports_distance_estimates_and_unknown_data(client, headers, monkeypatch):
    import surroundings
    monkeypatch.setattr(surroundings, "analyze", lambda _: {
        "address": "수원", "nearby": {"공원": [{"name": "시험 공원", "meters": 400}]}, "air": None})
    response = client.post("/api/neighborhood/analyze", headers=headers, json={"address": "수원"})
    assert response.status_code == 200
    result = response.json()["data"]
    assert result["nearby"]["공원"][0]["walk_minutes_estimate"] == [5, 8]
    assert result["air"] is None
    assert any("미확인" in note for note in result["notes"])


def test_rental_comparisons_do_not_reuse_previous_profile(client, headers, server, monkeypatch):
    from notice_contracts import NoticeKey, RuleSourceSnapshot
    from test_rental_result_view import _general_rules
    import rental_dispatch
    context = RuleSourceSnapshot(NoticeKey("공공임대", "result"), "v1", "normalized", "ready", rules=_general_rules())
    monkeypatch.setattr(server, "find_rental", lambda _: {"notice_id": "result", "provider": "공공임대",
                                                        "title": "일반 매입임대", "pages": ["기준표"]})
    monkeypatch.setattr(rental_dispatch, "resolve_rental_context", lambda *_: context)
    for amount, expected in [(400, "satisfied"), (500, "not_satisfied")]:
        response = client.post("/api/rentals/compare", headers=headers, json={
            "notice": {"provider": "공공임대", "notice_id": "result"},
            "profile": {**PROFILE, "household": 3},
            "answers": {"household_monthly": amount, "household_assets": 10000, "recent_children": "없음"}})
        assert response.status_code == 200, response.text
        income = next(check for check in response.json()["data"]["review"]["checks"] if check["field"] == "monthly_income")
        assert income["outcome"] == expected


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
    monkeypatch.setattr(server, "neighborhood_analysis", slow)

    async def scenario():
        application = server.create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(application), base_url="http://test") as client:
            first = asyncio.create_task(client.post("/api/neighborhood/analyze", headers=headers, json={"address": "수원"}))
            try:
                assert await asyncio.to_thread(started.wait, 3)
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                assert not finished.is_set()
                second = await client.post("/api/neighborhood/analyze", headers=headers, json={"address": "서울"})
                assert second.status_code == 429
            finally:
                release.set()
                await asyncio.to_thread(finished.wait, 3)
            # 완료 콜백이 슬롯을 반환한 뒤 다음 요청을 받을 수 있어야 한다.
            for _ in range(100):
                await asyncio.sleep(.005)
                response = await client.post("/api/neighborhood/analyze", headers=headers, json={"address": "서울"})
                if response.status_code != 429:
                    break
            assert response.status_code == 200
    asyncio.run(scenario())


def test_rental_search_applies_house_specific_qualification(client, headers, server, monkeypatch):
    import housing
    from search import PASS, REVIEW
    row = dict(pblancNm="공공임대 모집", pblancId="500", suplyInsttNm="공공임대", brtcNm="서울특별시",
               fullAdres="서울특별시 동대문구 장안벚꽃로 317", signguNm="동대문구",
               beginDe="20200101", endDe="20990110", rentGtn=3000000, mtRntchrg=500000,
               url="https://www.myhome.go.kr")
    monkeypatch.setenv("MYHOME_API_KEY", secrets.token_urlsafe(32))
    monkeypatch.setattr(housing, "fetch_myhome_announcements", lambda _: (housing.group_announcements([row]), []))
    original = housing.load_notice
    def female_only(notice):
        notice = original(notice)
        for house in notice["rows"]:
            house["gender_use"] = "여성전용"
        return notice
    monkeypatch.setattr(housing, "load_notice", female_only)
    monkeypatch.setattr(server, "review_rental", lambda notice, profile: {
        "notice": server.public_notice(notice), "review": {"status": PASS, "rank": None, "gender": None,
            "profile": {"marriage": "미혼", "wedding": "아니요", "children": "없음", "age": 29}, "summary": "공통 기준 충족"},
        "questions": [], "source": {}})
    response = client.post("/api/rentals/search", headers=headers, json={"regions": ["서울"], "profile": PROFILE})
    assert response.status_code == 200
    item = response.json()["data"]["items"][0]
    assert item["review"]["qualification_status"] == REVIEW
    assert item["houses"][0]["review"]["qualification_status"] == REVIEW


def test_current_rental_bundle_takes_precedence_over_archived_record(server, tmp_path):
    from notice_contracts import NoticeBundle, NoticeKey
    from notice_repository import NoticeRepository
    key = NoticeKey("공공임대", "rental-1")
    repo = NoticeRepository(tmp_path / "housing.sqlite")
    repo.save_record("rental_notice", f"{key.provider}:{key.source_id}", {
        "provider": key.provider, "notice_id": key.source_id, "title": "이전 공고",
        "pdf": "https://official.example/old.pdf", "pages": ["이전 원문"]})
    repo.save_bundle(NoticeBundle(key, "v2", [], status="fetched", facts={
        "provider": key.provider, "notice_id": key.source_id, "title": "현재 정정 공고"}))
    repo.close()
    notice = server.find_rental(server.NoticeRef(provider=key.provider, notice_id=key.source_id))
    assert notice["title"] == "현재 정정 공고"
    assert "이전 원문" not in notice.get("pages", [])


def test_live_pdf_change_does_not_reuse_previous_approved_rules(server, tmp_path, monkeypatch):
    from notice_contracts import NoticeKey, NoticeBundle, RuleSourceSnapshot
    from notice_repository import NoticeRepository
    from test_rental_result_view import _general_rules
    import rental_dispatch
    key = NoticeKey("공공임대", "rental-1")
    repo = NoticeRepository(tmp_path / "housing.sqlite")
    repo.save_bundle(NoticeBundle(key, "v1", [], status="fetched", facts={"title": "기존 공고"},
                                 metadata={"main_sha256": "old-digest"}))
    repo.close()
    source = RuleSourceSnapshot(key, "v1", "normalized", "ready", rules=_general_rules())
    monkeypatch.setattr(rental_dispatch, "resolve_rental_context", lambda *_: source)
    notice = {"provider": key.provider, "notice_id": key.source_id, "title": "일반 매입임대",
              "pages": ["변경된 원문"], "pdf_sha256": "new-digest"}
    result = server.review_rental(notice, server.normalized_profile(server.RentalProfile(**PROFILE)))
    assert result["source"]["state"] == "pending"
    assert result["questions"] == []
