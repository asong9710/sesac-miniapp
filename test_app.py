from test_ui_helpers import input_app
"""외부 호출과 로컬 설정을 격리한 검색·자격·화면 회귀 테스트."""
import os
os.environ["SALPYEOJIP_WARM_UP"] = "0"  # 화면 테스트마다 리랭커(약 2GB)를 불러오지 않게 합니다.
from datetime import date
from io import BytesIO
from pathlib import Path
import tempfile
from unittest import TestCase, mock
import json
import requests

from openpyxl import Workbook
from streamlit.testing.v1 import AppTest

from eligibility import PASS, REVIEW, MANUAL, FAIL, compare, solar_quotes, youth_result, youth_rules
from housing import _extract_lh_supply_xlsx_rows, fetch_myhome_announcements, group_announcements, load_notice
from notice_terms import happy_rows, lease_terms, national_rows, national_supply
from search import UNKNOWN, age_on, area_label, matches, money, today
from surroundings import analyze, DEMO, DEMO_ADDRESS

TITLE = "서울 청년 매입임대 예비입주자 모집"
# 아래 수치는 비교 로직을 시험하기 위한 가상 공고의 값입니다.
PAGE = """입주자격 무주택자인 미혼 청년 19세 이상 39세 이하 또는 대학교 재학생, 취업준비생
외국인은 신청 불가 입주순위 수급자 한부모가족 차상위계층
1순위 수급자 등 자격 확인 2순위 본인과 부모의 월평균소득 이하 (2인) 5,000,000원
총자산 30,000만원 이하, 자동차 3,000만원 이하
3순위 본인의 월평균소득 이하 (1인) 3,000,000원 총자산 20,000만원 이하, 자동차 2,000만원 이하"""


def fixture_youth_compare(notice, profile):
    """가상 기준표의 순위 계산만 검사합니다. 앱의 공고 승인은 실제 PDF로 별도 검사합니다."""
    rules = youth_rules(notice["title"], notice["pages"])
    return youth_result(dict(rules, program="매입"), profile)
ROW = dict(pblancNm=TITLE, pblancId="1", suplyInsttNm="LH", brtcNm="서울특별시",
           fullAdres="서울특별시 동대문구 장안벚꽃로 317", signguNm="동대문구", beginDe="20200101",
           endDe="20990110", rentGtn=3000000, mtRntchrg=500000, url="https://www.myhome.go.kr")
FILTER = dict(regions=["서울"], districts=["동대문구"], states=["접수 중"])
NOW = date(2026, 12, 12)



def type_address(app, text):
    """선택 칸에 주소를 직접 입력한 것처럼 합니다. AppTest는 목록에 없는 값을 고를 수 없어, 입력 기록에 먼저 넣습니다."""
    app.session_state["typed_addresses"] = [text]
    app.run()
    app.selectbox(key="environment_choice").set_value(text).run()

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
        selected = matches(n, dict(FILTER, deposit=1000000, rent=300000), NOW, "추천순")
        self.assertEqual(selected[0]["missing"], ["실제 보증금", "월세"])
        self.assertFalse(matches(n, dict(FILTER, deposit=999999), NOW, "추천순"))
        # 월세를 알 수 없는 주택도 빼지 않고 확인할 항목으로 남깁니다.
        self.assertEqual(matches(n, dict(FILTER, rent=300000), NOW, "추천순")[0]["missing"], ["월세"])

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
        self.assertEqual(matches(n, dict(FILTER, area=16.3), NOW, "추천순")[0]["missing"], ["면적"])
        self.assertFalse(matches(n, dict(FILTER, area=17.0), NOW, "추천순"))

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


class HouseCardTests(TestCase):
    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    @mock.patch("eligibility.chat")
    def test_many_houses_show_cards_and_save_each(self, *mocks):
        book = Workbook()
        sheet = book.active
        sheet.append(["순번"] + [None] * 7 + ["임대조건"])
        sheet.append([None] * 8 + ["기본 임대조건"])
        sheet.append([None, "주소", "동", "호", "주택유형", "전용\n면적(㎡)", "공용 면적", "승강기", "임대보증금(원)", "월임대료(원)"])
        sheet.append([1, ROW["fullAdres"], None, "301", "다가구주택", 19.0, 12.4, "N", 2000000, 150000])
        sheet.append([2, ROW["fullAdres"], None, "302", "다가구주택", 25.0, 12.4, "N", 2000000, 90000])
        data = BytesIO()
        book.save(data)
        rows = _extract_lh_supply_xlsx_rows(data.getvalue(), group_announcements([ROW])[0])
        with mock.patch("housing.fetch_lh_unit_rows", return_value=rows):
            app = input_app(default_timeout=10).run()
            search(app, home_choice="무주택", marriage_choice="미혼")
            # 상세 팝업의 임대조건 탭에 집별 카드가 처음부터 펼쳐져 있습니다.
            press(app, "자세히")
            self.assertFalse(app.exception)
            html = " ".join(h.proto.body for h in app.get("html"))
            # 대표 집 한 채 대신 여러 집 요약과 집별 카드가 나오고, 월세가 낮은 302호가 먼저 옵니다.
            self.assertIn("2호", html)
            self.assertLess(html.index("302호"), html.index("301호"))
            # 집마다 입지 버튼이 서고, 비교 기능을 걷어내어 담기 버튼은 없습니다.
            self.assertEqual(len([b for b in app.button if b.label == "입지"]), 2)
            self.assertFalse([b for b in app.button if "담기" in b.label or b.label == "비교"])


class AttachmentNameTests(TestCase):
    def test_house_list_names_differ_by_region_office(self):
        from housing import _LHAttachmentParser
        # 경기북부 청년 매입임대는 '공급대상주택목록', 다른 본부는 '공급주택목록'으로 올립니다.
        page = """<ul>
          <li><a href="javascript:fileDownLoad('101');">(261210)경기북부청년매입임대주택예비입주자모집공고문.pdf</a></li>
          <li><a href="javascript:fileDownLoad('102');">(261210)경기북부청년매입임대주택공급대상주택목록.xlsx</a></li>
          <li><a href="javascript:fileDownLoad('103');">공급주택목록.xlsx</a></li>
          <li><a href="javascript:fileDownLoad('104');">청년매입임대_QnA.hwpx</a></li></ul>"""
        parser = _LHAttachmentParser()
        parser.feed(page)
        self.assertEqual([a["file_id"] for a in parser.attachments], ["101", "102", "103"])
        with mock.patch("housing._is_lh_official_url", return_value=True), \
                mock.patch("housing._fetch_lh_resource", side_effect=[(page.encode(), None, "utf-8"), (b"xlsx", None, None)]), \
                mock.patch("housing._extract_lh_supply_xlsx_rows", return_value=[{"row": 1}]) as parse:
            from housing import fetch_lh_unit_rows
            rows = fetch_lh_unit_rows({"housing_type": "매입임대", "notice_url": "https://apply.lh.or.kr/x"})
        self.assertEqual(rows, [{"row": 1}])
        self.assertEqual(parse.call_count, 1)

    def test_notice_pdf_skips_qa_and_pamphlet(self):
        from housing import _notice_pdf_candidates
        pdf = lambda i, name: dict(file_id=i, name=name, extension="pdf")
        # 본문과 Q&A가 함께 올라온 공고도 본문 PDF 하나를 고릅니다.
        picked = _notice_pdf_candidates([pdf("1", "여기가_입주자모집공고문_6차.pdf"), pdf("2", "여기가_입주자모집공고문_QA.pdf")])
        self.assertEqual([a["file_id"] for a in picked], ["1"])
        picked = _notice_pdf_candidates([pdf("3", "과천_입주자모집공고문.pdf"), pdf("4", "과천_공고_팸플릿.pdf"),
                                         pdf("5", "별첨1.공고_제출서류.pdf")])
        self.assertEqual([a["file_id"] for a in picked], ["3"])
        # 본문이 둘로 보이면 고르지 않습니다.
        self.assertEqual(len(_notice_pdf_candidates([pdf("6", "A 모집공고문.pdf"), pdf("7", "B 모집공고문.pdf")])), 2)


class SearchTests(TestCase):
    def test_no_mixed_prices(self):
        n = load_notice(group_announcements([ROW, dict(ROW, rentGtn=10000000, mtRntchrg=200000)])[0])
        f = dict(FILTER, deposit=3000000, rent=200000)
        self.assertEqual(matches(n, f, NOW, "추천순"), [])
        n["rows"][0].update(rank1_deposit="1000000", rank1_monthly_rent="320000",
                            rank1_max_deposit="6000000", rank1_max_monthly_rent="120000")
        self.assertFalse(matches(n, f, NOW, "추천순"))
        converted = matches(n, dict(f, deposit=6000000), NOW, "추천순")[0]
        self.assertEqual(converted["plan"], "1순위 보증금 전환 계산")
        self.assertEqual((converted["deposit"], converted["rent"]), (4000000, 200000))
        self.assertEqual(money(235000), "23만 5,000원")

    def test_unknown_and_closed(self):
        n = load_notice(group_announcements([dict(ROW, endDe="20261211"), dict(ROW, rentGtn=0)])[0])
        selected = matches(n, dict(FILTER, deposit=5000000), NOW, "추천순")
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["missing"], ["보증금"])
        self.assertFalse(matches(n, dict(FILTER, districts=["서대문구"]), NOW, "추천순"))
        self.assertEqual(matches(n, dict(FILTER, move=6), NOW, "추천순")[0]["missing"], ["입주 시기"])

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
        self.assertEqual(fixture_youth_compare(n, profile)["rank"], 3)
        self.assertEqual(fixture_youth_compare(n, profile)["status"], PASS)
        self.assertEqual(fixture_youth_compare(n, dict(profile, monthly=301))["status"], REVIEW)
        self.assertEqual(fixture_youth_compare(n, dict(profile, home="주택 보유"))["status"], FAIL)
        self.assertEqual(fixture_youth_compare(n, dict(profile, priority="해당"))["rank"], 1)
        self.assertEqual(fixture_youth_compare(n, dict(profile, members=2, family_monthly=200, family_assets=1, family_car=0))["rank"], 2)
        self.assertEqual(compare(n, profile)["status"], "자동 판단 불가")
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
        with mock.patch("surroundings.kakao_key", return_value=None), \
                mock.patch("surroundings.air_quality", return_value={"pm10":1}), \
                mock.patch("surroundings.nearby_facilities", return_value=({}, {}, False)):
            result = analyze("서울특별시 마포구 성암로 28")
        self.assertEqual(result["places"], {})
        self.assertEqual(result["air"]["pm10"], 1)


def search(app, income="소득 없음", birth=date(1997, 3, 15), **choices):
    """한 페이지 입력 화면을 채우고 공고 찾기를 누릅니다."""
    required = {"household_choice":"1인", "marriage_choice":"미혼", "children_choice":"없음"}
    required.update(choices)
    if birth is not None:
        app.date_input(key="birth").set_value(birth)
    if income is not None:
        app.selectbox(key="income_range").set_value(income)
    for key, value in required.items():
        app.segmented_control(key=key).set_value(value)
    next(b for b in app.button if b.label == "공고 찾기").click().run()
    return app


def pick_amount(app, key, choice):
    """판단 근거 창의 총자산·차량가액·소득 '기준 이하인지' 칸 하나를 고릅니다."""
    import re
    control = next(c for c in app.get("button_group")
                   if c.key and re.fullmatch(rf"amount_[^_]+_{key}_[\d.]+_[\d.]+", c.key))
    control.set_value(choice).run()


