"""외부 호출과 로컬 설정을 격리한 검색·자격·화면 회귀 테스트."""
from datetime import date
from io import BytesIO
from unittest import TestCase, mock
import json

from openpyxl import Workbook
from streamlit.testing.v1 import AppTest

from eligibility import PASS, REVIEW, FAIL, compare, solar_quotes
from housing import _extract_lh_supply_xlsx_rows, fetch_myhome_announcements, group_announcements, load_notice
from notice_terms import happy_rows, lease_terms, national_rows, national_supply
from search import area_label, matches, money
from surroundings import analyze, DEMO

TITLE = "서울 청년 매입임대 예비입주자 모집"
# 아래 수치는 비교 로직을 시험하기 위한 가상 공고의 값입니다.
PAGE = """입주자격 무주택자인 미혼 청년 19세 이상 39세 이하 또는 대학교 재학생, 취업준비생
외국인은 신청 불가 입주순위 수급자 한부모가족 차상위계층
1순위 수급자 등 자격 확인 2순위 본인과 부모의 월평균소득 이하 (2인) 5,000,000원
총자산 30,000만원 이하, 자동차 3,000만원 이하
3순위 본인의 월평균소득 이하 (1인) 3,000,000원 총자산 20,000만원 이하, 자동차 2,000만원 이하"""
ROW = dict(pblancNm=TITLE, pblancId="1", suplyInsttNm="LH", brtcNm="서울특별시",
           fullAdres="서울특별시 동대문구 장안벚꽃로 317", signguNm="동대문구", beginDe="20200101",
           endDe="20990110", rentGtn=3000000, mtRntchrg=500000, url="https://www.myhome.go.kr")
FILTER = dict(regions=["서울"], districts=["동대문구"], states=["접수 중"], unknown=False)
NOW = date(2026, 12, 12)


class NoticeTermsTests(TestCase):
    def test_lease_terms_and_budget(self):
        terms = lease_terms([
            "공급호수 : 7,000호",
            "전세보증금 지원한도액 수도권(서울, 경기, 인천) 단독형 1인 120백만원/호 호당 전용면적 85㎡ 이하",
            "기본임대조건(입주자부담) - 임대보증금 : 100만원 - 월 임대료 : 지원금에 대한 연 1.2~2.2% 이자",
        ])
        self.assertEqual(terms["support"], (120000000, 2))
        self.assertEqual(terms["deposit"], (1000000, 3))
        self.assertEqual(terms["area_limit"], (85, 2))
        n = load_notice(group_announcements([ROW])[0])
        n.update(terms_source="전세임대", lease=terms)
        n["rows"][0].update(api_deposit="", api_monthly_rent="", exclusive_area="")
        selected = matches(n, dict(FILTER, deposit=1000000, rent=300000, unknown=True), NOW, "추천순")
        self.assertEqual(selected[0]["missing"], ["실제 보증금", "월세"])
        self.assertFalse(matches(n, dict(FILTER, deposit=999999, unknown=True), NOW, "추천순"))
        self.assertFalse(matches(n, dict(FILTER, rent=300000), NOW, "추천순"))

    def test_happy_rejects_misaligned_price_and_preserves_area_range(self):
        rows = [
            ["공급형별", "공급대상", "", "모집 예비자수"] + [None] * 9,
            [None] * 4 + ["주거 전용"] + [None] * 4 + ["임대보증금(천원)", None, None, "월임대료(원)"],
            [None] * 9 + ["계", "계약금", "잔금", None],
            ["16", "대학생", "", "100", "16.19\n16.55"] + [None] * 4 + ["37,400", "1,870", "35,530", "155,830"],
            [None, "청년", "", "30", None] + [None] * 4 + ["39,600", "1,980", "37,620", "165,000"],
            ["29", "청년", "", "15", "29.2"] + [None] * 4 + ["50,000", "2,000", "46,000", "200,000"],
        ]
        terms = happy_rows(rows, "가좌 행복주택")
        self.assertEqual([(t["deposit"], t["rent"]) for t in terms], [(37400000, 155830), (39600000, 165000)])
        self.assertEqual(terms[1]["sizes"], [16.19, 16.55])
        n = load_notice(group_announcements([ROW])[0])
        n["rows"][0]["area_range"] = (16.19, 16.55)
        row = matches(n, dict(FILTER, area=16.0), NOW, "추천순")[0]
        self.assertEqual(area_label(row), "16.19~16.55㎡")
        self.assertFalse(matches(n, dict(FILTER, area=16.3), NOW, "추천순"))
        self.assertFalse(matches(n, dict(FILTER, area=17.0, unknown=True), NOW, "추천순"))

    def test_national_joins_by_complex_and_type(self):
        from collections import defaultdict
        variants = defaultdict(lambda: (set(), set()))
        national_supply([
            ["단지명", "주택형"] + [None] * 7 + ["모집할예비자수"],
            [None, None, "주거전용"] + [None] * 7,
            ["행복단지", "36", "36.63"] + [None] * 6 + ["70"],
            ["다른단지", "36", "38.12"] + [None] * 6 + ["30"],
        ], variants)
        terms = national_rows([
            ["단지명", "주택형", "임대조건", None, None, None],
            [None, None, "임대보증금(원)", None, None, "월임대료(원)"],
            [None] * 6,
            [None, None, "계", "계약금", "잔금", None],
            ["다른단지", "36", "13,780,000", "689,000", "13,091,000", "166,640"],
        ], variants)
        self.assertEqual((terms[0]["sizes"], terms[0]["count"], terms[0]["deposit"]), ([38.12], 30, 13780000))


