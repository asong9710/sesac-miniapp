"""마이홈의 서울·경기 공고를 저장소(Supabase)에 넣습니다. 검색 화면은 여기 넣은 공고를 읽습니다.

흐름
1. notice_sync 표로 '오늘 이미 끝났는지, 다른 앱 프로세스가 돌리는 중인지' 확인하고, 아니면 '진행 중'으로 표시합니다.
2. 마이홈에서 서울·경기 공고를 받고, 접수 마감이 14일 넘게 지난 공고는 뺍니다(앱 화면과 같은 기준).
3. 목록 정보가 그대로이고 오늘 이미 넣은 공고는 건너뜁니다. 그래서 하루 두 번째 실행은 새 공고·바뀐 공고만 받습니다.
4. 공고마다 PDF 를 받아 sha256 앞 12자리로 저장소에 있는지 봅니다. 없으면 표를 살려 청크로 나눠(chunk_pdf) 넣고,
   같은 공고의 옛 PDF 버전 청크는 지웁니다(quote_source.ensure_indexed).
5. 검색 화면이 읽을 공고 정보·주택별 행(housing.load_notice 결과)과 원문 쪽 글을 notice_listings 에 넣습니다.
6. 서울·경기 목록을 다 받았으면 이번 목록에 없는 공고를 notice_listings 에서 지웁니다.
7. 마감이 14일 넘게 지난 청크를 지우고, 결과(넣은 수·건너뛴 수·실패 수)와 끝난 시각을 기록합니다.

GitHub Actions 예약 실행(.github/workflows/notice-sync-workflow.yml)이 평일 한국 시각 09:10·13:10 에 main() 을 부릅니다.
앱 접속 때는 동기화하지 않습니다. 공고 하나를 넣은 뒤에는 잠깐 쉬어 저장소에 부담을 줄입니다.
직접 돌리기: uv run python notice_sync.py
"""
import json
import time
from datetime import timedelta
from hashlib import sha256

SYNC_NAME = "myhome_notices"
REGIONS = ("서울", "경기")
PAUSE_SECONDS = 1.0


def recent(notice, today, keep_days=None):
    """접수 마감이 keep_days 일 넘게 지나지 않은 공고인가. 마감일을 모르면 남깁니다."""
    from quote_source import KEEP_DAYS, end_day
    end = end_day(notice)
    if not end:
        return True
    cutoff = int((today - timedelta(days=KEEP_DAYS if keep_days is None else keep_days)).strftime("%Y%m%d"))
    return end >= cutoff


