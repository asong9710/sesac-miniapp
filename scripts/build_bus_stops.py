"""국토교통부 전국 버스정류장 위치정보에서 서울·경기·인천 정류장만 골라 data/bus_stops.json으로 저장합니다.

카카오 장소 검색에는 버스정류장이 거의 없고 공개 지도 서버는 자주 응답하지 않아, 파일로 두고 씁니다.
    uv run python scripts/build_bus_stops.py
자료는 연 1회 갱신됩니다. 출처: 국토교통부 (공공데이터포털, 이용허락범위 제한 없음)
"""
import csv
import io
import json
from datetime import date
from pathlib import Path

import requests

OUT = Path(__file__).resolve().parent.parent / "data" / "bus_stops.json"
PORTAL = "https://www.data.go.kr"
AGENT = {"User-Agent": "Mozilla/5.0 (Salpyeojip-Housing-Preview/1.0)"}
DATASET = ("15067528", "uddi:ed6af349-4869-4c9a-82e1-82ecc32c686e")
REGION = ("서울", "경기", "인천")


def download():
    """공공데이터포털 화면의 내려받기 버튼과 같은 순서로 파일을 받습니다."""
    info = requests.post(f"{PORTAL}/tcs/dss/selectFileDataDownload.do", headers=AGENT, timeout=30, data=dict(
        publicDataPk=DATASET[0], publicDataDetailPk=DATASET[1], fileDetailSn=1, publicDataTyCode="PR0051")).json()
    title = info["dataSetFileDetailInfo"].get("dataNm") or info["dataSetFileDetailInfo"].get("publicDataSj")
    raw = requests.get(f"{PORTAL}/cmm/cmm/fileDownload.do", headers=AGENT, timeout=300,
                       params=dict(atchFileId=info["atchFileId"], fileDetailSn=info["fileDetailSn"])).content
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return title, list(csv.DictReader(io.StringIO(raw.decode(encoding))))
        except UnicodeDecodeError:
            continue
    raise SystemExit("버스정류장 파일의 글자 인코딩을 읽지 못했습니다.")


def main():
    title, rows = download()
    stops, seen = [], set()
    for row in rows:
        if not row["도시명"].startswith(REGION):
            continue
        try:
            lat, lon = round(float(row["위도"]), 5), round(float(row["경도"]), 5)
        except ValueError:
            continue
        # 여러 버스정보시스템에 같은 정류장이 겹쳐 올라오므로 이름과 위치(약 10m)가 같으면 하나만 남깁니다.
        key = (row["정류장명"], round(lat, 4), round(lon, 4))
        if key in seen:
            continue
        seen.add(key)
        stops.append([row["정류장명"], lat, lon])
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"source": "국토교통부 전국 버스정류장 위치정보 (공공데이터포털)", "file": title,
                               "updated": date.today().isoformat(), "stops": stops},
                              ensure_ascii=False, separators=(",", ":")))
    print(f"{title}: 전체 {len(rows)}곳 중 서울·경기·인천 {len(stops)}곳, {OUT.stat().st_size / 1024:.0f}KB → {OUT}")


if __name__ == "__main__":
    main()
