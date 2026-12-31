"""공고 카드의 정보 보존과 독립적인 주택 선택 동작을 검사합니다."""
import os
os.environ["SALPYEOJIP_WARM_UP"] = "0"
from datetime import date
from pathlib import Path
from unittest import TestCase

from streamlit.testing.v1 import AppTest


def card_data(kind="general"):
    from eligibility import compare, PASS, OK
    from general_purchase import recruitment_units
    from housing import announcement_location_rows, _unit_rows
    from search import matches, STATES
    from test_general_purchase import notice as general_notice, profile

    filters = dict(regions=["서울"], districts=[], states=STATES, deposit=None, rent=None, area=None, move=None)
    location = dict(address="서울특별시 동대문구 장안벚꽃로 317", region="서울특별시 동대문구",
                    start_date="2026.12.21", end_date="2026.12.23", deposit="2000000",
                    monthly_rent="150000", area="19", household_count="1")
    n = dict(notice_id="화면검사:"+kind, title="화면 검사 공고", provider="LH", housing_type="매입임대",
             region="서울", notice_url="https://www.myhome.go.kr", locations=[location], move=None,
             detailed=kind == "many", terms_source="공급주택목록" if kind == "many" else "마이홈")
    if kind == "general":
        n.update(general_notice(), detailed=True, terms_source="모집단위")
        api_rows = announcement_location_rows(n)
        n["rows"] = _unit_rows(n, recruitment_units(n["pages"]), n["pages"], api_rows)
        p = profile(registered_district=None, general_prior_resident=None, household_assets=None,
                    household_car=None, owns_car=None, recent_children=None, household_known=True)
        review = compare(n, p)
    else:
        n["rows"] = announcement_location_rows(n)
        n["rows"][0]["unit"] = "301"
        if kind == "many":
            n["rows"].append(dict(n["rows"][0], unit="302", exclusive_area="25", api_monthly_rent="90000"))
        if kind == "lease":
            n.update(terms_source="전세임대", lease=dict(support=(120000000, 1), deposit=(1000000, 1),
                     rate=("연 1.2~2.2%", 2), over_60m_rate=(2.2, 2), count=(100, 1)), pages=[])
            n["rows"][0].update(address="확인 필요", api_deposit="", api_monthly_rent="")
        review = dict(status=PASS, rank=None, summary="입력한 조건으로 자격을 충족해요.",
                      checks=[{"확인 항목":"무주택", "결과":OK, "공고 기준":"무주택", "내 조건":"무주택"}])
    rows = matches(n, filters, date(2026, 12, 18), None, review=review)
    return n, rows, review, filters


def card_app(kind="general", status=None, filters_override=None, row_overrides=None):
    return AppTest.from_string(f'''
from pathlib import Path
import streamlit as st
from test_notice_cards import card_data
root = Path.cwd()
source = (root / "app.py").read_text().split("# 바꿀 자리: 화면 글")[0]
scope = {{"__file__":str(root / "app.py"), "__name__":"공고카드검사"}}
exec(compile(source, "app.py", "exec"), scope)
scope["state"] = st.session_state
# 카드 입지 칸은 시험에서 주변을 실제로 조회하지 않게 막아 둬요.
scope["analyze"] = lambda address, point=None: dict(error="시험에서는 조회하지 않아요")
n, rows, review, filters = card_data({kind!r})
for raw, updates in zip(n["rows"], {row_overrides or []!r}):
    raw.update(updates)
filters.update({filters_override or {}!r})
rows = scope["matches"](n, filters, scope["today"](), None, review=review)
if {status!r} is not None:
    review = dict(review, status={status!r})
s = st.session_state
s.setdefault("saved", {{}})
s.setdefault("opened", set())
s.filters = filters
s.reviews = {{n["notice_id"]:review}}
s.listings = [n]
s.fixture_key = scope["serial"](n["notice_id"])
st.html(root / "style.css")
scope["listing"](n, rows, review)
scope["show_open_evidence"]()
''', default_timeout=15).run()


def markup(app):
    return " ".join(h.proto.body for h in app.get("html") if not h.proto.body.startswith("<style>"))