class SupplySheetTests(TestCase):
    def notice(self, labels, prices, rank=None):
        book = Workbook()
        sheet = book.active
        sheet.append(["순번"] + [None] * 7 + [rank or "임대조건"])
        sheet.append([None] * 8 + ["기본 임대조건", None, "임대료→보증금 최대전환시"])
        sheet.append([None, "주소", "동", "호", "주택유형", "전용\n면적(㎡)", "공용 면적", "승강기"] + labels)
        sheet.append([1, ROW["fullAdres"], None, "301", "기숙사", 19.073, 12.4, "Y"] + prices)
        data = BytesIO()
        book.save(data)
        book.close()
        notice = group_announcements([ROW])[0]
        notice["rows"] = _extract_lh_supply_xlsx_rows(data.getvalue(), notice)
        return notice

    def test_dormitory_terms(self):
        n = self.notice(["임대보증금(원)", "월임대료(원)"] * 2, [600000, 385000, 45000000, 163000])
        rows = matches(n, FILTER, NOW, "추천순", rank=2)
        self.assertEqual([(r["plan"], r["deposit"], r["rent"]) for r in rows],
                         [("기본 임대조건", 600000, 385000), ("최대전환", 45000000, 163000)])
        self.assertEqual((rows[0]["area"], rows[0]["common_area"], rows[0]["elevator"]), (19.073, "12.4", "있음"))
        self.assertFalse(matches(n, dict(FILTER, deposit=600000, rent=200000), NOW, "추천순"))

    def test_partial_sheet_preserves_known_columns(self):
        n = self.notice(["임대보증금(원)", "알 수 없는 열"], [600000, 385000])
        row = matches(n, FILTER, NOW, "추천순")[0]
        self.assertEqual((row["area"], row["deposit"], row["rent"]), (19.073, 600000, None))
        n = self.notice([], [])
        self.assertEqual(matches(n, FILTER, NOW, "추천순")[0]["area"], 19.073)

    def test_ranked_sheet_still_filters_by_rank(self):
        n = self.notice(["임대보증금", "월임대료"], [1000000, 200000], rank="청년 1순위")
        self.assertEqual(matches(n, FILTER, NOW, "추천순", rank=1)[0]["plan"], "1순위 기본")
        self.assertFalse(matches(n, FILTER, NOW, "추천순", rank=2))


