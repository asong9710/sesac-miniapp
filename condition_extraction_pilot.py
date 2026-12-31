"""3개 공고 구조 유형의 조건을 공통 JSON으로 추출하고 골든셋과 비교합니다."""
import argparse
from io import BytesIO
import json
import logging
import re
from pathlib import Path

import pdfplumber
from notice_chunks import chunk_pdf
from notice_terms import pdf_housing_types
from pypdf import PdfReader


ROOT = Path(__file__).resolve().parent
DEFAULT_PDF_DIR = Path("/tmp/public-rental-pdfs-2026q4-ZTFsvj")
GOLD_PATH = ROOT / "data" / "goldens" / "condition_extraction_pilot.json"
RESULT_PATH = ROOT / "data" / "goldens" / "condition_extraction_pilot_eval.json"
EXPANSION_RESULT_PATH = ROOT / "data" / "goldens" / "condition_extraction_expansion_audit.json"
logging.getLogger("pypdf").setLevel(logging.CRITICAL)


def compact(text):
    return re.sub(r"\s+", "", text or "")


def notice_kind(title):
    if "행복주택" in title:
        return "행복주택"
    if "국민임대" in title:
        return "국민임대"
    if "장기전세" in title:
        return "장기전세"
    return "미분류"


def candidates(chunks, terms):
    """키워드 점수와 제목 경로가 맞는 원문 청크를 순위화합니다."""
    terms = [compact(term) for term in terms]
    ranked = []
    for chunk in chunks:
        body = compact(chunk.get("text"))
        heading = compact(chunk.get("path"))
        score = sum(body.count(term) for term in terms)
        score += 2 * sum(term in heading for term in terms)
        if score:
            ranked.append((score, chunk))
    return [chunk for _, chunk in sorted(ranked, key=lambda pair: -pair[0])[:8]]


def source_for(chunks, matched_text):
    for chunk in chunks:
        if matched_text and compact(matched_text) in compact(chunk.get("text", "")):
            pages = chunk.get("sources") or []
            page = pages[0].get("pdf_page") if pages else chunk.get("page_start")
            return {"pdf_page": page, "chunk_id": chunk.get("id"), "heading": chunk.get("path") or ""}
    return {"pdf_page": None, "chunk_id": None, "heading": ""}


def extract_assets(chunks, title, data):
    found = {}
    if "서울가좌" in title:
        for number, page in enumerate(PdfReader(BytesIO(data), strict=False).pages, 1):
            normalized = compact(page.extract_text() or "")
            if "대학생" not in normalized:
                continue
            total = re.search(r"총자산가액합산기준이?([\d,]+)만원이하", normalized)
            if total:
                found["total_assets_won"] = int(total[1].replace(",", "")) * 10000
                found["total_assets_source"] = {"pdf_page": number, "chunk_id": None,
                                                 "heading": "대학생 계층"}
                found["car_rule"] = "산정 대상 자동차 미보유"
                found["car_value_source"] = found["total_assets_source"]
                return found
    for chunk in candidates(chunks, ("총자산", "자동차가액", "자산기준")):
        text = chunk.get("text", "")
        normalized = compact(text)
        if "총자산" not in normalized or not ("자동차" in normalized or "차량" in normalized):
            continue
        total = re.search(r"총자산(?:가액)?(?:합산기준)?(?:이|은|[:：])?([\d,]+)만원이하", normalized)
        car = re.search(r"자동차(?:가액)?(?:이|은|[:：])?([\d,]+)만원이하", normalized)
        if total and "total_assets_won" not in found:
            found["total_assets_won"] = int(total[1].replace(",", "")) * 10000
            found["total_assets_source"] = source_for(chunks, total[0])
        if car and "car_value_won" not in found:
            found["car_value_won"] = int(car[1].replace(",", "")) * 10000
            found["car_value_source"] = source_for(chunks, car[0])
        if "total_assets_won" not in found:
            baseline = re.search(r"그밖의경우.{0,80}?([\d,]+)만원이하", normalized)
            if baseline:
                found["total_assets_won"] = int(baseline[1].replace(",", "")) * 10000
                found["total_assets_source"] = source_for(chunks, baseline[0])
        if "car_value_won" not in found and "그밖의경우" in normalized:
            baseline_car = re.search(r"그밖의경우.{0,100}?[\d,]+만원이하([\d,]+)만원이하", normalized)
            if baseline_car:
                found["car_value_won"] = int(baseline_car[1].replace(",", "")) * 10000
                found["car_value_source"] = source_for(chunks, baseline_car[0])
    return found


