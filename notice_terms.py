"""LH 모집공고에서 확인된 지원 조건과 주택형별 기본 임대조건."""
from collections import defaultdict
from io import BytesIO
import re

import pdfplumber
from saved_documents import page_label


def compact(value):
    return re.sub(r"\s+", "", value or "")


def amount(value):
    match = re.fullmatch(r"(\d+(?:,\d{3})*)(백만원|만원|원)", compact(value))
    if not match:
        return None
    return int(match[1].replace(",", "")) * {"백만원": 1000000, "만원": 10000, "원": 1}[match[2]]


def lease_terms(pages):
    """서로 다른 공고의 기준을 섞지 않고, 현재 읽은 원문에서만 채웁니다."""
    terms = {}
    for number, page in enumerate(pages, 1):
        body = compact(page.replace("|", " ") if hasattr(pages, "ranges") else page)
        if "전세보증금지원한도액" in body and "수도권(서울,경기,인천)" in body:
            support = re.search(r"단독형1인([\d,]+(?:백만원|만원|원))/호", body)
            if support:
                terms.setdefault("support", (amount(support[1]), number))
        family = re.search(r"전세금지원한도액(?:및대출(?:한도액)?)?구분수도권\(서울,경기,인천\)광역시.{0,32}?(?:지원한도액|기본)([\d,]+만원/호|\d+억(?:\d천)?(?:\d백)?만원)", body)
        if family:
            raw = family[1].removesuffix("/호")
            parts = re.fullmatch(r"(\d+)억(?:(\d)천)?(?:(\d)백)?만원", raw)
            value = (sum(int(n or 0)*scale for n, scale in zip(parts.groups(), (10**8,10**7,10**6)))
                     if parts else amount(raw))
            terms.setdefault("support", (value, number))
        if "기본임대조건(입주자부담)" in body:
            basic = re.search(r"기본임대조건\(입주자부담\)[-–]?임대보증금[:：]([\d,]+만원)", body)
            if basic:
                terms.setdefault("deposit", (amount(basic[1]), number))
            share = re.search(r"임대보증금[:：]지원한도액범위내전세보증금의(\d+(?:\.\d+)?%)", body)
            if share:
                terms.setdefault("share", (share[1], number))
            rate = re.search(r"월임대료\*?[:：][^■]{0,100}?연(\d+(?:\.\d+)?)~(\d+(?:\.\d+)?)%이자", body)
            if rate:
                terms.setdefault("rate", (f"{rate[1]}~{rate[2]}%", number))
            top = re.search(r"지원보증금규모4천만원이하4천만원초과[~∼]6천만원이하6천만원초과금리\(연이율\)[\d.]+%[\d.]+%(\d+(?:\.\d+)?)%",body)
            if top and rate and top[1] == rate[2]:
                terms.setdefault("over_60m_rate", (float(top[1]), number))
        area = re.search(r"(?:호당전용면적|국민주택규모\(전용면적)(\d+(?:\.\d+)?)㎡\)?이하", body)
        if area:
            terms.setdefault("area_limit", (float(area[1]), number))
        count = re.search(r"공급호수[:：]([\d,]+)호", body)
        if number <= 2 and count:
            terms.setdefault("count", (int(count[1].replace(",", "")), number))
    if hasattr(pages, "ranges"):
        return {key: (value, page_label(pages, page)) for key, (value, page) in terms.items()}
    return terms


def lease_example(terms):
    """수도권 한도와 같은 전세금, 추가 월세·우대 없이 최고 금리 구간에 해당하는 경우."""
    if "support" not in terms or "over_60m_rate" not in terms:
        return None
    total = terms["support"][0]
    if "share" in terms:
        deposit = round(total * float(terms["share"][0].rstrip("%")) / 100)
    elif "deposit" in terms:
        deposit = terms["deposit"][0]
    else:
        return None
    supported = total - deposit
    if supported > 60000000:
        return deposit, round(supported * terms["over_60m_rate"][0] / 1200)


def amounts(cell):
    if not cell:
        return []
    items = cell.split()
    if not all(re.fullmatch(r"\d+(?:,\d{3})*", item) for item in items):
        return []
    return [int(item.replace(",", "")) for item in items]


def areas(cell):
    if not cell:
        return []
    return [float(item) for item in cell.split() if re.fullmatch(r"\d+(?:\.\d+)?", item) and float(item) > 0]


def headers_match(rows, required):
    return all(any(compact(row[column]) == label for row in rows) for column, label in required.items())


def price_pairs(deposits, contracts, balances, rents, factor):
    columns = [amounts(value) for value in (deposits, contracts, balances, rents)]
    if len({len(col) for col in columns}) != 1:
        return []
    # 계·계약금·잔금 합계를 대조해 열·단위 오인식을 걸러냅니다.
    return [(deposit * factor, rent) for deposit, contract, balance, rent in zip(*columns)
            if deposit > 0 and deposit == contract + balance]


