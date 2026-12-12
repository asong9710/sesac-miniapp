"""선택한 단지 주변의 공개 시설과 대기질 모델 자료를 조회합니다."""
from functools import lru_cache
from math import atan2, cos, radians, sin, sqrt
import os
import re
import time
from threading import Lock
from urllib.parse import quote

import requests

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


def kakao_candidates(text):
    """설정된 국내 주소 검색 연결을 사용하고, 주소와 장소 이름을 모두 검색합니다."""
    key = os.getenv("KAKAO_REST_API_KEY")
    if not key:
        return []
    headers = {**AGENT, "Authorization": "KakaoAK " + key}
    for endpoint in ("address", "keyword"):
        response = requests.get(f"https://dapi.kakao.com/v2/local/search/{endpoint}.json",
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


def address_candidates(address):
    text = normalize_location(address)
    if not 2 <= len(text) <= 120 or not re.fullmatch(r"[가-힣A-Za-z0-9 ·.,-]+", text):
        return []
    if re.search(r"추천해|알려줘|해줘|주세요|메뉴|날씨", text):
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
    return candidates[0]["point"] if len(candidates) == 1 else None


def distance(a, b):
    x, y = map(radians, a)
    z, w = map(radians, b)
    h = sin((x-z)/2)**2 + cos(x)*cos(z)*sin((y-w)/2)**2
    return round(12742000 * atan2(sqrt(h), sqrt(1-h)))


def nearest_facilities(items, limit=3):
    ordered = sorted(items, key=lambda item: (item["meters"], item["name"], item["point"]))
    selected = []
    for item in ordered:
        if not 0 <= item["meters"] <= 1500:
            continue
        duplicate = any(
            (item.get("id") and item["id"] == previous.get("id")) or
            (item["name"] == previous["name"] and distance(item["point"], previous["point"]) <= 8)
            for previous in selected)
        if not duplicate:
            selected.append(item)
        if len(selected) == limit:
            break
    return selected


def facility_results(groups, limit):
    groups = {category: nearest_facilities(items, limit) for category, items in groups.items()}
    groups = {category: items for category, items in groups.items() if items}
    points = {category: items[0]["point"] for category, items in groups.items()}
    if limit == 1:
        return {category: (items[0]["name"], items[0]["meters"]) for category, items in groups.items()}, points
    return groups, points


def facilities(point, limit=1):
    filters = {"공원": ("leisure", "park"), "편의점": ("shop", "convenience"),
               "약국": ("amenity", "pharmacy"), "전철역": ("railway", "station"),
               "버스정류장": ("highway", "bus_stop")}
    queries = "".join(f'nwr(around:1500,{point[0]},{point[1]})["{k}"="{v}"];' for k, v in filters.values())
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
    return facility_results(groups, limit)


def search_facilities(point, limit=1):
    """경계 내에서 검색된 시설 중 직선거리가 가장 가까운 시설을 반환합니다."""
    lat, lon = point
    delta_lat = 1500 / 111320
    delta_lon = 1500 / (111320 * cos(radians(lat)))
    bounds = f"{lon-delta_lon},{lat+delta_lat},{lon+delta_lon},{lat-delta_lat}"
    groups = {}
    failed = False
    phrases = {"공원":"park", "편의점":"convenience store", "약국":"pharmacy",
               "버스정류장":"bus stop", "전철역":"railway station"}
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
            candidate = dict(name=name, meters=distance(point, position), point=position,
                             id=f"{item.get('osm_type')}/{item['osm_id']}" if item.get("osm_id") else None)
            groups.setdefault(category, []).append(candidate)
    found, points = facility_results(groups, limit)
    return found, points, failed


def nearby_facilities(point, limit=1):
    try:
        found, points = facilities(point, limit=limit)
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        found, points = {}, {}
    complete = all(category in found and (limit == 1 or len(found[category]) >= limit) for category in DEMO_PLACES)
    if complete:
        return found, points, False
    extra, positions, failed = search_facilities(point, limit=limit)
    if limit == 1:
        for category, item in extra.items():
            if item[1] < found.get(category, ("",1501))[1]:
                found[category], points[category] = item, positions[category]
        return found, points, failed
    combined = {category: list(found.get(category, [])) + list(extra.get(category, []))
                for category in set(found) | set(extra)}
    found, points = facility_results(combined, limit)
    return found, points, failed


def air_quality(point):
    try:
        return get_json("https://air-quality-api.open-meteo.com/v1/air-quality",
                        dict(latitude=point[0], longitude=point[1], current="pm10,pm2_5",
                             timezone="Asia/Seoul"))["current"]
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return {}


def analyze(address, point=None):
    if point is None:
        try:
            point = locate(address)
        except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError):
            return {"error": "주소 조회에 연결하지 못했습니다. 잠시 후 다시 시도하세요."}
    if not point:
        return {"error": "위치를 찾을 수 없습니다. 도로명과 건물 번호를 확인하거나 지역을 덧붙여 주세요."}
    demo = address in (DEMO, DEMO_ADDRESS)
    if demo:
        nearby = {category: [dict(name=name, meters=meters, point=DEMO_POINTS.get(category))]
                  for category, (name, meters) in DEMO_PLACES.items()}
        failed = False
    else:
        nearby, points, failed = nearby_facilities(point, limit=3)
        # 이전 세션에서 한 곳만 저장한 결과도 함께 처리합니다.
        nearby = {category: ([dict(name=items[0], meters=items[1], point=points.get(category))]
                              if isinstance(items, tuple) else items)
                  for category, items in nearby.items()}
    places = {category: (items[0]["name"], items[0]["meters"]) for category, items in nearby.items() if items}
    points = {category: items[0]["point"] for category, items in nearby.items() if items and items[0].get("point")}
    air = air_quality(point)
    return dict(demo=demo, places=places, points=points, nearby=nearby, air=air, point=point,
                facilities_failed=failed, address=DEMO_ADDRESS if demo else address)