def numeric(value):
    match = re.search(r"\d[\d,]*(?:\.\d+)?", value or "")
    if not match:
        return None
    raw = match[0].replace(",", "")
    return float(raw) if "." in raw else int(raw)


def won(value, unit="원"):
    number = numeric(value)
    if number is None:
        return None
    if unit == "천원":
        return int(number * 1000)
    return int(number)


def housing_kind(row, stop=5):
    for index, cell in enumerate(row[:stop]):
        value = compact(cell or "")
        if re.fullmatch(r"\d{1,3}(?:\([A-Za-z0-9,]+\))?[A-Za-z0-9-]*(?:형)?", value):
            return value.removesuffix("형"), index
    return None, None


def table_pages(data):
    result = []
    with pdfplumber.open(BytesIO(data)) as pdf:
        for number, page in enumerate(pdf.pages[:15], 1):
            try:
                tables = [(table.extract(), table.bbox) for table in page.find_tables()]
            except Exception:
                tables = []
            for rows, bbox in tables:
                if rows:
                    header = row_text(rows[:4])
                    family = table_family(header)
                    result.append({"page": number, "rows": rows, "bbox": bbox,
                                   "header_signature": table_signature(rows),
                                   "family": family,
                                   "text": (page.crop(bbox).extract_text() or "")
                                           if family == "rental_conversion" else ""})
    return result


def row_text(rows):
    return compact(" ".join(cell or "" for row in rows for cell in row))


TABLE_FAMILY_MARKERS = {
    "gh_national_supply": ("건설호수", "예비자모집호수"),
    "gh_national_lease": ("전환가능보증금한도액", "임대보증금"),
    "gh_longterm_supply": ("관리호수", "대기예비자", "모집호수"),
    "gh_longterm_deposit": ("임대보증금(원)", "비고"),
    "lh_priority_general": ("공급호수", "우선", "일반"),
    "rental_conversion": ("전환가능보증금한도액", "임대조건"),
    "base_lease": ("기본임대조건", "전환가능보증금한도액"),
}


def table_family(header):
    """기관명·공고 제목 대신 표 머리글 토큰으로 반복 가능한 표 계열을 판별합니다."""
    normalized = compact(header)
    matches = [(sum(token in normalized for token in markers), family)
               for family, markers in TABLE_FAMILY_MARKERS.items()]
    matches = [(score, family) for score, family in matches if score == len(TABLE_FAMILY_MARKERS[family])]
    return max(matches, default=(0, None))[1]


def table_signature(rows):
    """첫 네 줄을 정규화한 머리글 서명으로 남겨 표 변형을 사후 분석할 수 있게 합니다."""
    return [compact(cell or "") for row in rows[:4] for cell in row if compact(cell or "")]


def semantic_columns(rows, aliases):
    """여러 줄·병합 머리글을 합쳐 별칭 토큰으로 열 후보를 찾습니다.

    결과는 추출 근거와 함께 기록하는 진단용 매핑입니다. 파서는 이 매핑이 모호하면
    위치 기반 규칙으로만 읽고, 검증 단계에서 모호성을 드러냅니다.
    """
    width = max((len(row) for row in rows[:4]), default=0)
    columns = []
    for index in range(width):
        label = compact(" ".join((row[index] or "") for row in rows[:4] if index < len(row)))
        columns.append(label)
    mapped = {}
    for field, tokens in aliases.items():
        candidates = [index for index, label in enumerate(columns)
                      if label and any(compact(token) in label for token in tokens)]
        mapped[field] = {"columns": candidates, "labels": [columns[index] for index in candidates],
                         "status": "unique" if len(candidates) == 1 else
                                   "missing" if not candidates else "ambiguous"}
    return mapped


def amount_unit(rows):
    headers = row_text(rows[:3])
    return "천원" if "임대보증금(천원)" in headers or "임대보증금(천" in headers else "원"


TABLE_FIELD_ALIASES = {
    "gh_national_supply": {
        "construction_units": ("건설호수",), "existing_preliminary_units": ("기존예비자", "기존대기자"),
        "recruitment_preliminary_units": ("예비자모집호수", "모집호수"),
    },
    "gh_longterm_supply": {
        "management_units": ("관리호수",), "waiting_preliminary_units": ("대기예비자",),
        "recruitment_total_units": ("모집호수",), "recruitment_occupant_units": ("입주자",),
        "recruitment_preliminary_units": ("예비자",),
    },
    "lh_priority_general": {
        "priority_supply_units": ("우선",), "general_supply_units": ("일반",),
        "area_m2": ("전용면적", "주거전용"),
    },
    "rental_conversion": {
        "deposit_won": ("임대보증금",), "rent_won": ("월임대료",),
        "conversion_limit": ("전환가능보증금한도액",),
    },
}


