"""검증된 LH 기준표가 실제 비교 경로에 연결되는지 검사합니다."""
from hashlib import sha256
from pathlib import Path
import tempfile
from unittest import TestCase, mock

from eligibility import CHECK, NO, OK, REVIEW, compare
from housing import _normalize_pages, _notice_pages, fetch_notice_document
from notice_index import SOURCES


ROOT = Path(__file__).resolve().parent


def sample_notice(source):
    data = (ROOT / "data" / "notice_sources" / f"{source['sha256']}.pdf").read_bytes()
    return dict(
        notice_id=f"LH:{source['notice_id']}", title=source["title"],
        notice_url=f"https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do?panId={source['notice_id']}",
        pdf=f"https://apply.lh.or.kr/lhapply/lhFile.do?fileid={source['file_id']}",
        pdf_sha256=sha256(data).hexdigest(), pages=_normalize_pages(_notice_pages(data)),
    )


def profile(**changes):
    values = dict(age=29, home="무주택", marriage="미혼", national="대한민국 국적",
                  alternative="해당 없음", priority="해당 없음", monthly=400,
                  assets=20000, car=0)
    values.update(changes)
    return values


def item(result, label):
    return next(check for check in result["checks"] if check["확인 항목"] == label)


class VerifiedEligibilityTests(TestCase):
    def test_download_hash_is_carried_into_comparison(self):
        source = SOURCES[0]
        data = (ROOT / "data" / "notice_sources" / f"{source['sha256']}.pdf").read_bytes()
        with mock.patch("housing._fetch_notice_pdf", return_value=(data, "공식 PDF")):
            pages, url, digest = fetch_notice_document({})
        self.assertEqual(url, "공식 PDF")
        self.assertEqual(digest, source["sha256"])
        self.assertEqual(len(pages), 25)  # 원문 전체 25쪽: 기준 취득 단계에서 자르지 않습니다.

    def test_both_notices_use_verified_amounts_and_original_pages(self):
        for source, expected_page in zip(SOURCES, ("PDF 3쪽 · 인쇄 3쪽", "PDF 2쪽 · 인쇄 4쪽 오른쪽")):
            with self.subTest(source=source["key"]):
                result = compare(sample_notice(source), profile())
                self.assertTrue(result["verified_limits"])
                self.assertEqual(result["rank"], 3)
                income = item(result, "3순위 본인 월평균소득 (1인)")
                self.assertEqual(income["공고 기준"], "431만 7,797원 이하")
                self.assertEqual(income["근거"], expected_page)
                self.assertEqual(result["verified_table_url"].split("#")[-1],
                                 "page=3" if source["key"] == "seoul" else "page=2")

    def test_income_and_car_boundaries_and_notice_separation(self):
        for source in SOURCES[:2]:
            notice = sample_notice(source)
            below = compare(notice, profile(monthly=431.7797))
            above = compare(notice, profile(monthly=431.7798))
            self.assertEqual(item(below, "3순위 본인 월평균소득 (1인)")["결과"], OK)
            self.assertEqual(item(above, "3순위 본인 월평균소득 (1인)")["결과"], NO)
            car = item(compare(notice, profile(car=4000)), "3순위 본인 차량가액")
            self.assertEqual(car["결과"], NO if source["key"] == "seoul" else OK)

    def test_second_rank_needs_parent_scope_and_verified_people(self):
        result = compare(sample_notice(SOURCES[0]), profile(
            monthly=500, members=2, family_monthly=600, family_assets=10000, family_car=100))
        self.assertEqual(item(result, "2순위 본인과 부모 월평균소득 (2인)")["결과"], OK)
        self.assertEqual(item(result, "2순위 부모 검증 범위")["결과"], CHECK)
        self.assertEqual(result["status"], REVIEW)
        missing = compare(sample_notice(SOURCES[0]), profile(monthly=500))
        self.assertEqual(item(missing, "2순위 본인과 부모 월평균소득 및 합산 인원")["결과"], CHECK)

    def test_unmatched_pdf_version_or_identifiers_do_not_use_stored_limits(self):
        for change in ({"pdf_sha256": "0" * 64},
                       {"pdf": "https://apply.lh.or.kr/lhapply/lhFile.do?fileid=64851002"},
                       {"notice_url": "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do?panId=2015122300019211"}):
            with self.subTest(change=change):
                notice = dict(sample_notice(SOURCES[0]), **change)
                result = compare(notice, profile())
                self.assertEqual(result["status"], "자동 판단 불가")
                self.assertFalse(result.get("verified_limits"))

    def test_broken_verified_rules_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rules.json"
            path.write_text('{"schema_version":1,"rules":[]}', encoding="utf-8")
            with mock.patch("eligibility.DEFAULT_RULES", path):
                result = compare(sample_notice(SOURCES[0]), profile())
        self.assertEqual(result["status"], "자동 판단 불가")

    def test_2026_new_and_corrected_versions(self):
        seoul, original, corrected = (sample_notice(source) for source in SOURCES[2:])
        new_result = compare(seoul, profile(monthly=440, car=4400))
        self.assertTrue(new_result["verified_limits"])
        self.assertEqual(new_result["rank"], 3)
        self.assertEqual(item(new_result, "3순위 본인 월평균소득 (1인)")["공고 기준"], "457만 6,036원 이하")
        self.assertEqual(item(new_result, "3순위 본인 차량가액")["결과"], OK)
        previous = compare(original, profile())
        self.assertEqual(previous["status"], "자동 판단 불가")
        self.assertIn(SOURCES[4]["notice_id"], previous["replacement_notice_url"])
        current = compare(corrected, profile(monthly=440))
        self.assertTrue(current["verified_limits"])
        self.assertEqual(current["rank"], 3)
        self.assertEqual(item(current, "3순위 본인 월평균소득 (1인)")["근거"], "PDF 4쪽 · 인쇄 4쪽")

