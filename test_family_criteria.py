"""공식 LH 전세임대 PDF 표와 앱의 가구 자격 비교를 대조합니다."""
from hashlib import sha256
from pathlib import Path
import unittest

from eligibility import FAIL, PASS, REVIEW, compare
from family_criteria import extract_family_criteria
from housing import _normalize_pages, _notice_pages


CASES = (
    ("다자녀 전세임대", "8a6023cb889535d1362a8b7915c80d6997281b37048f0ad77ee0af02d58f6a91", "68868379", 3, 70, 5_717_900, 345_000_000),
    ("신혼·신생아 전세임대Ⅰ", "6f0296b0b3c67b7bc0ae4a1b2d4ee7260145196e7126248719fb9971e5c05cd1", "68868733", 2, 70, 4_693_016, 345_000_000),
    ("신혼·신생아 전세임대Ⅱ", "a4c7c51976edf6528dc0b645b69ea1757f4975909b923fcb2970dcc252af4440", "68869337", 2, 130, 8_212_778, 362_000_000),
)


def notice(case):
    title, digest, file_id, *_ = case
    data = (Path(__file__).parent / "data" / "notice_sources" / f"{digest}.pdf").read_bytes()
    return {"title": title,
            "pages": _normalize_pages(_notice_pages(data)),
            "pdf": f"https://apply.lh.or.kr/lhapply/com/file/download.do?fileid={file_id}",
            "pdf_sha256": sha256(data).hexdigest()}


def profile(case, **changes):
    family = case[0].startswith("다자녀")
    values = {"age": 29, "household": 1, "home": "무주택", "marriage": "미혼" if family else "기혼",
              "children": "2명 이상" if family else "없음", "family_home": "모두 무주택",
              "family_members": case[3], "household_monthly": 0,
              "household_assets": 0, "household_car": 0,
              "recent_children": "없음", "family_benefit": "해당 없음",
              "marriage_7years": "예", "both_earn": "아니요"}
    return dict(values, **changes)