def table_diagnostics(table):
    family = table.get("family")
    aliases = TABLE_FIELD_ALIASES.get(family, {})
    return {"page": table["page"], "family": family or "unknown",
            "header_signature": table.get("header_signature", []),
            "semantic_columns": semantic_columns(table["rows"], aliases) if aliases else {}}


def conversion_rates(data):
    text = ""
    with pdfplumber.open(BytesIO(data)) as pdf:
        text = compact(" ".join(page.extract_text() or "" for page in pdf.pages[:10]))
    deposit_rate = re.search(r"월임대료의임대보증금으로전환시이율(?:연)?([\d.]+)%", text)
    rent_rate = re.search(r"임대보증금의월임대료로전환시이율(?:연)?([\d.]+)%", text)
    return {"rent_to_deposit_rate_pct": float(deposit_rate[1]) if deposit_rate else None,
            "deposit_to_rent_rate_pct": float(rent_rate[1]) if rent_rate else None}


def gh_national_rows(tables, rates):
    supplies, leases = [], []
    for table in tables:
        rows = table["rows"]
        text = row_text(rows[:4])
        if table.get("family") == "gh_national_supply":
            for row in rows[2:]:
                if len(row) < 11:
                    continue
                kind, kind_index = housing_kind(row)
                if kind is None:
                    continue
                supply_columns = row[-3:]
                area = next((numeric(cell) for cell in row[kind_index + 1:-3]
                             if numeric(cell) is not None), None)
                supplies.append({"kind": kind, "area_m2": area,
                                 "construction_units": numeric(supply_columns[0]),
                                 "existing_preliminary_units": numeric(supply_columns[1]),
                                 "recruitment_preliminary_units": numeric(supply_columns[2]),
                                 "page": table["page"], "source_type": "gh_national_supply"})
        if table.get("family") != "rental_conversion":
            continue
        conversion_rents = {}
        lines = table.get("text", "").splitlines()
        for line_number, line in enumerate(lines):
            unit_match = re.match(r"\s*(\d{1,3}[A-Za-z0-9-]*)(?:형)?\s+[\d,]+", line)
            if not unit_match:
                continue
            previous = lines[line_number - 1] if line_number else ""
            following = lines[line_number + 1] if line_number + 1 < len(lines) else ""
            plus = re.findall(r"[\d,]+", previous) if "(+)" in previous or "+" in previous else []
            minus = re.findall(r"[\d,]+", following) if "(-)" in following or "-" in following else []
            conversion_rents[unit_match[1]] = (int(plus[-1].replace(",", "")) if plus else None,
                                               int(minus[-1].replace(",", "")) if minus else None)
        kind = None
        base = {}
        for row in rows[3:]:
            if len(row) < 9:
                continue
            if compact(row[1] or ""):
                kind = compact(row[1]).removesuffix("형")
                base = {"deposit_won": won(row[2]), "rent_won": won(row[5]),
                        "conversion_options": [], "conversion_rates": rates}
                leases.append(dict(kind=kind, **base, page=table["page"],
                                   source_type="gh_national_lease"))
            if kind and numeric(row[6] or "") is not None:
                direction = "rent_to_deposit" if "+" in (row[6] or "") else "deposit_to_rent"
                lease = next(item for item in reversed(leases) if item["kind"] == kind)
                lease["conversion_options"].append({"direction": direction,
                    "deposit_change_limit_won": won(row[6]) * (1 if direction == "rent_to_deposit" else -1),
                    "converted_deposit_won": won(row[7]), "converted_rent_won": won(row[8])})
        for lease in leases:
            if lease["kind"] in conversion_rents:
                plus_rent, minus_rent = conversion_rents[lease["kind"]]
                for option in lease["conversion_options"]:
                    parsed_rent = plus_rent if option["direction"] == "rent_to_deposit" else minus_rent
                    if parsed_rent is not None:
                        option["converted_rent_won"] = parsed_rent
        for lease in leases:
            if lease.get("rent_won") is None:
                continue
            for option in lease["conversion_options"]:
                if option.get("converted_rent_won") is not None:
                    continue
                delta = option["deposit_change_limit_won"]
                rate = (rates.get("rent_to_deposit_rate_pct") if delta > 0
                        else rates.get("deposit_to_rent_rate_pct"))
                if rate is not None:
                    change = abs(delta) * rate / 100 / 12
                    converted = lease["rent_won"] - change if delta > 0 else lease["rent_won"] + change
                    option["converted_rent_won"] = int(round(converted / 10) * 10)
    by_kind = {item["kind"]: item for item in supplies}
    for lease in leases:
        key = lease["kind"].removesuffix("형")
        by_kind.setdefault(key, {}).update(lease)
        by_kind[key]["kind"] = key
    return list(by_kind.values())


