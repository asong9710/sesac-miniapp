from datetime import date

import subscription_api


def test_fetch_notices_normalizes_special_and_general_supply(monkeypatch):
    monkeypatch.setenv("MYHOME_API_KEY", "test-key")
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{
                "HOUSE_NM": "예시 단지", "HOUSE_MANAGE_NO": "100",
                "PBLANC_NO": "200", "SUBSCRPT_AREA_CODE_NM": "서울",
                "RCEPT_BGNDE": "2027-01-01", "RCEPT_ENDDE": "2027-01-02",
                "SPSPLY_RCEPT_BGNDE": "2027-01-01", "SPSPLY_RCEPT_ENDDE": "2027-01-01",
                "RCRIT_PBLANC_DE": "2026-12-20", "HSSPLY_ADRES": "서울 예시구",
                "TOT_SUPLY_HSHLDCO": "12", "HOUSE_SECD": "01",
            }], "totalCount": 1}

    def get(url, params, timeout):
        calls.append((url, params, timeout))
        return Response()

    monkeypatch.setattr(subscription_api.requests, "get", get)

    notices = subscription_api.fetch_subscription_notices(date(2026, 12, 1), date(2027, 1, 31))

    assert len(notices) == 1
    assert notices[0]["notice_id"] == "100:200"
    assert {item["kind"] for item in notices[0]["routes"]} == {"special", "general"}
    assert calls[0][1]["serviceKey"] == "test-key"


def test_same_myhome_key_enables_subscription_api(monkeypatch):
    monkeypatch.setenv("MYHOME_API_KEY", "shared-key")
    assert subscription_api.configured()


def test_missing_myhome_api_key_returns_no_notices(monkeypatch):
    monkeypatch.delenv("MYHOME_API_KEY", raising=False)
    monkeypatch.setenv("CHEONGYAK_API_KEY", "unused")

    assert not subscription_api.configured()
    assert subscription_api.fetch_subscription_notices(date(2026, 1, 1), date(2026, 1, 31)) == []


def test_filters_out_supply_routes_whose_acceptance_has_started_before_today():
    notices = [
        {"notice_id": "upcoming", "routes": [
            {"kind": "special", "start": "2026-12-28", "label": "특별공급"},
            {"kind": "general", "start": "2026-12-29", "label": "일반공급"},
            {"kind": "residual", "start": "20270104", "label": "무순위·잔여세대"},
        ]},
        {"notice_id": "closed", "routes": [
            {"kind": "general", "start": "2026-12-28", "label": "일반공급"},
        ]},
        {"notice_id": "unknown", "routes": [
            {"kind": "general", "start": None, "label": "일반공급"},
        ]},
    ]

    filtered = subscription_api.filter_future_application_notices(notices, date(2026, 12, 29))

    assert [notice["notice_id"] for notice in filtered] == ["upcoming"]
    assert [route["kind"] for route in filtered[0]["routes"]] == ["general", "residual"]
    assert notices[0]["routes"][0]["start"] == "2026-12-28"


def test_limits_subscription_notices_to_seoul_and_gyeonggi():
    notices = [
        {"notice_id": "seoul-short", "region": "서울", "routes": []},
        {"notice_id": "seoul-full", "region": "서울특별시", "routes": []},
        {"notice_id": "gyeonggi-short", "region": "경기", "routes": []},
        {"notice_id": "gyeonggi-full", "region": "경기도", "routes": []},
        {"notice_id": "chungnam", "region": "충남", "routes": []},
        {"notice_id": "unknown", "region": "지역 확인 필요", "routes": []},
    ]

    filtered = subscription_api.filter_seoul_gyeonggi_notices(notices)

    assert [notice["notice_id"] for notice in filtered] == [
        "seoul-short", "seoul-full", "gyeonggi-short", "gyeonggi-full"
    ]
