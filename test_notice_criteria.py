"""기준 틀(notice_criteria): 채우기 → 원문 확인 → 공통 판정기."""
import json
from unittest import TestCase

import notice_criteria as form
from eligibility import (compact, criteria_result, family_criteria, happy_newlywed_criteria, happy_student_criteria,
                         happy_youth_criteria, independent_living_criteria, judge_criteria, landlord_rental_criteria,
                         longterm_jeonse_criteria, national_criteria, senior_purchase_criteria)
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


YOUTH = [compact("청년계층■공급대상 무주택자로서 (청년)19세이상39세이하 혼인중이아닐것 월평균소득 "
                 "총자산가액이25,100만원이하이고총자산중자동차가액이4,542만원이하 입주전까지주택청약종합저축 "
                 "출산자녀2인이상20%가산,출산자녀1인10%가산 세대주인청년(세대기준)1인4,576,036원이하120%"
                 "2인6,452,897원이하110%3인8,168,429원이하100% 구분가구원수출생자녀수")]
YOUTH_ONE = [compact("3-2.청년계층■공급대상 무주택자로서 (청년)19세이상39세이하 사회초년생"),
             compact("혼인중이아닐것 월평균소득 총자산가액이25,100만원이하이고총자산중자동차가액이4,542만원이하 "
                     "입주전까지주택청약종합저축 세대원(본인)1인4,576,036원이하 3-3.신혼부부")]
YOUNG = dict(age=30, home="무주택", marriage="미혼", children="없음", assets=20000, car=0, savings="예")


def youth(pages):
    marker = "청년계층■공급대상"
    page = next(i for i, body in enumerate(pages, 1) if marker in body)
    return happy_youth_criteria(pages, page, "".join(pages[page - 1:page + 1]).split(marker, 1)[1])


class HappyYouthCriteriaTests(TestCase):
    """행복주택 청년: 나이 범위·공통 자격(미혼·청약저축)·가구원 수 모를 때 1인으로 보기."""

    def test_fills_age_range_and_requires(self):
        c = youth(YOUTH)
        self.assertEqual((c["age_range"]["min"], c["age_range"]["max"], c["age_range"]["exception"]), (19, 39, "사회초년생"))
        self.assertEqual([need["name"] for need in c["requires"]], ["미혼", "청약저축"])
        self.assertEqual((c["income"]["base"], c["income"]["unknown_size"], c["assets"]["births"]), (100, 1, "open"))
        self.assertEqual(form.verify(c, YOUTH), [])

    def test_household_rows_and_unknown_size(self):
        c = youth(YOUTH)
        two = dict(YOUNG, household=2, household_known=True)
        self.assertEqual(judge_criteria(c, dict(two, household_monthly=640))["status"], PASS)
        self.assertEqual(judge_criteria(c, dict(two, household_monthly=650))["status"], FAIL)
        # 가구원 수를 입력하지 않은 청년은 1인(120%, 457.6만 원) 기준으로 봅니다.
        unknown = dict(YOUNG, household=1, household_known=False, monthly=450, household_monthly=450)
        self.assertEqual(judge_criteria(c, unknown)["status"], PASS)

    def test_out_of_age_range_goes_to_source(self):
        r = judge_criteria(youth(YOUTH), dict(YOUNG, age=45, monthly=300))
        self.assertEqual((r["status"], r["summary"]), (MANUAL, "사회초년생 예외 기준은 원문에서 확인하세요."))

    def test_one_person_amount_only(self):
        c = youth(YOUTH_ONE)
        self.assertEqual((c["income"]["limits"], c["income"]["page"]), ({"1": 4576036}, 2))
        self.assertEqual(criteria_result(c, YOUTH_ONE, dict(YOUNG, household=1, monthly=300))["status"], PASS)
        many = dict(YOUNG, household=3, household_known=True, household_monthly=300)
        # 다인 세대 기준은 원문에 없어 원문 확인이지만, 다른 항목이 미충족이면 미충족으로 알려 줍니다.
        self.assertEqual(criteria_result(c, YOUTH_ONE, many)["status"], MANUAL)
        self.assertEqual(criteria_result(c, YOUTH_ONE, dict(many, marriage="기혼"))["status"], FAIL)
        self.assertEqual(criteria_result(c, YOUTH_ONE, dict(many, household=4))["status"], MANUAL)


