"""기준 틀(notice_criteria): 채우기 → 원문 확인 → 공통 판정기."""
import json
from unittest import TestCase

import notice_criteria as form
from eligibility import (compact, criteria_result, independent_living_criteria, judge_criteria,
                         longterm_jeonse_criteria, national_criteria)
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
        self.assertEqual(self.c["income"]["rules"][:2], [{"if": {"size": 1}, "add": 20}, {"if": {"size": 2}, "add": 10}])
        self.assertTrue(form.uses(self.c["income"], "births_min"))
        self.assertFalse(form.uses(self.c["income"], "both_earn"))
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

    def test_percent_must_be_in_table_or_quote(self):
        c = json.loads(json.dumps(self.c))
        c["income"]["base"] = 100
        c["income"]["rules"].append({"if": {"size": 3}, "add": 15})
        problems = form.verify(c, PAGES)
        self.assertIn("income: 비율 100%가 표나 원문 문장에 없어요", problems)
        self.assertIn("income: 비율 15%가 표나 원문 문장에 없어요", problems)

    def test_unknown_rule_is_caught(self):
        c = json.loads(json.dumps(self.c))
        c["income"]["rules"].append({"if": {"장애": True}, "add": 10})
        self.assertTrue(any("가산 규칙을 읽을 수 없어요" in x for x in form.verify(c, PAGES)))


JEONSE = ["무주택세대구성원 미성년자(만19세미만)는 공급신청할 수 없습니다 외국인은 신청불가",
          "(하남미사:59㎡)해당세대의월평균소득이전년도도시근로자가구원수별가구당월평균소득의100%(1인가구120%,2인가구110%,"
          "맞벌이가구120%,맞벌이2인가구130%)이하 (감일:84㎡)해당세대의월평균소득이전년도도시근로자가구원수별가구당월평균소득의"
          "120%(1인가구140%,2인가구130%,맞벌이가구140%,맞벌이2인가구150%)이하"
          " 100%120%140%1인3,813,3634,576,0365,338,7082인5,866,7277,040,0728,213,418"
          "3인8,168,4299,802,11511,435,801 총자산가액41,700만원이하 개별자동차가액4,542만원이하"]
JEONSE_PAGES = [compact(page) for page in JEONSE]
ALONE = dict(age=30, home="무주택", marriage="미혼", children="없음", national="대한민국 국적",
             household=1, assets=10000, car=0)


class JeonseCriteriaTests(TestCase):
    """장기전세: 단지별 갈래와 맞벌이 가산 규칙을 기준 틀로 적고 공통 판정기로 비교합니다."""

    def setUp(self):
        self.c = longterm_jeonse_criteria(JEONSE_PAGES)

    def test_fills_complex_routes(self):
        routes = self.c["routes"]
        self.assertEqual(routes["kind"], "단지")
        self.assertEqual([item["name"] for item in routes["items"]], ["하남미사(59㎡)", "감일(84㎡)"])
        income = routes["items"][0]["income"]
        self.assertEqual(income["base"], 100)
        self.assertTrue(form.uses(income, "both_earn"))
        self.assertEqual(self.c["nationality"]["quote"], "외국인은신청불가")
        self.assertEqual(form.verify(self.c, JEONSE_PAGES), [])

    def test_percent_by_size_and_dual_income(self):
        income = self.c["routes"]["items"][0]["income"]
        self.assertEqual([form.percent(income, 1), form.percent(income, 2), form.percent(income, 2, both=True),
                          form.percent(income, 3), form.percent(income, 3, both=True)], [120, 110, 130, 100, 120])

    def test_routes_name_passing_complexes(self):
        # 1인 월 500만 원: 하남미사(120%, 457.6만)는 넘고 감일(140%, 533.9만)은 됩니다.
        r = judge_criteria(self.c, dict(ALONE, monthly=500, household_monthly=500))
        self.assertEqual((r["status"], r["rank"]), (PASS, None))
        self.assertEqual(r["summary"], "예비 비교 통과 · 소득 기준 충족 단지: 감일(84㎡)")
        self.assertEqual(judge_criteria(self.c, dict(ALONE, monthly=600))["status"], FAIL)

    def test_dual_income_household(self):
        # 3인 월 1,000만 원: 맞벌이가 아니면 두 단지(최대 120%, 980.2만) 모두 넘고, 맞벌이면 감일(140%, 1,143.6만)이 됩니다.
        family = dict(ALONE, marriage="기혼", household=3, household_known=True, household_monthly=1000)
        self.assertEqual(judge_criteria(self.c, dict(family, both_earn="아니요"))["status"], FAIL)
        self.assertEqual(judge_criteria(self.c, dict(family, both_earn="예"))["status"], PASS)

    def test_minor_cannot_apply(self):
        # 국민임대와 달리 장기전세는 미성년 예외가 없어 원문 확인이 아니라 미충족입니다.
        self.assertEqual(judge_criteria(self.c, dict(ALONE, age=17, monthly=300))["status"], FAIL)

    def test_one_person_only_sentence(self):
        pages = [JEONSE_PAGES[0], JEONSE_PAGES[1].replace(",2인가구110%,맞벌이가구120%,맞벌이2인가구130%", "")]
        c = longterm_jeonse_criteria(pages)
        self.assertEqual(c["routes"]["items"][0]["income"]["sizes"], [1])
        self.assertEqual(criteria_result(c, pages, dict(ALONE, monthly=300))["status"], PASS)
        family = dict(ALONE, marriage="기혼", household=3, household_monthly=500)
        self.assertEqual(criteria_result(c, pages, family)["status"], MANUAL)

    def test_wrong_complex_quote_is_caught(self):
        c = json.loads(json.dumps(self.c))
        c["routes"]["items"][1]["income"]["rules"][0]["set"] = 160
        self.assertEqual(criteria_result(c, JEONSE_PAGES, dict(ALONE, monthly=300))["status"], MANUAL)


