"""저장 청크 우선 조회, 공고 격리와 실제 PDF 쪽 범위를 검사합니다."""
from hashlib import sha256
from pathlib import Path
from unittest import TestCase, mock
import os

import housing
from eligibility import compare, excerpt, FAIL, PASS
from quote_source import group_by_page

NOTICE = dict(notice_id="LH:19631", title="2026년 청년 전세임대 1순위 입주자 수시모집",
              notice_url="https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do?panId=2015122300019376")
PDF = "https://apply.lh.or.kr/lhapply/lhFile.do?fileid=68869885"
DIGEST = sha256(b"source PDF").hexdigest()
TEXT = "신청자격 신청일 현재 본인이 무주택자이면서 혼인 중이 아닌 대학생 취업준비생 19~39세로 아래 1순위 유형 중 어느 하나에 해당하는 자 1순위 수급자 한부모가족 차상위계층"


def records(text=TEXT, start=3, end=4, notice=NOTICE, digest=DIGEST):
    return dict(ids=["chunk-1"], documents=[text], metadatas=[dict(
        notice_id=digest[:12], app_notice_id=notice["notice_id"], title=notice["title"],
        pdf_url=PDF, pdf_sha256=digest, version="chunk-version", chunk_id=1,
        page_start=start, page_end=end, printed_page=start, end_date=20261231)])