# 근거를 카드 위로 올리면서 그 창을 여는 버튼은 '추가 입력'(확인 필요)과
# '판단 근거 전체'(그 밖)로 갈렸습니다. 시험은 둘 다 '판단 근거'로 부릅니다.
EVIDENCE_LABELS = ("상세", "판단 근거", "판단 근거 전체", "추가 입력")


def press(app, label):
    # T4 목록: 카드의 "자세히"와 판단 근거 창이 "상세" 팝업 하나로 합쳐졌습니다.
    # 집이 여러 곳인 공고의 주택 목록은 팝업의 임대조건 탭에 처음부터 펼쳐져 있습니다.
    if label.startswith("주택 목록"):
        return app
    names = EVIDENCE_LABELS if label in ("판단 근거", "자세히") else (label,)
    next(b for b in app.button
         if b.label in names or any(b.label.startswith(x + " · ") for x in names)).click().run()
    return app


# 아래 세 공고 글은 LH 공식 PDF(2026-12) 의 신청자격·소득·자산 문장을 줄여 옮긴 것입니다. 쪽 순서는 원문과 같습니다.
JEONSE = ["모집공고일 현재 무주택세대구성원으로서 「민법」상 미성년자(만 19세 미만)는 공급 신청할 수 없습니다.",
          "외국인은 신청 불가합니다.",
          "(하남미사 26BL : 50㎡~60㎡) 해당 세대의 월평균소득이 전년도 도시근로자 가구원수별 가구당 월평균소득의 100%(1인가구 120%, 2인가구 110%) 이하."
          " (하남감일 B1BL : 60㎡초과) 해당 세대의 월평균소득이 전년도 도시근로자 가구원수별 가구당 월평균소득의 120%(1인가구 140%, 2인가구 130%) 이하."
          " 가구원수 70% 80% 90% 100% 110% 1인 2,669,354 3,050,690 3,432,027 3,813,363 4,194,699 2인 4,106,389"
          " 가구원수 120% 130% 140% 150% 160% 1인 4,576,036 4,957,372 5,338,708 5,720,045 6,101,381 2인 7,039,524"
          " 총자산 세대구성원 전원이 보유하고 있는 총 자산가액 41,700만원 이하 자동차 세대구성원 전원이 보유하고 있는 개별 자동차가액 4,542만원 이하"]
LANDLORD = ["공급대상자 : 입주자모집공고일 현재 무주택세대구성원 ※ 「민법」상 미성년자(19세 미만)는 공급 신청할 수 없습니다.",
            "(우선공급) 주거급여 수급자 무주택세대구성원으로서 주거급여수급자 (일반공급) 무주택세대구성원 입주자모집공고일 무주택세대구성원인 사람"]
INDEPENDENT = ["모집단위 장애인가구 1호 아동양육가구 1호 1인 가구 0호 외국인은 신청이 불가합니다.",
               "공고일 기준 무주택세대구성원(단, 장애인 1인 가구는 본인의 무주택 여부만 확인) ① 장애인 「장애인복지법」 제2조제2항에 의한 장애인등록을 한 자"
               " ② 아동양육가구 공고일 기준 만19세 미만의 미성년 자녀를 양육하는 가구 1인 4,576,036원 이하 120% 2인 6,452,897원 이하 110%"
               " 해당 세대가 보유하고 있는 총 자산가액 33,700만원 이하이고, 자동차가액 4,563만원 이하"
               " 행복주택 (신혼부부·한부모) 1인 0인 120% 345,000,000원 45,420,000원"]


JEONSE_TITLE = "2026 하남시 장기전세 예비입주자 모집공고"
INDEPENDENT_TITLE = "장애인 자립특화형 주택 여기가 입주자 모집공고(경기도 김포시)"


class OtherRentalTests(TestCase):
    profile = dict(age=29, home="무주택", marriage="미혼", children="없음", national="대한민국 국적", household=1)

    def test_longterm_jeonse_by_complex(self):
        n = dict(title="2026 하남시 장기전세 예비입주자 모집공고", pages=JEONSE)
        self.assertEqual(compare(n, self.profile)["status"], REVIEW)
        both = compare(n, dict(self.profile, monthly=400, assets=20000, car=0))
        self.assertEqual((both["status"], both["rank"]), (PASS, None))
        self.assertIn("하남미사26BL", both["summary"])
        one = compare(n, dict(self.profile, monthly=500, assets=20000, car=0))
        self.assertEqual(one["status"], PASS)
        self.assertNotIn("하남미사26BL", one["summary"])
        self.assertIn("PDF 3쪽", [c["근거"] for c in one["checks"]])
        over = compare(n, dict(self.profile, monthly=540, assets=20000, car=0))
        self.assertEqual(over["status"], FAIL)
        self.assertIn("533만 8,708원", over["summary"])
        self.assertEqual(compare(n, dict(self.profile, monthly=400, assets=41800, car=0))["status"], FAIL)
        self.assertEqual(compare(n, dict(self.profile, household=2))["status"], MANUAL)

    def test_landlord_has_no_income_limit(self):
        n = dict(title="[경기남부] 집주인 임대주택 예비입주자 모집공고", pages=LANDLORD)
        r = compare(n, self.profile)
        self.assertEqual(r["status"], PASS)
        self.assertIn("주거급여수급자", r["summary"])
        self.assertEqual(compare(n, dict(self.profile, home="주택 보유"))["status"], FAIL)
        self.assertEqual(compare(n, dict(self.profile, age=18))["status"], FAIL)
        # 소득 기준이 생긴 공고는 이 규칙으로 판단하지 않습니다.
        self.assertEqual(compare(dict(n, pages=LANDLORD + ["월평균소득 100% 이하"]), self.profile)["status"], MANUAL)

    def test_independent_living_routes(self):
        n = dict(title="장애인 자립특화형 주택 여기가 입주자 모집공고(경기도 김포시)", pages=INDEPENDENT)
        filled = dict(self.profile, monthly=300, assets=20000, car=0)
        self.assertEqual(compare(n, filled)["status"], REVIEW)
        self.assertEqual(compare(n, dict(filled, general_disability="아니요"))["status"], FAIL)
        r = compare(n, dict(filled, general_disability="예"))
        self.assertEqual(r["status"], PASS)
        self.assertIn("면접", r["summary"])
        self.assertEqual(compare(n, dict(filled, general_disability="예", monthly=460))["status"], FAIL)
        self.assertEqual(compare(n, dict(filled, general_disability="예", assets=34000))["status"], MANUAL)
        self.assertEqual(compare(n, dict(filled, general_disability="예", assets=34600))["status"], FAIL)
        # 2인 가구는 원문 표의 2인 110% 기준으로 비교해요.
        two = compare(n, dict(filled, general_disability="예", household=2, monthly=600))
        self.assertEqual(two["status"], PASS)
        self.assertIn("2인 가구 110%", next(c["공고 기준"] for c in two["checks"] if "소득" in c["확인 항목"]))


class HouseholdIncomeTests(TestCase):
    """가구원 수별 소득표: 2인 이상 가구도 원문 표의 해당 줄과 가산 비율로 비교합니다."""
    TABLE = ("1인2,669,3543,050,6903,432,027*가구원수는세대구성원전원을말함2인4,106,3894,693,0165,279,643"
             "3인5,717,9006,534,7437,351,5864인6,161,5417,041,7627,921,982")
    NATIONAL = ["무주택세대구성원 미성년자(19세미만)",
                "소득및자산보유기준 월평균소득(원)70%80%90%참고사항" + TABLE +
                " 총자산가액합산기준(345)백만원이하 개별자동차가액(4,542)만원이하 1인가구20%가산,2인가구10%가산"
                " 출산자녀2인이상20%가산,출산자녀1인10%가산"]
    JEONSE = ["모집공고일 현재 무주택세대구성원으로서 미성년자(만19세미만)는공급신청할수없습니다.",
              "(하남미사26BL:50㎡~60㎡)해당세대의월평균소득이전년도도시근로자가구원수별가구당월평균소득의100%"
              "(1인가구120%,2인가구110%,맞벌이가구120%,맞벌이2인가구130%)이하. 가구당월평균소득(원)70%80%90%100%110%"
              "1인2,669,3543,050,6903,432,0273,813,3634,194,6992인4,106,3894,693,0165,279,6435,866,2706,452,897"
              "3인5,717,9006,534,7437,351,5868,168,4298,985,272 총자산가액41,700만원이하 개별자동차가액4,542만원이하"]
    profile = dict(age=35, home="무주택", marriage="기혼", national="대한민국 국적", assets=100, car=0, household_known=True)

    def income(self, result):
        return next(c for c in result["checks"] if "소득" in c["확인 항목"])

    def test_table_reads_every_household_size(self):
        from eligibility import size_table, table_amount
        table = size_table("월평균소득(원)70%80%90%" + self.TABLE)
        self.assertEqual(sorted(table), [1, 2, 3, 4])
        self.assertEqual(table[3][70], 5717900)
        # 표에 없는 비율은 다른 비율에서 원 단위로 셉니다(3인 100% = 70% ÷ 0.7).
        self.assertEqual(table_amount(table, 3, 100), 8168429)

    def test_national_three_people_uses_70_percent(self):
        n = dict(title="국민임대", pages=self.NATIONAL)
        p = dict(self.profile, household=3, children="없음")
        ok = compare(n, dict(p, household_monthly=570))
        self.assertEqual(ok["status"], PASS)
        self.assertIn("3인 가구 70%", self.income(ok)["공고 기준"])
        self.assertEqual(compare(n, dict(p, household_monthly=580))["status"], FAIL)
        # 출산자녀 1명이면 10% 가산(80%)이라 같은 소득도 충족해요.
        self.assertEqual(compare(n, dict(p, children="1명", recent_children="1명", household_monthly=650))["status"], PASS)
        # 2인 가구는 10% 가산(80%)이에요.
        self.assertIn("2인 가구 80%", self.income(compare(n, dict(p, household=2, household_monthly=400)))["공고 기준"])

    def test_national_unknown_children_is_a_range(self):
        r = compare(dict(title="국민임대", pages=self.NATIONAL), dict(self.profile, household=3, household_monthly=700))
        self.assertEqual(self.income(r)["결과"], "확인 필요")

    def test_longterm_jeonse_dual_income_and_sizes(self):
        n = dict(title="2026 하남시 장기전세 예비입주자 모집공고", pages=self.JEONSE)
        p = dict(self.profile, household=3, both_earn="아니요")
        self.assertIn("3인 가구 100%", self.income(compare(n, dict(p, household_monthly=800)))["공고 기준"])
        self.assertEqual(compare(n, dict(p, household_monthly=820))["status"], FAIL)
        # 맞벌이 3인 가구는 120%(표에 없어 100%에서 계산)라 같은 소득도 충족해요.
        dual = compare(n, dict(p, both_earn="예", household_monthly=820))
        self.assertEqual(dual["status"], PASS)
        self.assertIn("980만 2,115원", self.income(dual)["공고 기준"])

    def test_happy_youth_household_head_uses_size_row(self):
        n = dict(title="행복주택", pages=[
            "청년계층■공급대상 무주택자로서 (청년)19세이상39세이하 혼인중이아닐것 월평균소득 "
            "총자산가액이25,100만원이하이고총자산중자동차가액이4,542만원이하 입주전까지주택청약종합저축 "
            "출산자녀2인이상20%가산,출산자녀1인10%가산 세대주인청년(세대기준)1인4,576,036원이하120%"
            "2인6,452,897원이하110%3인8,168,429원이하100% 구분가구원수출생자녀수"])
        p = dict(age=30, home="무주택", marriage="미혼", assets=100, car=0, savings="예", earned="예",
                 household=2, household_known=True, children="없음")
        ok = compare(n, dict(p, household_monthly=640))["targets"]["청년"]
        self.assertEqual(ok["status"], PASS)
        self.assertIn("2인 가구 110%", self.income(ok)["공고 기준"])
        self.assertEqual(compare(n, dict(p, household_monthly=650))["targets"]["청년"]["status"], FAIL)
        # 나이가 청년 범위를 벗어나면 사회초년생 예외라 원문 확인으로 둬요.
        self.assertEqual(compare(n, dict(p, age=45))["targets"]["청년"]["status"], MANUAL)

    def test_four_or_more_is_open_ended(self):
        r = compare(dict(title="국민임대", pages=self.NATIONAL), dict(self.profile, household=4, children="없음",
                                                                       household_monthly=700))
        self.assertEqual(self.income(r)["결과"], "확인 필요")


