import shutil
import tempfile
from datetime import date
from unittest import TestCase

from langchain_core.documents import Document

from quote_source import (EXCERPT, INDEXED, SEARCHED, eligibility_source, end_day, group_by_page, remove_expired)
from test_notice_keyword import WordEmbeddings

PAGES = ["1. 공급개요 모집 안내", "2. 신청자격 무주택 소득 기준 100% 이하 문의 02-123-4567", "3. 일정"]


def chunker(pages):
    return [dict(id=n, path="", text=page, embed_text=page, page_start=n, page_end=n) for n, page in enumerate(pages, 1)]


def notice(sha="a" * 64, app_id="LH:1", end="20261230"):
    return dict(notice_id=app_id, title="공고", pdf_sha256=sha, end_date=end, locations=[dict(end_date=end)])


class FakeSearch:
    def __init__(self):
        self.calls = []

    def __call__(self, query, k, notice_id=None, store=None):
        self.calls.append(notice_id)
        found = store.get(where={"notice_id": notice_id}, include=["documents", "metadatas"])
        return [dict(m, text=t) for t, m in zip(found["documents"], found["metadatas"]) if "소득" in t][:k]


class QuoteSourceTests(TestCase):
    def setUp(self):
        from langchain_chroma import Chroma
        self.directory = tempfile.mkdtemp()
        self.store = Chroma(collection_name="test_chunks", embedding_function=WordEmbeddings(),
                            persist_directory=self.directory, collection_metadata={"hnsw:space": "cosine"})

    def tearDown(self):
        shutil.rmtree(self.directory, ignore_errors=True)

    def ids(self, **where):
        return self.store.get(where=where, include=[])["ids"]

    def test_indexes_once_then_searches_and_hides_phone(self):
        search = FakeSearch()
        source, how = eligibility_source(notice(), PAGES, self.store, search, chunker, today=date(2026, 12, 18))
        self.assertEqual(how, INDEXED)
        self.assertEqual(list(source), ["2"])
        self.assertIn("[생략]", source["2"])
        self.assertNotIn("4567", source["2"])
        source, how = eligibility_source(notice(), PAGES, self.store, search, chunker, today=date(2026, 12, 18))
        self.assertEqual(how, SEARCHED)
        self.assertEqual(search.calls, ["aaaaaaaaaaaa", "aaaaaaaaaaaa"])
        meta = self.store.get(where={"notice_id": "aaaaaaaaaaaa"}, include=["metadatas"])["metadatas"][0]
        self.assertEqual((meta["app_notice_id"], meta["end_date"]), ("LH:1", 20261230))

    def test_new_pdf_version_removes_old_version_of_same_notice(self):
        search = FakeSearch()
        eligibility_source(notice("a" * 64), PAGES, self.store, search, chunker, today=date(2026, 12, 18))
        eligibility_source(notice("c" * 64, app_id="LH:2"), PAGES, self.store, search, chunker, today=date(2026, 12, 18))
        eligibility_source(notice("b" * 64), PAGES, self.store, search, chunker, today=date(2026, 12, 18))
        self.assertEqual(self.ids(notice_id="aaaaaaaaaaaa"), [])
        self.assertEqual(len(self.ids(notice_id="bbbbbbbbbbbb")), 3)
        self.assertEqual(len(self.ids(notice_id="cccccccccccc")), 3)  # 다른 공고는 그대로

    def test_removes_chunks_closed_more_than_two_weeks_ago_but_keeps_unknown(self):
        docs = [Document(page_content="소득", id=i, metadata=dict(notice_id=i, end_date=end))
                for i, end in (("old", 20261203), ("edge", 20261204), ("open", 20261230), ("unknown", 0))]
        self.store.add_documents(docs, ids=[d.id for d in docs])
        self.assertEqual(remove_expired(self.store, today=date(2026, 12, 18)), 1)
        self.assertEqual(sorted(self.store.get(include=[])["ids"]), ["edge", "open", "unknown"])

    def test_falls_back_to_excerpt(self):
        source, how = eligibility_source(dict(notice_id="LH:1"), PAGES, self.store, FakeSearch(), chunker)
        self.assertEqual(how, EXCERPT)

        def broken(*args, **kwargs):
            raise RuntimeError("검색 모델을 불러오지 못함")
        self.assertEqual(eligibility_source(notice(), PAGES, self.store, broken, chunker)[1], EXCERPT)
        self.assertEqual(eligibility_source(notice(), PAGES, self.store, lambda *a, **k: [], chunker)[1], EXCERPT)

    def test_end_day_takes_latest_location(self):
        self.assertEqual(end_day(dict(end_date="2026.12.01", locations=[dict(end_date="20261215"), dict(end_date="")])),
                         20261215)
        self.assertEqual(end_day(dict(end_date="")), 0)

    def test_group_by_page(self):
        self.assertEqual(group_by_page([dict(text="가", page_start=2), dict(text="나", page_start=2)]), {"2": "가\n나"})


class WarmUpTests(TestCase):
    def test_warm_up_loads_embeddings_and_kiwi_without_reranker(self):
        from unittest import mock
        import notice_keyword
        import notice_rerank
        calls = []

        class Embeddings:
            def embed_query(self, text):
                calls.append("embed")

        with mock.patch("notice_store.embeddings", lambda: Embeddings()), \
                mock.patch.object(notice_keyword, "kiwi_tokens", lambda text: calls.append("kiwi")), \
                mock.patch.object(notice_rerank, "load_reranker", lambda **kw: calls.append("reranker")):
            from quote_source import warm_up
            warm_up()
        self.assertEqual(calls, ["embed", "kiwi"])
