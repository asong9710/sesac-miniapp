"""한국환경공단 소음 측정 자료를 서울·경기 측정지점별 평균으로 줄여 data/noise.json에 저장합니다.

공공데이터포털에서 파일 4개를 내려받고, 좌표가 없는 지점은 카카오 로컬 REST API로 위치를 찾습니다.
    uv run python scripts/build_noise.py
자료는 연 1회 갱신되므로 새 파일이 올라오면 다시 실행합니다.
출처: 한국환경공단 (공공데이터포털, 이용허락범위 제한 없음)
"""
import csv
import io
import json
import os
from collections import defaultdict
from datetime import date
from pathlib import Path
import sys

import requests
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from surroundings import nearest_railway  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "noise.json"
PORTAL = "https://www.data.go.kr"
AGENT = {"User-Agent": "Mozilla/5.0 (Salpyeojip-Housing-Preview/1.0)"}
# 공공데이터포털 파일데이터 번호와 상세 번호입니다.
DATASETS = {
    "points": ("15093409", "uddi:7901c552-936f-4643-b37e-e48f729569ae"),   # 환경소음 측정망 지점 정보
    "daily": ("3042013", "uddi:9035a758-7365-420d-afbe-894ad17f0a97"),     # 소음진동측정망 운영정보(일평균)
    "aircraft": ("15065195", "uddi:8cf7ad0d-7909-4984-ace8-c574ce05d9ef"),  # 항공기소음 정보(월평균 Lden)
    "railway": ("15065383", "uddi:2b3efd04-0731-448f-832b-fad65c83eac9"),   # 철도소음 정보(반기)
}
REGION = ("서울", "경기", "인천")


def download(name):
    """공공데이터포털 화면의 내려받기 버튼과 같은 순서로 파일을 받습니다."""
    pk, detail = DATASETS[name]
    info = requests.post(f"{PORTAL}/tcs/dss/selectFileDataDownload.do", headers=AGENT, timeout=30, data=dict(
        publicDataPk=pk, publicDataDetailPk=detail, fileDetailSn=1, publicDataTyCode="PR0051")).json()
    title = info["dataSetFileDetailInfo"].get("dataNm") or info["dataSetFileDetailInfo"].get("publicDataSj")
    raw = requests.get(f"{PORTAL}/cmm/cmm/fileDownload.do", headers=AGENT, timeout=120,
                       params=dict(atchFileId=info["atchFileId"], fileDetailSn=info["fileDetailSn"])).content
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return title, list(csv.DictReader(io.StringIO(raw.decode(encoding))))
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"{title} 파일의 글자 인코딩을 읽지 못했습니다.")


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def kakao(path, query):
    response = requests.get(f"https://dapi.kakao.com/v2/local/search/{path}.json", timeout=10, params=dict(query=query, size=1),
                            headers={"Authorization": "KakaoAK " + (os.getenv("KAKAO_MAP_REST_API_KEY") or os.getenv("KAKAO_REST_API_KEY"))})
    response.raise_for_status()
    documents = response.json()["documents"]
    return (round(float(documents[0]["y"]), 6), round(float(documents[0]["x"]), 6), documents[0].get("address_name", "")) if documents else None


def environment(points, daily):
    values = defaultdict(list)
    for row in daily:
        values[row["측정지점"]].append(number(row["소음도"]))
    result = []
    for row in points:
        if not row["주소"].startswith(REGION) or not values.get(row["측정지점"]):
            continue
        result.append(dict(name=row["측정지점"], address=row["주소"], kind=row["지역"], zone=row["용도구분"],
                           legal=row["법적"], point=[float(row["위도"]), float(row["경도"])],
                           level=mean(values[row["측정지점"]]), days=sum(v is not None for v in values[row["측정지점"]])))
    return result


def aircraft(rows):
    groups = defaultdict(list)
    for row in rows:
        if row["주소"].startswith(REGION):
            groups[(row["공항명"], row["지점명"], row["주소"])].append(number(row["측정값"]))
    result = []
    for (airport, name, address), values in groups.items():
        found = kakao("address", address)
        if not found:
            print("  주소를 찾지 못해 뺍니다:", airport, name, address)
            continue
        result.append(dict(airport=airport, name=name, address=address, point=list(found[:2]),
                           lden=mean(values), max=max(v for v in values if v is not None), months=len(values)))
    return result


def railway(rows):
    groups = defaultdict(list)
    for row in rows:
        if row["권역"] == "수도권":
            groups[(row["대표노선"], row["측정지점"], row["용도구분"])].append(row)
    result = []
    for (line, name, zone), items in groups.items():
        found = kakao("keyword", name)
        if not found or not found[2].startswith(REGION):
            print("  위치를 찾지 못해 뺍니다:", line, name, found and found[2])
            continue
        # 측정지점은 선로 바로 옆이라, 지상 선로에서 200m보다 멀면 위치를 잘못 찾은 것으로 보고 뺍니다.
        track = nearest_railway(found[:2], radius=200)
        if not track:
            print("  찾은 위치가 지상 선로에서 멀어 뺍니다:", line, name, found[2])
            continue
        result.append(dict(line=line, track=track["name"], name=name, zone=zone, point=list(found[:2]), found=found[2],
                           day=mean(number(i["지면위낮평균"]) for i in items), night=mean(number(i["지면위밤22시"]) for i in items),
                           top_day=mean(number(i["최고소음예상층낮평균"]) for i in items),
                           top_night=mean(number(i["최고소음예상층밤22시"]) for i in items),
                           year=items[0]["연도"]))
    return result


def main():
    load_dotenv(ROOT / ".env")
    files = {name: download(name) for name in DATASETS}
    for name, (title, rows) in files.items():
        print(f"{title}: {len(rows)}줄")
    data = dict(source="한국환경공단 (공공데이터포털)", updated=date.today().isoformat(),
                files=[title for title, _ in files.values()],
                environment=environment(files["points"][1], files["daily"][1]),
                aircraft=aircraft(files["aircraft"][1]), railway=railway(files["railway"][1]))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    print(f"환경소음 {len(data['environment'])}곳, 항공기 {len(data['aircraft'])}곳, 철도 {len(data['railway'])}곳 → {OUT}")
    for item in data["railway"]:
        print("  철도", item["line"], item["name"], "→", item["found"])


if __name__ == "__main__":
    main()
