"""검색 화면이 읽는 공고 목록.

동기화(notice_sync.py)가 평일 09:10·13:10 에 저장소(Supabase notice_listings)에 넣은 공고를 읽습니다.
마지막 동기화가 직전 평일보다 오래됐거나 저장소를 읽지 못하면 None 을 돌려, 앱이 마이홈을 직접 부르게 합니다.
"""
from datetime import timedelta

from notice_sync import SYNC_NAME, seoul_day


def previous_weekday(day):
    """day 바로 전 평일. 월요일이면 금요일입니다."""
    day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def fresh(finished, today):
    """마지막 동기화가 직전 평일 이후에 끝났으면 저장본을 씁니다.

    평일 오전 실행이 실패해도 전날 오후 저장본은 쓰고, 이틀 넘게 실패하면 직접 조회로 넘어갑니다.
    주말에는 금요일 저장본을 씁니다(주말 공고는 거의 없음).
    """
    day = seoul_day(finished)
    return day is not None and day >= previous_weekday(today)


def in_regions(notice, regions):
    """고른 지역(서울·경기)의 위치만 남긴 공고. 고른 지역에 위치가 없으면 None.

    저장본은 서울·경기를 한 번에 받아 두 지역 위치가 한 공고에 섞여 있을 수 있어,
    마이홈을 그 지역만 불렀을 때와 같은 모양으로 맞춥니다. 주택별 행은 검색 조건(search.matches)이 지역으로 거릅니다.
    """
    locations = notice.get("locations") or []
    kept = [loc for loc in locations
            if not loc.get("province") or any(str(loc["province"]).startswith(r) for r in regions)]
    if locations and not kept:
        return None
    if len(kept) == len(locations):
        return notice
    labels = list(dict.fromkeys(loc["region"] for loc in kept if loc.get("region")))
    # 위치에서 만든 주택별 행(전세임대 등)도 고르지 않은 지역 것은 뺍니다. 지역을 모르는 행은 남깁니다.
    rows = [row for row in notice.get("rows") or []
            if not any(str(row.get("local_government") or "").startswith(other)
                       for other in ("서울", "경기") if other not in regions)]
    return dict(notice, locations=kept, regions=labels, region=" · ".join(labels) or "지역 확인 필요", rows=rows)


def stored_listings(store, regions, today):
    """(고른 지역의 저장된 공고 목록, 마지막 동기화 시각) 또는 None(저장본을 쓰지 않음)."""
    finished = store.last_finished(SYNC_NAME)
    if not fresh(finished, today):
        return None
    notices = [n for n in (in_regions(n, regions) for n in store.load_listings()) if n]
    if not notices:
        return None
    return notices, finished