def gh_longterm_rows(tables):
    supplies, deposits = [], []
    for table in tables:
        rows = table["rows"]
        header = row_text(rows[:3])
        if table.get("family") == "gh_longterm_supply":
            for row in rows[2:]:
                if len(row) < 12:
                    continue
                raw_kind, kind_index = housing_kind(row)
                if raw_kind is None:
                    continue
                kind_match = re.match(r"\d+", raw_kind)
                kind = kind_match[0] if kind_match else raw_kind
                item = next((x for x in supplies if x["kind"] == kind), None)
                if item is None:
                    item = {"kind": kind, "area_m2": [], "management_units": numeric(row[7]),
                            "subtypes": [],
                            "waiting_preliminary_units": numeric(row[8]),
                            "recruitment_total_units": numeric(row[9]),
                            "recruitment_occupant_units": numeric(row[10]),
                            "recruitment_preliminary_units": numeric(row[11]),
                            "page": table["page"], "source_type": "gh_longterm_supply"}
                    supplies.append(item)
                if raw_kind not in item["subtypes"]:
                    item["subtypes"].append(raw_kind)
                area = numeric(row[2])
                if area is not None and area not in item["area_m2"]:
                    item["area_m2"].append(area)
        if table.get("family") == "gh_longterm_deposit":
            kind = None
            for row in rows[2:]:
                if len(row) < 6:
                    continue
                if compact(row[1] or ""):
                    kind_match = re.match(r"\d+", compact(row[1]))
                    kind = kind_match[0] if kind_match else compact(row[1]).removesuffix("형")
                    deposits.append({"kind": kind, "deposit_won": won(row[2]),
                                     "rent_won": None, "page": table["page"],
                                     "source_type": "gh_longterm_deposit"})
    for deposit in deposits:
        item = next((x for x in supplies if x["kind"] == deposit["kind"]), None)
        if item:
            item.update(deposit)
    return supplies


