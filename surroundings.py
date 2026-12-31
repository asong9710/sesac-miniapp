"""선택한 단지 주변의 공개 시설과 대기질 모델 자료를 조회합니다."""
from functools import lru_cache
import json
from math import atan2, cos, radians, sin, sqrt
import os
import re
import time
from threading import Lock
from pathlib import Path
from urllib.parse import quote

import requests

from web_retry import send

DEMO = "서울휘경행복주택"
DEMO_ADDRESS = "서울특별시 동대문구 장안벚꽃로 317"
DEMO_SOURCE = "https://clustead.com/apartments/" + quote("동대문구/휘경동/서울휘경행복주택")
# 시연용 단지의 대표 좌표·시설별 직선거리. 다른 주소에 재사용하지 않습니다.
DEMO_PLACES = {"전철역": ("중랑역", 1041), "버스정류장": ("휘봉초등학교", 95),
               "공원": ("휘경동 어린이공원 2", 36), "편의점": ("CU 동일스위트점", 168),
               "약국": ("감초당온누리약국", 504)}
# 같은 출처에서 좌표까지 확인된 시설만 지도에 표시합니다.
DEMO_POINTS = {"전철역": (37.594917, 127.076116), "버스정류장": (37.5877064, 127.0696854),
               "공원": (37.5869712, 127.0696166), "편의점": (37.5878445, 127.0685335)}
AGENT = {"User-Agent": "Salpyeojip-Housing-Preview/1.0"}
_lock = Lock()


def get_json(url, params):
    response = requests.get(url, params=params, timeout=10, headers=AGENT)
    response.raise_for_status()
    return response.json()


def geocode(params):
    # 공개 지오코더의 초당 1회 제한을 주소·시설 조회가 함께 지킵니다.
    with _lock:
        try:
            return get_json(os.getenv("GEOCODER_URL", "https://nominatim.openstreetmap.org/search"), params)
        finally:
            time.sleep(1.05)


def normalize_location(text):
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"(\d+)\s*번\s*길", r"\1번길", text)
    text = re.sub(r"([가-힣0-9·.]+(?:로|길))\s+(\d+(?:번)?길)", r"\1\2", text)
    text = re.sub(r"^서울시?\s", "서울특별시 ", text)
    text = re.sub(r"^경기\s", "경기도 ", text)
    return text


def kakao_key():
    """카카오 로컬 REST API 키입니다. 예전 이름(KAKAO_REST_API_KEY)도 함께 읽습니다."""
    return os.getenv("KAKAO_MAP_REST_API_KEY") or os.getenv("KAKAO_REST_API_KEY")


# 카카오 장소 분류 코드로 찾는 시설과, 분류가 없어 검색어로 찾는 시설입니다.
KAKAO_SEARCHES = {"편의점": ("CS2", None), "약국": ("PM9", None), "학교": ("SC4", None),
                  "전철역": ("SW8", None), "공원": (None, "공원"), "버스정류장": (None, "버스정류장")}


def kakao_facilities(point, radius=1500):
    """카카오 로컬 REST API로 지정한 반경 안의 시설을 가까운 순으로 찾습니다."""
    headers = {**AGENT, "Authorization": "KakaoAK " + kakao_key()}
    groups = {}
    for category, (code, keyword) in KAKAO_SEARCHES.items():
        params = dict(x=point[1], y=point[0], radius=radius, sort="distance", size=15, page=1)
        params.update(category_group_code=code) if code else params.update(query=keyword)
        while params["page"] <= 3:
            response = send(requests.get, f"https://dapi.kakao.com/v2/local/search/{'category' if code else 'keyword'}.json",
                                    params=params, headers=headers, timeout=10)
            response.raise_for_status()
            payload = response.json()
            for item in payload.get("documents", []):
                name, kind = item["place_name"], item.get("category_name", "")
                if category == "공원" and "공원" not in kind:
                    continue
                # 시외·고속버스 터미널은 동네 버스정류장이 아니므로 뺍니다.
                if category == "버스정류장" and ("버스" not in name + kind or "시외" in kind or "고속" in kind):
                    continue
                if category == "전철역":
                    name = name.split(" ")[0]  # '금정역 4호선'과 '금정역 1호선'을 한 역으로 봅니다.
                    if any(previous["name"] == name for previous in groups.get(category, [])):
                        continue
                groups.setdefault(category, []).append(dict(
                    name=name, meters=int(item["distance"]), point=(float(item["y"]), float(item["x"])),
                    id="kakao/" + item["id"], url=item.get("place_url")))
            if payload.get("meta", {}).get("is_end", True):
                break
            params["page"] += 1
    return groups


