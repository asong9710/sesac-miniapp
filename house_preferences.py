"""희망 조건과 다른 주택도 목록에 남기고, 신청 자격별 임대조건 구분은 유지합니다."""
import re
from search import DISTRICTS, matches


def house_region(row):
    place = row.get("place") or row.get("local_government") or ""
    province = "서울" if place.startswith("서울") else "경기" if place.startswith("경기") else None
    return next((d for d in DISTRICTS.get(province, [])
                 if re.search(r"(?<![가-힣])" + d + r"(?![가-힣])", place)), "지역 확인 필요")


def all_house_rows(notice, filters, now, review):
    from eligibility import result_for_row
    relaxed = dict(filters, regions=["서울", "경기"], districts=[], deposit=None, rent=None, area=None, move=None)
    rows = matches(notice, relaxed, now, None, review=review)
    rows += [r for r in matches(notice, filters, now, None, review=review) if r.get("calculated")]
    for row in rows:
        row["review"] = result_for_row(row, review)
    return rows


def preference_fit(row, filters, notice, now):
    misses, unknown = [], []
    place = row.get("place", "")
    province = "서울" if place.startswith("서울") else "경기" if place.startswith("경기") else None
    if province and province not in filters["regions"]:
        misses.append("희망 지역 밖")
    if filters["districts"] and house_region(row) not in filters["districts"]:
        misses.append("희망 시·군·구 밖")
    for key, label in (("deposit", "보증금"), ("rent", "월세"), ("area", "면적")):
        limit, value = filters.get(key), row.get(key)
        if limit is None:
            continue
        if key == "area" and row.get("area_range"):
            low, high = row["area_range"]
            if high < limit:
                misses.append("면적 부족")
            elif low < limit:
                unknown.append("면적 확인 필요")
        elif value is None:
            unknown.append(label + " 확인 필요")
        elif (value < limit if key == "area" else value > limit):
            misses.append("면적 부족" if key == "area" else label + " 초과")
    if filters.get("move") is not None:
        when = re.fullmatch(r"(20\d{2})년(\d{1,2})월(?:예정)? \(PDF \d+(?:~\d+)?쪽\)", notice.get("move") or "")
        if when and "예비" not in notice["title"]:
            months = 12 * (int(when[1]) - now.year) + int(when[2]) - now.month
            if months > filters["move"]:
                misses.append("입주 희망 시기 밖")
            elif months < 0:
                unknown.append("입주 시기 확인 필요")
        else:
            unknown.append("입주 시기 확인 필요")
    if misses:
        return "miss", misses + unknown
    if unknown:
        return "unknown", unknown
    if row.get("calculated") or "최대전환" in row.get("plan", ""):
        return "convert", ["보증금 전환 시 희망 조건 충족"]
    return "fit", ["희망 조건 충족"]
