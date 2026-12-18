"""서울 일반 매입임대 공식 PDF의 순위·금액·지역 경계를 검사합니다."""
from datetime import date
from pathlib import Path
import unittest

from eligibility import FAIL, MANUAL, PASS, REVIEW, compare, result_for_row
from general_purchase import PDF_SHA256, extract_general_purchase
from housing import _normalize_pages, _notice_pages


def notice():
    data = (Path(__file__).parent / "data" / "notice_sources" / f"{PDF_SHA256}.pdf").read_bytes()
    return {"title": "[서울지역본부] 일반 매입임대주택 예비입주자 모집공고",
            "notice_url": "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do?panId=2015122300021086&ccrCnntSysDsCd=03&uppAisTpCd=13&aisTpCd=26&mi=1026",
            "pdf": "https://apply.lh.or.kr/lhapply/lhFile.do?fileid=69507232",
            "pdf_sha256": PDF_SHA256, "pages": _normalize_pages(_notice_pages(data))}


def profile(**changes):
    return dict({"age": 29, "birth": date(1997, 3, 15), "household": 1,
                 "home": "무주택", "family_home": "모두 무주택",
                 "monthly": (0, 0), "owns_car": "아니요",
                 "registered_district": "동대문구", "general_prior_resident": "아니요",
                 "general_priority": "해당 없음", "general_disability": "아니요",
                 "household_assets": 10_000, "recent_children": "없음"}, **changes)


class GeneralPurchaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.notice = notice()

    def test_original_pdf_table_and_pages(self):
        rules = extract_general_purchase(self.notice)
        self.assertEqual(rules["income"][50][1], 2_669_354)
        self.assertEqual(rules["income"][70][2], 4_693_016)
        self.assertEqual(rules["income"][100][7], 10_485_541)
        self.assertEqual(rules["assets"], [245_000_000, 270_000_000, 294_000_000])
        self.assertEqual(rules["cars"], [45_420_000, 49_960_000, 54_510_000])
        self.assertEqual(rules["income_source"]["pdf_page"], 4)
        self.assertEqual(rules["asset_source"]["pdf_page"], 5)
        self.assertIn("동대문구", rules["districts"])

    def test_search_profile_shows_actual_checks_not_generic_manual(self):
        basic = {"age": 29, "birth": date(1997, 3, 15), "household": 1,
                 "home": "무주택", "monthly": (0, 0), "owns_car": "아니요"}
        result = compare(self.notice, basic)
        self.assertEqual(result["status"], REVIEW)
        self.assertTrue(result["summary"].startswith("지원 전 확인할 기준 · 주민등록 자치구 일치"))
        self.assertIn("세대 총자산 2억 4,500만 원 이하", result["summary"])
        self.assertIn("자동차 4,542만 원 이하", result["summary"])
        income = next(item for item in result["checks"] if "(50%)" in item["확인 항목"])
        self.assertEqual(income["결과"], "충족")
        self.assertIn("266.9354만 원 이하", income["공고 기준"])
        self.assertEqual(income["근거"], "PDF 4쪽 · 인쇄 4쪽")

    def test_income_and_asset_boundaries(self):
        self.assertEqual(compare(self.notice, profile(household_monthly=266.9354))["status"], PASS)
        self.assertEqual(compare(self.notice, profile(household_monthly=266.9355))["status"], FAIL)
        self.assertEqual(compare(self.notice, profile(household_assets=24500))["status"], PASS)
        self.assertEqual(compare(self.notice, profile(household_assets=24500.0001))["status"], FAIL)
        self.assertEqual(compare(self.notice, profile(household_assets=27000, recent_children="1명"))["status"], PASS)
        self.assertEqual(compare(self.notice, profile(household_car=4542.0001))["status"], FAIL)

    def test_first_rank_and_district_specific_result(self):
        welfare = profile(general_priority="생계·의료급여 수급", household_assets=None)
        result = compare(self.notice, welfare)
        self.assertEqual(result["status"], PASS)
        self.assertEqual(result["rank"], 1)
        matching = dict(local_government="서울특별시 동대문구", place="동대문구", missing=[], state="접수 중")
        other = dict(local_government="서울특별시 강동구", place="강동구", missing=[], state="접수 중")
        self.assertEqual(result_for_row(matching, result)["status"], PASS)
        self.assertEqual(result_for_row(other, result)["status"], FAIL)

    def test_disability_route_and_version_fail_closed(self):
        disabled = profile(general_disability="예", household_monthly=300)
        self.assertEqual(compare(self.notice, disabled)["rank"], 1)
        self.assertEqual(compare(self.notice, profile(general_disability="예", household_monthly=400))["rank"], 2)
        self.assertEqual(compare(self.notice, profile(general_disability=None, household_monthly=400))["status"], REVIEW)
        changed = dict(self.notice, pdf_sha256="0" * 64)
        self.assertIsNone(extract_general_purchase(changed))
        self.assertEqual(compare(changed, profile())["status"], MANUAL)
        damaged = dict(self.notice, pages=list(self.notice["pages"]))
        damaged["pages"][3] = damaged["pages"][3].replace("2,669,354", "9,999,999")
        self.assertIsNone(extract_general_purchase(damaged))

    def test_multi_person_needs_household_income(self):
        applicant = profile(household=2, general_members=2, household_monthly=None,
                            household_assets=10_000)
        result = compare(self.notice, applicant)
        self.assertEqual(result["status"], REVIEW)
        self.assertIn("합산 월평균소득", result["summary"])

    def test_district_outside_list_and_threshold_answers(self):
        # 공고의 9개 자치구 밖 주민(예: 성동구)은 이 공고에 신청할 수 없습니다.
        self.assertEqual(compare(self.notice, profile(registered_district="성동구"))["status"], FAIL)
        # 출생자녀 수를 모를 때도 '기준 이하인지' 구간 답으로 자산을 비교합니다(기본 상한 이하면 충족).
        result = compare(self.notice, profile(recent_children=None, household_assets=(0, 10_000), household_car=(0, 1_000)))
        assets = next(c for c in result["checks"] if c["확인 항목"] == "세대구성원 합산 총자산")
        self.assertEqual(assets["결과"], "충족")
        self.assertEqual(assets["_key"], "household_assets")

    def test_card_uses_relaxed_asset_limits_when_child_count_is_known(self):
        result = compare(self.notice, profile(registered_district=None, recent_children="1명"))
        self.assertEqual(result["status"], REVIEW)
        self.assertIn("세대 총자산 2억 7,000만 원 이하", result["summary"])
        self.assertIn("자동차 4,996만 원 이하", result["summary"])
        self.assertNotIn("완화 가능", result["summary"])


