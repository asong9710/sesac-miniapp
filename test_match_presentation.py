"""공고 상태별 요약 일치율과 상세·판단 근거의 조건 표시를 검사합니다."""
from datetime import date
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

    def test_preferences_never_soften_the_qualification_verdict(self):
        # 희망 조건이 모두 맞아도 자격 결론에는 섞이지 않습니다.
        html = self.scope["detail_verdict"](review(FAIL, [OK]*8+[NO]), {})
        self.assertIn("지금 조건으로는 신청할 수 없어요", html)
        self.assertNotIn("희망 조건", html)
        self.assertNotIn("%", html)
        self.assertIn("공고문을 직접 확인해 주세요", self.scope["detail_verdict"](review(MANUAL), {}))

    def test_match_percent_counts_unknown_qualification_and_preference_items(self):
        checked, row = review(REVIEW, [OK, OK, CHECK]), dict(self.row, missing=["월세"])
        self.assertEqual(self.scope["match_percent"](checked, row)[0], 60)

    def test_preference_order_ignores_how_many_eligibility_checks_were_available(self):
        many_checks = review(REVIEW, [OK]*9+[CHECK])
        few_checks = review(REVIEW, [CHECK])
        partial = dict(self.row, missing=["월세"])
        self.assertEqual(self.scope["match_rate"](many_checks, partial), 0.5)
        self.assertEqual(self.scope["match_rate"](few_checks, self.row), 1.0)

    def test_preference_count_uses_selected_conditions_and_their_missing_reasons(self):
        row = dict(self.row, missing=["신청 가능 시·군·구", "소득에 따른 임대조건"])
        # 선택한 희망 조건은 지역·월세 2개입니다. 소득은 희망 조건에 더하지 않습니다.
        self.assertEqual([v for _, v in self.scope["preference_items"](row)], [CHECK, OK])
        self.scope["state"].filters.update(deposit=10000000)
        row["missing"] = ["실제 보증금"]
        self.assertEqual([v for _, v in self.scope["preference_items"](row)], [OK, CHECK, OK])

    def test_extra_rental_information_does_not_become_an_unselected_preference(self):
        self.scope["state"].filters.update(rent=None)
        row = dict(self.row, missing=["소득에 따른 임대조건"])
        self.assertEqual([v for _, v in self.scope["preference_items"](row)], [OK])
        self.assertIn("소득에 따른 임대조건", self.scope["preference_note"](review(REVIEW), row))

    def test_qualification_verdict_is_kept_separate_when_rent_is_unknown(self):
        row = dict(self.row, missing=["월세"])
        result = result_for_row(row, review(PASS, [OK]))
        self.assertEqual(result["status"], MANUAL)  # 기존 전체 검토 상태는 보존합니다.
        self.assertEqual(result.get("qualification_status"), PASS)
        self.assertEqual(result.get("qualification_summary"), "소득 기준 50% 원문 확인")
        self.assertIn("지금 조건으로 신청할 수 있어요", self.scope["detail_verdict"](result, {}))
        html = self.scope["preference_note"](result, row)
        self.assertIn("월세", html)
        self.assertIn("미확인", html)
        self.assertIn("접수 일정을 확인해야", html)  # 기존 종합 판단 설명도 남깁니다.

    def test_gender_is_a_qualification_requirement_not_a_preference(self):
        row = dict(self.row, needs_gender=True)
        result = result_for_row(row, review(PASS, [OK]))
        self.assertEqual(result["status"], REVIEW)
        self.assertEqual(result.get("qualification_status"), REVIEW)
        self.assertNotIn("신청할 수 있어요", self.scope["detail_verdict"](result, {}))

    def test_card_shows_percentage_and_detail_lists_each_check(self):
        app = card_app("single")
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("조건 일치 <b>100%</b>", html)
        self.assertNotIn("희망 조건 <b>", html)
        app.button(key="why"+app.session_state.fixture_key).click().run()
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("지금 조건으로 신청할 수 있어요", html)
        self.assertEqual(html.count('<li class="ok">'), 1)

    def test_summary_percentage_is_only_shown_for_available_notices(self):
        # 그 %는 희망 조건까지 함께 센 값이라, 자격을 못 가린 공고에 100%가 붙을 수 있습니다.
        # 판정 바로 옆에서 읽히면 숫자가 판정을 뒤집는 것처럼 보여, 지원 가능에만 답니다.
        badge = self.scope["card_match_badge"]
        html = badge(review(PASS, [OK, OK, CHECK]), dict(self.row, missing=["월세"]))
        self.assertIn("조건 일치 <b>60%</b>", html)
        self.assertIn("당첨 확률", html)
        for status in (REVIEW, MANUAL, FAIL):
            with self.subTest(status=status):
                self.assertEqual(badge(review(status, [OK, OK, CHECK]),
                                       dict(self.row, missing=["월세"])), "")
        qualified_failure = dict(review(MANUAL, [OK]), qualification_status=FAIL)
        self.assertEqual(badge(qualified_failure, self.row), "")

    def test_failed_notice_is_a_small_card_with_a_reason(self):
        app = card_app("single", status=FAIL)
        self.assertFalse(app.exception)
        # 지원 불가는 까닭만 적은 작은 카드로 둡니다.
        self.assertIn('class="m-card sm"', markup(app))
        self.assertIn('class="m-why"', markup(app))
        self.assertNotIn('class="match-count"', markup(app))
        app.button(key="why"+app.session_state.fixture_key).click().run()
        self.assertFalse(app.exception)
        self.assertIn("지금 조건으로는 신청할 수 없어요", markup(app))

    def test_card_lines_say_deadline_reason_and_next_step(self):
        self.scope["state"] = {}
        now = date(2026, 12, 30)
        self.scope["today"] = lambda: now
        due = self.scope["rent_due"]
        def chip(**row):
            c = due(row)
            return c["month"], c["day"], c["label"], c["hot"]
        self.assertEqual(chip(state="접수 중", end=date(2026, 12, 30)), ("12월", "30", "오늘 마감", True))
        self.assertEqual(chip(state="접수 중", end=date(2026, 12, 31)), ("12월", "31", "마감 D-1", False))
        self.assertEqual(chip(state="접수 예정", start=date(2027, 1, 4)), ("1월", "4", "D-5", False))
        self.assertEqual(chip(state="마감", end=date(2026, 12, 28)), ("12월", "28", "마감됨", False))
        self.assertEqual(chip(state="접수 중", end=None), ("", "?", "일정 확인", False))
        reason = self.scope["card_reason"]
        self.assertEqual(reason(dict(status=FAIL, summary="자녀 조건이 기준과 맞지 않아 여기서 제외합니다.")),
                         "자녀 조건이 기준과 맞지 않아요")
        self.assertEqual(reason(dict(status=FAIL)), "입력한 조건이 공급 대상과 맞지 않아요")
        self.assertEqual(self.scope["card_todo"](dict(status=MANUAL, checks=[]), {}), "공고문에서 자격 기준을 확인해 주세요")

    def test_detail_summary_explains_verdict_and_compares_each_item(self):
        verdict, checks = self.scope["detail_verdict"], self.scope["detail_checks"]
        html = verdict(review(REVIEW, [OK, CHECK]), {})
        self.assertIn("1가지만 확인하면 돼요", html)
        self.assertIn("자격 항목 0 항목은 입력한 조건과 맞아요. 자격 항목 1 항목은 더 확인해 주세요.", html)
        self.assertIn("지금 조건으로 신청할 수 있어요", verdict(review(PASS, [OK]), {}))
        self.assertIn("지금 조건으로는 신청할 수 없어요", verdict(review(FAIL, [OK, NO]), {}))
        self.assertIn("공고문을 직접 확인해 주세요", verdict(review(MANUAL), {}))
        self.assertIn("아직 판정하지 않았어요", verdict(review(MANUAL), dict(verification=dict(status="pending"))))
        html = checks(review(REVIEW, [OK, CHECK, NO]))
        for tone in ("ok", "warn", "bad"):
            self.assertEqual(html.count(f'<li class="{tone}">'), 1)
        self.assertIn("<span>원문 기준</span><em>시험 입력<small>PDF 1쪽</small></em>", html)
        self.assertLess(html.index("안 맞음"), html.index("맞음", html.index("확인 필요")))
        self.assertEqual(checks(review(MANUAL)), "")  # 비교한 항목이 없으면 같은 말을 되풀이하지 않습니다.

    def test_schedule_answer_uses_dates_and_documents_from_the_notice(self):
        self.scope["today"] = lambda: date(2026, 12, 30)
        answer = self.scope["schedule_answer"]
        row = dict(state="접수 예정", start=date(2027, 1, 4), end=date(2027, 1, 6))
        tone, title, note = answer(dict(winner_date="20270527"), row, [])
        self.assertEqual(title, "1월 4일~1월 6일 신청, 5월 27일 발표")
        self.assertIn("공고문에서 확인", note)  # 읽은 서류가 없으면 지어내지 않습니다.
        self.assertEqual(answer({}, dict(state="접수 중", start=None, end=date(2026, 12, 31)), [])[1], "12월 31일까지 신청")
        self.assertIn("공고문에서 확인", answer({}, dict(state="일정 확인", start=None, end=None), [])[1])
        self.assertIn("서류 7가지", answer({}, row, [
            "제출서류 주민등록표등본 주민등록표초본 가족관계증명서 개인정보수집 금융정보 자산보유사실확인서 재학증명서"])[2])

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
        # 한 줄 요약 문장은 "상세" 팝업으로 옮겼고, 목록은 판정별 묶음 제목으로 나눕니다.
        self.assertIn("지원할 수 있는 공고 <em>1</em>", html)
        app.segmented_control(key="status_filter").set_value("지원 가능").run()
        self.assertFalse(app.exception)
        self.assertIn("화면 검사 공고", markup(app))

    def test_qualification_is_independent_of_unknown_rent(self):
        # 비교 화면을 걷어내어, 월세를 모르는 행의 자격 판정을 판정 함수에서 바로 봅니다.
        _, rows, checked, _ = card_data("single")
        row = dict(rows[0], missing=["월세"])
        status = self.scope["qualification_status"](result_for_row(row, checked))
        self.assertEqual(self.scope["BADGES"][status], "지원 가능")


