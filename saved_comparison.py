"""주택 비교에 담은 공고를 사용자 브라우저에 보관하고, 다시 열 때 최신 공고 저장본과 맞춰 봅니다.

브라우저(localStorage)에만 두고 서버에는 저장하지 않습니다. 신청 조건이 아니라 담은 공고의 공개 정보와
담을 때의 판정 결과만 들어갑니다.
"""
from datetime import date
from pathlib import Path

STORAGE_KEY = "salpyeojip.saved-comparison.v1"
LIMIT = 20
# 담은 뒤 공고가 정정됐는지 볼 때 맞춰 보는 원래 행 값입니다. 접수 기간, 주소, 면적, 임대 조건이에요.
WATCHED = ("address", "start_date", "end_date", "exclusive_area", "api_deposit", "api_monthly_rent",
           *(f"{p}{s}_{k}" for p in ("rank1", "rank23", "benefit", "other", "standard")
             for s in ("", "_max") for k in ("deposit", "monthly_rent")))
FRESH, CHANGED, CLOSED, MISSING = "최신", "공고가 바뀌었어요", "마감", "목록에 없어요"


def pack(value):
    """JSON 으로 못 쓰는 날짜·튜플·집합을 표시를 붙여 바꿉니다. 그 밖의 알 수 없는 값은 버립니다."""
    if isinstance(value, bool) or value is None or isinstance(value, (str, int, float)):
        return value
    if isinstance(value, date):
        return {"$d": value.isoformat()}
    if isinstance(value, tuple):
        return {"$t": [pack(v) for v in value]}
    if isinstance(value, (set, frozenset)):
        return {"$s": sorted((pack(v) for v in value), key=repr)}
    if isinstance(value, list):
        return [pack(v) for v in value]
    if isinstance(value, dict):
        return {str(k): pack(v) for k, v in value.items()}
    return None


def unpack(value):
    if isinstance(value, list):
        return [unpack(v) for v in value]
    if not isinstance(value, dict):
        return value
    if len(value) == 1:
        (mark, inner), = value.items()
        try:
            if mark == "$d" and isinstance(inner, str):
                return date.fromisoformat(inner)
            if mark == "$t" and isinstance(inner, list):
                return tuple(unpack(v) for v in inner)
            if mark == "$s" and isinstance(inner, list):
                return {unpack(v) for v in inner}
        except (TypeError, ValueError):
            return None
    return {k: unpack(v) for k, v in value.items()}


def dump(saved):
    """state.saved({비교 ID: (공고 ID, 제목, 공고 주소, 행)}) → 브라우저에 쓸 목록."""
    return [dict(id=ident, notice_id=nid, title=title, url=url, row=pack(row))
            for ident, (nid, title, url, row) in list(saved.items())[:LIMIT]]


def load(items):
    """브라우저에서 읽은 목록을 state.saved 모양으로 되돌립니다. 모양이 어긋난 항목은 건너뜁니다."""
    restored = {}
    if not isinstance(items, list):
        return restored
    for item in items[:LIMIT]:
        if not isinstance(item, dict):
            continue
        ident, nid, title, url = (item.get(k) for k in ("id", "notice_id", "title", "url"))
        row = unpack(item.get("row"))
        if not (isinstance(ident, str) and isinstance(nid, str) and isinstance(title, str)
                and (url is None or isinstance(url, str)) and isinstance(row, dict)
                and isinstance(row.get("row_id"), int) and isinstance(row.get("place"), str)):
            continue
        row.setdefault("missing", [])
        restored[ident] = (nid, title, url, row)
    return restored


def freshness(notice_id, title, row, latest, now):
    """담은 집의 지금 상태. latest 는 {공고 ID: 최신 공고}, 저장본을 못 읽었으면 None 이에요."""
    end = row.get("end")
    if isinstance(end, date) and end < now:
        return CLOSED
    if latest is None:
        return None
    notice = latest.get(notice_id)
    if notice is None:
        return MISSING
    rows = notice.get("rows")
    if not isinstance(rows, list) or not 0 <= row["row_id"] < len(rows):
        return FRESH if notice.get("title") == title else CHANGED
    raw = rows[row["row_id"]]
    if notice.get("title") != title or any(str(raw.get(k) or "") != str(row.get(k) or "") for k in WATCHED):
        return CHANGED
    return FRESH


def browser_saved(state):
    """첫 화면은 막지 않고 그리면서 브라우저 저장본을 읽어 옵니다. 읽은 뒤부터 담을 때마다 브라우저에 씁니다."""
    import streamlit as st
    from streamlit.components.v2 import component

    storage = component("saved_comparison", js=Path(__file__).with_name("saved_comparison.js").read_text())
    hydrated = state.get("saved_hydrated", False)
    result = storage(key="saved_comparison", height=0,
                     data=dict(hydrated=hydrated, key=STORAGE_KEY, items=dump(state.saved) if hydrated else []),
                     default={"loaded": None}, on_loaded_change=lambda: None)
    loaded = result.loaded
    if isinstance(loaded, dict) and not hydrated:
        # 읽기 전에 이번 화면에서 담은 집은 그대로 두고, 저장본에서 온 집을 앞에 둡니다.
        state.saved = {**load(loaded.get("items")), **state.saved}
        state.saved_hydrated = True
        state.saved_storage_available = loaded.get("available", False)
        st.rerun()
