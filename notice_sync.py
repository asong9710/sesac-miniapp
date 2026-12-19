"""하루 한 번, 마이홈의 서울·경기 공고를 저장소(Supabase)에 넣습니다.

흐름
1. notice_sync 표로 '오늘 이미 끝났는지, 다른 앱 프로세스가 돌리는 중인지' 확인하고, 아니면 '진행 중'으로 표시합니다.
2. 마이홈에서 서울·경기 공고를 받고, 접수 마감이 14일 넘게 지난 공고는 뺍니다(앱 화면과 같은 기준).
3. 공고마다 PDF 를 받아 sha256 앞 12자리로 저장소에 있는지 봅니다. 없으면 표를 살려 청크로 나눠(chunk_pdf) 넣고,
   같은 공고의 옛 PDF 버전 청크는 지웁니다(quote_source.ensure_indexed).
4. 마감이 14일 넘게 지난 청크를 지우고, 결과(넣은 수·건너뛴 수·실패 수)를 기록합니다.

GitHub Actions 예약 실행(.github/workflows/notice-sync-workflow.yml)이 매일 한국 시각 09:00 에 main() 을 부릅니다.
앱 접속 때는 동기화하지 않습니다. 공고 하나를 넣은 뒤에는 잠깐 쉬어 저장소에 부담을 줄입니다.
직접 돌리기: uv run python notice_sync.py
"""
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


def sync(store, today=None, fetch_notices=None, fetch_pdf=None, read_pages=None, pause=PAUSE_SECONDS, force=False):
    """하루 한 번 동기화. 오늘 이미 했거나 다른 곳이 돌리는 중이면 None, 돌렸으면 결과 dict."""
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
    from notice_chunks import chunk_notice
    result = dict(notices=0, added=0, kept=0, no_pdf=0, failed=0, expired=0)
    try:
        notices, _ = fetch_notices(list(REGIONS))
        notices = [n for n in notices if recent(n, today)]
        result["notices"] = len(notices)
        for notice in notices:
            try:
                data, link = fetch_pdf(notice)
                if not data:
                    result["no_pdf"] += 1
                    continue
                notice = dict(notice, pdf=link, pdf_sha256=sha256(data).hexdigest())
                pages = read_pages(data)
                added = ensure_indexed(notice, pages, store,
                                       chunker=lambda pages, data=data, link=link: chunk_notice(data=data, pages=pages,
                                                                                               source_url=link))
                result["added" if added else "kept"] += 1
                if added:
                    time.sleep(pause)
            except Exception:  # 공고 하나가 실패해도 나머지는 계속 넣습니다.
                result["failed"] += 1
        result["expired"] = remove_expired(store, today)
    except Exception as problem:
        result["error"] = type(problem).__name__
        store.finish_sync(SYNC_NAME, today, result, done=False)
        raise
    store.finish_sync(SYNC_NAME, today, result)
    return result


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
    result = sync(store, force=True)
    print(f"동기화 결과: {result} · {time.time() - started:.0f}초")


if __name__ == "__main__":
    main()