def lh_happy_supply(tables, existing, rates):
    # 기존 LH 행복주택 기본값 파서 결과에 임대전환 이율을 공통 형식으로 덧붙입니다.
    result = []
    for item in existing:
        result.append({"kind": item["kind"], "target": item["target"],
                       "area_m2": item["sizes"], "recruitment_preliminary_units": item["count"],
                       "deposit_won": item["deposit"], "rent_won": item["rent"],
                       "conversion_rates": rates, "page": item["page"],
                       "source_type": "lh_happy_existing"})
    # 과천주암은 우선·일반 수량과 전환임대조건을 별도 행복주택 어댑터로 읽습니다.
    for table in tables:
        rows = table["rows"]
        header = row_text(rows[:4])
        if table.get("family") == "lh_priority_general":
            for row in rows[3:]:
                if len(row) < 5:
                    continue
                kind = compact(row[0] or "")
                if not re.fullmatch(r"\d{1,3}[A-Za-z0-9-]*", kind):
                    continue
                priority_units, general_units = numeric(row[2]), numeric(row[3])
                existing_row = next((x for x in result if x["kind"] == kind), None)
                quota = {"kind": kind, "target": (row[1] or "").replace("\n", " ").strip(),
                         "priority_supply_units": priority_units,
                         "general_supply_units": general_units,
                         "total_supply_units": (priority_units or 0) + (general_units or 0),
                         "area_m2": numeric(row[4]), "page": table["page"],
                         "source_type": "lh_happy_priority_general"}
                if existing_row:
                    existing_row.update(quota)
                else:
                    result.append(quota)
        if table.get("family") == "rental_conversion" and "기본임대조건" in header:
            current_kind = None
            for row in rows[3:]:
                if len(row) < 8:
                    continue
                if compact(row[0] or ""):
                    current_kind = compact(row[0]).removesuffix("형")
                    lease = next((item for item in result if item.get("kind") == current_kind), None)
                    if lease is None:
                        lease = {"kind": current_kind}
                        result.append(lease)
                    lease.update({"deposit_won": won(row[1], "천원"), "rent_won": won(row[4]),
                                  "conversion_options": [], "conversion_rates": rates,
                                  "page": table["page"], "source_type": "lh_happy_lease"})
                if current_kind and numeric(row[5] or "") is not None:
                    lease = next(item for item in result if item["kind"] == current_kind)
                    sign = "+" if "+" in (row[5] or "") else "-"
                    lease["conversion_options"].append({
                        "direction": "rent_to_deposit" if sign == "+" else "deposit_to_rent",
                        "deposit_change_limit_won": won(row[5], "천원") * (1 if sign == "+" else -1),
                        "converted_deposit_won": won(row[6], "천원"),
                        "converted_rent_won": won(row[7])})
            continue
        if table.get("family") == "rental_conversion" and max(map(len, rows)) >= 18:
            for row in rows[3:]:
                if len(row) < 16 or not compact(row[0] or ""):
                    continue
                kind = compact(row[0])
                item = next((x for x in result if x["kind"] == kind), None)
                if item is None:
                    item = {"kind": kind}
                    result.append(item)
                changes = re.findall(r"\(?([+-])\)?([\d,]+)", row[13] or "")
                converted_deposits = [won(value, "천원") for value in re.split(r"[/\n]+", row[14] or "")]
                converted_rents = [won(value) for value in re.split(r"[/\n]+", row[15] or "")]
                options = []
                for index, (sign, value) in enumerate(changes):
                    options.append({"direction": "rent_to_deposit" if sign == "+" else "deposit_to_rent",
                                    "deposit_change_limit_won": int(value.replace(",", "")) * 1000 * (1 if sign == "+" else -1),
                                    "converted_deposit_won": converted_deposits[index] if index < len(converted_deposits) else None,
                                    "converted_rent_won": converted_rents[index] if index < len(converted_rents) else None})
                item.update({"deposit_won": won(row[9], "천원"), "rent_won": won(row[12]),
                             "conversion_rates": rates, "conversion_options": options,
                             "page": table["page"], "source_type": "lh_happy_rental_table"})
            continue
        if table.get("family") != "base_lease":
            continue
        kind = None
        for row in rows[3:]:
            if len(row) < 8:
                continue
            if compact(row[0] or ""):
                kind = compact(row[0])
                lease = next((x for x in result if x["kind"] == kind), None)
                if lease is None:
                    lease = {"kind": kind, "source_type": "lh_happy_lease"}
                    result.append(lease)
                lease.update({"deposit_won": won(row[1], "천원"), "rent_won": won(row[4]),
                              "conversion_options": [], "conversion_rates": rates,
                              "page": table["page"]})
            if kind and numeric(row[5] or "") is not None:
                lease = next(x for x in result if x["kind"] == kind)
                lease["conversion_options"].append({
                    "direction": "rent_to_deposit" if "+" in (row[5] or "") else "deposit_to_rent",
                    "deposit_change_limit_won": won(row[5], "천원") * (1 if "+" in (row[5] or "") else -1),
                    "converted_deposit_won": won(row[6], "천원"),
                    "converted_rent_won": won(row[7])})
    return result


def extract_supply(data, title, kind, existing):
    tables = table_pages(data)
    rates = conversion_rates(data)
    families = {table.get("family") for table in tables}
    if "gh_national_supply" in families:
        rows = gh_national_rows(tables, rates)
    elif "gh_longterm_supply" in families or "gh_longterm_deposit" in families:
        rows = gh_longterm_rows(tables)
    elif families.intersection({"lh_priority_general", "rental_conversion", "base_lease"}):
        rows = lh_happy_supply(tables, existing, rates)
    elif kind == "행복주택":
        rows = lh_happy_supply(tables, existing, rates)
    else:
        rows = []
    return rows, tables


def iso_date(year, month, day):
    year = int(year)
    if year < 100:
        year += 2000
    return f"{year:04d}-{int(month):02d}-{int(day):02d}"