class FamilyCriteriaTest(unittest.TestCase):
    def test_official_pdfs_keep_thresholds_and_page(self):
        for case in CASES:
            with self.subTest(case=case[0]):
                source = notice(case)
                criteria = extract_family_criteria(source)
                self.assertIsNotNone(criteria)
                self.assertEqual(criteria["pdf_sha256"], case[1])
                self.assertEqual(criteria["income"][case[4]][case[3]], case[5])
                self.assertEqual(criteria["assets"][0], case[6])
                self.assertEqual(criteria["income_source"]["printed_page"], 2)
                self.assertEqual(criteria["income_source"]["pdf_page"], 1 if case == CASES[0] else 2)
                self.assertIn("#page=", criteria["income_source"]["source_url"])
                result = compare(source, {"age": 29, "household": 1, "home": "무주택", "marriage": "미혼"})
                self.assertEqual(result["status"], REVIEW)
                self.assertIn("소득", result["summary"])
                self.assertTrue(any("총자산" in item["확인 항목"] for item in result["checks"]))
                self.assertNotIn("가구 유형만 비교했습니다", result["summary"])

    def test_income_exact_limit_passes_and_one_won_over_fails(self):
        for case in CASES:
            with self.subTest(case=case[0]):
                source = notice(case)
                limit = case[5]
                self.assertEqual(compare(source, profile(case, household_monthly=limit / 10000))["status"], PASS)
                self.assertEqual(compare(source, profile(case, household_monthly=(limit + 1) / 10000))["status"], FAIL)

    def test_multi_child_welfare_route_does_not_require_income_or_assets(self):
        case = CASES[0]
        source = notice(case)
        eligible = profile(case, family_benefit="해당", family_members=None,
                           household_monthly=None, household_assets=None, household_car=None)
        self.assertEqual(compare(source, eligible)["status"], PASS)
        unknown = profile(case, family_benefit=None, household_monthly=1000)
        self.assertEqual(compare(source, unknown)["status"], REVIEW)

    def test_dual_income_and_asset_relaxation(self):
        case = CASES[1]
        source = notice(case)
        self.assertEqual(compare(source, profile(case, household_monthly=550, both_earn="예"))["status"], PASS)
        self.assertEqual(compare(source, profile(case, household_monthly=550, both_earn="아니요"))["status"], FAIL)
        self.assertEqual(compare(source, profile(case, household_monthly=550, both_earn=None))["status"], REVIEW)
        self.assertEqual(compare(source, profile(case, household_assets=37900, recent_children="1명"))["status"], PASS)
        self.assertEqual(compare(source, profile(case, household_assets=37900.0001, recent_children="1명"))["status"], FAIL)

    def test_newlywed_household_type_and_rank(self):
        # 공고 기준: 1순위 신생아 가구, 2순위 미성년 자녀가 있는 신혼·예비신혼, 3순위 자녀가 없는 신혼·예비신혼
        source = notice(CASES[1])
        single = dict(marriage="미혼", wedding="아니요", marriage_7years=None, children="1명")
        result = compare(source, profile(CASES[1], **single, newborn="예"))
        self.assertEqual((result["status"], result["rank"]), (PASS, 1))
        self.assertEqual(compare(source, profile(CASES[1], **dict(single, children="없음"), newborn="아니요"))["status"], FAIL)
        self.assertEqual(compare(source, profile(CASES[1], children="1명", newborn="아니요"))["rank"], 2)
        self.assertEqual(compare(source, profile(CASES[1], newborn="아니요"))["rank"], 3)
        engaged = profile(CASES[1], marriage="미혼", wedding="예", marriage_7years=None)
        self.assertEqual(compare(source, engaged)["status"], PASS)
        # 혼인 7년이 넘어도 6세 이하 자녀가 있으면 유자녀 혼인가구일 수 있어 확인 필요로 둡니다.
        older = profile(CASES[1], marriage_7years="아니요", children="1명", newborn="아니요")
        self.assertEqual(compare(source, older)["status"], REVIEW)
        self.assertEqual(compare(source, dict(older, children="없음"))["status"], FAIL)

    def test_multi_child_newborn_ranks(self):
        # 공고 기준: 1순위 신생아가구 중 수급자·차상위·한부모, 2순위 수급자 등 또는 소득·자산 기준 신생아가구
        case = CASES[0]
        source = notice(case)
        first = compare(source, profile(case, newborn="예", family_benefit="해당"))
        self.assertEqual((first["status"], first["rank"]), (PASS, 1))
        self.assertEqual(len(first["checks"]), len({id(c) for c in first["checks"]}))
        self.assertEqual(compare(source, profile(case, newborn="예"))["rank"], 2)
        self.assertEqual(compare(source, profile(case, newborn="아니요"))["rank"], 3)
        self.assertEqual(compare(source, profile(case, children="1명", newborn="예"))["status"], FAIL)

    def test_unverified_table_stays_manual(self):
        source = notice(CASES[2])
        source["pdf_sha256"] = None
        result = compare(source, profile(CASES[2]))
        self.assertFalse(result["checks"])
        self.assertNotEqual(result["status"], PASS)
        self.assertEqual(extract_family_criteria(source), None)

    def test_senior_age_exclusion_uses_original_pdf_sentence(self):
        source = {"title": "서울 고령자 매입임대주택 모집",
                  "pages": ["고령자 매입임대주택은 65세 이상 고령자만 신청 가능합니다."],
                  "pdf": "https://apply.lh.or.kr/lhapply/lhFile.do?fileid=69515805",
                  "pdf_sha256": "3cb1d33c28eaa269cf60a2ba7c07c135c0937102787f0d7d565e4ceb557fe4dc"}
        self.assertEqual(compare(source, {"age": 29})["status"], FAIL)
        self.assertNotEqual(compare(source, {"age": 65})["status"], PASS)


if __name__ == "__main__":
    unittest.main()