if __name__ == "__main__":
    unittest.main()


class RecruitmentUnitTest(unittest.TestCase):
    """집이 정해지지 않은 예비입주자 공고는 원문 1쪽의 자치구 × 가구 유형을 모집 단위 행으로 씁니다."""

    def test_table_becomes_units_and_rows_filter_by_household(self):
        from unittest import mock
        from general_purchase import recruitment_units
        from housing import load_notice
        from search import area_label, matches, options
        pages = notice()["pages"]
        units = recruitment_units(pages)
        self.assertEqual(len(units), 11)
        self.assertEqual(sum(u["count"] for u in units), 215)
        self.assertEqual([(u["label"], u["count"]) for u in units if u["district"] == "강서구"], [("1형", 20), ("2형", 30)])
        # 표 합계가 맞지 않으면 행을 만들지 않습니다.
        broken = [pages[0].replace("강서구 50 20 30", "강서구 50 20 31")] + pages[1:]
        self.assertEqual(recruitment_units(broken), [])

        data = (Path(__file__).parent / "data" / "notice_sources" / f"{PDF_SHA256}.pdf").read_bytes()
        api = {"title": "[서울지역본부] 일반 매입임대주택 예비입주자 모집공고", "region": "서울", "housing_type": "매입임대",
               "notice_url": notice()["notice_url"],
               "locations": [{"local_government": f"서울특별시 {d}", "start_date": "2026.12.21", "end_date": "2026.12.23",
                              "deposit": "0", "monthly_rent": "0"} for d in ("강서구", "서초구")]}
        with mock.patch("housing.fetch_lh_unit_rows", return_value=[]), \
                mock.patch("housing._fetch_notice_pdf", return_value=(data, notice()["pdf"])):
            loaded = load_notice(api)
        self.assertEqual((loaded["terms_source"], len(loaded["rows"])), ("모집단위", 11))
        rows = list(options(loaded, date(2026, 12, 18)))
        kangseo = next(r for r in rows if r["housing_name"] == "강서구 1형 모집")
        self.assertEqual((kangseo["plan"], area_label(kangseo), kangseo["household_count"], kangseo["start"]),
                         ("계약 때 개별 안내 · 시세 30% 수준", "40㎡ 이하", "20", date(2026, 12, 21)))
        filters = dict(states=["접수 예정"], regions=["서울"], districts=["강서구"], deposit=None, rent=None, area=None, move=None)
        names = lambda size: [r["housing_name"] for r in matches(loaded, filters, date(2026, 12, 18), None, review={"household": size})]
        self.assertEqual(names(1), ["강서구 1형 모집"])
        self.assertEqual(names(3), ["강서구 2형 모집"])
        self.assertEqual(names(None), ["강서구 1형 모집", "강서구 2형 모집"])
        # 넓은 집을 원하면 40㎡ 이하 유형은 빠집니다.
        self.assertEqual([r["housing_name"] for r in matches(loaded, dict(filters, area=50), date(2026, 12, 18), None)],
                         ["강서구 2형 모집"])