NEWLYWED = [compact(page) for page in (
    "공급일정",
    "3-1. 신혼부부·한부모가족 계층 ■ 일반공급대상자 무주택세대구성원으로서 아래의 요건을 모두 갖춘 자"
    " ➀-㉮ (신혼부부) 혼인중인 자 ➀-㉯ (예비신혼부부) 혼인을 계획 중이며 입주 전까지 혼인사실을 증명할 수 있을 것"
    " ➀-㉰ (한부모가족) 6세이하 자녀를 둔 한부모인 자(태아포함) ② 혼인기간이 7년 이내일 것 또는 6세 이하 자녀를 둔 자"
    " ③ 해당세대의 월평균소득이 전년도 도시근로자 가구원수별 가구당 월평균소득의 100퍼센트 이하(맞벌이 부부 120퍼센트 이하)일 것",
    "④ 해당 세대가 보유하고 있는 총 자산가액 합산기준 34,500만원 이하이고, 총 자산 중 자동차가액이 4,542만원 이하 일 것"
    " ⑤ 본인 또는 배우자 중 1인이 입주 전까지 주택청약종합저축 가입사실을 증명할 수 있을 것"
    " 한부모가족 X 2인 0인 110% 345,000,000원 45,420,000원 1인 120% 379,000,000원 49,960,000원"
    " 3인 이상 0인 100% 345,000,000원 45,420,000원 1인 110% 379,000,000원 49,960,000원 2인 이상 120% 413,000,000원 54,510,000원"
    " 가구원 수 전년도 도시근로자 가구원수별 가구당 월평균 소득 100% 110% 120% 130% 140%"
    " 2인 - 6,452,897원 이하 7,039,524원 이하 7,626,151원 이하 8,212,778원 이하"
    " 3인 8,168,429원 이하 8,985,272원 이하 9,802,115원 이하 10,618,958원 이하 11,435,801원 이하"
    " 4인 8,802,202원 이하 9,682,422원 이하 10,562,642원 이하 11,442,863원 이하 12,323,083원 이하"
    " 5인 9,326,985원 이하 10,259,684원 이하 11,192,382원 이하 12,125,081원 이하 13,057,779원 이하"
    " 6인 9,906,263원 이하 10,896,889원 이하 11,887,516원 이하 12,878,142원 이하 13,868,768원 이하")]
COUPLE = dict(age=31, home="무주택", household=2, household_known=True, marriage="기혼", marriage_7years="예",
              children="없음", both_earn="예", household_monthly=700, assets=20000, car=1000, savings="예")


class HappyNewlywedCriteriaTests(TestCase):
    """행복주택 신혼부부·한부모: 대상마다 어른 수·맞벌이 가산이 다르고, 자산 한도는 출산자녀 수로 오릅니다."""

    def setUp(self):
        self.c = happy_newlywed_criteria(NEWLYWED)

    def test_fills_three_targets(self):
        items = self.c["routes"]["items"]
        self.assertEqual([i["name"] for i in items], ["신혼부부", "예비신혼부부", "한부모가족"])
        self.assertEqual([(i["income"]["adults"], form.uses(i["income"], "both_earn")) for i in items],
                         [(2, True), (2, True), (1, False)])
        self.assertEqual(self.c["assets"]["births"], {"1": 379000000, "2": 413000000})
        self.assertEqual(form.verify(self.c, NEWLYWED), [])

    def test_couple_and_summary(self):
        r = judge_criteria(self.c, COUPLE)
        self.assertEqual(r["status"], PASS)
        self.assertTrue(r["summary"].startswith("신혼부부 기준 예비 비교 통과"))
        income = next(x for x in r["checks"] if x["확인 항목"] == "신혼부부 세대 월평균소득")
        self.assertEqual(income["공고 기준"], "762.6151만 원 이하 (2인 가구 130%)")
        self.assertEqual(judge_criteria(self.c, dict(COUPLE, both_earn="아니요"))["status"], FAIL)

    def test_birth_bonus_for_three_person_couple(self):
        # 부부 + 출생자녀 1명: 3인 110%(898.5만 원), 총자산 37,900만 원
        three = dict(COUPLE, household=3, children="1명", recent_children="1명", both_earn="아니요",
                     household_monthly=890, assets=36000)
        self.assertEqual(judge_criteria(self.c, three)["status"], PASS)
        self.assertEqual(judge_criteria(self.c, dict(three, recent_children="없음"))["status"], FAIL)

    def test_shared_household_assets(self):
        # 이 공고에서 총자산을 따로 받지 않았으면 다른 공고에서 받은 세대 합산 값을 씁니다.
        r = judge_criteria(self.c, dict(COUPLE, assets=None, household_assets=40000))
        self.assertEqual(r["status"], FAIL)
        self.assertIn("세대 총자산", r["summary"])

    def test_made_up_birth_limit_is_caught(self):
        c = json.loads(json.dumps(self.c))
        c["assets"]["births"]["2"] = 500000000
        self.assertIn("assets: 한도 500,000,000원이 원문 문장에 없어요", form.verify(c, NEWLYWED))
        c = json.loads(json.dumps(self.c))
        c["requires"].append(dict(name="보훈대상", page=3))
        self.assertIn("requires: 모르는 자격이에요(보훈대상)", form.verify(c, NEWLYWED))


STUDENT = [compact("대학생계층■공급대상 무주택자로서 대학생 취업준비생 졸업또는중퇴한지2년이내 혼인중이아닐것 "
                   "신청자부모와본인의월평균소득합계 1인4,500,000원이하 2인6,000,000원이하 "
                   "본인의총자산가액합산기준이10,800만원이하 자동차가액산출대상자동차를소유하고있지않을것")]