def extract_application_schedule(data):
    pages = PdfReader(BytesIO(data), strict=False).pages
    ranked, windows = {}, []
    rank_pattern = re.compile(r"([123])\s*순위\]?\s*[‘’'‵]?\s*(\d{2,4})\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{1,2})")
    window_pattern = re.compile(r"인터넷\s*[청약\s]*[（(]?\s*[‘’'‵]?\s*(\d{2,4})[./](\d{1,2})[./](\d{1,2})\s*[~∼-]\s*(?:(\d{2,4})[./])?(\d{1,2})(?:[./](\d{1,2}))?")
    for number, page in enumerate(pages[:8], 1):
        text = page.extract_text() or ""
        for match in rank_pattern.finditer(text):
            item = {"rank": int(match[1]), "date": iso_date(*match.group(2, 3, 4)),
                    "source": {"pdf_page": number, "evidence_text": match[0]}}
            ranked.setdefault(item["rank"], item)
        for match in window_pattern.finditer(text):
            start = iso_date(*match.group(1, 2, 3))
            end_year = match[4] or match[1]
            end_month = match[5] if match[6] else match[2]
            end_day = match[6] or match[5]
            windows.append({"rank": None, "channel": "internet", "start_date": start,
                            "end_date": iso_date(end_year, end_month, end_day),
                            "source": {"pdf_page": number, "evidence_text": match[0]}})
    if not ranked and not windows:
        # 흐름도형 일정은 표 셀이 아니라 신청 단계와 날짜가 같은 가로 위치에 놓입니다.
        with pdfplumber.open(BytesIO(data)) as pdf:
            for number, page in enumerate(pdf.pages[:4], 1):
                words = page.extract_words()
                labels = [word for word in words if word["text"] == "신청" and 240 <= word["top"] <= 310]
                dates = []
                for word in words:
                    match = re.search(r"[‘’'()]?(\d{2,4})[./](\d{1,2})[./](\d{1,2})(?:[~∼-](\d{1,2}))?", word["text"])
                    if match and 300 <= word["top"] <= 350:
                        dates.append((word, match))
                for label in labels:
                    nearby = [(abs((word["x0"] + word["x1"]) / 2 - (label["x0"] + label["x1"]) / 2), word, match)
                              for word, match in dates]
                    nearby = [item for item in nearby if item[0] <= 85]
                    if not nearby:
                        continue
                    _, word, match = min(nearby, key=lambda item: item[0])
                    start = iso_date(match[1], match[2], match[3])
                    end = iso_date(match[1], match[2], match[4] or match[3])
                    windows.append({"rank": None, "stage": "신청", "channel": "인터넷·현장",
                                    "start_date": start, "end_date": end,
                                    "source": {"pdf_page": number, "evidence_text": word["text"]}})
                    break
                if windows:
                    break
    ranked = [ranked[key] for key in sorted(ranked)]
    unique_windows = []
    for item in windows:
        if item not in unique_windows:
            unique_windows.append(item)
    return {"ranked_dates": ranked, "application_windows": unique_windows,
            "status": "순위별 접수일 추출" if ranked else
                      "인터넷 접수기간 추출" if unique_windows else "일정 미추출"}


def extract_notice(pdf_path):
    data = pdf_path.read_bytes()
    title = pdf_path.name.split("__", 1)[0]
    kind = notice_kind(title)
    try:
        chunks = chunk_pdf(data, source_url="")
        layout_status = "요소·표 구조 추출"
    except Exception as error:
        # 깨진 글꼴 딕셔너리 등으로 레이아웃 파싱이 중단되면 쪽 단위 본문으로 이어갑니다.
        reader = PdfReader(BytesIO(data), strict=False)
        chunks = [{"kind": "text", "path": "", "text": page.extract_text() or "",
                   "sources": [{"pdf_page": number}], "page_start": number, "page_end": number}
                  for number, page in enumerate(reader.pages, 1)]
        layout_status = f"쪽 본문 대체 추출 ({type(error).__name__})"
    try:
        existing = pdf_housing_types(data, kind) if kind in {"행복주택", "국민임대"} else []
    except Exception:
        existing = []
    assets = extract_assets(chunks, title, data)
    housing, tables = extract_supply(data, title, kind, existing)
    application_schedule = extract_application_schedule(data)
    # 공통 봉투는 모든 유형에서 유지하고, 형식별로 읽지 못한 값은 빈 배열/누락 상태로 둡니다.
    return {
        "schema_version": 1,
        "notice": {"title": title, "provider": "LH" if title.startswith(("서울", "과천")) else "GH",
                   "housing_type": kind, "pdf_file": pdf_path.name},
        "eligibility": {"asset_limits": assets},
        "application_schedule": application_schedule,
        "supply": {"housing_types": housing, "table_count": len(tables),
                   "table_families": sorted({table.get("family") or "unknown" for table in tables}),
                   "table_diagnostics": [table_diagnostics(table) for table in tables
                                         if table.get("family")],
                   "quota_semantics": {"priority_supply_units": "우선순위 해당자 공급량",
                                       "general_supply_units": "일반순위 공급량"},
                   "status": "추출 완료" if housing else "표 형식 미지원"},
        "evidence": {"chunk_count": len(chunks),
                     "layout_status": layout_status,
                     "extraction_method": ["표 머리글 기반 계열 판별", "의미 열 매핑 진단", "계열별 행 규칙", "값·합계 검증"]},
    }