class ScreenTests(TestCase):
    def test_auto_approved_candidate_refreshes_search_result(self):
        from notice_index import SOURCES
        from test_verified_eligibility import sample_notice

        source = SOURCES[2]
        sample = sample_notice(source)
        row = dict(ROW, pblancNm=source["title"], pblancId=source["notice_id"],
                   url=sample["notice_url"])
        rule_path = Path(__file__).resolve().parent / "data" / "notice_rules.json"
        rules = [rule for rule in json.loads(rule_path.read_text())["rules"]
                 if rule["notice_id"] == source["notice_id"]]
        approved = dict(status="approved", source=dict(
            notice_id=source["notice_id"], file_id=source["file_id"],
            sha256=source["sha256"], rules=rules))
        with mock.patch("housing.fetch_records", return_value=([row], None)), \
                mock.patch("housing.fetch_notice_document", return_value=(
                    sample["pages"], sample["pdf"], sample["pdf_sha256"])), \
                mock.patch("housing._fetch_lh_resource", return_value=None), \
                mock.patch("notice_registry.observe", return_value=dict(status="pending")) as observe, \
                mock.patch("notice_registry.verify_candidate_now", return_value=approved) as verify:
            app = input_app(default_timeout=15).run()
            search(app)
        observe.assert_called_once()
        verify.assert_called_once()
        self.assertFalse(app.exception)
        review = app.session_state.reviews[f"LH:{source['notice_id']}"]
        self.assertTrue(review["verified_limits"])
        self.assertEqual(app.session_state.listings[0]["verification"]["status"], "approved")

    def test_search_uses_approved_pdf_and_queues_changed_version(self):
        from notice_index import SOURCES
        from notice_registry import observe
        from test_verified_eligibility import sample_notice

        source = SOURCES[2]
        sample = sample_notice(source)
        row = dict(ROW, pblancNm=source["title"], pblancId=source["notice_id"],
                   url=sample["notice_url"])
        current = dict(status="current", current_pan_id=source["notice_id"])
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch("housing.fetch_records", return_value=([row], None)), \
                mock.patch("housing.fetch_notice_document", return_value=(
                    sample["pages"], sample["pdf"], sample["pdf_sha256"])) as pdf, \
                mock.patch("housing._fetch_lh_resource", return_value=None), \
                mock.patch("notice_registry.observe", side_effect=lambda item: observe(
                    item, Path(folder) / "registry.sqlite", revision=current)), \
                mock.patch("notice_registry.verify_candidate_now", return_value=dict(
                    status="pending", candidate_status="error")) as verify:
            app = input_app(default_timeout=15).run()
            search(app)
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state.listings[0]["verification"]["status"], "approved")
            self.assertTrue(app.session_state.reviews[f"LH:{source['notice_id']}"]["verified_limits"])

            pdf.return_value = (sample["pages"], sample["pdf"], "1" * 64)
            app = input_app(default_timeout=15).run()
            search(app)
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state.listings[0]["verification"]["status"], "pending")
            verify.assert_called_once()
            review = app.session_state.reviews[f"LH:{source['notice_id']}"]
            self.assertEqual(review["status"], "자동 판단 불가")
            self.assertFalse(review.get("verified_limits"))

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    @mock.patch("eligibility.chat")
    def test_screen(self, chat, pdf, fetch, env):
        app = input_app(default_timeout=10).run()
        # 필수 입력(지역·가구원 수·혼인 여부·자녀)이 비면 조회와 Solar 호출 없이 안내합니다.
        search(app, income=None, birth=None, children_choice=None)
        self.assertTrue(app.info)
        fetch.assert_not_called()
        pdf.assert_not_called()
        chat.assert_not_called()
        app.pills(key="regions").set_value([])
        search(app)
        self.assertTrue(app.info)
        fetch.assert_not_called()
        app.pills(key="regions").set_value(["서울"])
        search(app, household_choice="1인")
        self.assertFalse(app.exception)
        chat.assert_not_called()
        self.assertEqual(app.session_state.base_profile["age"], age_on(date(1997, 3, 15), today()))
        self.assertEqual(app.session_state.reviews["LH:1"]["status"], "자동 판단 불가")
        self.assertEqual(app.session_state.listings[0]["verification"]["status"], "unavailable")
        press(app, "자세히")
        press(app, "판단 근거")
        self.assertFalse(app.exception)
        self.assertEqual(len(app.dataframe), 0)
        # 메뉴 이름이 분양 청약이 생기면서 공고 탐색에서 공공임대로 바뀌었습니다.
        app.segmented_control(key="view").set_value("공공임대").run()
        press(app, "조건 수정")
        self.assertFalse(app.exception)
        self.assertEqual(app.date_input(key="birth").value, date(1997, 3, 15))

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    @mock.patch("eligibility.chat", side_effect=TimeoutError)
    def test_optional_solar_failure(self, chat, pdf, fetch, env):
        app = input_app(default_timeout=10).run()
        search(app)
        press(app, "자세히")
        press(app, "판단 근거")
        with mock.patch.dict("os.environ", {"UPSTAGE_API_KEY":"모의값"}):
            next(b for b in app.button if "Solar" in b.label).click().run()
        chat.assert_called_once()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.dataframe), 0)
        # 지원 가능이 아닌 공고는 원문을 버튼 대신 카드 안 글자 링크로 보여 줘요.
        self.assertIn("공고 원문", " ".join(h.proto.body for h in app.get("html")))
        self.assertTrue(any("계속" in m.value for m in app.info))

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([dict(ROW, endDe="20200110")], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    def test_closed_notices_only_recent_two_weeks(self, pdf, fetch, env):
        app = input_app(default_timeout=10).run()
        search(app)
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state.listings, [])

    def test_income_range_is_unknown_when_it_straddles_limit(self):
        n = dict(title=TITLE, pages=[PAGE])
        profile = dict(RecommendationTests.profile, members=2, family_monthly=0, assets=0, car=0)
        checks = lambda monthly: {c["확인 항목"]: c["결과"] for c in fixture_youth_compare(n, dict(profile, monthly=monthly))["checks"]}
        self.assertEqual(checks((250, 320))["3순위 본인 월평균소득 (1인)"], "확인 필요")
        self.assertEqual(checks((0, 250))["3순위 본인 월평균소득 (1인)"], "충족")
        self.assertEqual(checks((320, 360))["3순위 본인 월평균소득 (1인)"], "미충족")


