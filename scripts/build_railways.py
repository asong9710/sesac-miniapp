"""서울·경기 지상 철도 선로를 OpenStreetMap에서 한 번 내려받아 data/railways.json으로 저장합니다.

철도는 거의 바뀌지 않아 몇 달에 한 번만 다시 만들면 됩니다.
    uv run python scripts/build_railways.py
자료 출처: © OpenStreetMap 기여자 (ODbL)
"""
import json
from datetime import date
from pathlib import Path

import requests

# 서울특별시와 경기도를 덮는 범위(남, 서, 북, 동)입니다.
BBOX = (36.89, 126.37, 38.30, 127.86)
SERVERS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
           "https://overpass.kumi.systems/api/interpreter")
QUERY = (f"[out:json][timeout:300][bbox:{','.join(map(str, BBOX))}];"
         'way["railway"~"^(rail|subway|light_rail)$"]["tunnel"!~"^(yes|building_passage|culvert)$"]'
         '["service"!~"."]["usage"!~"^(industrial|military|tourism)$"];out tags geom;')
OUT = Path(__file__).resolve().parent.parent / "data" / "railways.json"


def underground(tags):
    try:
        return int(tags.get("layer", "0")) < 0
    except ValueError:
        return False


def fetch():
    errors = []
    for server in SERVERS:
        try:
            response = requests.post(server, data={"data": QUERY}, timeout=360,
                                     headers={"User-Agent": "Salpyeojip-Housing-Preview/1.0"})
            response.raise_for_status()
            return response.json()["elements"]
        except (requests.RequestException, ValueError, KeyError) as error:
            errors.append(f"{server}: {type(error).__name__}")
    raise SystemExit("철도 자료를 내려받지 못했습니다.\n" + "\n".join(errors))


def main():
    lines = []
    for way in fetch():
        tags = way.get("tags", {})
        if underground(tags) or len(way.get("geometry", [])) < 2:
            continue
        name = tags.get("name") or tags.get("name:ko") or ""
        # 소수점 다섯째 자리(약 1m)까지만 남겨 파일을 줄입니다.
        points = [[round(p["lat"], 5), round(p["lon"], 5)] for p in way["geometry"]]
        lines.append([name, points])
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"source": "© OpenStreetMap 기여자 (ODbL)", "updated": date.today().isoformat(),
                               "bbox": BBOX, "lines": lines}, ensure_ascii=False, separators=(",", ":")))
    print(f"{len(lines)}개 선로 구간, {OUT.stat().st_size / 1024:.0f}KB → {OUT}")


if __name__ == "__main__":
    main()