def listing_hash(notice):
    """마이홈 목록에서 받은 공고 정보의 해시. 같으면 공고·주택 목록을 다시 받지 않아도 됩니다."""
    return sha256(json.dumps(notice, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def sync(store, today=None, fetch_notices=None, fetch_pdf=None, read_pages=None, load_listing=None,
         pause=PAUSE_SECONDS, force=False, on_fetched=None, recheck_documents=False):
    """동기화. 오늘 이미 했거나 다른 곳이 돌리는 중이면 None, 돌렸으면 결과 dict.

    저장소에 공고 목록 칸(save_listing)이 있으면 검색 화면이 읽을 공고·주택별 행·원문도 넣습니다.
    목록 정보가 그대로이고 오늘 이미 넣은 공고는 PDF 도 다시 받지 않고 건너뜁니다(하루 두 번째 실행부터).
    """
    from quote_source import ensure_indexed, remove_expired
    if today is None:
        from search import today as seoul_today
        today = seoul_today()
    if not force and not store.claim_sync(SYNC_NAME, today):
        return None
    if fetch_notices is None:
        from housing import fetch_myhome_announcements as fetch_notices
    if fetch_pdf is None:
        from housing import _fetch_notice_pdf as fetch_pdf
    if read_pages is None:
        from housing import _normalize_pages, _notice_pages

        def read_pages(data):
            return _normalize_pages(_notice_pages(data))
    listings = hasattr(store, "save_listing")
    if listings and load_listing is None:
        from housing import load_notice as load_listing
    from notice_chunks import chunk_notice
    result = dict(notices=0, added=0, kept=0, no_pdf=0, failed=0, expired=0)
    if listings:
        result.update(listed=0, unchanged=0, removed=0)
    try:
        notices, issues = fetch_notices(list(REGIONS))
        result['source_complete']=not bool(issues)
        result['source_issue_count']=len(issues)
        notices = [n for n in notices if recent(n, today)]
        result["notices"] = len(notices)
        saved = store.listing_hashes() if listings else {}
        for notice in notices:
            key = listing_hash(notice)
            old = saved.get(notice["notice_id"])
            if not recheck_documents and old and old[0] == key and seoul_day(old[1]) == today:
                result["unchanged"] += 1
                continue
            try:
                data, link = fetch_pdf(notice)
                if data and on_fetched:
                    on_fetched(notice, data, link)
                pages = read_pages(data) if data else None
                if data:
                    indexed = dict(notice, pdf=link, pdf_sha256=sha256(data).hexdigest())
                    added = ensure_indexed(indexed, pages, store,
                                           chunker=lambda pages, data=data, link=link: chunk_notice(
                                               data=data, pages=pages, source_url=link))
                    result["added" if added else "kept"] += 1
                    if added:
                        time.sleep(pause)
                else:
                    result["no_pdf"] += 1
                if listings:
                    listing_notice = dict(notice)
                    listing_notice['_prefetched_document'] = (pages or [], link, sha256(data).hexdigest() if data else None)
                    listing_notice['_prefetched_pdf_bytes']=data
                    loaded = load_listing(listing_notice)
                    loaded.pop('_prefetched_document', None)
                    loaded.pop('_prefetched_pdf_bytes',None)
                    stored_pages = loaded.pop("pages", None) or pages
                    if data and not loaded.get("pdf_sha256"):
                        loaded.update(pdf=loaded.get("pdf") or link, pdf_sha256=sha256(data).hexdigest())
                    store.save_listing(notice["notice_id"], key, loaded, stored_pages)
                    result["listed"] += 1
            except Exception:  # 공고 하나가 실패해도 나머지는 계속 넣습니다.
                result["failed"] += 1
        if listings and not issues:
            # 한 지역이라도 목록을 다 받지 못했으면, 빠진 공고를 마감된 것으로 오해해 지우지 않습니다.
            result["removed"] = store.keep_listings([n["notice_id"] for n in notices])
        result["expired"] = remove_expired(store, today)
        if listings and hasattr(store, "save_area"):
            areas(store, today, result)
    except Exception as problem:
        result["error"] = type(problem).__name__
        store.finish_sync(SYNC_NAME, today, result, done=False)
        raise
    store.finish_sync(SYNC_NAME, today, result, done=not result['failed'] and result['source_complete'])
    return result


def areas(store, today, result):
    """주소가 있는 공고의 입지 분석과 한 줄 평가를 미리 만들어 둡니다. 카카오 REST 키가 없으면 건너뛰어요.
    입지를 못 만들어도 공고 동기화는 성공으로 남깁니다."""
    from surroundings import kakao_key
    if not kakao_key():
        result["areas"] = "카카오 키 없음"
        return
    from notice_areas import refresh_areas
    try:
        made, failed = refresh_areas(store, store.load_listings(), today)
        result.update(areas=made, area_failed=failed)
    except Exception as problem:
        result["areas"] = type(problem).__name__


def seoul_day(moment):
    """저장 시각(timestamptz)을 한국 날짜로. 시간대가 없으면 그대로 날짜만 씁니다."""
    if moment is None:
        return None
    if getattr(moment, "tzinfo", None) is not None:
        from zoneinfo import ZoneInfo
        moment = moment.astimezone(ZoneInfo("Asia/Seoul"))
    return moment.date() if hasattr(moment, "date") else moment


def main():
    from dotenv import load_dotenv
    from pathlib import Path
    load_dotenv(Path(__file__).resolve().with_name(".env"))
    from notice_pg import PgStore, database_url
    if not database_url():
        raise SystemExit("SUPABASE_DB_URL 이 없어 동기화하지 않습니다.")
    store = PgStore()
    store.ensure_schema()
    started = time.time()
    from notice_repository import open_repository
    repo = open_repository()
    try:
        result = run_scheduled_sync(store, repo)
    finally:
        repo.close()
    print(f"동기화 결과: {_sync_log_summary(result)} · {time.time() - started:.0f}초")
    if not result.get('ok'):
        raise SystemExit(1)




def _safe_error_diagnostic(exc):
    """요청 주소나 인증값을 기록하지 않고 실패 종류만 남긴다."""
    result = {'type': type(exc).__name__}
    known_messages = {'청약홈 API가 오류를 반환했습니다.': 'api_error_response',
                      '청약홈 분양정보를 불러오지 못했습니다.': 'request_failed',
                      '청약홈 응답 형식이 올바르지 않습니다.': 'invalid_response',
                      '청약홈 공고 목록 형식을 확인할 수 없습니다.': 'invalid_rows'}
    if type(exc).__name__ == 'SubscriptionAPIError' and str(exc) in known_messages:
        result['category'] = known_messages[str(exc)]
    cause = exc.__cause__
    if cause is not None:
        result['cause'] = type(cause).__name__
        response = getattr(cause, 'response', None)
        code = getattr(response, 'status_code', None) if response is not None else None
        if isinstance(code, int) and 100 <= code <= 599:
            result['http_status'] = code
    return result


def _sync_log_summary(result):
    """원문 본문은 숨기고 공고별 실패 유형과 누락 필드는 보존한다."""
    rental = result.get('rental') or {}
    subscription = result.get('subscription') or {}
    rental_sync = rental.get('sync') or {}
    items = (subscription.get('subscription') or {}).get('results') or []
    safe_items = []
    for item in items:
        safe = {key: item[key] for key in ('notice_id', 'status', 'cache_hit', 'database_verified',
                                           'reason_codes', 'issue_count', 'missing_fields',
                                           'review_attempts', 'max_review_attempts') if key in item}
        if 'reason_codes' not in safe:
            safe.update(_diagnostic_fields(item))
        special = item.get('special_analysis') or {}
        if special:
            safe['special_analysis'] = {key: special[key] for key in ('status', 'database_verified') if key in special}
            safe['special_analysis'].update(_diagnostic_fields(special))
        safe_items.append(safe)
    return {
        'ok': result.get('ok'),
        'publication_complete': result.get('publication_complete'),
        'rental': {**{key: rental[key] for key in ('ok', 'count', 'failed', 'statuses', 'error','status_counts','published','held','needs_review','needs_source','in_progress','superseded','publication_complete') if key in rental},
                   'results':rental.get('results',[]),
                   'sync': {key: rental_sync[key] for key in ('status', 'notices', 'added', 'kept', 'no_pdf', 'failed', 'listed', 'unchanged', 'error','source_complete','source_issue_count') if key in rental_sync}},
        'subscription': {**{key: subscription[key] for key in ('ok', 'count', 'failed', 'statuses', 'error', 'error_info','status_counts','publication_complete') if key in subscription},
                         'results': safe_items},
    }


def _diagnostic_fields(item):
    """비공개 원문 문장을 복제하지 않고 상태를 안정적인 원인 코드로 요약한다."""
    import re
    issues = item.get('issues') or []
    text = ' '.join(str(issue) for issue in issues).lower()
    rules = (
        ('SOURCE_VERSION_CHANGED', r'superseded|버전 변경|버전이 바뀌|소유권.*만료'),
        ('CONTRACT_REFERENCE', r'질문.*참조|식별자.*중복|질문.*고유|참조 누락|조건 참조'),
        ('ROUTE_CONDITION_LINK', r'경로.*조건|경로에 연결되지 않은 조건|route_'),
        ('CALCULATION_MISMATCH', r'산식|계산|합계|비율|가산'),
        ('ELIGIBILITY_SCOPE_MISMATCH', r'자녀|가구|소득|자산|차량|무주택|나이|연령'),
        ('SOURCE_CITATION_MISMATCH', r'인용.*불일치|근거.*불일치|원문 인용|인용 확인 실패|단위.*불일치|쪽수.*불일치'),
        ('PAYMENT_TABLE_UNVERIFIED', r'납부|지급|금액|회차|payment'),
        ('SOURCE_UNAVAILABLE', r'공식.*원문|공식.*본문|pdf|원문 페이지를 읽지 못'),
    )
    codes = [code for code, pattern in rules if re.search(pattern, text)]
    status = item.get('status')
    if not codes:
        codes = [{'needs_source': 'SOURCE_OR_REQUIRED_FIELD_UNVERIFIED',
                  'needs_review': 'SOURCE_VALIDATION_FAILED', 'held': 'REVIEW_REJECTED',
                  'superseded': 'SOURCE_VERSION_CHANGED', 'failed': 'PROCESSING_FAILED'}.get(status,
                                                                                             'STATUS_DETAIL_UNAVAILABLE')]
    missing = item.get('missing_fields') or []
    return {'reason_codes': list(dict.fromkeys(codes)),
            'issue_count': len(issues),
            **({'missing_fields': list(dict.fromkeys(str(value) for value in missing))} if missing else {})}


def run_scheduled_sync(store, repo, as_of=None):
    """기존 예약 진입점에서 임대와 청약을 독립적으로 시도하고 실패를 합친다."""
    from notice_processing import process_notice
    from collections import Counter
    from subscription_pipeline import sync_subscription_notices
    results = {'rental': {'ok': False, 'count': 0, 'failed': 0, 'statuses': []},
               'subscription': {'ok': False, 'count': 0, 'failed': 0, 'statuses': []}}
    print('청약 공고 동기화 시작', flush=True)
    try:
        subscription = sync_subscription_notices(repo, as_of=as_of)
        results['subscription'].update(subscription=subscription, count=subscription.get('count', 0),
                                       statuses=[r.get('status', 'unknown') for r in subscription.get('results', [])],
                                       failed=sum(r.get('status') == 'failed' or (r.get('special_analysis') or {}).get('status') == 'failed' for r in subscription.get('results', [])))
        results['subscription']['ok'] = results['subscription']['failed'] == 0
        results['subscription']['status_counts']=dict(Counter(results['subscription']['statuses']))
        results['subscription']['publication_complete']=(results['subscription']['ok'] and all(
            r.get('status')=='published' and (r.get('special_analysis') or {}).get('status','published')=='published'
            for r in subscription.get('results',[])))
    except Exception as exc:
        results['subscription']['error'] = type(exc).__name__
        results['subscription']['error_info'] = _safe_error_diagnostic(exc)
    print(f"청약 공고 동기화 완료: {_sync_log_summary(results)['subscription']}", flush=True)
    print('공공임대 공고 동기화 시작', flush=True)
    try:
        fetched = {}
        def remember_download(notice, data, link):
            from notice_contracts import FetchedAttachment
            fetched[notice['notice_id']] = [FetchedAttachment(
                title='모집공고문', source_url=link,
                media_type='application/pdf' if data.lstrip().startswith(b'%PDF-') else 'application/octet-stream',
                data=data)]
        # 메타데이터가 같아도 같은 URL의 공고문만 정정될 수 있다. 예약 실행은
        # 본문을 한 번 확인하고 받은 바이트를 뒤의 파이프라인에 그대로 전달한다.
        synced = sync(store, force=True, on_fetched=remember_download,recheck_documents=True)
        results['rental']['sync'] = synced if synced is not None else {'status': 'already_running'}
        rental_items=[]
        listings = store.load_listings()
        for notice in listings:
            try:
                attachments = fetched.get(notice.get('notice_id'))
                outcome = process_notice(notice, repo, product='rental',
                                         **({'supplied_attachments': attachments} if attachments else {}))
                results['rental']['statuses'].append(outcome.get('status', 'unknown'))
                rental_items.append({'provider':notice.get('provider',''),'notice_id':notice['notice_id'],
                                     **{k:outcome[k] for k in ('status','cache_hit','stage','error_type',
                                                               'missing_fields','review_attempts',
                                                               'max_review_attempts') if k in outcome},
                                     **_diagnostic_fields(outcome)})
                if outcome.get('status')=='failed':results['rental']['failed']+=1
            except Exception as exc:
                results['rental']['failed'] += 1
                results['rental']['statuses'].append('failed')
                rental_items.append({'provider':notice.get('provider',''),'notice_id':notice.get('notice_id',''),
                                     'status':'failed','error_type':type(exc).__name__})
        results['rental']['results']=rental_items
        counts=dict(Counter(results['rental']['statuses']))
        results['rental']['status_counts']=counts
        for status in ('published','held','needs_review','needs_source','in_progress','superseded'):
            results['rental'][status]=counts.get(status,0)
        results['rental']['count'] = len(listings)
        results['rental']['ok'] = (results['rental']['failed'] == 0 and not (synced or {}).get('error')
                                    and not (synced or {}).get('failed') and (synced or {}).get('source_complete',True))
        results['rental']['publication_complete']=(results['rental']['ok']
            and all(status=='published' for status in results['rental']['statuses']))
    except Exception as exc:
        results['rental']['error'] = type(exc).__name__
    print(f"공공임대 공고 동기화 완료: {_sync_log_summary(results)['rental']}", flush=True)
    results['ok'] = results['rental']['ok'] and results['subscription']['ok']
    results['publication_complete']=all(product.get('publication_complete',False) for product in
                                         (results['rental'],results['subscription']))
    return results


if __name__ == "__main__":
    main()
