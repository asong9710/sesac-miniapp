"""자주 가는 곳(회사·학교)까지 대중교통 시간을 찾습니다.

카카오맵 대중교통 길찾기(REST)로 좌표에서 좌표까지 버스·지하철 경로와 걷는 시간·요금·환승을 받습니다.
입지 분석과 같은 카카오 REST 키를 쓰고, 장소 이름은 보내지 않고 좌표만 보냅니다.
출발 시각은 고를 수 없고 카카오가 조회 시점 기준으로 계산해요.
"""
import re

import requests

from surroundings import AGENT, kakao_key

TRANSIT_URL = "https://dapi.kakao.com/v2/routing/publictraffic"
MAX_OPTIONS = 5


def api_key():
    return kakao_key()


def minutes(seconds):
    return round((seconds or 0) / 60)


def step_segment(step, first, last):
    """카카오 경로의 한 구간을 (종류, 이름, 분)으로 바꿉니다. 0분 걷기는 None."""
    props = step["properties"]
    kind, time = props.get("type"), minutes(props.get("time"))
    if kind == "WALKING":
        if not time:
            return None
        if first or last:
            return ("walk", "도보", time)
        stop = (props.get("stops") or [{}])[0].get("name", "")
        # '중앙보훈병원역3번출구', '잠실(송파구청)'처럼 붙은 출구 번호와 괄호는 떼요.
        stop = re.sub(r"\d+번\s*출구$", "", stop.split("(")[0]).strip()
        return ("transfer", f"{stop} 환승".strip(), time)
    name = ((props.get("vehicles") or [{}])[0].get("name") or "").strip()
    return ("subway" if kind == "SUBWAY" else "bus", name, max(time, 1))


def route_option(route, link=None):
    props = route["properties"]
    steps = route.get("steps") or []
    segments = [seg for i, step in enumerate(steps)
                if (seg := step_segment(step, i == 0, i == len(steps) - 1))]
    rides = [name for kind, name, _ in segments if kind in ("subway", "bus")]
    return dict(source="kakao", minutes=minutes(props.get("totalTime")), transfers=props.get("transfers", 0),
                fare=(props.get("fare") or {}).get("value"), segments=segments,
                walk=sum(m for kind, _, m in segments if kind in ("walk", "transfer")),
                name=" → ".join(dict.fromkeys(rides)) or "도보", link=link)


def commute(home, place):
    """단지(home)에서 목적지(place)까지 경로들을 빠른 순으로 돌려줍니다. home·place는 (위도, 경도)입니다."""
    key = api_key()
    if not key:
        return []
    try:
        response = requests.get(TRANSIT_URL, timeout=10, headers={**AGENT, "Authorization": "KakaoAK " + key},
                                params=dict(start_x=f"{home[1]:.6f}", start_y=f"{home[0]:.6f}",
                                            end_x=f"{place[1]:.6f}", end_y=f"{place[0]:.6f}"))
        if response.status_code != 200:
            return []
        body = response.json()
    except (requests.RequestException, ValueError):
        return []
    if not isinstance(body, dict):
        return []
    if body.get("status") != "OK":
        return []
    link = (body.get("properties") or {}).get("landingURL")
    options = sorted((route_option(route, link) for route in body.get("routes") or []),
                     key=lambda option: (option["minutes"], option["transfers"]))
    unique, seen = [], set()
    for option in options:
        if option["name"] not in seen:
            seen.add(option["name"])
            unique.append(option)
    return unique[:MAX_OPTIONS]


def verdict(minutes):
    """(글, 수준) 수준 0 무난·1 보통·2 멂"""
    return ("다니기 무난", 0) if minutes <= 45 else ("다니기 보통", 1) if minutes <= 60 else ("조금 멀어요", 2)
