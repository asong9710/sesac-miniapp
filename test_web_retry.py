"""끊긴 조회만 다시 보내고, 확정된 답과 인증키는 건드리지 않는지 봅니다."""
from datetime import date
from types import SimpleNamespace

import pytest
import requests

import subscription_market
import web_retry
from web_retry import send

URL = "https://example.test/list?serviceKey=비밀"


def answers(*items):
    """차례로 돌려주거나 올리는 가짜 조회입니다. 부른 횟수를 셉니다."""
    left, calls = list(items), []

    def call(url, **options):
        calls.append(options)
        item = left.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(status_code=item)
    return call, calls


def test_dropped_connection_and_server_error_are_asked_again():
    call, calls = answers(requests.ConnectionError(), 503, 200)
    assert send(call, URL, timeout=3).status_code == 200
    assert calls == [{"timeout": 3}] * 3


def test_definite_answers_are_not_asked_again():
    for status in (403, 404, 429):
        call, calls = answers(status, 200)
        assert send(call, URL).status_code == status and len(calls) == 1


def test_slow_answer_is_asked_only_once_more():
    call, calls = answers(*[requests.ReadTimeout()] * 6)
    with pytest.raises(requests.ReadTimeout):
        send(call, URL, tries=6)
    assert len(calls) == 2


def test_failure_keeps_the_original_error_hides_the_key_and_rests(caplog):
    call, calls = answers(*[requests.ConnectionError("serviceKey=비밀")] * 5)
    with pytest.raises(requests.ConnectionError):
        send(call, URL)
    assert len(calls) == 3
    assert "example.test ConnectionError" in caplog.text and "비밀" not in caplog.text
    # 멈춘 사이트에는 한 번씩만 묻습니다.
    with pytest.raises(requests.ConnectionError):
        send(call, URL)
    assert len(calls) == 4
    # 다시 살아나면 표시를 지웁니다.
    call, _ = answers(200)
    send(call, URL)
    assert not web_retry._down


def test_last_server_error_is_returned_for_the_caller_to_judge():
    call, calls = answers(500, 500, 500)
    assert send(call, URL).status_code == 500 and len(calls) == 3


def market(monkeypatch, fetch):
    monkeypatch.setenv("MOLIT_API_KEY", "시험")
    monkeypatch.setattr(subscription_market, "resolve_market_address",
                        lambda address: {"lawd_code": "11650", "district": "반포동"})
    monkeypatch.setattr(subscription_market, "comparison_targets",
                        lambda facts, address: [{"lawd_code": "11650", "area": 59, "build_year": 2027, "districts": ["반포동"]}])
    monkeypatch.setattr(subscription_market, "_complex_point", lambda facts: None)
    monkeypatch.setattr(subscription_market, "fetch_month", fetch)
    return subscription_market.fetch_market_context({"address": "서울"}, date(2026, 12, 31))


def test_months_are_kept_in_order_when_asked_together(monkeypatch):
    seen = []
    monkeypatch.setattr(subscription_market, "compare_transactions",
                        lambda rows, facts, as_of: seen.extend(rows) or {"status": "verified"})
    result = market(monkeypatch, lambda code, month, key: [{"month": month}])
    assert result["status"] == "verified"
    assert [row["month"] for row in seen] == ["202612", "202611", "202610", "202609", "202608", "202607", "202606",
                                              "202605", "202604", "202603", "202602", "202601", "202512"]
    assert all(row["lawd_code"] == "11650" for row in seen)


def test_one_month_that_never_answers_is_not_called_no_trades(monkeypatch):
    def fetch(code, month, key):
        if month == "202609":
            raise requests.ConnectionError()
        return []
    assert market(monkeypatch, fetch)["status"] == "needs_source"


@pytest.fixture
def clock(monkeypatch):
    now, slept = [100.0], []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds
    monkeypatch.setattr(web_retry, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep))
    monkeypatch.setattr(web_retry, "_gaps", {})
    monkeypatch.setattr(web_retry, "_next", {})
    monkeypatch.setattr(web_retry, "_down", {})
    return now, slept


def test_only_the_named_site_is_spaced(clock):
    now, slept = clock
    web_retry.space_requests("example.test", 2)
    call, calls = answers(200, 200, 404, 200, 200, 200)
    send(call, URL)
    assert slept == []                      # 첫 요청은 기다리지 않음
    now[0] += .5
    send(call, URL)
    assert slept == [1.5]                   # 이미 지난 시간은 뺌
    send(call, URL)
    now[0] += 5
    send(call, URL)
    assert slept == [1.5, 2]                # 충분히 지났으면 바로 보냄
    send(call, "https://other.test/a")
    send(call, "https://other.test/a")
    assert slept == [1.5, 2] and len(calls) == 6


def test_retry_after_a_drop_also_keeps_the_gap(clock):
    now, slept = clock
    web_retry.space_requests("example.test", 2)
    call, _ = answers(requests.ConnectionError(), 200)
    assert send(call, URL).status_code == 200
    assert sum(slept) == 2


def test_nothing_is_spaced_unless_the_sync_turns_it_on(clock):
    call, _ = answers(200, 200)
    send(call, URL)
    send(call, URL)
    assert clock[1] == []


def test_scheduled_sync_spaces_lh_requests(clock, monkeypatch):
    import notice_pg
    import notice_repository
    import notice_sync
    seen = []
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(notice_pg, "database_url", lambda: "x")
    monkeypatch.setattr(notice_pg, "PgStore", lambda: SimpleNamespace(ensure_schema=lambda: None))
    monkeypatch.setattr(notice_repository, "open_repository", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(notice_sync, "run_scheduled_sync", lambda *a: seen.append(dict(web_retry._gaps)) or {"ok": True})
    notice_sync.main()
    assert seen == [{"apply.lh.or.kr": notice_sync.LH_GAP_SECONDS}]
