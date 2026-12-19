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
         pause=PAUSE_SECONDS, force=False):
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
        notices = [n for n in notices if recent(n, today)]
        result["notices"] = len(notices)
        saved = store.listing_hashes() if listings else {}
        for notice in notices:
            key = listing_hash(notice)
            old = saved.get(notice["notice_id"])
            if old and old[0] == key and seoul_day(old[1]) == today:
                result["unchanged"] += 1
                continue
            try:
                data, link = fetch_pdf(notice)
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
                    loaded = load_listing(notice)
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
    store.finish_sync(SYNC_NAME, today, result)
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
    result = sync(store, force=True)
    print(f"동기화 결과: {result} · {time.time() - started:.0f}초")


if __name__ == "__main__":
    main()
