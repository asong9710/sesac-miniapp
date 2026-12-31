import shutil
import tempfile
from datetime import date
from unittest import TestCase

from notice_pg import clean, where_sql
from notice_sync import recent, sync
from test_notice_keyword import WordEmbeddings


def test_rental_failure_still_attempts_subscription(monkeypatch):
    import notice_sync
    import notice_processing
    import subscription_pipeline
    calls = []
    monkeypatch.setattr(notice_sync, 'sync', lambda store, force=False, on_fetched=None, **_k: {'added': 0})
    monkeypatch.setattr(notice_sync, 'run_scheduled_sync', notice_sync.run_scheduled_sync)
    monkeypatch.setattr(notice_processing, 'process_notice', lambda notice, repo, product: (_ for _ in ()).throw(RuntimeError('rental')))
    monkeypatch.setattr(subscription_pipeline, 'sync_subscription_notices', lambda repo, as_of=None: calls.append('subscription') or {'count': 0, 'results': []})
    store = type('Store', (), {'load_listings': lambda self: [{'notice_id': 'x'}]})()

    result = notice_sync.run_scheduled_sync(store, object())

    assert calls == ['subscription']
    assert result['rental']['failed'] == 1
    assert result['subscription']['ok'] is True
    assert result['ok'] is False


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
        self.assertIsNone(self.store.last_day)  # 일부 실패를 완료로 기록해 재시도를 막지 않는다.
        retried=self.run_sync()
        self.assertEqual(retried['failed'],0)
        self.assertEqual(self.store.last_day,date(2026,12,18))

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

    def test_sync_passes_downloaded_bytes_to_pipeline_callback(self):
        fetched=[]
        sync(self.store, today=date(2026,12,18), fetch_notices=notices, fetch_pdf=fetch_pdf,
             read_pages=read_pages, pause=0, on_fetched=lambda notice,data,url: fetched.append((notice['notice_id'],data,url)))
        self.assertEqual([item[0] for item in fetched], ['LH:1','LH:2'])
        self.assertEqual(fetched[0][1], b'pdf-1')


class ListingStore(SyncStore):
    """동기화 테스트 저장소에 검색 화면용 공고 목록 칸을 더한 것."""

    def __init__(self):
        super().__init__()
        self.listings, self.loaded = {}, []

    def listing_hashes(self):
        return {k: (v["hash"], v["day"]) for k, v in self.listings.items()}

    def save_listing(self, notice_id, source_hash, notice, pages):
        self.listings[notice_id] = dict(hash=source_hash, notice=notice, pages=pages, day=self.today)

    def keep_listings(self, notice_ids):
        gone = [k for k in self.listings if k not in notice_ids]
        for k in gone:
            del self.listings[k]
        return len(gone)


class ListingSyncTests(TestCase):
    def setUp(self):
        self.store = ListingStore()

    def tearDown(self):
        shutil.rmtree(self.store.directory, ignore_errors=True)

    def run_sync(self, day=date(2026, 12, 18), fetch=notices):
        self.store.today = day

        def load(notice):
            self.store.loaded.append(notice["notice_id"])
            return dict(notice, rows=[{"local_government": "서울특별시"}], pages=None)
        return sync(self.store, today=day, fetch_notices=fetch, fetch_pdf=fetch_pdf, read_pages=read_pages,
                    load_listing=load, pause=0, force=True)

    def test_saves_listings_with_pages_and_pdf_hash(self):
        result = self.run_sync()
        self.assertEqual((result["listed"], result["unchanged"]), (3, 0))
        self.assertEqual(set(self.store.listings), {"LH:1", "LH:2", "LH:3"})
        first = self.store.listings["LH:1"]
        self.assertEqual(first["notice"]["rows"], [{"local_government": "서울특별시"}])
        self.assertTrue(first["notice"]["pdf_sha256"])
        self.assertIn("pdf-1", first["pages"][0])
        self.assertIsNone(self.store.listings["LH:3"]["pages"])  # PDF 가 없어도 목록에는 넣음

    def test_second_run_same_day_skips_unchanged_notices(self):
        self.run_sync()
        self.store.loaded.clear()
        result = self.run_sync()
        self.assertEqual((result["listed"], result["unchanged"]), (0, 3))
        self.assertEqual(self.store.loaded, [])
        result = self.run_sync(day=date(2026, 12, 19))  # 다음 날 첫 실행은 다시 받음
        self.assertEqual(result["listed"], 3)

    def test_changed_notice_is_loaded_again(self):
        self.run_sync()
        self.store.loaded.clear()

        def changed(regions):
            items, issues = notices(regions)
            items[0] = dict(items[0], title="[정정] 공고 1")
            return items, issues
        result = self.run_sync(fetch=changed)
        self.assertEqual((result["listed"], self.store.loaded), (1, ["LH:1"]))

    def test_removes_missing_notices_only_when_both_regions_loaded(self):
        self.run_sync()

        def partial(regions):
            items, _ = notices(regions)
            return items[:1], ["경기에서 같은 페이지가 반복돼 조회한 공고만 표시합니다."]
        self.assertEqual(self.run_sync(day=date(2026, 12, 19), fetch=partial)["removed"], 0)
        self.assertEqual(len(self.store.listings), 3)

        def fewer(regions):
            items, _ = notices(regions)
            return items[:1], []
        self.assertEqual(self.run_sync(day=date(2026, 12, 20), fetch=fewer)["removed"], 2)
        self.assertEqual(set(self.store.listings), {"LH:1"})