class RecommendationTests(TestCase):
    profile = dict(age=29, home="무주택", marriage="미혼", national="대한민국 국적",
                   priority="해당 없음", monthly=200, household=1, alternative="해당 없음")

    def test_price_after_priority_exclusion(self):
        notice = load_notice(group_announcements([ROW])[0])
        notice["pages"] = [PAGE]
        notice["rows"][0].update(rank1_monthly_rent=200000, rank23_monthly_rent=350000)
        review = fixture_youth_compare(notice, self.profile)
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
        r = fixture_youth_compare(n, dict(self.profile, monthly=301, members=2, family_monthly=520))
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
        app = input_app(default_timeout=10).run()
        search(app)
        self.assertFalse(app.exception)
        options = app.segmented_control(key="status_filter").options
        self.assertFalse([o for o in options if o.startswith("지원 가능")])  # 0건인 분류는 탭에서 뺍니다.
        # 추가 입력 필요와 자동 판단 불가는 모두 '확인 필요'로 묶어 셉니다.
        self.assertIn("확인 필요 2", options)
        self.assertEqual(sorted(r["status"] for r in app.session_state.reviews.values()), ["자동 판단 불가", "자동 판단 불가"])

    def test_happy_separate_targets(self):
        n = dict(title="행복주택", pages=[
            "대학생계층■공급대상 무주택자로서 대학생 취업준비생 졸업또는중퇴한지2년이내 혼인중이아닐것 신청자부모와본인의월평균소득합계 1인4,500,000원이하 2인6,000,000원이하 본인의총자산가액합산기준이10,800만원이하 자동차가액산출대상자동차를소유하고있지않을것",
            "청년계층■공급대상 무주택자로서 (청년)19세이상39세이하 사회초년생 혼인중이아닐것 월평균소득 총자산가액이25,100만원이하 자동차가액이4,542만원이하 입주전까지주택청약종합저축 1인4,500,000원이하"])
        r = compare(n, dict(self.profile, assets=15000, car=0, savings="예", earned="예"))
        self.assertEqual(r["status"], PASS)
        self.assertEqual(r["targets"]["대학생"]["status"], FAIL)
        self.assertEqual(r["targets"]["청년"]["status"], PASS)
        self.assertNotEqual(compare(dict(n, pages=n["pages"][:1]), self.profile)["status"], PASS)

    def test_happy_newlywed_target_says_which_group(self):
        # 신혼희망타운 행복주택처럼 청년·대학생 계층이 없으면 어떤 계층 공고인지 알려 줍니다.
        n = dict(title="과천주암 C2블록 신혼희망타운 행복주택 입주자 모집공고", pages=[
            "65세이상고령자및장애인등정보취약계층에한하여현장접수", "3-1.신혼부부·한부모가족계층■일반공급대상자"])
        r = compare(n, self.profile)
        self.assertEqual(r["status"], MANUAL)
        self.assertIn("신혼부부·한부모가족 계층", r["summary"])
        self.assertNotIn("고령자", r["summary"])

    # 과천주암 C2블록 신혼희망타운 행복주택(2026.12.16 공고) PDF 5~6쪽 문구를 줄인 것입니다.
    NEWLYWED_HAPPY = [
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
        " 6인 9,906,263원 이하 10,896,889원 이하 11,887,516원 이하 12,878,142원 이하 13,868,768원 이하"]
    NEWLYWED_TITLE = "과천주암 C2블록 신혼희망타운 행복주택 입주자 모집공고"

    def newlywed(self, **values):
        base = dict(age=31, home="무주택", national="대한민국 국적", household=2, marriage="기혼",
                    marriage_7years="예", children="없음", both_earn="예", monthly=700, assets=20000, car=1000, savings="예")
        return compare(dict(title=self.NEWLYWED_TITLE, pages=self.NEWLYWED_HAPPY), dict(base, **values))

    def test_happy_newlywed_couple_passes(self):
        r = self.newlywed()
        self.assertEqual((r["status"], r["best_target"]), (PASS, "신혼부부·한부모"))
        self.assertTrue(r["summary"].startswith("신혼부부 기준 예비 비교 통과"))
        income = next(c for c in r["checks"] if c["확인 항목"] == "신혼부부 세대 월평균소득")
        self.assertEqual((income["공고 기준"], income["근거"]), ("762만 6,151원 이하 (2인 가구 130%)", "PDF 3쪽"))
        # 맞벌이가 아니면 2인 110% 기준(645만 원)을 넘어 미충족입니다.
        self.assertEqual(self.newlywed(both_earn="아니요")["status"], FAIL)

    def test_happy_newlywed_needs_more_input(self):
        # 맞벌이를 모르면 645만~763만 원 사이 소득은 확인 필요, 자산·청약저축이 비어도 확인 필요입니다.
        self.assertEqual(self.newlywed(both_earn=UNKNOWN)["status"], REVIEW)
        r = self.newlywed(assets=None, savings=UNKNOWN, monthly=(430, 540))
        self.assertEqual(r["status"], REVIEW)
        self.assertIn("세대 총자산", r["summary"])
        # '4인 이상'은 7인 이상 가산까지 열려 있어 소득이 커도 미충족으로 단정하지 않습니다.
        self.assertEqual(self.newlywed(household=4, monthly=1500)["status"], REVIEW)

    def test_happy_newlywed_birth_bonus_and_failures(self):
        # 2023.3.28. 이후 출생자녀 1명이면 3인 가구 110%·총자산 37,900만 원 기준을 씁니다.
        r = self.newlywed(household=3, children="1명", recent_children="1명", both_earn="아니요", monthly=890, assets=36000)
        self.assertEqual(r["status"], PASS)
        self.assertEqual(self.newlywed(household=3, children="1명", recent_children="없음", both_earn="아니요",
                                       monthly=890, assets=36000)["status"], FAIL)
        # 결혼 계획이 없는 미혼 1인 가구는 세 경로 모두 해당하지 않습니다.
        r = self.newlywed(household=1, marriage="미혼", marriage_7years=None, wedding="아니요")
        self.assertEqual(r["status"], FAIL)
        self.assertEqual(set(r["targets"]), {"신혼부부·한부모"})
        # 예비신혼부부는 혼인으로 구성될 2인 세대 기준이고, 맞벌이 130%를 넘으면 미충족입니다.
        self.assertEqual(self.newlywed(household=1, marriage="미혼", marriage_7years=None, wedding="예", monthly=700)["status"], PASS)
        self.assertEqual(self.newlywed(household=1, marriage="미혼", marriage_7years=None, wedding="예", monthly=900)["status"], FAIL)
        # 혼인 7년이 넘어도 6세 이하 자녀가 있으면 신청할 수 있어, 자녀가 있으면 확인 필요로 둡니다.
        self.assertEqual(self.newlywed(marriage_7years="아니요")["status"], FAIL)
        self.assertEqual(self.newlywed(marriage_7years="아니요", children="1명")["status"], REVIEW)

    def test_happy_target_section_continues_on_next_page(self):
        from search import row_review
        # 청년 계층 문단이 다음 쪽으로 이어져도 읽고, 대상 표시가 없는 마이홈 행에는 대표 대상 판정을 잇습니다.
        n = dict(title="행복주택", pages=[
            "3-2.청년계층■공급대상 무주택자로서 (청년)19세이상39세이하 사회초년생",
            "혼인중이아닐것 월평균소득 총자산가액이25,100만원이하이고총자산중자동차가액이4,542만원이하 입주전까지주택청약종합저축 세대원(본인)1인4,576,036원이하 3-3.신혼부부"])
        r = compare(n, dict(self.profile, assets=15000, car=0, savings="예", earned="예"))
        self.assertEqual((r["status"], r["best_target"]), (PASS, "청년"))
        row = row_review(dict(target=None), r)
        self.assertEqual(row["status"], PASS)
        self.assertTrue(row["summary"].startswith("청년 계층 기준"))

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
        app = input_app(default_timeout=10).run()
        app.number_input(key="rent").set_value(30.0)
        # 1순위 조건은 첫 화면에서 고르고, 판단 근거 창에서는 다시 묻지 않습니다.
        app.selectbox(key="priority_choice").set_value("수급자 가구")
        # 자녀 수와 신생아도 첫 화면에서 받습니다.
        app.checkbox(key="newborn_check").check()
        search(app, home_choice="무주택", marriage_choice="미혼", children_choice="1명")
        profile = app.session_state.base_profile
        self.assertEqual((profile["priority"], profile["children"], profile["newborn"]), ("해당", "1명", "예"))
        press(app, "자세히")
        press(app, "판단 근거")
        asked = [g.key for g in app.get("button_group")]
        self.assertNotIn("extra_priority", asked)
        self.assertNotIn("extra_national", asked)
        self.assertFalse(app.exception)
        self.assertFalse([o for o in app.segmented_control(key="status_filter").options if o.startswith("지원 가능")])
        self.assertIn("확인 필요 1",app.segmented_control(key="status_filter").options)
        self.assertEqual(app.session_state.reviews["LH:1"]["status"], "자동 판단 불가")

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
        app = input_app(default_timeout=10).run()
        search(app, home_choice="무주택", marriage_choice="미혼")
        # 추가 자격 정보는 확인 필요 공고의 판단 근거 창에서 받습니다.
        press(app, "자세히")
        press(app, "판단 근거")
        # 검증 전 청년 매입임대는 판정하지 않으므로 금액 질문 없이 원문 확인으로 남습니다.
        self.assertFalse([g for g in app.get("button_group") if g.key and g.key.startswith("amount_")])
        self.assertNotIn("extra_national", [g.key for g in app.get("button_group")])
        self.assertFalse(app.exception)
        self.assertIn("확인 필요 1",app.segmented_control(key="status_filter").options)
        press(app, "조건 수정")
        search(app, home_choice="보유")
        self.assertFalse([o for o in app.segmented_control(key="status_filter").options if o.startswith("지원 가능")])
        self.assertIn("확인 필요 1",app.segmented_control(key="status_filter").options)


class FormChangeTests(TestCase):
    """조건 수정에서 첫 화면 항목을 바꾸면, 판단 근거 창에서 같은 내용으로 받은 예전 답이 새 값을 덮지 않아야 합니다."""

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    def test_changed_household_drops_linked_dialog_answers(self, pdf, fetch, env):
        app = input_app(default_timeout=10).run()
        search(app, household_choice="3인", home_choice="무주택")
        # 판단 근거 창에서 인원 3인·무주택·자치구·총자산을 답해 둔 상태입니다.
        app.session_state.extras = dict(family_members=3, general_members=3, family_home="모두 무주택",
                                        registered_district="강동구", household_assets=(0, 30000))
        app.session_state.amount_answers = dict(household_assets={(1, 2, 2): ("ok", (0, 30000))})
        press(app, "조건 수정")
        search(app, household_choice="4인 이상")
        self.assertFalse(app.exception)
        extras = app.session_state.extras
        # 가구원 수와 짝인 인원 답만 지우고, 관계없는 답은 그대로 둡니다.
        self.assertNotIn("family_members", extras)
        self.assertNotIn("general_members", extras)
        self.assertEqual(extras["family_home"], "모두 무주택")
        self.assertEqual(extras["registered_district"], "강동구")
        self.assertIn("household_assets", app.session_state.amount_answers)
        self.assertEqual(app.session_state.base_profile["household"], 4)

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    def test_same_form_keeps_dialog_answers(self, pdf, fetch, env):
        app = input_app(default_timeout=10).run()
        search(app, household_choice="3인", car_choice="있음")
        app.session_state.extras = dict(family_members=3, car=(0, 2000))
        press(app, "조건 수정")
        # search 도우미는 가구원 수를 늘 채우므로, 같은 서식이려면 3인을 다시 넣어야 합니다.
        # 빈 채로 부르면 1인으로 바뀌고, 그때는 짝인 창 답을 지우는 것이 맞는 동작입니다.
        search(app, household_choice="3인")
        self.assertEqual(app.session_state.extras, dict(family_members=3, car=(0, 2000)))


class FormPrefillTests(TestCase):
    """첫 화면에서 받은 값은 판단 근거 창에서 다시 묻지 않도록 미리 채웁니다."""

    def test_prefill_maps_form_answers(self):
        from eligibility import form_prefill
        self.assertEqual(form_prefill("3인", "무주택", "없음", (320, 360), "1명"),
                         dict(general_members=3, family_members=3, family_home="모두 무주택", car=0, household_car=0))
        # 1인 가구는 본인 소득이 곧 세대 합산 소득이고, 자녀가 없으면 출생자녀도 없음이에요.
        self.assertEqual(form_prefill("1인", "보유", None, (0, 0), "없음"),
                         dict(general_members=1, family_home="주택 보유", household_monthly=(0, 0), recent_children="없음"))
        # '4인 이상'·미입력은 정확한 인원을 몰라 채우지 않습니다.
        self.assertEqual(form_prefill("4인 이상", None, "있음", (250, 320), None), {})

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    def test_search_puts_prefill_in_profile(self, pdf, fetch, env):
        app = input_app(default_timeout=10).run()
        search(app, household_choice="3인", home_choice="무주택", car_choice="없음")
        profile = app.session_state.base_profile
        self.assertEqual((profile["family_members"], profile["family_home"], profile["household_car"]), (3, "모두 무주택", 0))
        self.assertFalse(app.exception)


class OtherRentalScreenTests(TestCase):
    """장기전세·장애인 자립특화형 공고는 판단 근거 창에서 필요한 정보를 더 받아 다시 비교합니다."""

    def open_dialog(self, title, pages):
        with mock.patch("housing.fetch_records", return_value=([dict(ROW, pblancNm=title)], None)), \
                mock.patch("housing.fetch_notice_document", return_value=(pages, "")), \
                mock.patch("dotenv.load_dotenv"):
            app = input_app(default_timeout=15).run()
            search(app, home_choice="무주택", marriage_choice="미혼")
            press(app, "자세히")
            press(app, "판단 근거")
        return app

    def test_independent_living_asks_disability_and_amount_thresholds(self):
        app = self.open_dialog(INDEPENDENT_TITLE, INDEPENDENT)
        self.assertEqual(app.session_state.reviews["LH:1"]["status"], REVIEW)
        # 추가 정보는 드롭다운 대신 버튼으로 고르고, 고르면 바로 다시 비교합니다.
        self.assertNotIn("총자산 (만 원)", [f.label for f in app.number_input])
        app.button_group(key="extra_general_disability").set_value("예").run()
        if "extra_national" in [g.key for g in app.get("button_group")]:
            app.button_group(key="extra_national").set_value("대한민국 국적").run()
        pick_amount(app, "assets", "ok")
        pick_amount(app, "car", "none")
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state.reviews["LH:1"]["status"], PASS)
        self.assertEqual(app.session_state.extras["car"], 0)

    def test_longterm_jeonse_amount_over_limit_fails(self):
        app = self.open_dialog(JEONSE_TITLE, JEONSE)
        self.assertNotIn("extra_general_disability", [g.key for g in app.get("button_group")])
        pick_amount(app, "car", "over")
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state.reviews["LH:1"]["status"], FAIL)