class SearchTests(TestCase):
    def test_no_mixed_prices(self):
        n = load_notice(group_announcements([ROW, dict(ROW, rentGtn=10000000, mtRntchrg=200000)])[0])
        f = dict(FILTER, deposit=3000000, rent=200000)
        self.assertEqual(matches(n, f, NOW, "추천순"), [])
        n["rows"][0].update(rank1_deposit="1000000", rank1_monthly_rent="320000",
                            rank1_max_deposit="6000000", rank1_max_monthly_rent="120000")
        self.assertFalse(matches(n, f, NOW, "추천순"))
        self.assertEqual(matches(n, dict(f, deposit=6000000), NOW, "추천순")[0]["plan"], "1순위 최대전환")
        self.assertEqual(money(235000), "23.5만 원")

    def test_unknown_and_closed(self):
        n = load_notice(group_announcements([dict(ROW, endDe="20261211"), dict(ROW, rentGtn=0)])[0])
        self.assertFalse(matches(n, dict(FILTER, deposit=5000000), NOW, "추천순"))
        selected = matches(n, dict(FILTER, deposit=5000000, unknown=True), NOW, "추천순")
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["missing"], ["보증금"])
        self.assertFalse(matches(n, dict(FILTER, districts=["서대문구"]), NOW, "추천순"))
        self.assertFalse(matches(n, dict(FILTER, move=6), NOW, "추천순"))

    @mock.patch("housing.os.getenv", return_value="모의값")
    @mock.patch("housing.requests.get")
    def test_correction_across_pages(self, get, _):
        get.return_value.json.side_effect = [{"totalCount": 2, "items": [ROW]},
            {"totalCount": 2, "items": [dict(ROW, pblancId="2", beforePblancId="1")]}]
        notices, issues = fetch_myhome_announcements(["서울"])
        self.assertFalse(issues)
        self.assertEqual([n["notice_id"] for n in notices], ["LH:2"])
        self.assertEqual(get.call_args.kwargs["params"]["pageNo"], 2)

    def test_eligibility(self):
        n = dict(title=TITLE, pages=[PAGE])
        profile = dict(home="무주택", marriage="미혼", age=29, national="대한민국 국적",
                       priority="해당 없음", monthly=300, assets=20000, car=0)
        self.assertEqual(compare(n, profile)["rank"], 3)
        self.assertEqual(compare(n, profile)["status"], PASS)
        self.assertEqual(compare(n, dict(profile, monthly=301))["status"], REVIEW)
        self.assertEqual(compare(n, dict(profile, home="주택 보유"))["status"], FAIL)
        self.assertEqual(compare(n, dict(profile, priority="해당"))["rank"], 1)
        self.assertEqual(compare(n, dict(profile, members=2, family_monthly=200, family_assets=1, family_car=0))["rank"], 2)
        self.assertEqual(compare(dict(n, pages=[]), profile)["status"], "자동 판단 불가")

    @mock.patch("eligibility.chat")
    def test_only_grounded_quotes(self, chat):
        items = [{"page":1, "quote":"무주택자인 미혼 청년"}, {"page":2, "quote":"없는 자격 기준을 만들지 않음"}]
        chat.return_value = {"choices":[{"message":{"content":json.dumps(dict(items=items))}}]}
        self.assertEqual(solar_quotes([PAGE], "시험"), ["PDF 1쪽 · 무주택자인 미혼 청년"])

    @mock.patch("surroundings.get_json", return_value={})
    def test_neighborhood(self, get):
        self.assertIn("error", analyze("오늘 저녁 메뉴 추천해줘"))
        get.assert_not_called()
        result = analyze(DEMO)
        self.assertIn("약국", result["places"])
        self.assertFalse(result["air"])


    @mock.patch("surroundings.locate", return_value=(37.5, 127.0))
    @mock.patch("surroundings.get_json", side_effect=[{}, {"current":{"pm10":1, "pm2_5":1, "time":"2026-12-12T12:00"}}])
    def test_missing_all_facilities(self, api, locate):
        result = analyze("서울특별시 마포구 성암로 28")
        self.assertEqual(result["places"], {})
        self.assertEqual(result["air"]["pm10"], 1)