class StoredDocumentTests(TestCase):
    def read(self, data, notice=None):
        n = dict(notice or NOTICE)
        with mock.patch.dict(os.environ, SUPABASE_DB_URL="postgresql://test.invalid/db"), \
                mock.patch("notice_pg.PgStore.get", return_value=data), \
                mock.patch("housing._fetch_lh_resource", side_effect=TimeoutError("LH 응답 없음")) as network:
            result = housing.fetch_notice_document(n)
        return n, result, network

    def test_saved_chunks_are_used_without_lh_download(self):
        n, (pages, url, digest), network = self.read(records())
        self.assertTrue(any(pages))
        self.assertEqual(url, PDF)
        self.assertEqual(digest, DIGEST)
        self.assertEqual(network.call_count, 0)
        self.assertIn(TEXT, " ".join(pages))

    def test_multi_page_qualification_and_excerpt_keep_start_and_end(self):
        n, (pages, url, digest), _ = self.read(records())
        n.update(pages=pages, pdf=url, pdf_sha256=digest)
        p = dict(age=29, home="무주택", marriage="미혼", priority="해당 없음", alternative="해당 없음")
        result = compare(n, p)
        self.assertEqual(result["status"], FAIL)
        self.assertTrue(result["checks"])
        self.assertTrue(all(c["근거"] == "PDF 3~4쪽" for c in result["checks"]))
        self.assertIn("3~4", excerpt(pages))

    def test_single_page_keeps_existing_citation(self):
        n, (pages, url, digest), _ = self.read(records(start=3, end=3))
        n.update(pages=pages, pdf=url, pdf_sha256=digest)
        result = compare(n, dict(age=29, home="무주택", marriage="미혼", priority="해당", alternative="해당 없음"))
        self.assertEqual(result["status"], PASS)
        self.assertTrue(all(c["근거"] == "PDF 3쪽" for c in result["checks"]))

    def test_other_notice_mixed_versions_and_invalid_ranges_are_not_used(self):
        invalid = []
        for changes in [dict(app_notice_id="LH:other"), dict(title="다른 공고"),
                        dict(page_end=2), dict(page_start=0), dict(pdf_url="https://example.test/a.pdf"),
                        dict(pdf_sha256="0" * 64)]:
            data = records()
            data["metadatas"][0].update(changes)
            invalid.append(data)
        mixed = records()
        mixed["ids"].append("chunk-2")
        mixed["documents"].append("다른 버전")
        mixed["metadatas"].append(dict(mixed["metadatas"][0], version="other-version", chunk_id=2))
        invalid.append(mixed)
        for data in invalid:
            with self.subTest(metadata=data["metadatas"]):
                _, (pages, _, _), _ = self.read(data)
                self.assertFalse(any(pages))

    def test_empty_store_or_database_error_falls_back_to_existing_pdf_reader(self):
        for value in [dict(ids=[], documents=[], metadatas=[]), ConnectionError("DB 응답 없음")]:
            with self.subTest(value=type(value).__name__), \
                    mock.patch.dict(os.environ, SUPABASE_DB_URL="postgresql://test.invalid/db"), \
                    mock.patch("notice_pg.PgStore.get", **({"side_effect":value} if isinstance(value, Exception) else {"return_value":value})), \
                    mock.patch("housing._fetch_notice_pdf", return_value=(b"source PDF", PDF)), \
                    mock.patch("housing._notice_pages", return_value=["원문 자격"]):
                self.assertEqual(housing.fetch_notice_document(dict(NOTICE)), (["원문 자격"], PDF, DIGEST))

    def test_no_database_setting_preserves_existing_fetch(self):
        with mock.patch.dict(os.environ, SUPABASE_DB_URL=""), \
                mock.patch("housing._fetch_notice_pdf", return_value=(b"source PDF", PDF)), \
                mock.patch("housing._notice_pages", return_value=["원문 자격"]):
            self.assertEqual(housing.fetch_notice_document(dict(NOTICE)), (["원문 자격"], PDF, DIGEST))

    def test_lease_listing_keeps_stored_qualification_and_rent_information(self):
        data = records(TEXT + " 임대조건 임대보증금 100만원 월임대료 연 1.2~2.2% 지원한도액 수도권 12,000만원")
        n = dict(NOTICE, housing_type="전세임대", locations=[])
        with mock.patch.dict(os.environ, SUPABASE_DB_URL="postgresql://test.invalid/db"), \
                mock.patch("notice_pg.PgStore.get", return_value=data), \
                mock.patch("housing._fetch_lh_resource", side_effect=TimeoutError("LH 응답 없음")):
            result = housing.load_notice(n)
        self.assertTrue(any(result["pages"]))
        self.assertEqual(result["pdf"], PDF)
        self.assertEqual(result["terms_source"], "전세임대")
        self.assertIn("임대보증금", " ".join(result["pages"]))

    def test_verified_pdf_hash_checks_and_qualification_do_not_change(self):
        from notice_index import SOURCES
        from test_verified_eligibility import sample_notice, profile
        source = SOURCES[2]
        notice = sample_notice(source)
        data = dict(ids=[], documents=[], metadatas=[])
        for page, text in enumerate(notice["pages"], 1):
            row = records(text, page, page, notice, source["sha256"])
            data["ids"].append(f"chunk-{page}")
            data["documents"].append(text)
            data["metadatas"].append(dict(row["metadatas"][0], chunk_id=page, pdf_url=notice["pdf"]))
        _, (pages, url, digest), _ = self.read(data, notice)
        self.assertEqual(pages, notice["pages"])
        self.assertEqual(url, notice["pdf"])
        self.assertEqual(digest, source["sha256"])
        self.assertEqual(compare(dict(notice, pages=pages), profile()), compare(notice, profile()))

    def test_quote_search_cites_range_instead_of_only_start(self):
        self.assertEqual(group_by_page([dict(text="공고 기준", page_start=3, page_end=4)]), {"3~4":"공고 기준"})

    def test_new_chunks_keep_full_pdf_version_and_original_link(self):
        from notice_store import chunks_to_documents
        from quote_source import ensure_indexed
        class Store:
            def __init__(self):
                self.documents = []
            def get(self, **kwargs):
                return dict(ids=[], metadatas=[])
            def add_documents(self, documents, ids):
                self.documents.extend(documents)
        store = Store()
        n = dict(NOTICE, pdf=PDF, pdf_sha256=DIGEST)
        ensure_indexed(n, [TEXT], store, chunker=lambda pages: [dict(id=1, embed_text=TEXT, page_start=3, page_end=4)])
        self.assertEqual(store.documents[0].metadata.get("pdf_sha256"), DIGEST)
        self.assertEqual(store.documents[0].metadata["notice_url"], NOTICE["notice_url"])

    def test_legacy_chunks_do_not_invent_full_pdf_hash(self):
        data = records()
        data["metadatas"][0].pop("pdf_sha256")
        _, (pages, _, digest), _ = self.read(data)
        self.assertTrue(any(pages))
        self.assertIsNone(digest)

    def test_senior_age_comparison_uses_stored_chunks_and_page_range(self):
        n = dict(NOTICE, title="[서울지역본부] 고령자 매입임대주택 예비입주자 모집공고")
        n, (pages, url, digest), _ = self.read(records("고령자 매입임대주택은 65세 이상 고령자만 신청 가능합니다.", notice=n), n)
        n.update(pages=pages, pdf=url, pdf_sha256=digest)
        result = compare(n, dict(age=29))
        self.assertEqual(result["status"], FAIL)
        self.assertEqual(result["checks"][0]["근거"], "PDF 3~4쪽")

    def test_failed_empty_result_can_load_stored_document_on_retry(self):
        root = Path(__file__).resolve().parent
        scope = {"__file__":str(root / "app.py"), "__name__":"저장자료재조회검사"}
        exec(compile((root / "app.py").read_text().split("# 바꿀 자리: 화면 글")[0], "app.py", "exec"), scope)
        notice = dict(NOTICE, pages=[])
        with mock.patch.dict(os.environ, SUPABASE_DB_URL="postgresql://test.invalid/db"), \
                mock.patch("notice_pg.PgStore.get", return_value=records()), \
                mock.patch("housing._fetch_lh_resource", side_effect=TimeoutError("LH 응답 없음")):
            scope["ensure_docs"]([notice])
        self.assertTrue(any(notice["pages"]))
        self.assertEqual(notice["pdf"], PDF)

    def test_general_notice_loader_uses_saved_document_before_remote_pdf(self):
        n = dict(NOTICE, title="고령자 매입임대주택", housing_type="매입임대", locations=[])
        with mock.patch.dict(os.environ, SUPABASE_DB_URL="postgresql://test.invalid/db"), \
                mock.patch("notice_pg.PgStore.get", return_value=records("고령자 매입임대주택은 65세 이상 고령자만 신청 가능합니다.", notice=n)), \
                mock.patch("housing._fetch_lh_resource", side_effect=TimeoutError("LH 응답 없음")):
            result = housing.load_notice(n)
        self.assertTrue(any(result.get("pages", [])))
        self.assertEqual(result.get("pdf"), PDF)

    def test_saved_table_keeps_support_rent_example_and_page_range(self):
        from saved_documents import StoredPages
        from notice_terms import lease_terms, lease_example
        pages = StoredPages([
            "전세보증금 지원한도액 구분 | 수도권(서울,경기,인천) | 광역시 단독형 | 1인 | 120백만원/호 | 95백만원/호",
            "기본 임대조건(입주자 부담) - 임대보증금 : 100만원 - 월 임대료 : 지원금에 대한 연 1.2~2.2% 이자 "
            "지원보증금 규모 | 4천만원 이하 | 4천만원 초과~6천만원 이하 | 6천만원 초과 금리(연이율) | 1.2% | 1.7% | 2.2%"], {1:2, 2:3})
        terms = lease_terms(pages)
        self.assertEqual(terms.get("support"), (120000000, "1~2"))
        self.assertEqual(terms.get("over_60m_rate"), (2.2, "2~3"))
        self.assertEqual(terms.get("deposit"), (1000000, "2~3"))
        self.assertEqual(terms.get("rate"), ("1.2~2.2%", "2~3"))
        self.assertEqual(lease_example(terms), (1000000, 218167))

    def test_move_filter_recognizes_date_with_page_range(self):
        from datetime import date
        from search import matches
        from test_notice_cards import card_data
        n, _, review, filters = card_data("single")
        n["move"] = "2027년1월예정 (PDF 3~4쪽)"
        filters["move"] = 3
        rows = matches(n, filters, date(2026, 12, 18), None, review=review)
        self.assertTrue(rows)
        self.assertNotIn("입주 시기", rows[0]["missing"])
