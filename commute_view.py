"""입지 분석의 '자주 가는 곳까지' 카드: 회사·학교를 넣으면 대중교통 시간과 경로를 보여 줍니다."""
from html import escape

import streamlit as st

from commute import api_key, commute, departure_time, verdict
from neighborhood_view import icon, nearest
from surroundings import address_candidates

MAX_PLACES = 3
KINDS = ("회사", "학교", "자주 가는 곳")
# 노선 색(수도권 지하철 공식 색에 가깝게). 버스와 걷기는 따로 칠합니다.
LINE_COLORS = {"1호선": "#0052a4", "2호선": "#00a84d", "3호선": "#ef7c1c", "4호선": "#00a5de", "5호선": "#996cac",
               "6호선": "#cd7c2f", "7호선": "#747f00", "8호선": "#e6186c", "9호선": "#bdb092", "신분당선": "#d4003b",
               "경의중앙선": "#77c4a3", "수인분당선": "#f5a200", "공항철도": "#0090d2", "경춘선": "#0c8e72",
               "우이신설선": "#b0ce18", "신림선": "#6789ca", "서해선": "#81a914", "GTX-A": "#9a6292"}


def route_bar(option):
    """구간을 시간 비율대로 나눈 막대입니다. 칸 안에 '7호선 9분', '논현 환승 5분'처럼 이름과 시간을 씁니다."""
    cells = []
    for kind, name, minutes in option["segments"]:
        title = f"{name} {minutes}분"
        if kind in ("walk", "wait", "transfer"):
            # 1~2분짜리 짧은 칸은 글자가 잘리지 않게 숫자만 씁니다(마우스를 올리면 전체 이름).
            text = str(minutes) if minutes <= 2 else ("대기 " + str(minutes) if kind == "wait" else title)
            cells.append(f'<span class="cm-seg cm-gap" style="flex:{max(minutes, 1.6)}" title="{escape(title)}">{escape(text)}</span>')
            continue
        color = LINE_COLORS.get(name, "#3d7fc4" if kind == "bus" else "#5d6b77")
        label = f"{name} {minutes}분" if kind == "subway" else f"버스 {name} {minutes}분"
        cells.append(f'<span class="cm-seg" style="flex:{minutes};background:{color}" title="{escape(label)}">{escape(label)}</span>')
    return f'<div class="cm-bar">{"".join(cells)}</div>'


def option_meta(option):
    parts = [f"{option['depart'][:5]} 열차"] if option.get("depart") else []
    parts += [f"환승 {option['transfers']}회", f"걷기 {option['walk']}분"]
    if option.get("fare"):
        parts.append(f"{option['fare']:,}원")
    return " · ".join(parts)


def home_station(result):
    found = next((item for item in nearest(result) if item[0] == "전철역"), None)
    if not found or found[2] > 1000:
        return None
    return dict(name=found[1], meters=found[2], point=found[3])


def add_place(state, kind, query):
    places = state.commute_places
    if len(places) >= MAX_PLACES:
        return f"장소는 {MAX_PLACES}곳까지 넣을 수 있어요. 하나를 지운 뒤 추가해 주세요."
    try:
        candidates = address_candidates(query)
    except Exception:
        return "주소 검색에 연결하지 못했어요. 잠시 후 다시 시도해 주세요."
    if not candidates:
        return "그 이름으로 위치를 찾지 못했어요. 도로명 주소나 건물 이름으로 넣어 주세요."
    places.append(dict(kind=kind, name=query.strip(), address=candidates[0]["address"],
                       point=tuple(candidates[0]["point"])))
    state.commute_pick = len(places) - 1
    return None


# 출발 시간은 고르지 않고 출근 시간대 하나로 봅니다.
DEPARTURE = "평일 오전 8시"


def remember(widget, key):
    # 태그를 접으면 위젯이 사라져 값이 지워지므로, 고른 값을 따로 기억해 둡니다.
    st.session_state[key] = st.session_state[widget]


