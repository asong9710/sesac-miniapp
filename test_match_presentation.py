"""공고 상태별 요약 일치율과 상세·판단 근거의 조건 표시를 검사합니다."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, mock
from streamlit.testing.v1 import AppTest

from eligibility import PASS, FAIL, REVIEW, MANUAL, OK, NO, CHECK, result_for_row
from test_notice_cards import card_app, card_data, markup


def review(status, outcomes=()):
    return dict(status=status, rank=None, summary="소득 기준 50% 원문 확인",
                checks=[{"확인 항목":f"자격 항목 {i}", "결과":v, "공고 기준":"원문 기준",
                         "내 조건":"시험 입력", "근거":"PDF 1쪽"} for i,v in enumerate(outcomes)])


class MatchPresentationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parent
        cls.scope = {"__file__": str(root / "app.py"), "__name__":"자격표시검사"}
        source = (root / "app.py").read_text().split("# 바꿀 자리: 화면 글")[0]
        exec(compile(source, "app.py", "exec"), cls.scope)

    def setUp(self):
        self.scope["state"] = SimpleNamespace(filters=dict(deposit=None, rent=200000, area=None, move=None))
        self.row = dict(missing=[], state="접수 중")

    def test_all_preferences_matching_does_not_turn_failure_into_a_percentage(self):
        html = self.scope["match_badge"](review(FAIL, [OK]*8+[NO]), self.row)
        self.assertIn("희망 조건", html)
        self.assertIn("2/2", html)
        self.assertIn("신청 자격과 별개", html)
        self.assertNotIn("%", html)
        verdict = self.scope["verdict_markup"](review(FAIL, [OK]*8+[NO]), self.row)
        self.assertIn("신청 자격", verdict)
        self.assertIn("조건 미충족", verdict)
        self.assertIn('class="ev-ring"', verdict)
        self.assertIn('aria-label="조건 일치 91%"', verdict)
        self.assertIn("소득 기준 50% 원문 확인", verdict)

    def test_unverified_eligibility_stays_unverified_when_preferences_all_match(self):
        html = self.scope["verdict_markup"](review(MANUAL), self.row)
        self.assertIn("원문 확인 필요", html)
        self.assertIn("희망 조건", html)
        self.assertIn("2/2", html)
        self.assertIn('aria-label="조건 일치 100%"', html)
        self.assertIn('class="ev-ring"', html)
        self.assertIn("당첨 확률", html)

    def test_dialog_ring_counts_unknown_qualification_and_preference_items(self):
        html = self.scope["verdict_markup"](review(REVIEW, [OK, OK, CHECK]), dict(self.row, missing=["월세"]))
        self.assertIn('aria-label="조건 일치 60%"', html)
        self.assertIn("추가 입력 필요", html)

    def test_preference_order_ignores_how_many_eligibility_checks_were_available(self):
        many_checks = review(REVIEW, [OK]*9+[CHECK])
        few_checks = review(REVIEW, [CHECK])
        partial = dict(self.row, missing=["월세"])
        self.assertEqual(self.scope["match_rate"](many_checks, partial), 0.5)
        self.assertEqual(self.scope["match_rate"](few_checks, self.row), 1.0)

    def test_preference_count_uses_selected_conditions_and_their_missing_reasons(self):
        row = dict(self.row, missing=["신청 가능 시·군·구", "소득에 따른 임대조건"])
        # 선택한 희망 조건은 지역·월세 2개입니다. 소득은 희망 조건에 더하지 않습니다.
        self.assertIn("1/2", self.scope["match_badge"](review(REVIEW), row))
        self.scope["state"].filters.update(deposit=10000000)
        row["missing"] = ["실제 보증금"]
        self.assertIn("2/3", self.scope["match_badge"](review(REVIEW), row))

    def test_extra_rental_information_does_not_become_an_unselected_preference(self):
        self.scope["state"].filters.update(rent=None)
        row = dict(self.row, missing=["소득에 따른 임대조건"])
        self.assertIn("1/1", self.scope["match_badge"](review(REVIEW), row))
        self.assertIn("소득에 따른 임대조건", self.scope["verdict_markup"](review(REVIEW), row))

    def test_qualification_verdict_is_kept_separate_when_rent_is_unknown(self):
        row = dict(self.row, missing=["월세"])
        result = result_for_row(row, review(PASS, [OK]))
        self.assertEqual(result["status"], MANUAL)  # 기존 전체 검토 상태는 보존합니다.
        self.assertEqual(result.get("qualification_status"), PASS)
        self.assertEqual(result.get("qualification_summary"), "소득 기준 50% 원문 확인")
        html = self.scope["verdict_markup"](result, row)
        self.assertIn("신청 가능성 있음", html)
        self.assertIn("희망 조건", html)
        self.assertIn("1/2", html)
        self.assertIn("월세", html)
        self.assertIn("미확인", html)
        self.assertIn("접수 일정을 확인해야", html)  # 기존 종합 판단 설명도 남깁니다.

    def test_gender_is_a_qualification_requirement_not_a_preference(self):
        row = dict(self.row, needs_gender=True)
        result = result_for_row(row, review(PASS, [OK]))
        self.assertEqual(result["status"], REVIEW)
        self.assertEqual(result.get("qualification_status"), REVIEW)
        html = self.scope["verdict_markup"](result, row)
        self.assertIn("추가 입력 필요", html)
        self.assertIn("성별", html)
        self.assertIn("2/2", html)

    def test_card_restores_percentage_and_two_separate_detail_bars(self):
        app = card_app("single")
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("조건 일치 <b>100%</b>", html)
        self.assertNotIn("희망 조건 <b>", html)
        # 신청 자격과 희망 조건 막대는 "상세" 팝업의 자격 탭에 있습니다.
        app.button(key="why"+app.session_state.fixture_key).click().run()
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("신청 자격 1/1", html)
        self.assertIn("희망 조건 1/1", html)
        self.assertEqual(html.count('class="segs"'), 2)

    def test_summary_percentage_is_only_shown_for_available_notices(self):
        # 그 %는 희망 조건까지 함께 센 값이라, 자격을 못 가린 공고에 100%가 붙을 수 있습니다.
        # 판정 바로 옆에서 읽히면 숫자가 판정을 뒤집는 것처럼 보여, 지원 가능에만 답니다.
        badge = self.scope.get("card_match_badge", self.scope["match_badge"])
        html = badge(review(PASS, [OK, OK, CHECK]), dict(self.row, missing=["월세"]))
        self.assertIn("조건 일치 <b>60%</b>", html)
        self.assertIn("당첨 확률", html)
        for status in (REVIEW, MANUAL, FAIL):
            with self.subTest(status=status):
                self.assertEqual(badge(review(status, [OK, OK, CHECK]),
                                       dict(self.row, missing=["월세"])), "")
        qualified_failure = dict(review(MANUAL, [OK]), qualification_status=FAIL)
        self.assertEqual(badge(qualified_failure, self.row), "")

    def test_failed_notice_hides_summary_match_but_keeps_both_detail_bars(self):
        app = card_app("single", status=FAIL)
        self.assertFalse(app.exception)
        self.assertIn("지원 불가", markup(app))
        self.assertNotIn('class="match-count"', markup(app))
        app.button(key="why"+app.session_state.fixture_key).click().run()
        self.assertFalse(app.exception)
        self.assertIn("신청 자격 1/1", markup(app))
        self.assertIn("희망 조건 1/1", markup(app))
        self.assertEqual(markup(app).count('class="segs"'), 2)

    def test_detail_bars_keep_matched_unknown_and_failed_items_for_every_status(self):
        for status in (PASS, REVIEW, MANUAL, FAIL):
            with self.subTest(status=status):
                html = self.scope["match_markup"](review(status, [OK, CHECK, NO]), dict(self.row, missing=["월세"]))
                self.assertIn("신청 자격 1/3", html)
                self.assertIn("희망 조건 1/2", html)
                self.assertEqual(html.count('class="segs"'), 2)
                self.assertEqual(html.count('class="seg pass"'), 2)
                self.assertEqual(html.count('class="seg unknown"'), 2)
                self.assertEqual(html.count('class="seg fail"'), 1)

    def test_unknown_rent_keeps_qualification_filter_badge_and_summary_consistent(self):
        app = AppTest.from_string('''
from pathlib import Path
from datetime import date
import streamlit as st
from test_notice_cards import card_data
root = Path.cwd()
scope = {"__file__":str(root / "app.py"), "__name__":"분리표시검사"}
exec(compile((root / "app.py").read_text().split("# 바꿀 자리: 화면 글")[0], "app.py", "exec"), scope)
scope["state"] = st.session_state
scope["today"] = lambda: date(2026, 12, 18)
# 카드 입지 칸은 시험에서 주변을 실제로 조회하지 않게 막아 둬요.
scope["analyze"] = lambda address, point=None: dict(error="시험에서는 조회하지 않아요")
n, rows, review, filters = card_data("single")
n["rows"][0]["api_monthly_rent"] = ""
filters["rent"] = 200000
s = st.session_state
s.setdefault("saved", {})
s.setdefault("opened", set())
s.filters, s.reviews, s.listings = filters, {n["notice_id"]:review}, [n]
s.issues, s.profile_note = [], "시험 조건"
scope["refresh_candidate_reviews"] = lambda: None
scope["results"]()
''', default_timeout=15).run()
        self.assertFalse(app.exception)
        self.assertIn("지원 가능 1", app.segmented_control(key="status_filter").options)
        html = markup(app)
        self.assertIn("조건 일치 <b>67%</b>", html)
        # 한 줄 요약 문장은 "상세" 팝업으로 옮겼고, 행에는 같은 판정 배지가 남습니다.
        self.assertIn('<span class="u-badge ok">지원 가능</span>', html)
        app.segmented_control(key="status_filter").set_value("지원 가능").run()
        self.assertFalse(app.exception)
        self.assertIn("화면 검사 공고", markup(app))

    def test_qualification_is_independent_of_unknown_rent(self):
        # 비교 화면을 걷어내어, 월세를 모르는 행의 자격 판정을 판정 함수에서 바로 봅니다.
        _, rows, checked, _ = card_data("single")
        row = dict(rows[0], missing=["월세"])
        status = self.scope["qualification_status"](result_for_row(row, checked))
        self.assertEqual(self.scope["BADGES"][status], "지원 가능")


class ResultQualityTests(TestCase):
    """결과 품질 단계: 정렬 기준과 공급 대상 태그."""
    setUpClass = classmethod(MatchPresentationTests.setUpClass.__func__)
    setUp = MatchPresentationTests.setUp

    def test_sort_uses_the_same_percent_as_the_card(self):
        # 희망 조건(접수 중 공고)만 보면 둘 다 100%라 같지만, 카드의 조건 일치 %는 자격 항목까지 합쳐 달라요.
        # 카드에 %가 붙는 것은 지원 가능뿐이라, 띠와 카드를 견주려면 지원 가능으로 둡니다.
        low = review(PASS, [CHECK, CHECK, CHECK, CHECK, OK])
        high = review(PASS, [OK, OK, OK, CHECK, OK])
        self.assertEqual(self.scope["match_rate"](low, self.row), self.scope["match_rate"](high, self.row))
        self.assertGreater(self.scope["match_percent"](high, self.row)[0], self.scope["match_percent"](low, self.row)[0])
        self.assertIn(f'조건 일치 <b>{self.scope["match_percent"](high, self.row)[0]}%</b>',
                      self.scope["card_match_badge"](high, self.row))

    def test_target_label_marks_notices_for_specific_households(self):
        label = self.scope["target_label"]
        self.assertEqual(label(dict(title="2026년 신혼·신생아 전세임대Ⅱ 입주자 수시모집 공고")), "신혼·신생아 대상")
        self.assertEqual(label(dict(title="2026 다자녀 전세임대 입주자 수시모집 공고")), "다자녀 대상")
        self.assertEqual(label(dict(title="[서울지역본부] 일반 매입임대주택 예비입주자 모집공고")), "")