BUS_STOPS = Path(__file__).with_name("data") / "bus_stops.json"


@lru_cache(maxsize=1)
def bus_stop_data():
    """국토교통부 전국 버스정류장 위치정보 중 서울·경기·인천 정류장입니다(scripts/build_bus_stops.py)."""
    try:
        return tuple(tuple(stop) for stop in json.loads(BUS_STOPS.read_text())["stops"])
    except (OSError, ValueError, KeyError, TypeError):
        return ()


def file_bus_stops(point, radius=1500):
    """반경 안 버스정류장을 가까운 순으로 돌려줍니다. 길 건너편의 같은 이름 정류장은 가까운 한 곳만 남깁니다.
    자료 파일이 없으면 None입니다."""
    stops = bus_stop_data()
    if not stops:
        return None
    # 위도 1도 약 111km, 경도 1도는 이 위도에서 약 88km라 반경보다 조금 넓은 상자로 먼저 거릅니다.
    lat_span, lon_span = radius / 110_000, radius / 87_000
    found = {}
    for name, lat, lon in stops:
        if abs(lat - point[0]) > lat_span or abs(lon - point[1]) > lon_span:
            continue
        meters = round(distance(point, (lat, lon)))
        if meters <= radius and (name not in found or meters < found[name]["meters"]):
            found[name] = dict(name=name, meters=meters, point=(lat, lon), id=f"bus/{name}")
    return sorted(found.values(), key=lambda item: (item["meters"], item["name"]))


def kakao_nearby(point, limit=3, radius=1500):
    """카카오 검색 결과에 버스정류장을 더합니다. 카카오에는 정류장이 거의 없어 국토교통부 정류장 파일을 먼저 씁니다."""
    groups = kakao_facilities(point, radius=radius)
    stops = file_bus_stops(point, radius=radius)
    if stops is not None:
        groups["버스정류장"] = stops
    buses = groups.get("버스정류장", [])
    # 파일이 없고 카카오에서도 400m 안의 정류장을 못 찾았을 때만 느린 공개 지도 조회를 합니다.
    if stops is None and (not buses or buses[0]["meters"] > 400):
        try:
            osm, _ = facilities(point, limit=limit, radius=radius)
            groups.setdefault("버스정류장", []).extend(osm.get("버스정류장", []))
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
            pass
    found, points = facility_results(groups, limit, radius=radius)
    return found, points


def kakao_candidates(text):
    """설정된 국내 주소 검색 연결을 사용하고, 주소와 장소 이름을 모두 검색합니다."""
    key = kakao_key()
    if not key:
        return []
    headers = {**AGENT, "Authorization": "KakaoAK " + key}
    for endpoint in ("address", "keyword"):
        response = send(requests.get, f"https://dapi.kakao.com/v2/local/search/{endpoint}.json",
                                params={"query": text, "size": 15}, headers=headers, timeout=10)
        response.raise_for_status()
        candidates = {}
        for item in response.json().get("documents", []):
            road = item.get("road_address")
            address = (road or item.get("address") or {}).get("address_name") if endpoint == "address" else item.get("road_address_name") or item.get("address_name")
            if not address or not address.startswith(("서울", "경기")):
                continue
            label = address
            if endpoint == "keyword" and item.get("place_name"):
                label += " (" + item["place_name"] + ")"
            candidates.setdefault(label, dict(address=label, point=(float(item["y"]), float(item["x"]))))
        if candidates:
            return list(candidates.values())
    return []


