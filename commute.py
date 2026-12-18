"""자주 가는 곳(회사·학교)까지 대중교통 시간을 찾습니다.

- 서울교통공사 최단경로이동정보: 지하철 역에서 역까지, 열차 시간표 기준 시간·요금·환승을 줍니다.
- 서울특별시 대중교통환승경로 조회: 좌표에서 좌표까지 버스·지하철 경로와 탑승 시간을 줍니다(걷는 시간 제외).
두 API 모두 공공데이터포털 인증키(MYHOME_API_KEY)를 씁니다. 장소 이름은 보내지 않고 역 이름과 좌표만 보냅니다.
"""
from datetime import date, datetime, timedelta
import os
import re

import requests

from surroundings import AGENT, distance, kakao_key

METRO_URL = "https://apis.data.go.kr/B553766/path2/getShtrmPath2"
TRANSIT_URL = "http://ws.bus.go.kr/api/rest/pathinfo/getPathInfoByBusNSub"
WALK = 67  # 분당 걷는 거리(m), 입지 분석 도보 시간과 같은 값
STATION_RADIUS = 1500  # 목적지에서 지하철역을 찾는 반경(m)

# 출발 시간 선택지: (이름, 요일 종류, 시각)
DEPARTURES = {"평일 오전 8시": ("weekday", 8), "평일 오전 9시": ("weekday", 9),
              "평일 오후 6시": ("weekday", 18), "주말 오전 10시": ("weekend", 10)}


def api_key():
    return os.getenv("MYHOME_API_KEY")


def walk_minutes(meters):
    return max(1, round(meters / WALK))


def departure_time(label, today=None):
    """선택한 출발 시간을 내일 이후 가장 가까운 해당 요일의 'yyyy-MM-dd HH:mm:ss'로 바꿉니다."""
    kind, hour = DEPARTURES.get(label, DEPARTURES["평일 오전 8시"])
    day = (today or date.today()) + timedelta(days=1)
    while (day.weekday() < 5) != (kind == "weekday"):
        day += timedelta(days=1)
    return datetime(day.year, day.month, day.day, hour).strftime("%Y-%m-%d %H:%M:%S")


def station_names(name):
    """카카오 역 이름을 API가 아는 이름 후보로 바꿉니다. 예) '총신대입구(이수)역' → 총신대입구(이수), 총신대입구, 이수"""
    base = re.sub(r"역$", "", re.sub(r"\s.*$", "", name.strip()))
    names = [base]
    inner = re.search(r"\(([^)]+)\)", base)
    if inner:
        names += [base[:inner.start()], inner.group(1)]
    return list(dict.fromkeys(n for n in names if n))


def metro_route(start, end, when):
    """두 역 사이 최소 시간 지하철 경로입니다. 찾지 못하면 None입니다."""
    key = api_key()
    if not key:
        return None
    for a in station_names(start):
        for b in station_names(end):
            body = None
            for _ in range(2):  # 가끔 빈 응답이 와서 한 번 더 부릅니다.
                try:
                    response = requests.get(METRO_URL, timeout=15, headers=AGENT, params=dict(
                        serviceKey=key, dataType="JSON", dptreStn=a, arvlStn=b, searchDt=when, searchType="duration"))
                    data = response.json()
                except (requests.RequestException, ValueError):
                    continue
                code = str((data.get("header") or {}).get("resultCode"))
                if code == "10":  # 역 이름을 모름: 다른 이름 후보로 넘어갑니다.
                    break
                if code == "00" and (data.get("body") or {}).get("paths"):
                    body = data["body"]
                    break
            if body:
                return metro_option(body, when)
    return None


def metro_option(body, when=None):
    """서울교통공사 응답을 화면에 쓰는 경로 하나로 줄입니다. 같은 호선이 이어지는 구간은 한 구간으로 묶습니다."""
    legs = []
    for path in body["paths"]:
        seconds = int(path.get("reqHr") or 0)
        if path.get("trsitYn") == "Y":
            legs.append(dict(kind="transfer", name=f"{path['dptreStn']['stnNm']} 환승", seconds=seconds))
            continue
        line = path["dptreStn"]["lineNm"]
        if legs and legs[-1]["kind"] == "subway" and legs[-1]["name"] == line:
            legs[-1]["seconds"] += seconds
            legs[-1]["to"] = path["arvlStn"]["stnNm"]
            legs[-1]["arrive"] = path.get("trainArvlTm")
        else:
            legs.append(dict(kind="subway", name=line, start=path["dptreStn"]["stnNm"], to=path["arvlStn"]["stnNm"],
                             seconds=seconds, depart=path.get("trainDptreTm"), arrive=path.get("trainArvlTm")))
    rides = [leg for leg in legs if leg["kind"] == "subway"]
    ride = round(int(body.get("totalReqHr") or 0) / 60)
    # 첫 열차를 기다리는 시간은 검색 시각과 첫 열차 출발 시각의 차이입니다.
    wait = 0
    if when and rides and rides[0].get("depart"):
        try:
            start = datetime.strptime(when[11:19], "%H:%M:%S")
            leave = datetime.strptime(rides[0]["depart"], "%H:%M:%S")
            wait = max(0, round((leave - start).total_seconds() / 60))
        except ValueError:
            wait = 0
    transfers = [(leg["name"], max(1, round(leg["seconds"] / 60))) for leg in legs if leg["kind"] == "transfer"]
    # 역마다 서는 시간은 구간 시간에 없어서, 남는 시간을 지하철 구간 길이 비율로 나눠 막대가 전체 시간과 맞게 합니다.
    riding = max(len(rides), ride - wait - sum(m for _, m in transfers))
    seconds = sum(leg["seconds"] for leg in rides) or 1
    shares = [max(1, round(riding * leg["seconds"] / seconds)) for leg in rides]
    if shares:
        shares[-1] = max(1, riding - sum(shares[:-1]))
    share = iter(shares)
    segments = [("wait", "대기", wait)] if wait else []
    for leg in legs:
        if leg["kind"] == "subway":
            segments.append(("subway", leg["name"], next(share)))
        else:
            segments.append(("transfer", leg["name"], max(1, round(leg["seconds"] / 60))))
    return dict(source="metro", ride=ride, fare=body.get("totalCardCrg"),
                transfers=int(body.get("trsitNmtm") or 0), depart=rides[0].get("depart") if rides else None,
                start=rides[0]["start"] if rides else None, end=rides[-1]["to"] if rides else None, segments=segments)