class MatchSortTests(TestCase):
    """자격 우선 정렬은 같은 판정 안에서 희망 조건이 더 맞는 공고를 먼저 보여 줍니다."""

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    def test_card_shows_match_count_and_sorts_by_it(self, pdf, env):
        rows = [dict(ROW, pblancId="2", pblancNm=TITLE + " 나", mtRntchrg=""), dict(ROW, pblancId="1", pblancNm=TITLE + " 가")]
        with mock.patch("housing.fetch_records", return_value=(rows, None)):
            app = input_app(default_timeout=15).run()
            app.number_input(key="rent").set_value(60.0)
            search(app, home_choice="무주택", marriage_choice="미혼")
        # 조건 일치 칩은 지원 가능 카드에만 답니다. 여기 두 공고는 자격을 못 가려
        # 확인 필요로 서므로 칩이 없어야 하고, 정렬은 그래도 일치 개수를 따릅니다.
        markup = "".join(h.proto.body for h in app.get("html"))
        self.assertIn("확인 필요", markup)
        self.assertNotIn('class="match-count"', markup)
        # 같은 판정이면 일치 개수가 많은 공고(월세가 확인된 '가')가 먼저 나옵니다.
        titles = [h.proto.body for h in app.get("html") if 'class="m-t"' in h.proto.body]
        self.assertLess(titles.index(next(t for t in titles if TITLE + " 가" in t)),
                        titles.index(next(t for t in titles if TITLE + " 나" in t)))


class ProfileChoiceTests(TestCase):
    def test_marriage_choices_map_to_compare_fields(self):
        from eligibility import marriage_profile
        self.assertEqual(marriage_profile("결혼 예정"), dict(marriage="미혼", wedding="예"))
        self.assertEqual(marriage_profile("7년 이내"), dict(marriage="기혼", marriage_7years="예"))
        self.assertEqual(marriage_profile("7년 넘음"), dict(marriage="기혼", marriage_7years="아니요"))
        self.assertEqual(marriage_profile(None), {})

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("housing.fetch_records", return_value=([ROW], None))
    @mock.patch("housing.fetch_notice_document", return_value=([PAGE], ""))
    @mock.patch("eligibility.chat")
    def test_no_children_ignores_newborn_check(self, *mocks):
        app = input_app().run()
        app.checkbox(key="newborn_check").check()
        search(app, children_choice="없음")
        self.assertEqual(app.session_state.base_profile["newborn"], "아니요")

    def test_priority_choice_is_single_and_maps_fields(self):
        from eligibility import priority_profile
        self.assertEqual(priority_profile("해당 없음"), dict(priority="해당 없음", family_benefit="해당 없음"))
        self.assertEqual(priority_profile("차상위계층 가구"), dict(priority="해당", family_benefit="해당"))
        # 수급자는 생계·의료·주거급여가 섞여 있어 국민·일반매입의 1순위 복지 자격은 정하지 않습니다.
        self.assertNotIn("general_priority", priority_profile("수급자 가구"))
        self.assertEqual(priority_profile("지원대상 한부모 가족")["general_priority"], "지원대상 한부모가족")


class EnvironmentTabTests(TestCase):
    # 카카오 지도 키가 있으면 지도가 iframe 이 아니라 스크립트로 그려져서, 대체 지도를 보도록 비웁니다.
    @mock.patch.dict("os.environ", {"KAKAO_MAP_API_KEY": ""})
    @mock.patch("surroundings.kakao_key", return_value=None)
    @mock.patch("surroundings.get_json", return_value={"current":{"pm10":0,"time":"2026-12-12T09:00"}})
    def test_demo_map_transport_partial_air_and_invalid_address(self, api, _key):
        app = input_app().run()
        app.segmented_control(key="view").set_value("입지 분석").run()
        self.assertFalse(app.exception)
        box = app.selectbox(key="environment_choice")
        self.assertEqual(box.options[0], "주소 직접 입력")
        self.assertIsNone(box.value)
        self.assertEqual(box.proto.placeholder, "주소나 건물명을 입력하세요")
        self.assertFalse(app.text_input)
        app.selectbox(key="environment_choice").set_value(DEMO).run()
        self.assertEqual(len(app.get("iframe")), 1)
        # 공기 태그를 누르면 그 칩만 펼칩니다.
        summary = " ".join(h.proto.body for h in app.get("html"))
        self.assertNotIn('class="air-chips"', summary)
        app.button_group(key="area_pick").set_value("공기").run()
        summary = " ".join(h.proto.body for h in app.get("html"))
        self.assertIn("미세먼지 좋음 0㎍/㎥", summary)
        self.assertNotIn("초미세먼지", summary.split('class="air-chips"')[1].split("</div>")[0])
        self.assertIn('class="area-src"', summary)
        self.assertNotIn("크게 보기", str(app.get("link_button")))
        # 한 지도에 시설마다 가장 가까운 곳을 핀으로 올리고, 버스와 지하철은 따로 표시합니다.
        map_html = app.get("iframe")[0].proto.srcdoc
        self.assertIn("지하철 · 중랑역", map_html)
        self.assertIn("버스 · 휘봉초등학교", map_html)
        self.assertIn("pin-time", map_html)
        # 공통 머리 H3: 주소를 고르면 그 단지 이름이 한 줄 제목이 됩니다.
        head = next(el.value for el in app.get("html") if 'class="u-h3"' in el.value)
        self.assertIn(DEMO, head)
        api.assert_called_once()
        # 주소 직접 입력을 고르면 같은 칸이 비워져 바로 입력할 수 있습니다.
        app.selectbox(key="environment_choice").set_value("주소 직접 입력").run()
        self.assertIsNone(app.selectbox(key="environment_choice").value)
        self.assertFalse(app.get("iframe"))
        type_address(app, "오늘 저녁 메뉴 추천해줘")
        self.assertTrue(app.warning)
        self.assertFalse(app.get("iframe"))

    @mock.patch("surroundings.get_json")
    @mock.patch("surroundings.locate",return_value=(37.5,127.0))
    def test_nearest_facility_keeps_its_coordinates(self, locate, api):
        api.side_effect = [{"elements":[
            {"tags":{"name":"먼 공원","leisure":"park"},"lat":37.503,"lon":127.0},
            {"tags":{"name":"가까운 공원","leisure":"park"},"center":{"lat":37.501,"lon":127.0}}
        ]},{"current":{}}]
        with mock.patch("surroundings.kakao_key", return_value=None), \
                mock.patch("surroundings.air_quality", return_value={}), \
                mock.patch("surroundings.nearby_facilities", return_value=(
                    {"공원":[dict(name="가까운 공원",meters=111,point=(37.501,127.0))]},
                    {"공원":(37.501,127.0)},False)):
            result = analyze("검색한 단지")
        self.assertEqual(result["places"]["공원"], ("가까운 공원",111))
        self.assertEqual(result["points"]["공원"], (37.501,127.0))


class WalkingTimeTests(TestCase):
    def test_estimated_times_round_up_and_preserve_order(self):
        from neighborhood_view import walking_time
        # 시안과 같이 직선거리를 분당 67m로 나눕니다.
        self.assertEqual(walking_time(36), "도보 약 1분")
        self.assertEqual(walking_time(168), "도보 약 3분")
        self.assertEqual(walking_time(504), "도보 약 8분")
        self.assertEqual(walking_time(1041), "도보 약 16분")


class AddressSearchTests(TestCase):
    records = [
        dict(display_name="416, 천호대로, 용답동, 성동구, 서울특별시, 대한민국",
             address=dict(house_number="416",road="천호대로"),lat="37.5610467",lon="127.0651701"),
        dict(display_name="세븐일레븐, 416, 천호대로, 용답동, 성동구, 서울특별시, 대한민국",
             address=dict(house_number="416",road="천호대로"),lat="37.5610227",lon="127.0650984")]

    def setUp(self):
        # Kakao 주소 검색이 설정되어 있어도 이 클래스는 geocode fixture만 검사합니다.
        self.kakao_patcher=mock.patch("surroundings.kakao_candidates",return_value=[])
        self.kakao_patcher.start()

    def tearDown(self):
        self.kakao_patcher.stop()

    @mock.patch("surroundings.kakao_candidates", return_value=[])
    @mock.patch("surroundings.geocode")
    def test_short_full_and_no_spaces_find_same_building(self, geocode, _kakao):
        from surroundings import address_candidates
        geocode.return_value = self.records
        for query in ["천호대로 416", "천호대로416", "서울특별시 성동구 천호대로 416"]:
            candidates = address_candidates(query)
            self.assertEqual(candidates, [dict(address="서울특별시 성동구 천호대로 416",point=(37.5610467,127.0651701))])
        self.assertEqual(address_candidates("오늘 저녁 메뉴 추천해줘"), [])

    @mock.patch("surroundings.kakao_key", return_value=None)
    @mock.patch("surroundings.kakao_candidates", return_value=[])
    @mock.patch("surroundings.geocode")
    def test_ambiguous_addresses_require_choice(self, geocode, _kakao, _key):
        from surroundings import address_candidates,locate
        geocode.return_value = self.records + [dict(self.records[0],display_name="416, 천호대로, 하남시, 경기도, 대한민국")]
        self.assertEqual(len(address_candidates("천호대로 416")),2)
        self.assertIsNone(locate("천호대로 416"))
        self.assertEqual(len(address_candidates("성동구 천호대로 416")),1)

    @mock.patch("surroundings.geocode")
    def test_bounded_facility_search_selects_closest(self, geocode):
        from surroundings import search_facilities
        def response(params):
            if params["q"] == "pharmacy":
                return [dict(name="먼 약국",lat="37.57",lon="127.065"),
                        dict(name="가까운 약국",lat="37.5611",lon="127.065")]
            return []
        geocode.side_effect = response
        found, points, failed = search_facilities((37.5610467,127.0651701))
        self.assertEqual(found["약국"][0], "가까운 약국")
        self.assertEqual(points["약국"],(37.5611,127.065))
        self.assertFalse(failed)

    @mock.patch("surroundings.air_quality", return_value={})
    @mock.patch("surroundings.search_facilities",return_value=({"약국":[dict(name="온누리약국", meters=180, point=(37.562,127.065))]},{"약국":(37.562,127.065)},False))
    @mock.patch("surroundings.facilities",side_effect=requests.Timeout)
    def test_facility_server_failure_falls_back(self, facilities, search, air):
        with mock.patch("surroundings.kakao_key",return_value=None):
            result = analyze("서울특별시 성동구 천호대로 416",point=(37.5610467,127.0651701))
        self.assertEqual(result["places"]["약국"],("온누리약국",180))

    # 카카오 지도 키가 있으면 지도가 iframe 이 아니라 스크립트로 그려져서, 대체 지도를 보도록 비웁니다.
    @mock.patch.dict("os.environ", {"KAKAO_MAP_API_KEY": ""})
    @mock.patch("surroundings.kakao_key", return_value=None)
    @mock.patch("dotenv.load_dotenv")
    @mock.patch("surroundings.air_quality",return_value={})
    @mock.patch("surroundings.nearby_facilities",return_value=({"약국":("시험 약국",180)},{"약국":(37.562,127.065)},False))
    @mock.patch("surroundings.kakao_candidates",return_value=[])
    @mock.patch("surroundings.geocode")
    def test_short_address_through_screen(self, geocode, kakao_candidates, facilities, air, env, _key):
        geocode.return_value = self.records
        app = input_app().run()
        app.segmented_control(key="view").set_value("입지 분석").run()
        type_address(app, "천호대로 416")
        self.assertFalse(app.exception)
        self.assertTrue(app.get("iframe"))
        self.assertIn("서울특별시 성동구 천호대로 416", app.get("iframe")[0].proto.srcdoc)
        self.assertEqual(app.session_state.geo["서울특별시 성동구 천호대로 416"]["places"]["약국"],("시험 약국",180))


    @mock.patch("surroundings.geocode")
    def test_station_search_excludes_rail_tracks(self, geocode):
        from surroundings import search_facilities
        geocode.side_effect = lambda params: ([dict(name="방향전환선",type="subway",lat="37.561",lon="127.065"),
                                              dict(name="장한평",type="station",lat="37.5615",lon="127.0652")]
                                             if params["q"] == "railway station" else [])
        found, _, _ = search_facilities((37.5610467,127.0651701))
        self.assertEqual(found["전철역"][0],"장한평")