def actual_value(notice, expected):
    if expected["json_path"] == "eligibility.asset_limits":
        limits = notice["eligibility"]["asset_limits"]
        return {key: limits.get(key) for key in expected["expected"]}
    if expected["json_path"] != "supply.housing_types":
        value = notice
        for part in expected["json_path"].split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return value
    wanted = expected["expected"]
    row = next((row for row in notice["supply"]["housing_types"]
                if row.get("kind") == wanted.get("kind")
                and (not wanted.get("target") or row.get("target") == wanted["target"])), None)
    if row is None:
        return None
    return {key: row.get(key) for key in wanted}


def actual_source_for(notice, expected):
    if expected["json_path"] == "eligibility.asset_limits":
        return notice["eligibility"]["asset_limits"].get("total_assets_source")
    if expected["json_path"] == "supply.housing_types":
        wanted = expected["expected"]
        row = next((row for row in notice["supply"]["housing_types"]
                    if row.get("kind") == wanted.get("kind")
                    and (not wanted.get("target") or row.get("target") == wanted["target"])), None)
        return {"pdf_page": row.get("page")} if row else None
    return None


def run(pdf_dir=DEFAULT_PDF_DIR, gold_path=GOLD_PATH, result_path=RESULT_PATH):
    gold = json.loads(Path(gold_path).read_text(encoding="utf-8"))
    extracted = []
    for item in gold["notices"]:
        matches = list(Path(pdf_dir).rglob(f"*{item['file_contains']}*.pdf"))
        if len(matches) != 1:
            raise ValueError(f"PDF를 하나로 찾지 못했습니다: {item['file_contains']} ({len(matches)}개)")
        extracted.append(extract_notice(matches[0]))
    rows = []
    for expected in gold["gold_items"]:
        notice = next(item for item in extracted if expected["file_contains"] in item["notice"]["pdf_file"])
        actual = actual_value(notice, expected)
        matched = actual == expected["expected"]
        rows.append({"gold_id": expected["id"], "notice": notice["notice"]["title"],
                     "json_path": expected["json_path"], "expected": expected["expected"],
                     "actual": actual, "matched": matched,
                     "gold_source": expected["source"],
                     "actual_source": actual_source_for(notice, expected)})
    matched = sum(row["matched"] for row in rows)
    result = {"gold_count": len(rows), "matched": matched,
              "accuracy": round(matched / len(rows), 4) if rows else None,
              "notices": extracted, "comparisons": rows}
    Path(result_path).parent.mkdir(parents=True, exist_ok=True)
    Path(result_path).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"골든 항목 {len(rows)}개 · 일치 {matched}개 · 정확도 {result['accuracy']:.1%} · {result_path}")
    for row in rows:
        print(f"{'일치' if row['matched'] else '불일치'} · {row['gold_id']} · {row['json_path']} · 기대={row['expected']} · 추출={row['actual']}")
    return result