def bus_number(name):
    """'8100예용인'과 '8100용인'처럼 같은 번호의 지역 표시만 다른 버스를 한 노선으로 봅니다."""
    match = re.fullmatch(r"(\d+)[가-힣]+", name or "")
    return match.group(1) if match and not name.endswith("호선") else name


def transit_routes(home, place):
    """서울시 버스·지하철 환승 경로입니다. [(탑승 시간, 구간 목록)] 형식의 dict 목록, 실패하면 빈 목록입니다."""
    key = api_key()
    if not key:
        return []
    try:
        response = requests.get(TRANSIT_URL, timeout=15, headers=AGENT, params=dict(
            serviceKey=key, startX=home[1], startY=home[0], endX=place[1], endY=place[0], resultType="json"))
        items = ((response.json().get("msgBody") or {}).get("itemList")) or []
    except (requests.RequestException, ValueError, AttributeError):
        return []
    routes = []
    for item in items:
        legs = item.get("pathList") or []
        legs = legs if isinstance(legs, list) else [legs]
        try:
            ride = int(item["time"])
            stops = [((float(leg["fy"]), float(leg["fx"])), (float(leg["ty"]), float(leg["tx"]))) for leg in legs]
        except (KeyError, TypeError, ValueError):
            continue
        if not legs:
            continue
        routes.append(dict(source="transit", ride=ride, legs=legs, stops=stops))
    return routes


def transit_option(route, home, place):
    """탑승 시간에 단지→첫 정류장, 마지막 정류장→목적지 걷는 시간을 더합니다. 구간 시간은 거리 비율로 나눈 어림값입니다."""
    stops = route["stops"]
    walk_in = walk_minutes(distance(home, stops[0][0]))
    walk_out = walk_minutes(distance(stops[-1][1], place))
    lengths = [max(distance(a, b), 1) for a, b in stops]
    segments = [("walk", "도보", walk_in)]
    for leg, length in zip(route["legs"], lengths):
        name = leg.get("routeNm") or "노선"
        kind = "subway" if name.endswith("호선") or "선" in name[-1:] else "bus"
        segments.append((kind, bus_number(name), max(1, round(route["ride"] * length / sum(lengths)))))
    segments.append(("walk", "도보", walk_out))
    return dict(source="transit", minutes=route["ride"] + walk_in + walk_out, ride=route["ride"], walk=walk_in + walk_out,
                transfers=len(route["legs"]) - 1, fare=None, depart=None, segments=segments,
                name=" → ".join(bus_number(leg.get("routeNm")) for leg in route["legs"]))


def nearest_station(point, radius=STATION_RADIUS):
    """카카오 장소 검색으로 반경 안 가장 가까운 지하철역입니다. 없거나 실패하면 None입니다."""
    if not kakao_key():
        return None
    try:
        response = requests.get("https://dapi.kakao.com/v2/local/search/category.json", timeout=10,
                                headers={**AGENT, "Authorization": "KakaoAK " + kakao_key()},
                                params=dict(category_group_code="SW8", x=point[1], y=point[0], radius=radius,
                                            sort="distance", size=5))
        response.raise_for_status()
        place = (response.json().get("documents") or [None])[0]
    except (requests.RequestException, ValueError, KeyError):
        return None
    if not place:
        return None
    return dict(name=place["place_name"].split(" ")[0], meters=int(place["distance"]),
                point=(float(place["y"]), float(place["x"])))


def commute(home, home_station, place, when):
    """단지(home)에서 목적지(place)까지 경로들을 빠른 순으로 돌려줍니다. 겹치는 노선 조합은 한 번만 남깁니다.

    home_station: 단지에서 가장 가까운 역 dict(name, meters, point) 또는 None
    """
    options = []
    end_station = nearest_station(place) if home_station else None
    if home_station and end_station and station_names(home_station["name"])[0] != station_names(end_station["name"])[0]:
        metro = metro_route(home_station["name"], end_station["name"], when)
        if metro:
            walk_in = walk_minutes(home_station["meters"])
            walk_out = walk_minutes(distance(end_station["point"], place))
            metro.update(minutes=metro["ride"] + walk_in + walk_out, walk=walk_in + walk_out,
                         segments=[("walk", "도보", walk_in), *metro["segments"], ("walk", "도보", walk_out)],
                         name=" → ".join(dict.fromkeys(name for kind, name, _ in metro["segments"] if kind == "subway")))
            options.append(metro)
    options += [transit_option(route, home, place) for route in transit_routes(home, place)]
    options.sort(key=lambda option: (option["minutes"], option["transfers"]))
    unique, seen = [], set()
    for option in options:
        if option["name"] not in seen:
            seen.add(option["name"])
            unique.append(option)
    return unique


def verdict(minutes):
    """(글, 수준) 수준 0 무난·1 보통·2 멂"""
    return ("다니기 무난", 0) if minutes <= 45 else ("다니기 보통", 1) if minutes <= 60 else ("조금 멀어요", 2)