def test_special_analysis_failure_marks_scheduled_sync_failed(monkeypatch):
    import notice_sync, subscription_pipeline
    monkeypatch.setattr(notice_sync,'sync',lambda *a,**k:{})
    monkeypatch.setattr(subscription_pipeline,'sync_subscription_notices',lambda *a,**k:{'count':1,'results':[{'status':'published','special_analysis':{'status':'failed'}}]})
    store=type('Store',(),{'load_listings':lambda self:[]})()
    result=notice_sync.run_scheduled_sync(store,object())
    assert result['subscription']['failed']==1
    assert not result['subscription']['ok'] and not result['ok']


def test_scheduled_sync_runs_subscription_before_rental(monkeypatch):
    import notice_sync, subscription_pipeline
    steps = []
    def subscription(*args, **kwargs):
        steps.append('subscription')
        return {'count': 0, 'results': []}
    def rental(*args, **kwargs):
        steps.append('rental')
        return {}
    monkeypatch.setattr(subscription_pipeline, 'sync_subscription_notices', subscription)
    monkeypatch.setattr(notice_sync, 'sync', rental)
    store = type('Store', (), {'load_listings': lambda self: []})()
    assert notice_sync.run_scheduled_sync(store, object())['ok']
    assert steps == ['subscription', 'rental']


def test_sync_log_summary_excludes_original_content():
    from notice_sync import _sync_log_summary
    result = {'subscription': {'ok': True, 'subscription': {'results': [
        {'notice_id': 'notice-1', 'status': 'published', 'database_verified': True,
         'issues': ['원문 상세 내용'], 'rules': {'text': '원문 상세 내용'},
         'special_analysis': {'status': 'published', 'database_verified': True, 'issues': ['상세 내용']}}
    ]}}}
    summary = _sync_log_summary(result)
    assert '원문 상세 내용' not in str(summary)
    item = summary['subscription']['results'][0]
    assert item['database_verified'] and item['special_analysis']['database_verified']


def test_sync_log_summary_keeps_safe_failure_diagnostics():
    from notice_sync import _sync_log_summary
    result={'subscription': {'subscription': {'results': [
        {'notice_id':'n1','status':'needs_review','issues':['질문 참조 누락: 비공개 인용 문자열'],
         'missing_fields':['payment_date'],'review_attempts':3,'max_review_attempts':3}
    ]}}}
    item=_sync_log_summary(result)['subscription']['results'][0]
    assert item['reason_codes']==['CONTRACT_REFERENCE']
    assert item['issue_count']==1 and item['missing_fields']==['payment_date']
    assert item['review_attempts']==3 and item['max_review_attempts']==3
    assert '비공개 인용 문자열' not in str(item)


def test_rental_download_failure_marks_scheduled_sync_failed(monkeypatch):
    import notice_sync, subscription_pipeline
    monkeypatch.setattr(notice_sync, 'sync', lambda *a, **k: {'failed': 1})
    monkeypatch.setattr(subscription_pipeline, 'sync_subscription_notices', lambda *a, **k: {'count': 0, 'results': []})
    store = type('Store', (), {'load_listings': lambda self: []})()
    result = notice_sync.run_scheduled_sync(store, object())
    assert not result['rental']['ok'] and not result['ok']


def test_subscription_error_diagnostics_do_not_include_request_details(monkeypatch):
    import notice_sync, requests, subscription_api, subscription_pipeline
    response = requests.Response()
    response.status_code = 429
    cause = requests.HTTPError('비공개 요청 정보', response=response)
    def failed(*args, **kwargs):
        raise subscription_api.SubscriptionAPIError('청약홈 분양정보를 불러오지 못했습니다.') from cause
    monkeypatch.setattr(subscription_pipeline, 'sync_subscription_notices', failed)
    monkeypatch.setattr(notice_sync, 'sync', lambda *a, **k: {})
    store = type('Store', (), {'load_listings': lambda self: []})()
    result = notice_sync.run_scheduled_sync(store, object())
    info = result['subscription']['error_info']
    assert info['category'] == 'request_failed'
    assert info['cause'] == 'HTTPError' and info['http_status'] == 429
    assert '비공개 요청 정보' not in str(notice_sync._sync_log_summary(result))
    assert not result['subscription']['ok']


