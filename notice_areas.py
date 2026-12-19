"""공고 주소마다 입지 분석과 한 줄 평가를 미리 만들어 두고 읽습니다.

공고 동기화(notice_sync)가 주소가 있는 공고의 주변 시설·대기질을 조회하고 한 줄 평가를 만들어 저장소에 넣으면,
검색 화면은 저장된 값을 읽기만 해서 카드 요약에 처음부터 입지 한 줄을 보여 줍니다.
카카오 REST 키가 없으면 만들지 않고, Solar 키가 없으면 규칙으로 만든 평가를 넣습니다. 주소 외 개인정보는 다루지 않습니다.
"""
from datetime import date, datetime, timedelta

UNKNOWN = "확인 필요"
FRESH_DAYS = 30  # 같은 주소의 입지는 이 기간 안에는 다시 조회하지 않아요.
NO_AREA_SOURCES = ("전세임대", "모집단위")


def clean_address(raw):
    address = str(raw or "").split("(")[0].split(",")[0].strip()
    return address if address and address != UNKNOWN else ""


def notice_address(notice):
    """카드에 입지를 보여 줄 공고의 주소. 집이 정해지지 않은 공고나 주소가 여러 곳인 공고는 빈 글자예요."""
    if notice.get("terms_source") in NO_AREA_SOURCES:
        return ""
    found = {clean_address(r.get("address")) for r in notice.get("rows") or []} - {""}
    return found.pop() if len(found) == 1 else ""


def jsonable(value):
    """좌표 튜플 등을 JSON 으로 넣을 수 있게 목록으로 바꿉니다."""
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def build_area(address, analyze=None, comment=None):
    """주소 하나의 입지 결과(한 줄 평가 포함). 조회하지 못하면 None."""
    if analyze is None:
        from surroundings import analyze
    if comment is None:
        from neighborhood_view import area_comment as comment
    result = analyze(address)
    if "error" in result:
        return None
    comment(result)
    return jsonable(result)


def refresh_areas(store, notices, now, build=build_area, limit=None):
    """저장된 지 오래됐거나 없는 주소만 새로 만들어 넣고, 지금 공고에 없는 주소는 지웁니다. (만든 수, 실패 수)."""
    wanted = {a for a in (notice_address(n) for n in notices) if a}
    saved = store.area_times()
    made = failed = 0
    for address in sorted(wanted):
        when = saved.get(address)
        if when is not None and when.date() >= now - timedelta(days=FRESH_DAYS):
            continue
        if limit is not None and made + failed >= limit:
            break
        try:
            area = build(address)
        except Exception:
            area = None
        if area is None:
            failed += 1
            continue
        store.save_area(address, area)
        made += 1
    store.keep_areas(wanted)
    return made, failed