def location_candidates(records, numbered=None):
    candidates = {}
    for item in records:
        info = item.get("address") or {}
        display = item.get("display_name", "")
        province = next((region for region in ("서울특별시", "경기도") if region in display), None)
        if not province:
            continue
        if numbered:
            road, number = numbered
            if str(info.get("house_number", "")).replace(" ", "") != number or info.get("road") != road:
                continue
        elif item.get("type") in ("administrative", "quarter", "suburb", "residential", "road"):
            continue
        try:
            point = (float(item["lat"]), float(item["lon"]))
        except (KeyError, ValueError, TypeError):
            continue
        local = list(reversed([part.strip() for part in display.split(",")
                               if re.fullmatch(r"[가-힣]+[시군구]", part.strip())
                               and part.strip() not in ("서울특별시", "경기도")]))
        road = info.get("road", "")
        number = info.get("house_number", "")
        parts = [province, *local, road, str(number)]
        if not road:
            parts.append(info.get("quarter") or info.get("suburb") or "")
        label = " ".join(part for part in parts if part)
        name = item.get("name") or info.get("amenity") or info.get("building")
        if not numbered and name:
            label += " (" + name + ")"
        if not numbered and not name and not number:
            continue
        candidates.setdefault(label, dict(address=label, point=point))
    return list(candidates.values())


def plausible_location(text):
    """주소나 장소 이름처럼 보이는 입력인지 확인합니다. 질문·부탁 문장은 검색하지 않습니다."""
    return bool(2 <= len(text) <= 120 and re.fullmatch(r"[가-힣A-Za-z0-9 ·.,-]+", text)
                and not re.search(r"추천해|알려줘|해줘|주세요|메뉴|날씨", text))


def address_candidates(address):
    text = normalize_location(address)
    if not plausible_location(text):
        return []
    road_match = re.fullmatch(r"(?:(?P<area>[가-힣0-9·. ]+)\s+)?(?P<road>[가-힣0-9·.]+(?:로|길))\s*(?P<number>\d+(?:-\d+)?)", text)
    numbered = (road_match["road"], road_match["number"]) if road_match else None
    queries = [text]
    if numbered:
        queries.append(" ".join(numbered))
    else:
        queries.append(text.replace(" ", ""))
    params = dict(format="jsonv2", countrycodes="kr", addressdetails=1, limit=30,
                  viewbox="126.3,38.3,127.9,36.8", **{"accept-language":"ko"})
    error = None
    try:
        domestic = kakao_candidates(text)
        if domestic:
            return domestic
    except requests.RequestException as exc:
        error = exc
    for query in dict.fromkeys(queries):
        try:
            records = geocode(dict(params, q=query))
            candidates = location_candidates(records, numbered)
        except (requests.RequestException, ValueError, TypeError) as exc:
            error = exc
            continue
        if candidates:
            area = (road_match["area"] or "") if road_match else ""
            preferred = [c for c in candidates if all(part in c["address"] for part in area.split())]
            return preferred or candidates
    if numbered:
        try:
            records = geocode(dict(params, street=f"{numbered[1]} {numbered[0]}",
                                   country="대한민국"))
            candidates = location_candidates(records, numbered)
            if candidates:
                return candidates
        except (requests.RequestException, ValueError, TypeError) as exc:
            error = exc
    if error:
        raise error
    return []


@lru_cache(maxsize=256)
def locate(address):
    if address in (DEMO, DEMO_ADDRESS):
        return 37.5868956, 127.0700164
    candidates = address_candidates(address)
    # 카카오 검색은 정확도 순으로 돌려주므로 첫 결과를 씁니다. 공개 지도는 한 곳으로 좁혀질 때만 씁니다.
    return candidates[0]["point"] if len(candidates) == 1 or candidates and kakao_key() else None


def distance(a, b):
    x, y = map(radians, a)
    z, w = map(radians, b)
    h = sin((x-z)/2)**2 + cos(x)*cos(z)*sin((y-w)/2)**2
    return round(12742000 * atan2(sqrt(h), sqrt(1-h)))


def nearest_facilities(items, limit=3, radius=1500):
    ordered = sorted(items, key=lambda item: (item["meters"], item["name"], item["point"]))
    selected = []
    for item in ordered:
        if not 0 <= item["meters"] <= radius:
            continue
        duplicate = any(
            (item.get("id") and item["id"] == previous.get("id")) or
            (item["name"] == previous["name"] and distance(item["point"], previous["point"]) <= 8)
            for previous in selected)
        if not duplicate:
            selected.append(item)
        if limit is not None and len(selected) == limit:
            break
    return selected