class ScreenTests(TestCase):
    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    @mock.patch("eligibility.chat")
    def test_screen(self, chat, pdf, fetch, env):
        app = AppTest.from_file("app.py", default_timeout=10).run()
        app.multiselect(key="regions").set_value([])
        app.button[0].click().run()
        self.assertTrue(app.info)
        fetch.assert_not_called()
        app.multiselect(key="regions").set_value(["서울"])
        app.button[0].click().run()
        app.button[1].click().run()
        self.assertTrue(app.info)
        pdf.assert_not_called()
        chat.assert_not_called()
        app.number_input(key="age").set_value(29)
        app.number_input[4].set_value(0.0)
        app.button[1].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state.reviews["LH:1"]["status"], REVIEW)
        app.session_state[app.expander[1].key] = True
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.dataframe), 1)
        app.button[2].click().run()
        app.segmented_control[0].set_value("관심 주택").run()
        self.assertEqual(len(app.dataframe), 1)
        app.segmented_control[0].set_value("집 찾기").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.number_input(key="age").value, 29)

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    @mock.patch("eligibility.chat", side_effect=TimeoutError)
    def test_optional_solar_failure(self, chat, pdf, fetch, env):
        app = AppTest.from_file("app.py", default_timeout=10).run()
        app.button[0].click().run()
        for panel in app.expander[1:3]:
            app.session_state[panel.key] = True
        app.run()
        self.assertEqual(len(app.download_button), 1)
        with mock.patch.dict("os.environ", {"UPSTAGE_API_KEY":"모의값"}):
            next(b for b in app.button if "Solar" in b.label).click().run()
        chat.assert_called_once()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.dataframe), 1)
        self.assertTrue(app.link_button)
        self.assertTrue(any("계속" in m.value for m in app.info))


