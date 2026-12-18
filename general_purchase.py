"""서울지역본부 일반 매입임대 공고의 1·2순위 기준을 공식 PDF에서 읽습니다."""
import re
from urllib.parse import parse_qs, urlparse


NOTICE_ID = "2015122300021086"
FILE_ID = "69507232"
PDF_SHA256 = "de631baf924f70d0bfd04f9e593d687c99bc923a502b1d7c4bd58dc9b762f59d"
AMOUNT = r"\d{1,3},\d{3},\d{3}"
EXPECTED_INCOME = {
    50: (2_669_354, 3_519_762, 4_084_215, 4_401_101, 4_663_493, 4_953_132, 5_242_771),
    70: (3_432_027, 4_693_016, 5_717_900, 6_161_541, 6_528_890, 6_934_384, 7_339_879),
    100: (4_576_036, 6_452_897, 8_168_429, 8_802_202, 9_326_985, 9_906_263, 10_485_541),
}
EXPECTED_ASSETS = (245_000_000, 270_000_000, 294_000_000)
EXPECTED_CARS = (45_420_000, 49_960_000, 54_510_000)


def compact(value):
    return re.sub(r"\s+", "", value)


def source(pdf, page):
    return dict(pdf_page=page, printed_page=page, side="전체", source_url=f"{pdf}#page={page}")


def extract_general_purchase(notice):
    """공고·PDF 버전과 신청자격·순위·기준표가 모두 일치할 때만 반환합니다."""
    title = compact(notice.get("title", ""))
    page_url = urlparse(notice.get("notice_url") or "")
    pdf_url = urlparse(notice.get("pdf") or "")
    if ("일반매입임대주택" not in title or "청년" in title
            or page_url.hostname != "apply.lh.or.kr"
            or parse_qs(page_url.query).get("panId") != [NOTICE_ID]
            or pdf_url.hostname != "apply.lh.or.kr"
            or parse_qs(pdf_url.query).get("fileid") != [FILE_ID]
            or notice.get("pdf_sha256") != PDF_SHA256):
        return None
    pages = [compact(page) for page in notice.get("pages", [])]
    if len(pages) < 5 or "서울지역본부일반매입임대주택예비입주자모집공고" not in pages[0]:
        return None
    qualification, rank_table, income_page, asset_page = pages[2], pages[3], pages[3], pages[4]
    if not all(value in qualification for value in (
            "입주자모집공고일(2026.11.24)", "무주택세대구성원", "기입주자는신청불가",
            "사업대상지역", "19세미만")):
        return None
    district_match = re.search(r"→서울시해당자치구\(([^)]+)\)단위로모집", qualification)
    if not district_match:
        return None
    districts = tuple(district_match[1].split("/"))
    if len(districts) != 9 or not all(re.fullmatch(r"[가-힣]+구", value) for value in districts):
        return None
    if not all(value in rank_table for value in (
            "■신청자격세부내역", "1순위", "생계·의료급여수급자", "지원대상한부모가족",
            "주거지원시급가구", "저소득고령자", "70%이하장애인", "2순위",
            "50%이하", "100%이하장애인", "■소득·자산세부기준")):
        return None
    header = re.search(r"구분((?:[1-7]인가구){7})", income_page)
    if not header or [int(n) for n in re.findall(r"([1-7])인가구", header[1])] != list(range(1, 8)):
        return None
    tail = income_page[header.end():]
    income = {}
    for percent in (50, 70, 100):
        row = re.search(rf"{percent}%((?:{AMOUNT}원){{7}})", tail)
        if row is None:
            return None
        amounts = [int(n.replace(",", "")) for n in re.findall(AMOUNT, row[1])]
        if len(amounts) != 7 or tuple(amounts) != EXPECTED_INCOME[percent]:
            return None
        income[percent] = dict(zip(range(1, 8), amounts))
    if not all(value in tail for value in ("월평균소득액은세전금액", "모두합산한금액", "1인가구는20%p")):
        return None
    asset_table = re.search(rf"총자산가액((?:{AMOUNT}원이하){{3}})자동차가액((?:{AMOUNT}원이하){{3}})", asset_page)
    if asset_table is None or "2023년3월28일이후출산한자녀" not in asset_page:
        return None
    assets = [int(n.replace(",", "")) for n in re.findall(AMOUNT, asset_table[1])]
    cars = [int(n.replace(",", "")) for n in re.findall(AMOUNT, asset_table[2])]
    if tuple(assets) != EXPECTED_ASSETS or tuple(cars) != EXPECTED_CARS:
        return None
    return dict(districts=districts, income=income, assets=assets, cars=cars,
                qualification_source=source(notice["pdf"], 3),
                rank_source=source(notice["pdf"], 4),
                income_source=source(notice["pdf"], 4),
                asset_source=source(notice["pdf"], 5), pdf_sha256=PDF_SHA256)


TYPES = {1: dict(label="1형", households=(1, 1), area_range=(0, 40), area_text="40㎡ 이하", who="1인 가구"),
         2: dict(label="2형", households=(2, 4), area_range=(40, 85), area_text="40㎡ 초과~85㎡ 이하", who="2~4인 가구"),
         3: dict(label="3형", households=(5, None), area_range=(85, 10**6), area_text="85㎡ 초과", who="5인 이상 가구")}


def recruitment_units(pages):
    """예비입주자 공고의 '모집지역 및 모집세대수' 표를 자치구 × 가구 유형 행으로 읽습니다.

    집이 아직 정해지지 않은 공고라 모집 단위가 비교 대상입니다. 표의 칸 합계가 하나라도 맞지 않으면 빈 목록을 돌려줍니다.
    """
    text = " ".join(pages)
    header = re.search(r"모집지역\s?및\s?모집세대수\s?:\s?총\s?(\d+)\s?세대\s?구분\s?계\s?"
                       r"1인\s?가구\s?\(1형\)\s?2\s?[~～∼]\s?4인\s?가구\s?\(2형\)\s?5인\s?가구\s?이상\s?\(3형\)", text)
    if not header:
        return []
    count = r"(\d+|-)"
    body = text[header.end():]
    total = re.search(rf"합계\s{count}\s{count}\s{count}\s{count}", body)
    if not total:
        return []
    num = lambda v: 0 if v == "-" else int(v)
    units, sums = [], [0, 0, 0, 0]
    for match in re.finditer(rf"([가-힣]+(?:구|시|군))\s{count}\s{count}\s{count}\s{count}", body[:total.start()]):
        values = [num(v) for v in match.groups()[1:]]
        if values[0] != sum(values[1:]):
            return []
        sums = [a + b for a, b in zip(sums, values)]
        units += [dict(district=match[1], kind=kind, count=n, **TYPES[kind])
                  for kind, n in zip((1, 2, 3), values[1:]) if n]
    if sums != [num(v) for v in total.groups()] or sums[0] != int(header[1]):
        return []
    # 유형별 면적은 공고문의 '공급유형별 공급주택' 문장이 있을 때만 붙입니다.
    flat = re.sub(r"\s+", "", text)
    if not all(v in flat for v in ("1인가구(1형):전용면적40㎡이하", "85㎡초과")):
        for unit in units:
            unit.update(area_range=None, area_text=None)
    return units