def commute_trip(result):
    """고른 장소까지 가장 빠른 경로를 찾아 dict(kind, minutes, level, place, options)로 돌려줍니다. 장소가 없으면 None입니다."""
    if not api_key() or not result.get("point"):
        return None
    state = st.session_state
    places = state.setdefault("commute_places", [])
    cache = state.setdefault("commute_cache", {})
    if not places:
        return None
    choice = state.get("commute_choice", 0)
    if choice not in range(len(places)):
        choice = state.commute_choice = 0
    when = DEPARTURE
    place = places[choice]
    key = (tuple(result["point"]), place["point"], when)
    if key not in cache:
        with st.spinner("대중교통 경로를 찾고 있어요."):
            options = commute(tuple(result["point"]), home_station(result), place["point"], departure_time(when))
        if not options:
            return dict(kind=place["kind"], place=place, options=[], minutes=None, level=1)
        cache[key] = options
    options = cache[key]
    return dict(kind=place["kind"], place=place, options=options, minutes=options[0]["minutes"],
                level=verdict(options[0]["minutes"])[1])


def render_add_place():
    """태그 줄 끝의 '＋ 회사·학교' 버튼입니다. 추가하면 그 장소의 경로를 펼쳐 보여 줍니다."""
    if not api_key():
        return
    state = st.session_state
    with st.popover("회사·학교", icon=":material/add:", key="commute_add_pop"):
        with st.form("commute_add", clear_on_submit=True, border=False):
            kind = st.segmented_control("종류", KINDS, default="회사", required=True, key="commute_kind")
            query = st.text_input("주소나 건물명", placeholder="예) 강남역, 서울시립대")
            submitted = st.form_submit_button("추가", type="primary")
        if submitted and query.strip():
            problem = add_place(state, kind, query)
            if problem:
                st.warning(problem)
            else:
                state.commute_choice = len(state.commute_places) - 1
                state.area_pick_next = "출근"
                st.rerun()


def render_commute(trip):
    """출퇴근 태그를 눌렀을 때 펼치는 상자: 글자를 넣은 구간 막대와 설명 한 줄(다른 경로, 지우기)입니다."""
    state = st.session_state
    places = state.commute_places
    box = st.container(key="commute_box")
    if len(places) > 1:
        state.commute_place_w = state.get("commute_choice", 0)
        box.segmented_control("자주 가는 곳", list(range(len(places))), key="commute_place_w", required=True,
                              format_func=lambda i: f"{places[i]['kind']} · {places[i]['name']}",
                              label_visibility="collapsed", on_change=remember, args=("commute_place_w", "commute_choice"))
    options = trip["options"]
    if options:
        box.html(route_bar(options[0]))
    row = box.container(horizontal=True, vertical_alignment="center", key="commute_row")
    best = options[0] if options else {}
    facts = [DEPARTURE + " 기준"]
    if best.get("depart"):
        facts.append(f"{best['depart'][:5]} 열차")
    if best.get("fare"):
        facts.append(f"{best['fare']:,}원")
    text = " · ".join(facts) if options else "대중교통 경로를 찾지 못했어요. 잠시 후 다시 시도하거나 다른 장소로 바꿔 보세요."
    row.html(f'<div class="cm-meta"><b>{escape(trip["place"]["name"])}</b>{text}</div>')
    if len(options) > 1:
        with row.popover(f"다른 경로 {len(options[1:3])}", type="tertiary", key="commute_alts"):
            st.html("".join(f'<div class="cm-alt"><span>{escape(o["name"])}</span><small>{option_meta(o)}</small>'
                            f'<b>{o["minutes"]}분</b></div>' for o in options[1:3]))
    if row.button("", key="commute_remove", type="tertiary", icon=":material/close:", help="이 장소 지우기"):
        places.pop(state.get("commute_choice", 0))
        state.commute_choice = 0
        if not places:
            state.pop("area_pick", None)
        st.rerun()


TRANSIT_NOTE = ("대중교통 서울교통공사 최단경로이동정보(열차 시간표 기준)·서울특별시 대중교통환승경로 조회, "
                "걷는 시간은 직선거리로 더한 어림값")