class SupplyPlaceTests(TestCase):
    """단지가 여럿인 공고에서 한 단지의 값에 다른 단지의 세대수가 붙지 않는지 검사합니다."""
    setUpClass = classmethod(MatchPresentationTests.setUpClass.__func__)

    def rows(self, *spots):
        return [dict(housing_name=name, place=f"서울특별시 {gu} 길 1", address=f"서울특별시 {gu} 길 1", local_government=f"서울특별시 {gu}",
                     deposit=deposit, rent=rent, household_count=count) for name, gu, deposit, rent, count in spots]

    notice = dict(terms_source="마이홈", household_count=37, locations=[])

    def test_counts_and_prices_are_summed_over_complexes(self):
        rows = self.rows(("서울양원S1BL", "중랑구", 33651000, 126190, "191"), ("서울공릉", "노원구", 34000000, 136000, "37"))
        self.assertEqual(self.scope["supply_label"](self.notice, rows), "2개 단지 228세대")
        self.assertEqual(self.scope["rent_values"](self.notice, rows[0], rows), ["3,365만 1,000원~3,400만 원", "12만 6,190원~13만 6,000원"])
        table = self.scope["place_table"](self.notice, rows)
        self.assertIn("서울 중랑구 길 1", table)
        self.assertLess(table.index("12만 6,190원"), table.index("191세대"))
        self.assertLess(table.index("191세대"), table.index("서울공릉"))
        self.assertEqual(self.scope["card_place"](rows), "서울 중랑구, 노원구")

    def test_unknown_values_are_not_guessed(self):
        rows = self.rows(("가", "중랑구", None, None, "확인 필요"), ("나", "노원구", 34000000, 136000, "37"))
        self.assertEqual(self.scope["supply_label"](self.notice, rows), "2개 단지")
        self.assertEqual(self.scope["rent_values"](self.notice, rows[0], rows), ["", ""])
        html = self.scope["card_money"](self.notice, rows[0], rows)
        self.assertIn("보증금·월세는 공고문에 있어요", html)
        self.assertNotIn("공고문 확인", html)

    def test_single_complex_and_house_list_counts(self):
        rows = self.rows(("가", "중랑구", 1000000, 100000, "1,191"))
        self.assertEqual(self.scope["supply_label"](self.notice, rows), "1,191세대")
        self.assertEqual(self.scope["place_table"](self.notice, rows), "")
        listed = dict(terms_source="공급주택목록", locations=[dict(household_count=n) for n in (7, 3, 2, 10, 4)])
        self.assertEqual(self.scope["supply_label"](listed, rows), "26세대")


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