class NoticeCardTests(TestCase):
    """M1 목록: 카드를 누르면 요약 · 자격 · 임대조건 · 입지 · 원문 탭 팝업이 뜹니다."""

    def open_detail(self, app):
        app.button(key="why"+app.session_state.fixture_key).click().run()
        self.assertFalse(app.exception)
        return app

    def test_general_keeps_limits_units_schedule_and_evidence(self):
        app = card_app()
        self.assertFalse(app.exception)
        initial = markup(app)
        # 카드에는 종류와 곳 · 마감 · 제목 · 모집 단위 수 · 할 일만 둡니다.
        for text in ["m-due", "강동구", "4개 모집 단위", "m-todo"]:
            self.assertIn(text, initial)
        self.assertNotIn("기존 입주</dt>", initial)
        # 지역명만 있는 모집단위를 개별 주택 주소로 보내지 않아 입지 단추가 없습니다.
        self.assertFalse([b for b in app.button if b.key == "geo"+app.session_state.fixture_key])
        self.open_detail(app)
        html = markup(app) + " ".join(c.value for c in app.caption)
        for text in ["강서구", "금천구", "서초구", "2억 4,500만 원", "4,542만 원", "85세대", "2026. 12. 21. ~ 2026. 12. 23.",
                     "40㎡ 이하", "시세 30% 수준", "4/8", "1/1", "기존 입주", "출생자녀", "20세대", "15세대", "30세대"]:
            self.assertIn(text, html)
        self.assertEqual([t.label for t in app.tabs], ["요약", "자격", "임대조건", "입지", "원문"])
        # 자격 탭은 판정 요약과 항목 목록으로 8개 비교 항목을 모두 보여 줍니다.
        self.assertIn("ev-verdict", html)
        review = next(iter(app.session_state.reviews.values()))
        self.assertEqual(len(review["checks"]), 8)
        for c in review["checks"]:
            self.assertTrue(c["확인 항목"] in html or c.get("_key"), c["확인 항목"])
        # 공고 자치구 밖이면 '다른 시·군·구'를 눌러 실제 이름을 고릅니다. 그래야 다른 공고에도 맞게 쓰여요.
        district = app.button_group(key="extra_district_button")
        self.assertIn("다른 시·군·구", district.options)
        district.set_value("다른 시·군·구").run()
        app.selectbox(key="extra_district_other").set_value("성동구").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state.extras["registered_district"], "성동구")

    def test_place_button_moves_to_the_area_screen(self):
        app = card_app("single")
        key = app.session_state.fixture_key
        # 비교 기능을 걷어내어 담기 버튼은 없고, 카드에는 전체를 덮는 상세 단추 하나만 있습니다.
        self.assertFalse([b for b in app.button if b.key == "save"+key])
        self.assertEqual([b.label for b in app.button], ["상세 · 화면 검사 공고"])
        self.open_detail(app)
        app.button(key="geo"+key).click().run()
        self.assertFalse(app.exception)
        # 팝업을 닫고 그 주소로 입지 분석 탭을 엽니다.
        self.assertEqual(app.session_state.environment_choice, "서울특별시 동대문구 장안벚꽃로 317")
        self.assertEqual(app.session_state.view, "입지 분석")
        self.assertNotIn("evidence_key", app.session_state)

    def test_house_list_is_in_the_terms_tab(self):
        app = card_app("many")
        self.assertNotIn("302호", markup(app))
        self.open_detail(app)
        self.assertIn("302호", markup(app))
        # 집이 여러 곳이면 입지 탭은 집별 입지 단추로 안내하고, 담기 버튼은 없습니다.
        self.assertTrue(any("집마다 입지" in c.value for c in app.caption))
        self.assertTrue([b for b in app.button if b.label == "입지"])
        self.assertFalse([b for b in app.button if "담기" in b.label])

    def test_lease_still_has_limits_examples_and_sources(self):
        app = self.open_detail(card_app("lease"))
        text = markup(app) + " ".join(c.value for c in app.caption) + " ".join(m.value for m in app.markdown)
        # 금액을 원 단위로 제대로 읽어 주면서 12,000만 원이 1억 2,000만 원으로 바뀌었습니다.
        for value in ["수도권 기본 지원 한도", "1억 2,000만 원", "공고상 기본 연이율", "PDF", "100호", "예시"]:
            self.assertIn(value, text)


AREA = dict(source="kakao", facility_radius=1000, point=(37.58, 127.07), air={},
            nearby={"편의점": [dict(name="편의점", meters=60)], "버스정류장": [dict(name="정류장", meters=70)],
                    "전철역": [dict(name="역", meters=900)]},
            analysis=("무난 · 걸어서 장 보기 편하지만 지하철은 조금 멀어요", True), analysis_version=4)


class CardAreaTests(TestCase):
    def test_area_tab_shows_summary_line_and_tags(self):
        app = card_app("single")
        key = app.session_state.fixture_key
        self.assertNotIn("AI 입지", markup(app))
        app.session_state.geo = {"서울특별시 동대문구 장안벚꽃로 317": dict(AREA)}
        app.button(key="why"+key).click().run()
        self.assertFalse(app.exception)
        html = markup(app)
        # 판정 배지와 이유, AI 의견이라는 표시를 함께 보여 줘요.
        self.assertIn('<span class="verdict v1">무난</span>걸어서 장 보기 편하지만', html)
        self.assertIn("AI 의견 · 참고용", html)
        self.assertIn("생활 편의", html)
        self.assertIn("편의점 1분", html)
        self.assertEqual(app.button(key="geo"+key).label, "입지 분석 화면에서 크게 보기")

    def test_failed_lookup_explains_and_lease_has_no_area(self):
        app = card_app("single")
        app.button(key="why"+app.session_state.fixture_key).click().run()
        self.assertTrue(any("주변 시설을 불러오지 못했어요" in c.value for c in app.caption))
        lease = card_app("lease")
        lease.button(key="why"+lease.session_state.fixture_key).click().run()
        self.assertFalse(any("주변 시설" in c.value for c in lease.caption))
        self.assertTrue(any("단지 주소를 확인하지 못해" in c.value for c in lease.caption))