class GeneralLocationSearchTests(TestCase):
    # 이 묶음은 geocode 로 받은 값을 다듬는 부분만 봅니다. 환경에 카카오 키가 있으면
    # address_candidates 가 카카오를 먼저 써서 geocode 까지 가지 않으므로 카카오를 막습니다.
    @mock.patch("surroundings.kakao_candidates", return_value=[])
    @mock.patch("surroundings.geocode")
    def test_building_name_and_space_variation(self, geocode, _kakao):
        from surroundings import address_candidates
        geocode.side_effect = [[], [dict(name="수원kt위즈파크", type="stadium",lat="37.2997",lon="127.0098",
                                        display_name="수원kt위즈파크, 경수대로, 조원동, 장안구, 수원시, 경기도, 대한민국",
                                        address=dict(road="경수대로",province="경기도"))]]
        result = address_candidates("수원 KT 위즈 파크")
        self.assertEqual(result[0]["address"], "경기도 수원시 장안구 경수대로 (수원kt위즈파크)")
        self.assertEqual(geocode.call_args.kwargs, {})
        self.assertEqual(geocode.call_args.args[0]["q"], "수원KT위즈파크")

    @mock.patch("surroundings.kakao_candidates", return_value=[])
    @mock.patch("surroundings.geocode")
    def test_parentheses_and_numbered_road(self, geocode, _kakao):
        from surroundings import address_candidates
        geocode.return_value = [dict(name="",lat="37.4",lon="127.1",
                                     display_name="12, 동백죽전대로527번길, 기흥구, 용인시, 경기도, 대한민국",
                                     address=dict(house_number="12",road="동백죽전대로527번길"))]
        result = address_candidates("경기도 용인시 기흥구 동백죽전대로527번길 12 (중동)")
        self.assertEqual(result[0]["address"], "경기도 용인시 기흥구 동백죽전대로527번길 12")

    @mock.patch("surroundings.kakao_candidates", return_value=[])
    @mock.patch("surroundings.geocode")
    def test_street_without_building_number_is_not_used_as_building(self, geocode, _kakao):
        from surroundings import address_candidates
        geocode.return_value = [dict(name="테헤란로",type="road",lat="37.5",lon="127.0",
                                     display_name="테헤란로, 강남구, 서울특별시, 대한민국",address=dict(road="테헤란로"))]
        self.assertEqual(address_candidates("테헤란로 212"), [])

    @mock.patch.dict("os.environ", {"KAKAO_REST_API_KEY":"모의값"})
    @mock.patch("surroundings.requests.get")
    def test_domestic_jibun_address(self, get):
        from surroundings import address_candidates
        get.return_value.json.return_value = dict(documents=[dict(x="127.1",y="37.4",road_address=None,
            address=dict(address_name="경기도 성남시 분당구 정자동 178-1"))])
        result = address_candidates("경기도 성남시 분당구 정자동 178-1")
        self.assertEqual(result[0]["address"], "경기도 성남시 분당구 정자동 178-1")
        self.assertEqual(result[0]["point"],(37.4,127.1))

    # 카카오 지도 키가 있으면 지도가 iframe 이 아니라 스크립트로 그려져서, 대체 지도를 보도록 비웁니다.
    @mock.patch.dict("os.environ", {"KAKAO_MAP_API_KEY": ""})
    @mock.patch("dotenv.load_dotenv")
    @mock.patch("surroundings.address_candidates")
    def test_place_name_enters_from_top_of_menu(self, search, env):
        search.return_value = [dict(address="경기도 수원시 장안구 경수대로 (수원KT위즈파크)",point=(37.2997,127.0098))]
        with mock.patch("surroundings.nearby_facilities",return_value=({}, {}, False)), mock.patch("surroundings.air_quality",return_value={}):
            app = input_app().run()
            app.segmented_control(key="view").set_value("입지 분석").run()
            self.assertIsNone(app.selectbox(key="environment_choice").value)
            type_address(app, "수원 KT 위즈 파크")

            self.assertFalse(app.exception)
            self.assertTrue(app.get("iframe"))


class NearbyThreeTests(TestCase):
    def test_merge_deduplicates_then_orders_three(self):
        from surroundings import nearby_facilities
        a = dict(name="가편의점",meters=100,point=(37.5009,127.0),id="node/1")
        b = dict(name="나편의점",meters=200,point=(37.5018,127.0),id="node/2")
        c = dict(name="다편의점",meters=300,point=(37.5027,127.0),id="node/3")
        d = dict(name="라편의점",meters=400,point=(37.5036,127.0),id="node/4")
        outside = dict(name="검색범위밖",meters=1600,point=(37.52,127.0))
        with mock.patch("surroundings.facilities",return_value=({"편의점":[d,a]},{})), mock.patch(
                "surroundings.search_facilities",return_value=({"편의점":[b,dict(a),outside,c]}, {}, False)):
            found, points, failed = nearby_facilities((37.5,127),limit=3)
        self.assertEqual([item["name"] for item in found["편의점"]], ["가편의점","나편의점","다편의점"])
        self.assertEqual(points["편의점"], (37.5009,127.0))
        self.assertFalse(failed)

    @mock.patch("surroundings.get_json")
    def test_source_preserves_three_distinct_stores(self, get):
        from surroundings import facilities
        get.return_value = {"elements":[
            dict(id=n,type="node",lat=37.5+n/10000,lon=127.0,tags=dict(shop="convenience",name=f"편의점{n}"))
            for n in (4,1,2,3)]}
        found, _ = facilities((37.5,127.0),limit=3)
        self.assertEqual([item["name"] for item in found["편의점"]],["편의점1","편의점2","편의점3"])

    # 카카오 지도 키가 있으면 지도가 iframe 이 아니라 스크립트로 그려져서, 대체 지도를 보도록 비웁니다.
    @mock.patch.dict("os.environ", {"KAKAO_MAP_API_KEY": ""})
    @mock.patch("dotenv.load_dotenv")
    def test_nearest_store_on_map_and_three_in_list(self, env):
        # 반경 1km로 조회한 결과만 다시 쓰므로 저장된 결과에도 범위를 적어 둡니다.
        result = dict(demo=False,point=(37.5,127.0),places={},points={},air={},facility_radius=1000,nearby={
            "편의점":[dict(name=f"편의점{n}",meters=n*100,point=(37.5+n/10000,127.0)) for n in (1,2,3)]})
        app = input_app().run()
        app.session_state.geo[DEMO_ADDRESS] = result
        app.segmented_control(key="view").set_value("입지 분석").run()
        app.selectbox(key="environment_choice").set_value(DEMO).run()
        self.assertFalse(app.exception)
        # 지도에는 가장 가까운 한 곳만 핀으로, 목록에는 세 곳을 모두 보여 줍니다.
        map_html = app.get("iframe")[0].proto.srcdoc
        self.assertIn("편의점1",map_html)
        self.assertNotIn("편의점2",map_html)
        listed = " ".join(h.proto.body for h in app.get("html"))
        for name in ("편의점1","편의점2","편의점3"):
            self.assertIn(name,listed)
        from neighborhood_view import category_places
        self.assertEqual(len(category_places(result,"편의점")),3)
        self.assertEqual(category_places(result,"약국"),[])


class RoadSpacingTests(TestCase):
    def test_numbered_road_spacing_is_normalized(self):
        from surroundings import normalize_location
        for query in ("경기대로 761번길 10", "경기대로761 번 길 10", "경기대로761번길 10"):
            self.assertEqual(normalize_location(query), "경기대로761번길 10")
        self.assertEqual(normalize_location("경기도 오산시 경기대로 761번길 10"),
                         "경기도 오산시 경기대로761번길 10")
        self.assertEqual(normalize_location("세종대로 110"), "세종대로 110")

    @mock.patch("surroundings.geocode")
    def test_normalized_road_is_sent_to_search_provider(self, geocode):
        from surroundings import address_candidates
        geocode.return_value = [dict(lat="37.3",lon="127.0",
            display_name="10, 공공로761번길, 수원시, 경기도, 대한민국",
            address=dict(house_number="10",road="공공로761번길"))]
        candidates = address_candidates("공공로 761번길 10")
        self.assertEqual(geocode.call_args.args[0]["q"], "공공로761번길 10")
        self.assertEqual(candidates[0]["address"],"경기도 수원시 공공로761번길 10")

    @mock.patch.dict("os.environ",{"KAKAO_REST_API_KEY":"모의값"})
    @mock.patch("surroundings.requests.get")
    def test_domestic_search_receives_normalized_address(self, get):
        from surroundings import address_candidates
        get.return_value.json.return_value = dict(documents=[dict(x="127.0",y="37.3",
            road_address=dict(address_name="경기도 수원시 공공로761번길 10"))])
        self.assertEqual(address_candidates("공공로 761번길 10")[0]["address"],"경기도 수원시 공공로761번길 10")
        self.assertEqual(get.call_args.kwargs["params"]["query"],"공공로761번길 10")


class ConfigurationLoadingTests(TestCase):
    @mock.patch("housing.fetch_records", return_value=([], None))
    @mock.patch("dotenv.load_dotenv")
    def test_dotenv_path_is_anchored_to_app_directory(self, load, fetch):
        from pathlib import Path
        import os
        import tempfile
        root = Path(__file__).resolve().parent
        original = Path.cwd()
        try:
            with tempfile.TemporaryDirectory() as elsewhere:
                os.chdir(elsewhere)
                with mock.patch.dict("os.environ", {}, clear=False):
                    os.environ.pop("PYTHON_DOTENV_DISABLED", None)
                    app = AppTest.from_file(str(root / "app.py")).run()
                    self.assertFalse(app.exception)
                    self.assertEqual(Path(load.call_args.args[0]), root / ".env")
                    self.assertFalse(load.call_args.kwargs["override"])
        finally:
            os.chdir(original)


