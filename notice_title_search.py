"""개인 신청 조건 없이 모집 중·예정 공고를 이름으로 찾습니다."""
import re
from search import day


def find_title_notices(notices, query, now):
    words = re.findall(r"[가-힣a-z0-9]+", query.casefold())
    if not words:
        return []
    result = []
    for notice in notices:
        title = re.sub(r"[^가-힣a-z0-9]", "", notice["title"].casefold())
        if (all(word in title for word in words)
                and any(not day(loc.get("end_date")) or day(loc["end_date"]) >= now for loc in notice.get("locations", []))):
            result.append(notice)
    return result