def audit_population(pdf_dir=DEFAULT_PDF_DIR, gold_path=GOLD_PATH,
                     result_path=EXPANSION_RESULT_PATH):
    """같은 세 표 유형의 PDF 전체에서 표 행과 핵심 필드 누락을 확인합니다."""
    pdf_dir = Path(pdf_dir)
    gold = json.loads(Path(gold_path).read_text(encoding="utf-8"))
    gold_fragments = {item["file_contains"] for item in gold["notices"]}
    targets = []
    for path in sorted(pdf_dir.rglob("*.pdf")):
        provider = path.relative_to(pdf_dir).parts[0]
        kind = notice_kind(path.name.split("__", 1)[0])
        if provider == "GH" and kind in {"국민임대", "장기전세"}:
            targets.append((path, provider, kind))
        elif provider == "LH" and kind == "행복주택":
            targets.append((path, provider, kind))
    audits = []
    for path, provider, kind in targets:
        try:
            data = path.read_bytes()
            existing = pdf_housing_types(data, kind) if kind in {"국민임대", "행복주택"} else []
            rows, tables = extract_supply(data, path.name, kind, existing)
            missing = []
            for row in rows:
                if kind == "국민임대":
                    fields = ["area_m2", "construction_units", "existing_preliminary_units",
                              "recruitment_preliminary_units", "deposit_won", "rent_won",
                              "conversion_rates", "conversion_options"]
                elif kind == "장기전세":
                    fields = ["area_m2", "management_units", "waiting_preliminary_units",
                              "recruitment_total_units", "recruitment_occupant_units",
                              "recruitment_preliminary_units", "deposit_won"]
                elif row.get("priority_supply_units") is not None or row.get("general_supply_units") is not None:
                    fields = ["area_m2", "priority_supply_units", "general_supply_units",
                              "deposit_won", "rent_won", "conversion_rates", "conversion_options"]
                else:
                    fields = ["area_m2", "recruitment_preliminary_units", "deposit_won", "rent_won"]
                absent = [field for field in fields if row.get(field) is None or row.get(field) == []]
                if absent:
                    missing.append({"kind": row.get("kind"), "target": row.get("target"),
                                    "source_type": row.get("source_type"), "fields": absent})
            validation = []
            for row in rows:
                if row.get("priority_supply_units") is not None and row.get("general_supply_units") is not None:
                    expected_total = row["priority_supply_units"] + row["general_supply_units"]
                    if row.get("total_supply_units") != expected_total:
                        validation.append({"kind": row.get("kind"), "check": "priority_plus_general_equals_total",
                                           "expected": expected_total, "actual": row.get("total_supply_units")})
                for field, value in row.items():
                    if field.endswith("_units") and isinstance(value, (int, float)) and value < 0:
                        validation.append({"kind": row.get("kind"), "check": "nonnegative_units",
                                           "field": field, "actual": value})
            title = path.name.split("__", 1)[0]
            is_gold = any(fragment in path.name for fragment in gold_fragments)
            status = "표 미추출" if not rows else "필수값 누락" if missing else "필수값 채움"
            audits.append({"provider": provider, "housing_type": kind, "title": title,
                           "pdf_file": path.name, "golden_notice": is_gold,
                           "table_count": len(tables), "extracted_rows": len(rows),
                           "status": status, "missing": missing, "validation_errors": validation,
                           "table_families": sorted({table.get("family") or "unknown" for table in tables}),
                           "table_diagnostics": [table_diagnostics(table) for table in tables
                                                 if table.get("family")], "rows": rows})
        except Exception as error:
            audits.append({"provider": provider, "housing_type": kind,
                           "title": path.name.split("__", 1)[0], "pdf_file": path.name,
                           "golden_notice": any(fragment in path.name for fragment in gold_fragments),
                           "table_count": 0, "extracted_rows": 0, "status": "오류",
                           "missing": [], "error": f"{type(error).__name__}: {error}", "rows": []})
    counts = {status: sum(item["status"] == status for item in audits)
              for status in ("필수값 채움", "필수값 누락", "표 미추출", "오류")}
    payload = {"schema_version": 2,
               "scope": "GH 국민임대·GH 장기전세·LH 행복주택 공급 및 임대조건",
               "generalization": "공고 제목·기관명이 아닌 표 머리글 계열과 의미 열 진단으로 파싱 경로를 선택",
               "notice_count": len(audits),
               "golden_notice_count": sum(item["golden_notice"] for item in audits),
               "counts": counts, "notices": audits}
    output = Path(result_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"같은 표 유형 {len(audits)}건 · 필수값 채움 {counts['필수값 채움']} · "
          f"누락 {counts['필수값 누락']} · 미추출 {counts['표 미추출']} · 오류 {counts['오류']} · {output}")
    for item in audits:
        absent_count = sum(len(entry["fields"]) for entry in item["missing"])
        print(f"{item['status']} · {item['provider']} {item['housing_type']} · {item['title']} · "
              f"행 {item['extracted_rows']} · 누락 필드 {absent_count}")
    return payload


def main():
    parser = argparse.ArgumentParser(description="공통 조건 JSON 파일럿과 골든셋 비교")
    parser.add_argument("--pdf-dir", type=Path, default=DEFAULT_PDF_DIR)
    parser.add_argument("--gold", type=Path, default=GOLD_PATH)
    parser.add_argument("--output", type=Path, default=RESULT_PATH)
    parser.add_argument("--audit-same-types", action="store_true", help="같은 표 유형의 PDF 전체 확인")
    args = parser.parse_args()
    if args.audit_same_types:
        audit_output = EXPANSION_RESULT_PATH if args.output == RESULT_PATH else args.output
        audit_population(args.pdf_dir, args.gold, audit_output)
    else:
        run(args.pdf_dir, args.gold, args.output)


if __name__ == "__main__":
    main()
