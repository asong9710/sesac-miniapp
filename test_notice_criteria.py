"""기준 틀(notice_criteria): 채우기 → 원문 확인 → 공통 판정기."""
import json
from unittest import TestCase

import notice_criteria as form
from eligibility import compact, criteria_result, judge_criteria, national_criteria
from search import FAIL, MANUAL, PASS, REVIEW

NATIONAL = ["무주택세대구성원 미성년자(19세미만)",
            "소득및자산보유기준 월평균소득(원)70%80%90%참고사항1인2,669,3543,050,6903,432,027"
            "2인4,106,3894,693,0165,279,6433인5,717,9006,534,7437,351,586"
            " 총자산가액합산기준(345)백만원이하 개별자동차가액(4,542)만원이하 1인가구20%가산,2인가구10%가산"
            " 출산자녀2인이상20%가산,출산자녀1인10%가산"]
PAGES = [compact(page) for page in NATIONAL]
PROFILE = dict(age=35, home="무주택", assets=100, car=0, household=3, household_known=True, children="없음")


class CriteriaFormTests(TestCase):
    def setUp(self):
        self.c = national_criteria(PAGES)

    def test_national_fills_the_form(self):
        self.assertEqual(self.c["home"], dict(scope="세대", page=1, quote="무주택세대구성원"))
        self.assertEqual(self.c["income"]["table"]["3"]["70"], 5717900)
        self.assertEqual((self.c["assets"]["limit"], self.c["car"]["limit"]), (345000000, 45420000))
        self.assertEqual(self.c["income"]["birth_bonus"], {"1": 10, "2": 20})
        self.assertEqual(form.verify(self.c, PAGES), [])

    def test_form_survives_json_round_trip(self):
        # 동기화 때 저장했다가 검색 때 읽어도 같은 판정이 나와야 해요.
        stored = json.loads(json.dumps(self.c, ensure_ascii=False))
        p = dict(PROFILE, household_monthly=570)
        self.assertEqual(judge_criteria(stored, p), judge_criteria(self.c, p))

    def test_percent_and_amount(self):
        income = self.c["income"]
        self.assertEqual(form.percent(income, 1, 0), 90)
        self.assertEqual(form.percent(income, 3, 1), 80)
        self.assertEqual(form.percent(income, 3, 5), 90)  # 출산자녀 가산은 2명 이상 20%까지
        self.assertEqual(form.amount(income, 3, 80), 6534743)
        self.assertEqual(form.amount(income, 3, 100), 8168429)  # 표에 없는 비율은 70% 금액에서 셉니다
        self.assertIsNone(form.amount(income, 9, 70))

    def test_judge_uses_household_row(self):
        self.assertEqual(judge_criteria(self.c, dict(PROFILE, household_monthly=570))["status"], PASS)
        self.assertEqual(judge_criteria(self.c, dict(PROFILE, household_monthly=580))["status"], FAIL)
        unknown = dict(PROFILE, household_monthly=700)
        unknown.pop("children")
        self.assertEqual(judge_criteria(self.c, unknown)["status"], REVIEW)

    def test_exceptions_go_to_the_source(self):
        r = judge_criteria(dict(self.c, exceptions=[dict(label="단독세대주", page=1)]), PROFILE)
        self.assertEqual((r["status"], r["summary"]), (MANUAL, "미성년·단독세대주 예외 기준은 원문에서 확인하세요."))
        self.assertEqual(judge_criteria(self.c, dict(PROFILE, age=17))["status"], MANUAL)


class VerifyTests(TestCase):
    """틀의 숫자·문장이 원문에 없으면(예: 추출이 지어낸 값) 판정하지 않고 원문 확인으로 둡니다."""

    def setUp(self):
        self.c = national_criteria(PAGES)

    def test_made_up_amount_is_caught(self):
        c = json.loads(json.dumps(self.c))
        c["income"]["table"]["3"]["70"] = 6000000
        self.assertIn("income 3인 70%: 원문 2쪽에 '6,000,000'가 없어요", form.verify(c, PAGES))
        self.assertEqual(criteria_result(c, PAGES, dict(PROFILE, household_monthly=570))["status"], MANUAL)

    def test_wrong_page_or_quote_is_caught(self):
        c = json.loads(json.dumps(self.c))
        c["assets"]["quote"] = "총자산가액합산기준(400)백만원이하"
        c["car"]["page"] = 9
        problems = form.verify(c, PAGES)
        self.assertTrue(any(x.startswith("assets:") for x in problems))
        self.assertTrue(any("쪽 번호가 원문 범위 밖" in x for x in problems))

    def test_base_percent_must_be_in_table(self):
        c = json.loads(json.dumps(self.c))
        c["income"]["base"] = 100
        self.assertIn("income: 기준 비율 100%가 표에 없어요", form.verify(c, PAGES))