def test_sync_reports_published_held_needs_review_separately(monkeypatch):
    import notice_sync,notice_processing,subscription_pipeline
    monkeypatch.setattr(notice_sync,'sync',lambda *_a,**_k:{'failed':0})
    monkeypatch.setattr(subscription_pipeline,'sync_subscription_notices',lambda *_a,**_k:{'count':0,'results':[]})
    statuses=['published','held','needs_review','needs_source','in_progress','superseded','failed']
    rows=[{'provider':'LH','notice_id':s} for s in statuses]
    store=type('Store',(),{'load_listings':lambda _:rows})()
    monkeypatch.setattr(notice_processing,'process_notice',lambda n,*_a,**_k:{'status':n['notice_id']})
    result=notice_sync.run_scheduled_sync(store,object())
    rental=result['rental']
    assert rental['failed']==1 and not result['ok']
    assert rental['status_counts']=={s:1 for s in statuses}
    assert rental['publication_complete'] is False
    assert rental['published']==1 and rental['held']==1 and rental['needs_review']==1
    assert rental['needs_source']==1 and rental['in_progress']==1


def test_review_hold_is_execution_success_but_not_publication_success(monkeypatch):
    import notice_sync,notice_processing,subscription_pipeline
    monkeypatch.setattr(notice_sync,'sync',lambda *_a,**_k:{})
    monkeypatch.setattr(subscription_pipeline,'sync_subscription_notices',lambda *_a,**_k:{'count':0,'results':[]})
    monkeypatch.setattr(notice_processing,'process_notice',lambda *_a,**_k:{'status':'held'})
    store=type('Store',(),{'load_listings':lambda _:[{'provider':'LH','notice_id':'held'}]})()
    result=notice_sync.run_scheduled_sync(store,object())
    assert result['ok'] and not result['publication_complete']
    assert result['rental']['ok'] and result['rental']['held']==1
    assert not notice_sync._sync_log_summary(result)['publication_complete']


def test_partial_collection_is_not_recorded_as_completed_day():
    store=SyncStore()
    try:
        result=sync(store,today=date(2026,12,30),fetch_notices=lambda _: ([],['일부 지역 조회 실패']),
                    fetch_pdf=fetch_pdf,read_pages=read_pages,pause=0)
        assert result['source_complete'] is False
        assert store.last_day is None
    finally:shutil.rmtree(store.directory,ignore_errors=True)


def test_scheduled_rechecks_document_even_when_listing_metadata_is_unchanged(monkeypatch):
    import notice_sync,notice_processing,subscription_pipeline
    observed=[]
    monkeypatch.setattr(notice_sync,'sync',lambda *_a,**kw:observed.append(kw) or {})
    monkeypatch.setattr(subscription_pipeline,'sync_subscription_notices',lambda *_a,**_k:{'count':0,'results':[]})
    store=type('Store',(),{'load_listings':lambda _:[]})()
    notice_sync.run_scheduled_sync(store,object())
    assert observed[0]['recheck_documents'] is True


def test_recheck_detects_silent_pdf_change_on_same_day():
    from hashlib import sha256
    store=ListingStore();store.today=date(2026,12,30)
    def load(n):return dict(n,rows=[],pages=None)
    try:
        sync(store,today=store.today,fetch_notices=notices,fetch_pdf=fetch_pdf,read_pages=read_pages,
             load_listing=load,pause=0,force=True)
        new=b'pdf-silent-correction'
        result=sync(store,today=store.today,fetch_notices=notices,
                    fetch_pdf=lambda n:(new if n['notice_id']=='LH:1' else fetch_pdf(n)[0],fetch_pdf(n)[1]),
                    read_pages=read_pages,load_listing=load,pause=0,force=True,recheck_documents=True)
        assert store.listings['LH:1']['notice']['pdf_sha256']==sha256(new).hexdigest()
        assert result['unchanged']==0
    finally:shutil.rmtree(store.directory,ignore_errors=True)


def test_happy_listing_reuses_prefetched_pdf_bytes(monkeypatch):
    import housing
    from hashlib import sha256
    data=b'%PDF-prefetched';digest=sha256(data).hexdigest()
    notice={'notice_id':'LH:prefetched','title':'행복주택','housing_type':'행복주택',
            '_prefetched_document':(['원문'],'https://official.example/notice.pdf',digest),
            '_prefetched_pdf_bytes':data}
    monkeypatch.setattr(housing,'fetch_lh_unit_rows',lambda _:[])
    monkeypatch.setattr(housing,'_notice_pages',lambda _:['원문'])
    monkeypatch.setattr(housing,'pdf_housing_types',lambda *_:[])
    monkeypatch.setattr(housing,'_fetch_notice_pdf',lambda _:(_ for _ in ()).throw(AssertionError('본문 중복 다운로드')))
    result=housing.load_notice(notice)
    assert result['pdf_sha256']==digest and result['pages']==['원문']


def test_missing_prefetched_pdf_is_not_retried_inside_listing(monkeypatch):
    import housing
    notice={'notice_id':'other:missing','title':'행복주택','housing_type':'행복주택',
            '_prefetched_document':([], '', None),'_prefetched_pdf_bytes':None}
    monkeypatch.setattr(housing,'fetch_lh_unit_rows',lambda _:[])
    monkeypatch.setattr(housing,'_fetch_notice_pdf',lambda _:(_ for _ in ()).throw(AssertionError('수집 실패 본문 중복 재시도')))
    result=housing.load_notice(notice)
    assert result['pages']==[] and result['terms_status']=='원문 미확보'