class KakaoMapTests(TestCase):
    VALUE = dict(status="ok", query=DEMO_ADDRESS, point=[37.5869, 127.07], address=DEMO_ADDRESS,
                 nearby={"학교": [dict(name="휘경초등학교", meters=300, point=[37.588, 127.071], url="https://place.map.kakao.com/1")],
                         "전철역": [dict(name="회기역", meters=900, point=[37.59, 127.06], url="")]})

    def test_converts_browser_search_result(self):
        from kakao_view import to_geo
        geo = to_geo(self.VALUE)
        self.assertEqual(geo["source"], "kakao")
        self.assertEqual(geo["places"]["학교"], ("휘경초등학교", 300))
        self.assertEqual(geo["points"]["전철역"], (37.59, 127.06))

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("surroundings.air_quality", return_value={"pm10": 10, "pm2_5": 5})
    @mock.patch("kakao_view.kakao_map")
    def test_uses_kakao_result_when_key_is_set(self, kakao_map, air, env):
        kakao_map.return_value = self.VALUE
        nearby=self.VALUE["nearby"]
        points={name:tuple(rows[0]["point"]) for name,rows in nearby.items()}
        with mock.patch.dict("os.environ", {"KAKAO_MAP_API_KEY": "모의값"}), \
                mock.patch("surroundings.kakao_key",return_value="모의 REST 키"), \
                mock.patch("surroundings.kakao_nearby",return_value=(nearby,points)):
            app = input_app().run()
            app.segmented_control(key="view").set_value("입지 분석").run()
            app.selectbox(key="environment_choice").set_value(DEMO).run()
        self.assertFalse(app.exception)
        geo = app.session_state.geo[DEMO_ADDRESS]
        self.assertEqual(geo["source"], "kakao")
        self.assertEqual(geo["air"]["pm10"], 10)
        # 시설 목록은 카카오맵 컴포넌트가 지도 아래에 그리므로, 저장한 결과를 지도에 다시 넘기는지 봅니다.
        nearby = kakao_map.call_args.kwargs["nearby"]
        names = [i["name"] for items in nearby.values() for i in items]
        self.assertIn("휘경초등학교", names)
        self.assertIn("https://place.map.kakao.com/1", [i.get("url") for items in nearby.values() for i in items])

    @mock.patch("dotenv.load_dotenv")
    @mock.patch("surroundings.get_json", return_value={"elements": []})
    @mock.patch("kakao_view.kakao_map", return_value=dict(status="sdk_error", query=DEMO_ADDRESS))
    def test_falls_back_to_public_map_when_sdk_fails(self, kakao_map, api, env):
        with mock.patch.dict("os.environ", {"KAKAO_MAP_API_KEY": "모의값"}):
            app = input_app().run()
            app.segmented_control(key="view").set_value("입지 분석").run()
            app.selectbox(key="environment_choice").set_value(DEMO).run()
        self.assertFalse(app.exception)
        self.assertTrue(app.session_state.kakao_failed)
        self.assertTrue(app.get("iframe"))
        self.assertTrue(any("공개 지도로 보여 드려요" in c.value for c in app.caption))
        self.assertFalse(any("개발자 콘솔" in c.value for c in app.caption))


class KakaoRestTests(TestCase):
    @staticmethod
    def reply(params):
        docs = {"CS2": [dict(id="1", place_name="CU 위브점", distance="61", x="126.96", y="37.39", category_name="가정,생활 > 편의점", place_url="u1")],
                "SW8": [dict(id="2", place_name="금정역 4호선", distance="910", x="126.94", y="37.37", category_name="교통", place_url="u2"),
                        dict(id="3", place_name="금정역 1호선", distance="916", x="126.94", y="37.37", category_name="교통", place_url="u3")],
                "버스정류장": [dict(id="4", place_name="호계시외버스정류장", distance="1474", x="126.9", y="37.3", category_name="교통,수송 > 교통시설 > 고속,시외버스정류장", place_url="u4"),
                          dict(id="5", place_name="구군포교 버스정류장", distance="246", x="126.95", y="37.38", category_name="교통,수송 > 교통시설", place_url="u5")],
                "공원": [dict(id="6", place_name="공원식당", distance="100", x="126.95", y="37.38", category_name="음식점", place_url="u6")]}
        response = mock.Mock()
        response.json.return_value = {"documents": docs.get(params.get("category_group_code") or params.get("query"), [])}
        return response

    @mock.patch("surroundings.facilities", side_effect=requests.Timeout)
    @mock.patch("surroundings.requests.get")
    def test_kakao_rest_search_filters_and_merges(self, get, osm):
        from surroundings import kakao_nearby
        get.side_effect = lambda url, params, headers, timeout: self.reply(params)
        # 버스정류장 파일이 없을 때의 카카오 결과 거르기를 봅니다.
        with mock.patch.dict("os.environ", {"KAKAO_MAP_REST_API_KEY": "모의값"}), \
                mock.patch("surroundings.bus_stop_data", return_value=()):
            found, points = kakao_nearby((37.39, 126.96))
        self.assertEqual(found["편의점"][0]["url"], "u1")
        # 같은 역의 다른 노선은 한 번만, 시외버스 터미널과 음식점 이름의 '공원'은 빼고 셉니다.
        self.assertEqual([i["name"] for i in found["전철역"]], ["금정역"])
        self.assertEqual([i["name"] for i in found["버스정류장"]], ["구군포교 버스정류장"])
        self.assertNotIn("공원", found)


class AreaAnalysisTests(TestCase):
    def test_air_grades_follow_forecast_limits(self):
        from neighborhood_view import air_grade
        self.assertEqual([air_grade("pm10", v) for v in (30, 31, 80, 81, 151)], ["좋음", "보통", "보통", "나쁨", "매우 나쁨"])
        self.assertEqual([air_grade("pm2_5", v) for v in (15, 16, 36, None)], ["좋음", "보통", "나쁨", None])


class AirMonthTests(TestCase):
    @mock.patch("surroundings.get_json", return_value={"current": {"pm10": 50, "pm2_5": 20, "time": "2026-12-17T10:00"},
                                                      "hourly": {"time": ["2026-12-16T10:00", "2026-12-17T10:00", "2026-12-17T11:00"],
                                                                 "pm10": [10, 30, 99], "pm2_5": [5, 15, 99]}})
    def test_model_month_average_until_now(self, get):
        from surroundings import air_quality
        air = air_quality((37.39, 126.95))
        self.assertEqual((air["source"], air["period"], air["pm10"], air["pm2_5"], air["pm10_now"]), ("model", "month", 20.0, 10.0, 50))
        self.assertEqual(get.call_args.args[1]["past_days"], 30)

    def test_month_chip_and_source(self):
        from neighborhood_view import air_chips, source_notes
        result = dict(nearby={}, air=dict(source="model", period="month", pm10=24.0, pm2_5=21.0,
                                          start="2026-11-17 00:00", end="2026-12-17 19:00"))
        body = air_chips(result) + " ".join(source_notes(result))
        self.assertIn("미세먼지 한 달 평균 좋음 24㎍/㎥", body)
        self.assertIn("11/17–12/17 평균", body)
        self.assertIn("Open-Meteo", body)
        self.assertNotIn("에어코리아", body)


class RailwayTests(TestCase):
    def test_nearest_surface_railway_from_file(self):
        from surroundings import nearest_railway
        # 시연 단지 주변 지상 철도는 중앙선이고, 강남역 일대는 지하 구간뿐이라 없음으로 나옵니다.
        rail = nearest_railway((37.5868956, 127.0700164))
        self.assertEqual(rail["name"], "중앙선")
        self.assertTrue(650 <= rail["meters"] <= 800)
        self.assertIsNone(nearest_railway((37.4979, 127.0276)))

    def test_missing_file_means_unknown(self):
        import surroundings
        with mock.patch("surroundings.railway_lines", return_value=()):
            self.assertEqual(surroundings.nearest_railway((37.5, 127.0)), {})

    def test_noise_chip(self):
        from neighborhood_view import noise_chips, source_notes
        result = dict(nearby={}, air={}, railway=dict(name="경의선", meters=80))
        self.assertIn("경의선에서 80m · 철도 소음 주의", noise_chips(result))
        self.assertIn("직선거리로 본 참고 정보", " ".join(source_notes(result)))
        self.assertIn("1km 안 지상 철도 없음", noise_chips(dict(nearby={}, air={}, railway=None)))
        result = dict(nearby={}, air={}, railway={})
        self.assertNotIn("철도", noise_chips(result) + " ".join(source_notes(result)))


class NoiseTests(TestCase):
    def setUp(self):
        import surroundings
        surroundings._metro.update(stations=None, checked=0.0)

    def test_nearby_noise_only_within_radius(self):
        from surroundings import nearby_noise
        # 수원 도심은 환경소음 측정지점이 가깝고, 강서 공항동은 김포공항 항공기 소음 측정지점이 가깝습니다.
        suwon = nearby_noise((37.2636, 127.0286))
        self.assertLessEqual(suwon["environment"]["meters"], 2000)
        self.assertIsNone(suwon["aircraft"])
        gangseo = nearby_noise((37.5625, 126.8100))
        self.assertEqual(gangseo["aircraft"]["airport"], "김포공항")
        with mock.patch("surroundings.noise_data", return_value={}):
            self.assertEqual(nearby_noise((37.5, 127.0)), {})

    @mock.patch.dict("os.environ", {"SEOUL_METRO_API_KEY": "test"})
    @mock.patch("surroundings.requests.get")
    def test_above_ground_station_from_floor_count(self, get):
        from surroundings import station_above_ground
        get.return_value.json.return_value = {"MetroStnBuildingInfo": {"row": [
            dict(SBWY_STNS_NM="건대입구", BLDG_FLR_CNT="3F"), dict(SBWY_STNS_NM="서울", BLDG_FLR_CNT="B2"),
            dict(SBWY_STNS_NM="노원", BLDG_FLR_CNT="1FB3"), dict(SBWY_STNS_NM="노원", BLDG_FLR_CNT="3F")]}}
        self.assertTrue(station_above_ground("건대입구역"))
        self.assertFalse(station_above_ground("서울역"))
        self.assertTrue(station_above_ground("노원역"))
        self.assertIsNone(station_above_ground("중랑역"))
        get.assert_called_once()

    def test_station_unknown_without_key(self):
        from surroundings import station_above_ground
        with mock.patch.dict("os.environ", {"SEOUL_METRO_API_KEY": ""}):
            self.assertIsNone(station_above_ground("건대입구역"))

    def test_noise_chips_and_source(self):
        from neighborhood_view import noise_chips, source_notes
        noise = dict(environment=dict(name="회기동", kind="일반", zone="주거지역", level=57.2, meters=1750),
                     aircraft=None, railway=dict(name="신내 삼현빌라", track="중앙선", day=59.3, night=57.2, meters=800))
        result = dict(nearby={"전철역": [dict(name="건대입구역", meters=300)]}, air={}, railway={}, noise=noise, station_above=True)
        body = noise_chips(result) + " ".join(source_notes(result))
        self.assertIn("생활 소음 연평균 57.2dB · 회기동 1.8km", body)
        self.assertIn("철도 소음 낮 59.3·밤 57.2dB · 신내 삼현빌라 800m", body)
        # 지상·고가역 여부는 칩으로 보이지 않고 AI 근거로만 씁니다.
        self.assertNotIn("지상·고가역", body)
        self.assertIn("한국환경공단", body)
        result = dict(nearby={}, air={}, railway={}, noise=dict(environment=None, aircraft=None, railway=None),
                      sirens=dict(fire=dict(name="휘경119안전센터", meters=150), emergency=dict(name="삼육서울병원 응급의료센터", meters=388)))
        body = noise_chips(result) + " ".join(source_notes(result))
        self.assertNotIn("측정지점 없음", body)
        self.assertNotIn("한국환경공단", body)
        self.assertIn("휘경119안전센터 150m · 사이렌 소음 주의", body)
        self.assertIn("삼육서울병원 응급의료센터 388m · 사이렌 소음 보통", body)

    @mock.patch.dict("os.environ", {"KAKAO_MAP_REST_API_KEY": "test"})
    @mock.patch("surroundings.requests.get")
    def test_sirens_keep_matching_category_only(self, get):
        from surroundings import kakao_sirens
        fire = [dict(place_name="안양소방서 테니스장", distance="347", category_name="스포츠,레저 > 테니스 > 테니스장"),
                dict(place_name="안양소방서", distance="393", category_name="사회,공공기관 > 행정기관 > 소방서")]
        er = [dict(place_name="병원응급실 전기차충전소", distance="100", category_name="교통,수송 > 자동차 > 전기차 충전소")]
        get.return_value.json.side_effect = [{"documents": fire}, {"documents": er}]
        found = kakao_sirens((37.39, 126.95))
        self.assertEqual((found["fire"]["name"], found["fire"]["meters"]), ("안양소방서", 393))
        self.assertIsNone(found["emergency"])


