"""검색 시 공고 버전 감지, 대기, 정정, 승인 흐름을 검사합니다."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from time import monotonic, sleep
from unittest import TestCase, mock

from eligibility import compare
from notice_index import SOURCES
from notice_registry import (approve_from_index, candidate_review, connect, current_pdf_file_id,
                             observe, pending,
                             prepare_candidate, revision_info, schedule_candidate, seed_approved,
                             verify_candidate_now, version_state)


def notice(source):
    return dict(title=source["title"], pages=["입주자격"],
                notice_url=f"https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do?panId={source['notice_id']}",
                pdf=f"https://apply.lh.or.kr/lhapply/lhFile.do?fileid={source['file_id']}",
                pdf_sha256=source["sha256"])


def current(source):
    return dict(status="current", current_pan_id=source["notice_id"])


class NoticeRegistryTests(TestCase):
    def test_search_waits_for_verified_rules_before_comparison(self):
        source = SOURCES[2]
        data = (Path(__file__).resolve().parent / "data" / "notice_sources" /
                f"{source['sha256']}.pdf").read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "registry.sqlite"
            with connect(db_path) as db:
                seed_approved(db)
                db.execute("UPDATE notice_versions SET status='pending' WHERE pan_id=?",
                           (source["notice_id"],))
            with mock.patch("notice_registry.revision_info", return_value=current(source)), \
                 mock.patch("notice_registry.current_pdf_file_id", return_value=source["file_id"]), \
                 mock.patch("notice_registry._download_lh", return_value=(data, "", "")):
                result = verify_candidate_now(notice(source), db_path=db_path,
                                              candidates_dir=root / "notice_candidates")
            self.assertEqual(result["status"], "approved")
            self.assertEqual(len(result["source"]["rules"]), 8)
            self.assertEqual(result["candidate_status"], "ready")

    def test_search_keeps_mismatched_pdf_pending(self):
        source = SOURCES[2]
        data = (Path(__file__).resolve().parent / "data" / "notice_sources" /
                f"{source['sha256']}.pdf").read_bytes()
        changed = dict(notice(source), pdf_sha256="1" * 64)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "registry.sqlite"
            observe(changed, db_path, revision=current(source))
            with mock.patch("notice_registry.revision_info", return_value=current(source)), \
                 mock.patch("notice_registry._download_lh", return_value=(data, "", "")):
                result = verify_candidate_now(changed, db_path=db_path,
                                              candidates_dir=root / "notice_candidates")
            self.assertEqual(result["status"], "pending")
            self.assertEqual(result["candidate_status"], "error")

    def test_search_timeout_keeps_candidate_pending(self):
        source = SOURCES[2]
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "registry.sqlite"
            with connect(db_path) as db:
                seed_approved(db)
                db.execute("UPDATE notice_versions SET status='pending' WHERE pan_id=?",
                           (source["notice_id"],))
            with mock.patch("notice_registry._INFLIGHT", set()), \
                 mock.patch("notice_registry._WORKERS") as workers:
                result = verify_candidate_now(notice(source), db_path=db_path,
                                              wait_seconds=0)
            workers.submit.assert_called_once()
            self.assertEqual(result["status"], "pending")
            self.assertEqual(result["candidate_status"], "queued")

    def wait_for_job(self, item, db_path):
        deadline = monotonic() + 20
        while monotonic() < deadline:
            state = version_state(item, db_path)
            if state.get("candidate_status") in ("ready", "error"):
                return state
            sleep(0.05)
        self.fail("후보 색인 작업이 끝나지 않았습니다.")

    def test_search_candidate_is_auto_approved_after_checks(self):
        source = SOURCES[2]
        data = (Path(__file__).resolve().parent / "data" / "notice_sources" /
                f"{source['sha256']}.pdf").read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "registry.sqlite"
            with connect(db_path) as db:
                seed_approved(db)
                db.execute("UPDATE notice_versions SET status='pending' WHERE pan_id=?",
                           (source["notice_id"],))
            with mock.patch("notice_registry.revision_info", return_value=current(source)), \
                 mock.patch("notice_registry.current_pdf_file_id", return_value=source["file_id"]), \
                 mock.patch("notice_registry._download_lh", return_value=(data, "", "")) as download:
                self.assertEqual(schedule_candidate(notice(source), db_path,
                    root / "notice_candidates"), "queued")
                self.assertEqual(self.wait_for_job(notice(source), db_path)["status"], "approved")
            self.assertEqual(download.call_count, 2)
            self.assertEqual(len(pending(db_path)), 0)
            self.assertTrue((root / "notice_candidates" / f"{source['sha256']}.pdf").exists())
            report = candidate_review(source["notice_id"], source["file_id"], source["sha256"],
                                      db_path=db_path, candidates_dir=root / "notice_candidates")
            self.assertEqual(len(report["rules"]), 8)
            self.assertTrue(all(check["passed"] for check in report["boundary_checks"]))
            result = observe(notice(source), db_path, revision=current(source))
            self.assertEqual(result["status"], "approved")

    def test_failed_pdf_hash_stays_pending(self):
        source = SOURCES[2]
        data = (Path(__file__).resolve().parent / "data" / "notice_sources" /
                f"{source['sha256']}.pdf").read_bytes()
        changed = dict(notice(source), pdf_sha256="1" * 64)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "registry.sqlite"
            observe(changed, db_path, revision=current(source))
            with mock.patch("notice_registry.revision_info", return_value=current(source)), \
                 mock.patch("notice_registry._download_lh", return_value=(data, "", "")):
                schedule_candidate(changed, db_path, root / "notice_candidates")
                state = self.wait_for_job(changed, db_path)
            self.assertEqual(state["status"], "pending")
            self.assertEqual(state["candidate_status"], "error")
            self.assertEqual(len(pending(db_path)), 1)
            self.assertEqual(compare(dict(changed, verification=dict(status="pending")),
                                     dict(age=29))["status"], "자동 판단 불가")
            failed = compare(dict(changed, verification=dict(status="pending", candidate_status="error")),
                             dict(age=29))
            self.assertIn("자동 검증에 실패", failed["summary"])

    def test_current_detail_attachment_id_is_checked(self):
        source = SOURCES[2]
        html = (f"<a href=\"javascript:fileDownLoad('{source['file_id']}')\">"
                "청년 매입임대 모집공고.pdf</a>").encode()
        with mock.patch("notice_registry._download_lh", return_value=(html, "text/html", "utf-8")):
            self.assertEqual(current_pdf_file_id(source["notice_id"]), source["file_id"])

    def test_corrected_pdf_report_shows_previous_pages_and_footnotes(self):
        original, corrected = SOURCES[3:5]
        data = (Path(__file__).resolve().parent / "data" / "notice_sources" /
                f"{corrected['sha256']}.pdf").read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "registry.sqlite"
            with connect(db_path) as db:
                seed_approved(db)
                db.execute("UPDATE notice_versions SET status='pending' WHERE pan_id=?",
                           (corrected["notice_id"],))
            with mock.patch("notice_registry.revision_info", return_value=current(corrected)), \
                 mock.patch("notice_registry._download_lh", return_value=(data, "", "")):
                prepare_candidate(corrected["notice_id"], corrected["file_id"],
                                  corrected["sha256"], db_path=db_path,
                                  candidates_dir=root / "notice_candidates")
            report = candidate_review(corrected["notice_id"], corrected["file_id"],
                                      corrected["sha256"], db_path=db_path,
                                      candidates_dir=root / "notice_candidates")
            self.assertEqual(report["previous_pan_id"], original["notice_id"])
            self.assertTrue(report["pdf_changes"])
            self.assertEqual(len(report["rules"]), 8)
            self.assertTrue(all(rule["source_url"].endswith(f"fileid={corrected['file_id']}#page={rule['pdf_page']}")
                                for rule in report["rules"]))
            self.assertTrue(any(rule["footnotes"] for rule in report["rules"]))

    def test_approved_sample_and_changed_pdf_are_separate_versions(self):
        source = SOURCES[2]
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "registry.sqlite"
            approved = observe(notice(source), db_path, revision=current(source))
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(len(approved["source"]["rules"]), 8)
            changed = dict(notice(source), pdf_sha256="1" * 64)
            result = observe(changed, db_path, revision=current(source))
            self.assertEqual(result["status"], "pending")
            self.assertEqual(len(pending(db_path)), 1)
            with connect(db_path) as db:
                old = db.execute("SELECT status FROM notice_versions WHERE pan_id=? AND pdf_sha256=?",
                                 (source["notice_id"], source["sha256"])).fetchone()
            self.assertEqual(old["status"], "superseded")
            self.assertEqual(compare(dict(changed, verification=result), dict(age=29))["status"], "자동 판단 불가")

    def test_new_notice_is_queued_once_even_with_concurrent_searches(self):
        unseen = dict(title="새 청년 매입임대 공고", pages=["기준표"],
                      notice_url="https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do?panId=999001",
                      pdf="https://apply.lh.or.kr/lhapply/lhFile.do?fileid=999002",
                      pdf_sha256="2" * 64)
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "registry.sqlite"
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: observe(unseen, db_path,
                    revision=dict(status="current", current_pan_id="999001")), range(8)))
            self.assertTrue(all(result["status"] == "pending" for result in results))
            self.assertEqual(len(pending(db_path)), 1)
            self.assertEqual(compare(dict(unseen, verification=results[0]), dict(age=29))["status"],
                             "자동 판단 불가")

    def test_official_correction_blocks_original_and_points_to_current(self):
        original, corrected = SOURCES[3:5]
        with tempfile.TemporaryDirectory() as folder:
            result = observe(notice(original), Path(folder) / "registry.sqlite",
                             revision=dict(status="superseded", current_pan_id=corrected["notice_id"]))
        self.assertEqual(result["status"], "superseded")
        review = compare(dict(notice(original), verification=result), dict(age=29))
        self.assertEqual(review["status"], "자동 판단 불가")
        self.assertIn(corrected["notice_id"], review["replacement_notice_url"])

    def test_missing_revision_confirmation_never_approves(self):
        source = SOURCES[2]
        with tempfile.TemporaryDirectory() as folder:
            result = observe(notice(source), Path(folder) / "registry.sqlite",
                             revision=dict(status="unknown", current_pan_id=None))
        self.assertEqual(result["status"], "pending")
        self.assertEqual(compare(dict(notice(source), verification=result), dict(age=29))["status"],
                         "자동 판단 불가")

    def test_revision_parser_reads_current_id(self):
        source = SOURCES[3]
        body = ("var panId = '2015122300020621'; var currPanId = '2015122300020688'; "
                "var panKdCd = '01'; var currPanKdCd = '02';").encode()
        with mock.patch("notice_registry._fetch_lh_resource", return_value=(body, "", "utf-8")) as fetch:
            result = revision_info(notice(source))
        self.assertEqual(result, dict(status="superseded", current_pan_id="2015122300020688"))
        self.assertIn("aisTpCd=26", fetch.call_args.args[0])
        self.assertIn(f"panId={source['notice_id']}", fetch.call_args.args[0])

    def test_candidate_requires_review_then_can_be_approved(self):
        source = SOURCES[2]
        data = (Path(__file__).resolve().parent / "data" / "notice_sources" /
                f"{source['sha256']}.pdf").read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "registry.sqlite"
            with connect(db_path) as db:
                seed_approved(db)
                db.execute("UPDATE notice_versions SET status='pending' WHERE pan_id=?",
                           (source["notice_id"],))
            with mock.patch("notice_registry.revision_info", return_value=current(source)), \
                 mock.patch("notice_registry._download_lh", return_value=(data, "", "")):
                index_path, rules_path = prepare_candidate(source["notice_id"], source["file_id"],
                                                           source["sha256"], db_path=db_path,
                                                           candidates_dir=root / "notice_candidates")
            self.assertTrue(index_path.exists())
            self.assertTrue(rules_path.exists())
            with self.assertRaises(ValueError):
                approve_from_index(source["notice_id"], source["file_id"], source["sha256"],
                                   db_path=db_path, index_path=index_path, revision=current(source))
            rules = approve_from_index(source["notice_id"], source["file_id"], source["sha256"],
                                       reviewed=True, db_path=db_path, index_path=index_path,
                                       revision=current(source))
            self.assertEqual(len(rules), 8)
            result = observe(notice(source), db_path, revision=current(source))
            self.assertEqual(result["status"], "approved")