def facility_results(groups, limit, radius=1500):
    groups = {category: nearest_facilities(items, limit, radius=radius) for category, items in groups.items()}
    groups = {category: items for category, items in groups.items() if items}
    points = {category: items[0]["point"] for category, items in groups.items()}
    if limit == 1:
        return {category: (items[0]["name"], items[0]["meters"]) for category, items in groups.items()}, points
    return groups, points


def facilities(point, limit=1, radius=1500):
    filters = {"공원": ("leisure", "park"), "편의점": ("shop", "convenience"),
               "약국": ("amenity", "pharmacy"), "전철역": ("railway", "station"),
               "버스정류장": ("highway", "bus_stop"), "학교": ("amenity", "school")}
    queries = "".join(f'nwr(around:{radius},{point[0]},{point[1]})["{k}"="{v}"];' for k, v in filters.values())
    data = get_json("https://overpass-api.de/api/interpreter", {"data": f"[out:json][timeout:8];({queries});out center;"})
    groups = {}
    for node in data.get("elements", []):
        tags = node.get("tags", {})
        pos = node.get("center", node)
        name = tags.get("name:ko") or tags.get("name") or tags.get("brand")
        if not name or "lat" not in pos or "lon" not in pos:
            continue
        position = (pos["lat"], pos["lon"])
        item = dict(name=name, meters=distance(point, position), point=position,
                    id=f"{node.get('type')}/{node['id']}" if node.get("id") else None)
        for label, (key, value) in filters.items():
            if tags.get(key) == value:
                groups.setdefault(label, []).append(item)
    return facility_results(groups, limit, radius=radius)


def search_facilities(point, limit=1, radius=1500):
    """경계 내에서 검색된 시설 중 직선거리가 가장 가까운 시설을 반환합니다."""
    lat, lon = point
    delta_lat = radius / 111320
    delta_lon = radius / (111320 * cos(radians(lat)))
    bounds = f"{lon-delta_lon},{lat+delta_lat},{lon+delta_lon},{lat-delta_lat}"
    groups = {}
    failed = False
    phrases = {"공원":"park", "편의점":"convenience store", "약국":"pharmacy",
               "버스정류장":"bus stop", "전철역":"railway station", "학교":"school"}
    for category, phrase in phrases.items():
        try:
            items = geocode(dict(q=phrase, format="jsonv2", bounded=1, viewbox=bounds,
                                 countrycodes="kr", limit=50, **{"accept-language":"ko"}))
        except (requests.RequestException, ValueError, TypeError):
            failed = True
            continue
        for item in items:
            if category == "전철역" and item.get("type") != "station":
                continue
            name = item.get("name")
            if not name:
                continue
            position = (float(item["lat"]), float(item["lon"]))
            meters = distance(point, position)
            if meters > radius:
                continue
            candidate = dict(name=name, meters=meters, point=position,
                             id=f"{item.get('osm_type')}/{item['osm_id']}" if item.get("osm_id") else None)
            groups.setdefault(category, []).append(candidate)
    found, points = facility_results(groups, limit, radius=radius)
    return found, points, failed


def nearby_facilities(point, limit=1, radius=1500):
    try:
        found, points = facilities(point, limit=limit, radius=radius)
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        found, points = {}, {}
    complete = all(category in found and (limit in (1, None) or len(found[category]) >= limit) for category in DEMO_PLACES)
    if complete:
        return found, points, False
    extra, positions, failed = search_facilities(point, limit=limit, radius=radius)
    if limit == 1:
        for category, item in extra.items():
            if item[1] < found.get(category, ("",1501))[1]:
                found[category], points[category] = item, positions[category]
        return found, points, failed
    combined = {category: list(found.get(category, [])) + list(extra.get(category, []))
                for category in set(found) | set(extra)}
    found, points = facility_results(combined, limit, radius=radius)
    return found, points, failed


RAILWAYS = Path(__file__).with_name("data") / "railways.json"


@lru_cache(maxsize=1)
def railway_lines():
    """미리 내려받은 서울·경기 지상 철도 선로입니다(scripts/build_railways.py). [(이름, 범위, 점 목록)]"""
    try:
        lines = json.loads(RAILWAYS.read_text())["lines"]
    except (OSError, ValueError, KeyError):
        return ()
    return tuple((name, (min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts)), pts)
                 for name, pts in lines)