class FacilityCardTests(TestCase):
    def test_list_below_map_shows_nearest_and_next_two(self):
        from neighborhood_view import render_facility_list
        nearby = {"편의점": [dict(name=f"편의점{n}", meters=n * 100) for n in (4, 1, 2, 3)],
                  "전철역": [dict(name="금정역", meters=910)], "학교": [dict(name="먼학교", meters=1200)]}
        result = dict(demo=False, point=(37.5, 127.0), nearby=nearby, source="kakao")
        with mock.patch("neighborhood_view.st.html") as html:
            render_facility_list("서울 어딘가", result)
        body = html.call_args.args[0]
        # 가장 가까운 종류가 먼저, 다음 두 곳까지만 펼침에 넣습니다.
        self.assertLess(body.index("편의점1"), body.index("금정역"))
        self.assertIn("<b>편의점1</b></span><span class=\"fl-mn\"><b>1분</b><small>100m</small>", body)
        self.assertIn("편의점3", body)
        self.assertNotIn("편의점4", body)
        self.assertIn('<details class="fl-row far"><summary class="fl-head">', body)
        self.assertIn("도보 5분 안에 <em>6종 중 1종</em>", body)
        self.assertEqual(body.count("1km 안에서 찾지 못했어요"), 4)

    def test_kakao_component_gets_list_settings(self):
        import kakao_view
        with mock.patch.object(kakao_view, "_component", return_value={}) as component:
            kakao_view.kakao_map("키", "주소")
        data = component.call_args.kwargs["data"]
        self.assertEqual((data["near"], data["walk"]), (5, 67))
        self.assertEqual(data["categories"][0], "편의점")
        self.assertIn("buildList", kakao_view.JS)

class BusStopFileTests(TestCase):
    def test_file_stops_near_konkuk(self):
        from surroundings import file_bus_stops
        stops = file_bus_stops((37.5404, 127.0692), 1000)
        self.assertGreater(len(stops), 10)
        self.assertLessEqual(stops[0]["meters"], 200)
        self.assertEqual(len({s["name"] for s in stops}), len(stops))
        self.assertEqual(stops, sorted(stops, key=lambda s: s["meters"]))

    def test_file_replaces_kakao_and_skips_osm(self):
        from surroundings import kakao_nearby
        stops = (("가까운정류장", 37.5001, 127.0), ("가까운정류장", 37.5002, 127.0), ("먼정류장", 37.6, 127.0))
        with mock.patch("surroundings.bus_stop_data", return_value=stops), \
                mock.patch("surroundings.kakao_facilities", return_value={"버스정류장": [dict(name="카페버스", meters=5, point=(37.5, 127.0))]}), \
                mock.patch("surroundings.facilities") as osm:
            found, _ = kakao_nearby((37.5, 127.0), limit=None, radius=1000)
        self.assertEqual([(i["name"], i["meters"]) for i in found["버스정류장"]], [("가까운정류장", 11)])
        osm.assert_not_called()

    def test_svg_icons_survive_as_css_masks(self):
        from neighborhood_view import icon
        html = icon("버스정류장")
        self.assertTrue(html.startswith('<span class="icon"'))
        self.assertNotIn("<svg", html)
        self.assertIn("mask-image:url('data:image/svg+xml,", html)


class HeadlineTests(TestCase):
    def result(self, **extra):
        nearby = {c: [dict(name=c, meters=60)] for c in ("편의점", "약국", "공원", "버스정류장", "전철역")}
        nearby["학교"] = [dict(name="학교", meters=620)]
        base = dict(nearby=nearby, air=dict(pm10=24.3, pm2_5=21.5, period="month"),
                    railway=dict(name="2호선", meters=0), noise={}, sirens={})
        base.update(extra)
        return base

    def test_grades_and_rule_headline(self):
        from neighborhood_view import area_grades, rule_headline
        result = self.result()
        grades = area_grades(result)
        self.assertEqual(grades, [("생활 편의", "좋음", 0), ("공기", "대체로 좋음", 0), ("소음", "주의", 2)])
        self.assertEqual(rule_headline(result, grades), "걸어서 다 되는 역세권, 다만 지상 철도 소음은 각오해야 해요")
        quiet = self.result(railway=None)
        self.assertEqual(rule_headline(quiet, area_grades(quiet)), "걸어서 다 되는 역세권이에요")

    @mock.patch.dict("os.environ", {"UPSTAGE_API_KEY": "모의값"})
    @mock.patch("neighborhood_view.chat", return_value={"choices": [{"message": {"content":
                "한 줄 평가: 역 앞이라 편하지만 소음은 각오해야 해요"}}]})
    def test_ai_headline_is_first_line(self, chat):
        from neighborhood_view import render_summary
        with mock.patch("neighborhood_view.st.html") as html, mock.patch("neighborhood_view.st.container") as row:
            render_summary(self.result())
        body = html.call_args_list[0].args[0]
        # AI 답에 판정이 없으면 규칙 판정(소음 주의 → 고민 필요)을 배지로 붙여요.
        self.assertIn('<div class="as-head"><span class="verdict v2">고민 필요</span> 역 앞이라 편하지만 소음은 각오해야 해요</div>', body)
        self.assertIn("AI 입지 의견 · 참고용", body)
        self.assertNotIn('class="area-ai"', body)
        # 소음 주의 태그는 주의 색으로 칠합니다(공기 다음 두 번째 알약).
        styles = " ".join(c.args[0] for c in html.call_args_list if "nth-of-type" in c.args[0])
        self.assertIn("button:nth-of-type(2){background:var(--warn-bg)", styles)
        # 가구를 고르지 않아 판정 아래에 이 집의 강점 한 줄이 붙어요.
        self.assertTrue(any("이 집의 강점" in c.args[0] for c in html.call_args_list))
        self.assertEqual(row.return_value.pills.call_args.args[1], ["공기", "소음"])


class CommuteTests(TestCase):
    KAKAO = {"status": "OK", "properties": {"landingURL": "https://map.kakao.com/link/by/traffic/출발,37.5,127.2/도착,37.4,127.0"},
             "routes": [
                 {"properties": {"type": "BUS_AND_SUBWAY", "totalTime": 3900, "transfers": 2, "fare": {"value": 2650}},
                  "steps": [{"properties": {"type": "BUS", "time": 1560, "vehicles": [{"name": "38"}]}},
                            {"properties": {"type": "WALKING", "time": 180, "stops": [{"name": "중앙보훈병원역2번출구"}]}},
                            {"properties": {"type": "SUBWAY", "time": 1200, "vehicles": [{"name": "9호선"}]}}]},
                 {"properties": {"type": "SUBWAY", "totalTime": 3660, "transfers": 2, "fare": {"value": 1850}},
                  "steps": [{"properties": {"type": "WALKING", "time": 240}},
                            {"properties": {"type": "SUBWAY", "time": 1260, "vehicles": [{"name": "5호선"}]}},
                            {"properties": {"type": "WALKING", "time": 0, "stops": [{"name": "천호(풍납토성)"}]}},
                            {"properties": {"type": "SUBWAY", "time": 360, "vehicles": [{"name": "8호선"}]}},
                            {"properties": {"type": "WALKING", "time": 180, "stops": [{"name": "잠실(송파구청)"}]}},
                            {"properties": {"type": "SUBWAY", "time": 720, "vehicles": [{"name": "2호선"}]}},
                            {"properties": {"type": "WALKING", "time": 300}}]},
                 {"properties": {"type": "SUBWAY", "totalTime": 4000, "transfers": 2, "fare": {"value": 1850}},
                  "steps": [{"properties": {"type": "SUBWAY", "time": 1260, "vehicles": [{"name": "5호선"}]}},
                            {"properties": {"type": "SUBWAY", "time": 360, "vehicles": [{"name": "8호선"}]}},
                            {"properties": {"type": "SUBWAY", "time": 720, "vehicles": [{"name": "2호선"}]}}]}]}

    @mock.patch.dict("os.environ", {"KAKAO_MAP_REST_API_KEY": "모의값"})
    @mock.patch("commute.requests.get")
    def test_kakao_routes_fastest_first(self, get):
        from commute import commute
        get.return_value = mock.Mock(status_code=200, json=mock.Mock(return_value=self.KAKAO))
        options = commute((37.5431, 127.2148), (37.4979, 127.0276))
        # 좌표는 경도(x)·위도(y) 순서로 보내고, 장소 이름은 보내지 않아요.
        params = get.call_args.kwargs["params"]
        self.assertEqual((params["start_x"], params["start_y"]), ("127.214800", "37.543100"))
        self.assertNotIn("s_name", params)
        self.assertEqual([o["name"] for o in options], ["5호선 → 8호선 → 2호선", "38 → 9호선"])
        best = options[0]
        self.assertEqual((best["minutes"], best["transfers"], best["fare"], best["walk"]), (61, 2, 1850, 12))
        # 처음·끝 걷기는 도보, 사이 걷기는 환승, 0분 걷기는 뺍니다.
        self.assertEqual(best["segments"], [("walk", "도보", 4), ("subway", "5호선", 21), ("subway", "8호선", 6),
                                            ("transfer", "잠실 환승", 3), ("subway", "2호선", 12), ("walk", "도보", 5)])
        self.assertTrue(best["link"].startswith("https://map.kakao.com/link/by/traffic/"))
        self.assertEqual(options[1]["segments"][0], ("bus", "38", 26))
        self.assertEqual(options[1]["segments"][1], ("transfer", "중앙보훈병원역 환승", 3))

    @mock.patch.dict("os.environ", {"KAKAO_MAP_REST_API_KEY": "모의값"})
    @mock.patch("commute.requests.get")
    def test_kakao_no_route(self, get):
        from commute import commute
        get.return_value = mock.Mock(status_code=200, json=mock.Mock(return_value={"status": "NO_RESULTS"}))
        self.assertEqual(commute((37.5, 127.0), (37.6, 127.1)), [])

    def test_verdict_levels(self):
        from commute import verdict
        self.assertEqual([verdict(m) for m in (45, 46, 61)], [("다니기 무난", 0), ("다니기 보통", 1), ("조금 멀어요", 2)])

    def test_summary_shows_commute_tag(self):
        from neighborhood_view import render_summary
        with mock.patch("neighborhood_view.st.html"), mock.patch("neighborhood_view.st.container") as row:
            render_summary(dict(nearby={}, air={}, railway={}), dict(kind="회사", minutes=37, level=0))
        pills = row.return_value.pills.call_args
        self.assertEqual(pills.args[1][-1], "출근")
        self.assertEqual(pills.kwargs["format_func"]("출근"), "회사까지 37분")

    def test_route_bar_labels_inside(self):
        from commute import route_option
        from commute_view import option_meta, route_bar
        option = route_option(self.KAKAO["routes"][1])
        bar = route_bar(option)
        # 칸 안에 이름과 시간을 쓰고, 1~2분짜리 칸은 숫자만 씁니다.
        self.assertIn(">5호선 21분</span>", bar)
        self.assertIn('>잠실 환승 3분</span>', bar)
        self.assertEqual(option_meta(option), "환승 2회 · 걷기 12분 · 1,850원")
