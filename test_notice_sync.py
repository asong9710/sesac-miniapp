import shutil
import tempfile
from datetime import date
from unittest import TestCase

from notice_pg import clean, where_sql
from notice_sync import recent, sync
from test_notice_keyword import WordEmbeddings


class WhereSqlTests(TestCase):
    def test_translates_chroma_filters(self):
        self.assertEqual(where_sql(None), ("true", []))
        self.assertEqual(where_sql({"notice_id": "abc"}), ("notice_id = %s", ["abc"]))
        self.assertEqual(where_sql({"kind": "table"}), ("metadata->>%s = %s", ["kind", "table"]))
        sql, values = where_sql({"$and": [{"app_notice_id": "LH:1"}, {"notice_id": {"$ne": "abc"}}]})
        self.assertEqual(sql, "(metadata->>%s = %s) and (notice_id <> %s)")
        self.assertEqual(values, ["app_notice_id", "LH:1", "abc"])
        sql, values = where_sql({"$and": [{"end_date": {"$gt": 0}}, {"end_date": {"$lt": 20261204}}]})
        self.assertEqual(sql, "((metadata->>%s)::numeric > %s) and ((metadata->>%s)::numeric < %s)")
        self.assertEqual(values, ["end_date", 0, "end_date", 20261204])

    def test_clean_removes_nul_bytes(self):
        self.assertEqual(clean({"path": "자격\x00", "pages": ["a\x00b", 3]}), {"path": "자격", "pages": ["ab", 3]})

    def test_rejects_unknown_operator(self):
        with self.assertRaises(ValueError):
            where_sql({"end_date": {"$in": [1]}})


class SyncStore:
    """임시 Chroma 에 동기화 기록(claim_sync·finish_sync)만 더한 시험용 저장소."""

    def __init__(self):
        from langchain_chroma import Chroma
        self.directory = tempfile.mkdtemp()
        self.chroma = Chroma(collection_name="test_chunks", embedding_function=WordEmbeddings(),
                             persist_directory=self.directory, collection_metadata={"hnsw:space": "cosine"})
        self.last_day, self.running, self.results = None, False, []

    def __getattr__(self, name):
        return getattr(self.chroma, name)

    def claim_sync(self, name, day, stale_minutes=30):
        if self.last_day == day or self.running:
            return False
        self.running = True
        return True

    def finish_sync(self, name, day, result, done=True):
        self.running = False
        self.last_day = day if done else self.last_day
        self.results.append(result)


def notices(regions):
    return [dict(notice_id="LH:1", title="공고 1", end_date="20261230"),
            dict(notice_id="LH:2", title="공고 2", end_date="20261230"),
            dict(notice_id="LH:old", title="지난 공고", end_date="20261101"),
            dict(notice_id="LH:3", title="PDF 없음", end_date="20261230")], []


def fetch_pdf(notice):
    return {"LH:1": b"pdf-1", "LH:2": b"pdf-2", "LH:old": b"pdf-old"}.get(notice["notice_id"]), "https://example.test/a.pdf"


def read_pages(data):
    return [f"1. 신청자격 소득 기준 {data.decode()}", "2. 일정"]


class SyncTests(TestCase):
    def setUp(self):
        self.store = SyncStore()

    def tearDown(self):
        shutil.rmtree(self.store.directory, ignore_errors=True)

    def run_sync(self, day=date(2026, 12, 18), **kwargs):
        return sync(self.store, today=day, fetch_notices=kwargs.get("fetch", notices), fetch_pdf=fetch_pdf,
                    read_pages=read_pages, pause=0)

    def test_adds_new_notices_once_per_day(self):
        result = self.run_sync()
        self.assertEqual((result["notices"], result["added"], result["no_pdf"], result["failed"]), (3, 2, 1, 0))
        stored = self.store.get(include=["metadatas"])["metadatas"]
        self.assertEqual({m["app_notice_id"] for m in stored}, {"LH:1", "LH:2"})
        self.assertIsNone(self.run_sync())  # 같은 날 두 번째 접속은 건너뜀
        result = self.run_sync(day=date(2026, 12, 19))
        self.assertEqual((result["added"], result["kept"]), (0, 2))

    def test_failure_of_one_notice_does_not_stop_others(self):
        def broken_pages(data):
            if data == b"pdf-1":
                raise ValueError("PDF 를 읽지 못함")
            return read_pages(data)
        result = sync(self.store, today=date(2026, 12, 18), fetch_notices=notices, fetch_pdf=fetch_pdf,
                      read_pages=broken_pages, pause=0)
        self.assertEqual((result["added"], result["failed"]), (1, 1))
        self.assertEqual(self.store.last_day, date(2026, 12, 18))

    def test_list_failure_is_recorded_without_marking_day_done(self):
        def down(regions):
            raise ConnectionError("마이홈 응답 없음")
        with self.assertRaises(ConnectionError):
            self.run_sync(fetch=down)
        self.assertIsNone(self.store.last_day)
        self.assertFalse(self.store.running)
        self.assertEqual(self.store.results[-1]["error"], "ConnectionError")

    def test_recent_uses_two_week_rule(self):
        self.assertTrue(recent(dict(end_date="20261204"), date(2026, 12, 18)))
        self.assertFalse(recent(dict(end_date="20261203"), date(2026, 12, 18)))
        self.assertTrue(recent(dict(end_date=""), date(2026, 12, 18)))
