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
               "공원": ("면목체육공원", 219), "편의점": ("CU 동일스위트점", 168),
               "약국": ("감초당온누리약국", 504)}
AGENT = {"User-Agent": "Salpyeojip-Housing-Preview/1.0"}
_lock = Lock()


def get_json(url, params):
    response = requests.get(url, params=params, timeout=10, headers=AGENT)
    response.raise_for_status()
    return response.json()


@lru_cache(maxsize=256)
def locate(address):
    if address in (DEMO, DEMO_ADDRESS):
        return 37.586824, 127.070111
    if not re.fullmatch(r"(?:서울(?:특별시)?|경기(?:도)?)\s+[가-힣0-9·. ]{2,70}(?:로|길|동|리)\s*\d+(?:-\d+)?", address):
        return None
    with _lock:
        try:
            records = get_json(os.getenv("GEOCODER_URL", "https://nominatim.openstreetmap.org/search"),
                               dict(q=address, format="jsonv2", countrycodes="kr", addressdetails=1, limit=3))
        finally:
            time.sleep(1.05)
    for result in records:
        info = result.get("address", {})
        if info.get("house_number") != address.split()[-1]:
            continue
        if address.split()[1] not in result["display_name"] or address.split()[-2] not in result["display_name"]:
            continue
        return float(result["lat"]), float(result["lon"])
    return None


def distance(a, b):
    x, y = map(radians, a)
    z, w = map(radians, b)
    h = sin((x-z)/2)**2 + cos(x)*cos(z)*sin((y-w)/2)**2
    return round(12742000 * atan2(sqrt(h), sqrt(1-h)))


def facilities(point):
    filters = {"공원": ("leisure", "park"), "편의점": ("shop", "convenience"),
               "약국": ("amenity", "pharmacy"), "전철역": ("railway", "station"),
               "버스정류장": ("highway", "bus_stop")}
    queries = "".join(f'nwr(around:1500,{point[0]},{point[1]})["{k}"="{v}"];' for k, v in filters.values())
    data = get_json("https://overpass-api.de/api/interpreter", {"data": f"[out:json][timeout:8];({queries});out center;"})
    found = {}
    for node in data.get("elements", []):
        tags = node.get("tags", {})
        pos = node.get("center", node)
        name = tags.get("name:ko") or tags.get("name") or tags.get("brand")
        if not name or "lat" not in pos or "lon" not in pos:
            continue
        meters = distance(point, (pos["lat"], pos["lon"]))
        for label, (key, value) in filters.items():
            if tags.get(key) == value and meters < found.get(label, ("", 1501))[1]:
                found[label] = (name, meters)
    return found


def analyze(address):
    try:
        point = locate(address)
    except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError):
        return {"error": "주소 조회에 연결하지 못했습니다. 잠시 후 다시 시도하세요."}
    if not point:
        return {"error": "위치를 찾을 수 없습니다. 서울·경기의 도로명 주소와 건물 번호를 확인하세요."}
    demo = address in (DEMO, DEMO_ADDRESS)
    try:
        places = DEMO_PLACES if demo else facilities(point)
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        places = {}
    try:
        air = get_json("https://air-quality-api.open-meteo.com/v1/air-quality",
                       dict(latitude=point[0], longitude=point[1], current="pm10,pm2_5", timezone="Asia/Seoul"))["current"]
    except (requests.RequestException, ValueError, TypeError, KeyError):
        air = {}
    return dict(demo=demo, places=places, air=air, point=point)