def happy_rows(rows, complex_name):
    if not headers_match(rows[:3], {0: "공급형별", 1: "공급대상", 3: "모집예비자수", 4: "주거전용",
                                    9: "계", 10: "계약금", 11: "잔금", 12: "월임대료(원)"}):
        return []
    unit_scale = {"임대보증금(원)": 1, "임대보증금(천원)": 1000}
    factor = unit_scale.get(compact(rows[1][9]))
    if factor is None:
        return []
    # 전용면적 셀이 여러 공급 대상을 가로질러 병합된 경우 주택형 범위만 알려 줍니다.
    by_type = defaultdict(list)
    for row in rows[3:]:
        if row[0]:
            kind = compact(row[0])
        elif not by_type:
            continue
        by_type[kind].append(row)
    terms = []
    for kind, group in by_type.items():
        if not re.fullmatch(r"\d{1,3}[A-Za-z0-9-]*", kind):
            continue
        shared_area = sorted(set(area for row in group for area in areas(row[4])))
        for row in group:
            target = " ".join((row[1] or "").split())
            if not target:
                continue
            own_area = areas(row[4])
            sizes = shared_area if any(other[4] is None for other in group) else own_area
            counts = amounts(row[3])
            count = counts[0] if len(counts) == 1 else None
            for deposit, rent in price_pairs(*row[9:13], factor):
                terms.append(dict(complex=complex_name, kind=kind, target=target,
                                  sizes=sizes, count=count, deposit=deposit, rent=rent))
    return terms


def national_supply(rows, variants):
    if not headers_match(rows[:2], {0: "단지명", 1: "주택형", 2: "주거전용", 9: "모집할예비자수"}):
        return
    complex_name = kind = ""
    for row in rows[2:]:
        if row[0]:
            complex_name, kind = compact(row[0]), ""
        kind = compact(row[1]) or kind
        sizes, counts = variants[(complex_name, kind)]
        sizes.update(areas(row[2]))
        counts.update(amounts(row[9]))


def national_rows(rows, variants):
    if not headers_match(rows[:4], {0: "단지명", 1: "주택형", 2: "계", 3: "계약금", 4: "잔금", 5: "월임대료(원)"}):
        return []
    factor = {"임대보증금(원)": 1, "임대보증금(천원)": 1000}.get(compact(rows[1][2]))
    if factor is None:
        return []
    terms = []
    complex_name = kind = ""
    for row in rows[4:]:
        if row[0]:
            complex_name, kind = compact(row[0]), ""
        kind = compact(row[1]) or kind
        if not complex_name or not re.fullmatch(r"\d{1,3}[A-Za-z0-9-]*", kind):
            continue
        sizes, counts = variants[(complex_name, kind)]
        for deposit, rent in price_pairs(*row[2:6], factor):
            terms.append(dict(complex=complex_name, kind=kind, target="", sizes=sorted(sizes),
                              count=next(iter(counts)) if len(counts) == 1 else None,
                              deposit=deposit, rent=rent))
    return terms


def pdf_housing_types(data, housing_type):
    """확인된 유형별 표의 기본 가격만 읽고 원문 쪽 번호를 남깁니다."""
    tables = []
    with pdfplumber.open(BytesIO(data)) as pdf:
        for number, page in enumerate(pdf.pages[:8], 1):
            previous_end = 0
            for table in sorted(page.find_tables(), key=lambda item: item.bbox[1]):
                rows = table.extract()
                if rows:
                    heading = ""
                    if housing_type == "행복주택" and previous_end < table.bbox[1]:
                        text = page.crop((0, previous_end, page.width, table.bbox[1])).extract_text() or ""
                        names = re.findall(r"^\s*[■□]\s*([^\n]+행복\s*주택)\s*$", text, re.MULTILINE)
                        heading = names[-1].strip() if names else ""
                    tables.append((number, heading, rows))
                previous_end = max(previous_end, table.bbox[3])
    variants = defaultdict(lambda: (set(), set()))
    if housing_type == "국민임대":
        for _, _, rows in tables:
            if len(rows[0]) >= 10:
                national_supply(rows, variants)
    result = []
    for number, heading, rows in tables:
        width = len(rows[0])
        if housing_type == "행복주택" and len(rows) > 3 and width >= 13:
            found = happy_rows(rows, heading)
        elif housing_type == "국민임대" and len(rows) > 4 and width >= 6:
            found = national_rows(rows, variants)
        else:
            continue
        result.extend(dict(item, page=number) for item in found)
    return result