INDEPENDENT = ["모집단위 장애인가구 1호 아동양육가구 1호 외국인은 신청이 불가합니다.",
               "공고일 기준 무주택세대구성원 ① 장애인 「장애인복지법」 제2조제2항에 의한 장애인등록을 한 자"
               " ② 아동양육가구 공고일 기준 만19세 미만의 미성년 자녀를 양육하는 가구 1인 4,576,036원 이하 120% 2인 6,452,897원 이하 110%"
               " 해당 세대가 보유하고 있는 총 자산가액 33,700만원 이하이고, 자동차가액 4,563만원 이하"
               " 행복주택 (신혼부부·한부모) 1인 0인 120% 345,000,000원 45,420,000원"]
INDEPENDENT_PAGES = [compact(page) for page in INDEPENDENT]


class IndependentCriteriaTests(TestCase):
    """장애인 자립특화형 주택: 대상 갈래(장애인·아동양육)와 본문·표가 다른 자산 한도를 기준 틀로 적습니다."""

    def setUp(self):
        self.c = independent_living_criteria(INDEPENDENT_PAGES)
        self.p = dict(ALONE, monthly=300, household_monthly=300, assets=20000, car=0)

    def test_fills_targets_and_two_limits(self):
        self.assertEqual([item["name"] for item in self.c["routes"]["items"]], ["장애인", "아동양육"])
        self.assertEqual(self.c["routes"]["kind"], "대상")
        self.assertEqual(self.c["assets"]["limits"], [337000000, 345000000])
        self.assertEqual(self.c["car"]["limits"], [45420000, 45630000])
        income = self.c["income"]
        self.assertEqual((income["base"], form.percent(income, 1), form.percent(income, 2)), (110, 120, 110))
        self.assertEqual(form.verify(self.c, INDEPENDENT_PAGES), [])

    def test_target_routes(self):
        self.assertEqual(judge_criteria(self.c, self.p)["status"], REVIEW)
        self.assertEqual(judge_criteria(self.c, dict(self.p, general_disability="아니요"))["status"], FAIL)
        r = judge_criteria(self.c, dict(self.p, general_disability="예"))
        self.assertEqual((r["status"], r["summary"]), (PASS, "예비 비교 통과 · 서류·면접 심사로 최종 선정됩니다."))

    def test_amount_between_text_and_table_goes_to_source(self):
        r = judge_criteria(self.c, dict(self.p, general_disability="예", assets=34000))
        self.assertEqual(r["status"], MANUAL)
        self.assertTrue(r["checks"])  # 원문 확인으로 두어도 항목별 비교는 보여 줍니다
        self.assertEqual(judge_criteria(self.c, dict(self.p, general_disability="예", assets=34600))["status"], FAIL)

    def test_limit_must_be_in_quote(self):
        c = json.loads(json.dumps(self.c))
        c["assets"]["limits"] = [337000000, 400000000]
        self.assertIn("assets: 한도 400,000,000원이 원문 문장에 없어요", form.verify(c, INDEPENDENT_PAGES))

    def test_unknown_requirement_is_caught(self):
        c = json.loads(json.dumps(self.c))
        c["routes"]["items"][0]["requires"].append(dict(name="보훈대상", page=2))
        self.assertIn("routes 장애인: 모르는 자격이에요(보훈대상)", form.verify(c, INDEPENDENT_PAGES))