PUPIL = dict(age=22, home="무주택", marriage="미혼", alternative="대학생", members=2, family_monthly=550,
             assets=5000, owns_car="아니요")


class HappyStudentCriteriaTests(TestCase):
    """행복주택 대학생: 소득은 부모와 본인의 합계를 부모·본인 인원수 금액과 비교하고, 자동차는 없어야 합니다."""

    def setUp(self):
        marker = "대학생계층■공급대상"
        self.c = happy_student_criteria(STUDENT, 1, STUDENT[0].split(marker, 1)[1])

    def test_fills_basis_and_requires(self):
        self.assertEqual((self.c["income"]["basis"], self.c["income"]["limits"]), ("부모합산", {"1": 4500000, "2": 6000000}))
        self.assertEqual([need["name"] for need in self.c["requires"]], ["미혼", "대학생·취업준비생", "자동차미보유"])
        self.assertEqual((self.c["assets"]["label"], self.c["assets"]["limit"]), ("본인 총자산", 108000000))
        self.assertEqual(form.verify(self.c, STUDENT), [])

    def test_parents_income_by_members(self):
        self.assertEqual(judge_criteria(self.c, PUPIL)["status"], PASS)
        self.assertEqual(judge_criteria(self.c, dict(PUPIL, family_monthly=650))["status"], FAIL)
        # 부모·본인 인원수를 모르면 어느 금액과 비교할지 몰라 확인 필요입니다.
        unknown = judge_criteria(self.c, dict(PUPIL, members=None))
        self.assertEqual(unknown["status"], REVIEW)
        self.assertIn("부모 합산 월평균소득 및 인원", unknown["summary"])

    def test_car_and_study_status(self):
        self.assertEqual(judge_criteria(self.c, dict(PUPIL, owns_car="예"))["status"], FAIL)
        self.assertEqual(judge_criteria(self.c, dict(PUPIL, alternative="직장인"))["status"], FAIL)

    def test_unknown_basis_is_caught(self):
        c = json.loads(json.dumps(self.c))
        c["income"]["basis"] = "형제합산"
        self.assertIn("income: 누구 소득인지 알 수 없어요(형제합산)", form.verify(c, STUDENT))


LANDLORD = [compact("무주택세대구성원 미성년자(19세 미만)는 공급신청할 수 없습니다"),
            compact("우선공급 주거급여수급자 일반공급 무주택세대구성원인 사람")]
SENIOR = [compact("공급일정"), compact("고령자 매입임대주택은 65세 이상 고령자만 신청 가능합니다.")]
MANY_KIDS = [compact("미성년자인 2명 이상의 직계비속을 양육하는 무주택세대구성원")]


class PartialCriteriaTests(TestCase):
    """일부 기준만 담는 틀: 집주인임대(소득·자산 기준 없음), 고령자(연령만), 다자녀·신혼(가구 유형만)."""

    def test_landlord_has_no_income(self):
        c = landlord_rental_criteria(LANDLORD)
        self.assertNotIn("income", c)
        self.assertEqual(form.verify(c, LANDLORD), [])
        r = judge_criteria(c, dict(age=30, home="무주택"))
        self.assertEqual(r["status"], PASS)
        self.assertIn("소득·자산 기준 없음", r["summary"])
        self.assertIn("(PDF 2쪽)", r["summary"])
        self.assertEqual(judge_criteria(c, dict(age=17, home="무주택"))["status"], FAIL)

    def test_senior_age_only(self):
        c = senior_purchase_criteria(SENIOR)
        self.assertEqual((c["age_range"]["min"], c["age_range"]["max"]), (65, None))
        self.assertEqual(form.verify(c, SENIOR), [])
        self.assertEqual(judge_criteria(c, dict(age=64))["status"], FAIL)
        r = judge_criteria(c, dict(age=70))
        self.assertEqual((r["status"], r["summary"]), (MANUAL, "연령 외에 순위·소득·자산·거주지 기준을 확인해야 합니다."))
        self.assertEqual(r["checks"][0]["공고 기준"], "공고일 기준 만 65세 이상")
        self.assertEqual(r["checks"][0]["결과"], "충족")

    def test_household_type_only(self):
        c = family_criteria(compact("다자녀 매입임대"), MANY_KIDS)
        self.assertEqual(c["requires"][0]["name"], "다자녀")
        self.assertEqual(form.verify(c, MANY_KIDS), [])
        self.assertEqual(judge_criteria(c, dict(children="없음"))["status"], FAIL)
        r = judge_criteria(c, dict(children="2명 이상"))
        self.assertEqual(r["status"], MANUAL)
        self.assertTrue(r["summary"].startswith("가구 유형만 비교했습니다"))
        self.assertTrue(r["checks"])