class RecommendationTests(TestCase):
    profile = dict(age=29, home="무주택", marriage="미혼", national="대한민국 국적",
                   priority="해당 없음", monthly=200, household=1, alternative="해당 없음")

    def test_price_after_priority_exclusion(self):
        notice = load_notice(group_announcements([ROW])[0])
        notice["pages"] = [PAGE]
        notice["rows"][0].update(rank1_monthly_rent=200000, rank23_monthly_rent=350000)
        review = compare(notice, self.profile)
        self.assertEqual(review["status"], REVIEW)
        self.assertIn(1, review.get("excluded", []))
        self.assertFalse(matches(notice, dict(FILTER, rent=250000), NOW, "추천순", review=review))
        self.assertEqual([r["rent"] for r in matches(notice, FILTER, NOW, "추천순", review=review)], [350000])

    def test_lease_first_only(self):
        n = dict(title="청년 전세임대 1순위", pages=["신청자격 신청일 현재 본인이 무주택자이면서 혼인 중이 아닌 대학생 취업준비생 19~39세로 아래 1순위 유형 중 어느 하나에 해당하는 자 1순위 수급자 한부모가족 차상위계층"])
        self.assertEqual(compare(n, self.profile)["status"], FAIL)
        self.assertEqual(compare(n, dict(self.profile, priority="해당"))["status"], PASS)
        self.assertEqual(compare(n, dict(self.profile, priority=None))["status"], REVIEW)
        self.assertNotEqual(compare(dict(n, pages=[]), self.profile)["status"], PASS)

    def test_dorm_third_without_assets(self):
        n = dict(title="기숙사형 청년주택", pages=["무주택자인 미혼 청년 대학교 및 대학원 재학생 19세 이상 39세 이하 3순위에 한하여 입주순위 수급자 한부모가족 차상위계층 1순위 수급자 등 자격확인 2순위 본인과 부모의 월평균소득 이하 (2인)5,000,000원 3순위 본인 월평균소득 이하 (1인)3,000,000원"])
        self.assertEqual(compare(n, self.profile)["rank"], 3)
        self.assertEqual(compare(n, dict(self.profile, monthly=400, priority="해당"))["status"], FAIL)

    def test_failure_explains_limit(self):
        n = dict(title=TITLE, pages=[PAGE])
        r = compare(n, dict(self.profile, monthly=301, members=2, family_monthly=520))
        self.assertIn("300만 원", r["summary"])
        self.assertIn("301만 원", r["summary"])

    def test_family_exceptions(self):
        n = dict(title="신혼·신생아 매입임대", pages=["입주자격 신혼부부 예비신혼부부 한부모가족 유자녀혼인가구 신생아가구"])
        self.assertEqual(compare(n, dict(self.profile, children="없음", wedding="아니요"))["status"], FAIL)
        self.assertNotEqual(compare(n, dict(self.profile, children="없음", wedding="예"))["status"], FAIL)
        self.assertNotEqual(compare(n, self.profile)["status"], FAIL)

    def test_family_lease(self):
        for label, value in [("기본1억5천5백만원1억2천만원",155000000), ("지원한도액14,500만원/호",145000000)]:
            terms = lease_terms(["전세금 지원한도액 구분 수도권(서울,경기,인천) 광역시 기타" + label,
                                 "기본 임대조건(입주자 부담) - 임대보증금: 지원한도액 범위 내 전세보증금의 5% - 월 임대료*: 지원금에 대한 연 1.2~2.2% 이자"])
            self.assertEqual(terms.get("support"), (value, 1))
            self.assertEqual(terms["share"], ("5%",2))
            self.assertEqual(terms["rate"], ("1.2~2.2%",2))

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW, dict(ROW, pblancId="2", pblancNm="별도 공급")], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    def test_recommendations_do_not_include_unchecked(self, pdf, fetch, env):
        app = AppTest.from_file("app.py", default_timeout=10).run()
        app.button[0].click().run()
        app.number_input(key="age").set_value(29)
        app.number_input[4].set_value(0.0)
        app.button[1].click().run()
        self.assertFalse(app.exception)
        options = app.segmented_control[1].options
        self.assertIn("추천 0", options)
        self.assertIn("추가 입력 필요 1", options)
        self.assertIn("자동 판단 불가 1", options)

    def test_happy_separate_targets(self):
        n = dict(title="행복주택", pages=[
            "대학생계층■공급대상 무주택자로서 대학생 취업준비생 졸업또는중퇴한지2년이내 혼인중이아닐것 신청자부모와본인의월평균소득합계 1인4,500,000원이하 2인6,000,000원이하 본인의총자산가액합산기준이10,800만원이하 자동차가액산출대상자동차를소유하고있지않을것",
            "청년계층■공급대상 무주택자로서 (청년)19세이상39세이하 사회초년생 혼인중이아닐것 월평균소득 총자산가액이25,100만원이하 자동차가액이4,542만원이하 입주전까지주택청약종합저축 1인4,500,000원이하"])
        r = compare(n, dict(self.profile, assets=15000, car=0, savings="예", earned="예"))
        self.assertEqual(r["status"], PASS)
        self.assertEqual(r["targets"]["대학생"]["status"], FAIL)
        self.assertEqual(r["targets"]["청년"]["status"], PASS)
        self.assertNotEqual(compare(dict(n, pages=n["pages"][:1]), self.profile)["status"], PASS)

    def test_national_one_person_only(self):
        n = dict(title="국민임대", pages=["무주택세대구성원 미성년자(19세미만)",
            "소득및자산보유기준 월평균소득(원)70%80%90%참고사항1인2,600,0003,000,0003,400,000 총자산가액합산기준(345)백만원이하 개별자동차가액(4,542)만원이하 1인가구20%가산"])
        p = dict(self.profile, assets=100, car=0, children="없음")
        self.assertEqual(compare(n, p)["status"], PASS)
        self.assertEqual(compare(n, dict(p, monthly=341))["status"], FAIL)
        self.assertNotEqual(compare(n, dict(p, household=2))["status"], PASS)

    def test_separate_welfare_prices(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["순번",None,None,"수급자, 지원대상 한부모가족, 차상위계층",None,"그 외(소득70%이하)"])
        sheet.append([None]*3+["기본 임대조건",None,"기본 임대조건"])
        sheet.append([None,"주소","호"]+["임대보증금","월임대료"]*2)
        sheet.append([1,ROW["fullAdres"],"101",1000000,200000,1000000,300000])
        data = BytesIO()
        book.save(data)
        book.close()
        n = group_announcements([ROW])[0]
        n["rows"] = _extract_lh_supply_xlsx_rows(data.getvalue(), n)
        self.assertEqual([r["rent"] for r in matches(n,FILTER,NOW,"추천순")],[200000,300000])

    def test_restricted_unit_and_wrong_target_do_not_get_recommended(self):
        n = load_notice(group_announcements([ROW])[0])
        n["pages"] = [PAGE]
        n["rows"][0].update(gender_use="여성전용")
        p = dict(self.profile, gender="남성", assets=20, car=0)
        r = compare(n,p)
        self.assertEqual(r.get("gender"), "남성")
        self.assertFalse(matches(n,FILTER,NOW,"추천순",review=r))
        n["rows"][0].update(gender_use="남여공용",target="대학생")
        r["targets"] = {"대학생":dict(status=FAIL,rank=None), "청년":dict(status=PASS,rank=None)}
        self.assertFalse(matches(n,FILTER,NOW,"추천순",review=r))

    def test_zero_earned_income_uses_matching_student_price(self):
        n = load_notice(group_announcements([ROW])[0])
        n["rows"][0].update(target="청년",housing_name="가단지",supply_type="16형",exclusive_area=16)
        n["rows"].append(dict(n["rows"][0],target="대학생",api_monthly_rent=180000))
        n["pages"] = ["소득이없는청년계층의경우동일면적대학생계층임대조건을적용"]
        r = dict(status=PASS, rank=None, earned="아니요", targets={"청년":dict(status=PASS,rank=None),"대학생":dict(status=FAIL,rank=None)})
        rows = matches(n,dict(FILTER,rent=200000),NOW,"추천순",review=r)
        self.assertEqual([(v["target"],v["rent"]) for v in rows], [("청년",180000)])

    def test_lease_footnotes(self):
        n = dict(title="2026년 청년 전세임대 1순위 입주자 수시모집", pages=[
            "신청일현재본인이무주택자이면서혼인중이아닌대학생1),취업준비생2),19~39세3)로아래1순위유형 수급자 한부모가족 차상위계층"])
        self.assertEqual(compare(n,self.profile)["status"],FAIL)
        self.assertEqual(compare(n,dict(self.profile,priority="해당"))["status"],PASS)

    def test_lease_limit_and_example(self):
        terms = lease_terms(["전세금지원한도액및대출 구분 수도권(서울,경기,인천) 광역시(세종시포함) 기타도(道)지역 지원한도액24,000만원/호",
                             "기본임대조건(입주자부담)-임대보증금:지원한도액범위내전세보증금의20%-월임대료:지원금에대한연1.2~2.2%이자 지원보증금규모별금리 지원보증금규모4천만원이하4천만원초과~6천만원이하6천만원초과금리(연이율)1.2%1.7%2.2%"])
        self.assertEqual(terms.get("support"),(240000000,1))
        from notice_terms import lease_example
        self.assertEqual(lease_example(terms),(48000000,352000))
        self.assertIsNone(lease_example({"support":(240000000,1)}))

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([dict(ROW,mtRntchrg="")],None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE],""))
    def test_unverified_rent_is_not_recommended(self, pdf, fetch, env):
        app = AppTest.from_file("app.py", default_timeout=10).run()
        app.number_input(key="rent").set_value(30.0)
        app.button[0].click().run()
        app.number_input(key="age").set_value(29)
        app.number_input[4].set_value(0.0)
        for key,value in dict(home="무주택",marriage="미혼",national="대한민국 국적",priority="해당").items():
            app.selectbox(key=key).set_value(value)
        app.button[1].click().run()
        self.assertFalse(app.exception)
        self.assertIn("추천 0",app.segmented_control[1].options)
        self.assertIn("자동 판단 불가 1",app.segmented_control[1].options)

    def test_missing_pdf_still_excludes_unavailable_price(self):
        n = load_notice(group_announcements([ROW])[0])
        n["pages"] = []
        n["rows"][0].update(rank1_monthly_rent=190000, rank23_monthly_rent=380000)
        result = compare(n, self.profile)
        self.assertFalse(matches(n, dict(FILTER,rent=200000), NOW, "추천순", review=result))
        self.assertEqual(result["status"], "자동 판단 불가")

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW],None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE],""))
    def test_monthly_income_alone_and_rechecking(self, pdf, fetch, env):
        app = AppTest.from_file("app.py",default_timeout=10).run()
        app.button[0].click().run()
        app.number_input(key="age").set_value(29)
        for field in app.number_input:
            if field.label in ["월평균소득 (만 원)", "총자산 (만 원)", "차량가액 (만 원)"]:
                field.set_value(0.0)
        for key,value in dict(home="무주택",marriage="미혼",national="대한민국 국적",priority="해당 없음").items():
            app.selectbox(key=key).set_value(value)
        app.button[1].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.segmented_control),2)
        self.assertIn("추천 1",app.segmented_control[1].options)
        app.selectbox(key="home").set_value("주택 보유")
        app.button[1].click().run()
        self.assertIn("추천 0",app.segmented_control[1].options)
        self.assertIn("조건 미충족 1",app.segmented_control[1].options)