def nearest_railway(point, radius=1000):
    """반경 안에서 가장 가까운 지상 철도의 이름과 직선거리(m)입니다. 없으면 None, 자료 파일이 없으면 {}입니다."""
    lines = railway_lines()
    if not lines:
        return {}
    lat0, lon0 = point
    # 좁은 범위라 위경도를 평면(m)으로 펴서 선분까지 거리를 잽니다.
    ky, kx = 111320.0, 111320.0 * cos(radians(lat0))
    pad = radius / ky
    best = None
    for name, (south, north, west, east), pts in lines:
        if south - pad > lat0 or north + pad < lat0 or west - pad * ky / kx > lon0 or east + pad * ky / kx < lon0:
            continue
        xy = [((lon - lon0) * kx, (lat - lat0) * ky) for lat, lon in pts]
        for (x1, y1), (x2, y2) in zip(xy, xy[1:]):
            dx, dy = x2 - x1, y2 - y1
            t = max(0.0, min(1.0, -(x1 * dx + y1 * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
            meters = sqrt((x1 + t * dx) ** 2 + (y1 + t * dy) ** 2)
            if meters <= radius and (best is None or meters < best["meters"]):
                best = dict(name=name, meters=round(meters))
    return best


NOISE = Path(__file__).with_name("data") / "noise.json"
# 단지에서 이 거리 안에 있는 측정지점 값만 참고로 보여 줍니다(m).
NOISE_RADIUS = {"environment": 2000, "aircraft": 3000, "railway": 1500}


@lru_cache(maxsize=1)
def noise_data():
    """한국환경공단 소음 측정지점 평균값입니다(scripts/build_noise.py)."""
    try:
        return json.loads(NOISE.read_text())
    except (OSError, ValueError):
        return {}


def nearby_noise(point):
    """종류별로 가장 가까운 소음 측정지점입니다. 반경 밖이면 None, 자료 파일이 없으면 빈 dict입니다."""
    data = noise_data()
    if not data:
        return {}
    found = {}
    for kind, radius in NOISE_RADIUS.items():
        best = min(((distance(point, item["point"]), item) for item in data.get(kind, [])), key=lambda x: x[0], default=None)
        found[kind] = dict(best[1], meters=best[0]) if best and best[0] <= radius else None
    return found


# 사이렌 소리가 잦은 곳입니다: (검색어, 카카오 분류 이름에 들어 있어야 하는 말)
SIRENS = {"fire": ("소방서", ("> 소방서",)), "emergency": ("응급실", ("> 응급실",))}
SIREN_RADIUS = 500


def kakao_sirens(point, radius=SIREN_RADIUS):
    """반경 안에서 가장 가까운 소방서(119안전센터 포함)와 응급실입니다. 키가 없거나 실패하면 빈 dict입니다."""
    if not kakao_key():
        return {}
    found = {}
    try:
        for kind, (query, marks) in SIRENS.items():
            response = send(requests.get, "https://dapi.kakao.com/v2/local/search/keyword.json", timeout=10,
                                    headers={**AGENT, "Authorization": "KakaoAK " + kakao_key()},
                                    params=dict(query=query, x=point[1], y=point[0], radius=radius, sort="distance", size=15))
            response.raise_for_status()
            # 이름만 비슷한 주차장·화장실·충전소는 빼고 분류가 맞는 곳만 씁니다.
            place = next((d for d in response.json()["documents"]
                          if any(mark in d.get("category_name", "") for mark in marks)), None)
            found[kind] = dict(name=place["place_name"], meters=int(place["distance"]), url=place.get("place_url")) if place else None
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return {}
    return found


_metro = {"stations": None, "checked": 0.0}


def above_ground_stations():
    """서울교통공사 1~8호선 역 이름별로 지상·고가역(지하층 없음)이면 True, 지하층이 있으면 False입니다.

    서울 열린데이터광장 역사건축정보는 자유이용이 허락되지 않아 파일로 저장하지 않고 실행 중에만 API로 읽습니다.
    키가 없거나 조회에 실패하면 None이고, 실패하면 10분 뒤 다시 시도합니다.
    """
    key = (os.getenv("SEOUL_METRO_API_KEY") or "").strip()
    if not key:
        return None
    if _metro["stations"] is not None or time.time() < _metro["checked"]:
        return _metro["stations"]
    try:
        response = requests.get(f"http://openapi.seoul.go.kr:8088/{quote(key)}/json/MetroStnBuildingInfo/1/1000/", timeout=8)
        response.raise_for_status()
        rows = response.json()["MetroStnBuildingInfo"]["row"]
        # 층수가 3F처럼 지하층(B) 없이 적힌 역만 지상·고가역으로 봅니다.
        stations = {}
        for row in rows:
            floors = str(row.get("BLDG_FLR_CNT", ""))
            name = row["SBWY_STNS_NM"].removesuffix("역")
            # 같은 이름의 역이 여러 호선이면 하나라도 지상·고가면 지상으로 봅니다.
            stations[name] = stations.get(name, False) or ("F" in floors and "B" not in floors)
        _metro["stations"] = stations
    except (requests.RequestException, ValueError, KeyError, TypeError):
        _metro["checked"] = time.time() + 600
    return _metro["stations"]


def station_above_ground(name):
    """역 이름이 지상·고가역이면 True, 지하역이면 False, 자료에 없거나(코레일·9호선 등) 확인할 수 없으면 None입니다."""
    stations = above_ground_stations()
    if stations is None or not name:
        return None
    return stations.get(re.sub(r"역$", "", re.sub(r"\s.*$", "", name)))


def air_quality(point):
    """최근 한 달 평균 대기질입니다. Open-Meteo 모델 추정치의 지난 30일 시간별 값으로 평균을 냅니다."""
    try:
        data = get_json("https://air-quality-api.open-meteo.com/v1/air-quality",
                        dict(latitude=point[0], longitude=point[1], current="pm10,pm2_5", hourly="pm10,pm2_5",
                             past_days=30, forecast_days=1, timezone="Asia/Seoul"))
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return {}
    current = data.get("current") or {}
    hourly = data.get("hourly") or {}
    if not current and not hourly:
        return {}
    stamp = str(current.get("time", ""))
    result = dict(current, source="model", period="now")
    if hourly.get("time"):
        past = [i for i, t in enumerate(hourly["time"]) if not stamp or t <= stamp]
        for key in ("pm10", "pm2_5"):
            values = [hourly[key][i] for i in past if hourly.get(key) and hourly[key][i] is not None]
            if values:
                result[key + "_now"] = current.get(key)
                result[key] = round(sum(values) / len(values), 1)
                result["period"] = "month"
        if past:
            result.update(start=hourly["time"][past[0]].replace("T", " "), end=hourly["time"][past[-1]].replace("T", " "))
    return result


def analyze(address, point=None):
    if point is None:
        try:
            point = locate(address)
        except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError):
            return {"error": "주소 조회에 연결하지 못했습니다. 잠시 후 다시 시도하세요."}
    if not point:
        return {"error": "위치를 찾을 수 없습니다. 도로명과 건물 번호를 확인하거나 지역을 덧붙여 주세요."}
    demo = address in (DEMO, DEMO_ADDRESS)
    source = "osm"
    nearby = None
    if kakao_key():
        try:
            nearby, _ = kakao_nearby(point, limit=None, radius=1000)
            source, failed = "kakao", False
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
            nearby = None
    if nearby is not None:
        pass
    elif demo:
        nearby = {category: [dict(name=name, meters=meters, point=DEMO_POINTS.get(category))]
                  for category, (name, meters) in DEMO_PLACES.items()}
        failed = False
    else:
        nearby, points, failed = nearby_facilities(point, limit=None, radius=1000)
        # 이전 세션에서 한 곳만 저장한 결과도 함께 처리합니다.
        nearby = {category: ([dict(name=items[0], meters=items[1], point=points.get(category))]
                              if isinstance(items, tuple) else items)
                  for category, items in nearby.items()}
    places = {category: (items[0]["name"], items[0]["meters"]) for category, items in nearby.items() if items}
    points = {category: items[0]["point"] for category, items in nearby.items() if items and items[0].get("point")}
    air = air_quality(point)
    return dict(demo=demo, places=places, points=points, nearby=nearby, air=air, point=point, source=source,
                facility_radius=1000,
                facilities_failed=failed, address=DEMO_ADDRESS if demo else address)
