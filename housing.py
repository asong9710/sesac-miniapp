"""마이홈 공고 및 LH 원문·공급목록 읽기."""
from functools import lru_cache
from hashlib import sha256
from time import monotonic
from html.parser import HTMLParser
from io import BytesIO
import os
import re
from general_purchase import recruitment_units
from urllib.parse import quote, urljoin, urlparse

import requests
from openpyxl import load_workbook
from pypdf import PdfReader

from notice_terms import compact, lease_terms, pdf_housing_types
from web_retry import send

MYHOME_API_URL = "https://apis.data.go.kr/1613000/HWSPR02/rsdtRcritNtcList"
LH_OFFICIAL_HOST = "apply.lh.or.kr"
LH_PAGE_MAX_BYTES = 2 * 1024 * 1024
LH_XLSX_MAX_BYTES = 15 * 1024 * 1024

def collect_announcements(value):
    records = []
    if isinstance(value, dict):
        if value.get("pblancNm"):
            records.append(value)
        else:
            for nested_value in value.values():
                records.extend(collect_announcements(nested_value))
    elif isinstance(value, list):
        for nested_value in value:
            records.extend(collect_announcements(nested_value))
    return records


def exclude_superseded_announcements(records):
    """정정공고가 beforePblancId로 가리키는 이전 공고를 제외합니다."""
    superseded_ids = {
        str(record.get("beforePblancId") or "").strip()
        for record in records
        if str(record.get("beforePblancId") or "").strip()
    }
    return [
        record
        for record in records
        if str(record.get("pblancId") or "").strip() not in superseded_ids
    ]


def group_announcements(records):
    grouped = {}
    for record in records:
        provider = record.get("suplyInsttNm") or "공급기관 미제공"
        title = record.get("pblancNm") or "공고명 미제공"
        notice_id = record.get("pblancId") or record.get("pblancNo")
        if notice_id:
            group_key = f"{provider}:{notice_id}"
        else:
            group_key = "|".join(
                [
                    str(provider),
                    str(title),
                    str(record.get("rcritPblancDe") or ""),
                    str(record.get("url") or record.get("pcUrl") or ""),
                ]
            )

        province = str(record.get("brtcNm") or "").strip()
        district_text = str(record.get("signguNm") or "").strip()
        if province and district_text.startswith(province):
            district_text = district_text[len(province):].strip()
        districts = [
            district.strip()
            for district in re.split(r"[,，、·]", district_text)
            if district.strip()
        ]
        location_region = " ".join(part for part in [province, " · ".join(districts)] if part)
        location = {
            "province": province,
            "districts": districts,
            "region": location_region,
            "address": record.get("fullAdres") or "",
            "housing_name": record.get("hsmpNm") or "",
            "area": record.get("exclusive_area") or record.get("prvuseAr") or "",
            "house_sn": record.get("houseSn"),
            "household_count": record.get("sumSuplyCo") or "",
            "deposit": record.get("rentGtn", ""),
            "monthly_rent": record.get("mtRntchrg", ""),
            "start_date": record.get("beginDe") or "",
            "end_date": record.get("endDe") or "",
        }
        if group_key not in grouped:
            compact_title = re.sub(r"\s+", "", str(title))
            supply_target = ("신혼·신생아" if any(word in compact_title for word in ("신혼", "신생아")) else
                             "다자녀" if "다자녀" in compact_title else
                             "청년" if "청년" in compact_title else
                             "고령자" if "고령자" in compact_title else None)
            grouped[group_key] = {
                "notice_id": group_key,
                "title": title,
                "supply_target": supply_target,
                "provider": provider,
                "housing_type": record.get("suplyTyNm") or "주택 유형 미제공",
                "house_type": record.get("houseTyNm") or "세부 유형 미제공",
                "region": "",
                "regions": [],
                "locations": [],
                "address": record.get("fullAdres") or "",
                "winner_date": record.get("przwnerPresnatnDe") or "",
                "apply_method": record.get("rceptMthdNm") or record.get("rceptMthd") or record.get("applyMethod") or None,
                "announcement_date": record.get("rcritPblancDe") or "",
                "start_date": record.get("beginDe") or "",
                "end_date": record.get("endDe") or "",
                "household_count": record.get("sumSuplyCo") or "",
                "deposit": location["deposit"],
                "monthly_rent": location["monthly_rent"],
                "notice_url": record.get("url") or record.get("pcUrl") or record.get("mobileUrl") or "",
                "source": "국토교통부 마이홈포털 공공주택 모집공고 조회 API",
            }

        grouped_item = grouped[group_key]
        if location_region and location_region not in grouped_item["regions"]:
            grouped_item["regions"].append(location_region)
        if location not in grouped_item["locations"]:
            grouped_item["locations"].append(location)

    for item in grouped.values():
        item["region"] = " · ".join(item["regions"]) or "지역 확인 필요"
    return list(grouped.values())

def _meta(data, key):
    if isinstance(data, dict):
        if key in data:
            return data[key]
        for child in data.values():
            value = _meta(child, key)
            if value is not None:
                return value
    return None


def fetch_records(region):
    code = {"서울": "11", "경기": "41"}[region]
    key = os.getenv("MYHOME_API_KEY", "").strip()
    if not key:
        return [], "공고 조회 연결을 설정한 뒤 다시 시도해 주세요."
    rows, seen = [], set()
    for page in range(1, 101):
        try:
            response = send(requests.get, MYHOME_API_URL, params={
                "serviceKey": key, "brtcCode": code, "numOfRows": 100,
                "pageNo": page, "_type": "json",
            }, timeout=12)
            response.raise_for_status()
            data = response.json()
            result = str(_meta(data, "resultCode") or "00")
            if result not in ("00", "0", "000", "0000", "03"):
                raise ValueError
            batch = collect_announcements(data)
            total = int(_meta(data, "totalCount") or 0)
            if not batch:
                if len(rows) < total:
                    raise ValueError
                return rows, None
            signature = hash(repr(batch))
            if signature in seen:
                return rows, f"{region}에서 같은 페이지가 반복돼 조회한 공고만 표시합니다."
            seen.add(signature)
            rows.extend(batch)
            if total and len(rows) >= total:
                return rows, None
        except (requests.RequestException, ValueError, TypeError):
            return rows, f"{region} 공고를 모두 가져오지 못했습니다. 잠시 후 다시 검색해 주세요."
    return rows, f"{region} 조회 한도에 도달해 일부 공고만 표시합니다."


def fetch_myhome_announcements(regions):
    records, issues = [], []
    for region in regions:
        items, issue = fetch_records(region)
        records.extend(items)
        if issue:
            issues.append(issue)
    return group_announcements(exclude_superseded_announcements(records)), issues


class _LHAttachmentParser(HTMLParser):
    """공식 공고 페이지에서 공급주택목록 XLSX와 PDF 첨부 정보를 찾습니다."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.attachments = []
        self._anchor = None

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            self._anchor = {"href": dict(attrs).get("href", ""), "text": []}

    def handle_data(self, data):
        if self._anchor is not None:
            self._anchor["text"].append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._anchor is not None:
            name = " ".join(self._anchor["text"]).strip()
            href = self._anchor["href"]
            extension_match = re.search(r"\.(xlsx|pdf)$", name, re.IGNORECASE)
            if extension_match and (_is_house_list(name) or ("공고" in name and name.lower().endswith(".pdf"))):
                match = re.search(r"fileDownLoad\s*\(\s*['\"]([A-Za-z0-9_-]{1,64})['\"]\s*\)", href)
                if not match:
                    match = re.search(r"(?:[?&])fileid=([A-Za-z0-9_-]{1,64})(?:[&#]|$)", href)
                if match:
                    self.attachments.append({
                        "name": name,
                        "file_id": match.group(1),
                        "extension": extension_match.group(1).lower(),
                    })
            self._anchor = None


def _extract_lh_supply_pdf_rows(pdf_bytes, announcement):
    """지원하는 LH 공급목록 PDF의 좌표 표를 세대 행으로 변환합니다."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(pdf_bytes), strict=False)
        if reader.is_encrypted or not reader.pages:
            return []

        page_fragments = []
        has_table_header = False
        for page in reader.pages:
            fragments = []

            def collect_fragment(text, _cm, tm, _font, _font_size):
                value = re.sub(r"\s+", " ", str(text or "")).strip()
                if value:
                    fragments.append((float(tm[4]), float(tm[5]), value))

            page_text = page.extract_text(visitor_text=collect_fragment) or ""
            normalized_page = _normalized_header(page_text)
            required_labels = (
                "순번", "지역본부", "주소", "동", "호", "전용면적", "주거공용면적",
                "면적계", "방수", "층수", "주택유형", "임대보증금", "월임대료",
            )
            expected_header_x = {
                "지역본부": (46.8,), "지역": (154.5,), "주소": (261.4,), "동": (331.5,), "호": (349.6,),
                "주택유형": (672.9,), "전용": (528.7,), "주거공용": (553.1,), "면적계": (586.5,),
                "방수": (613.7,), "층수": (632.3,), "승강기": (649.4,),
                "임대보증금": (703.1, 765.1), "월임대료": (737.0, 799.1),
                "청년1순위": (716.9,), "청년2순위,3순위": (769.2,),
            }
            normalized_fragments = [(_normalized_header(value), x, y) for x, y, value in fragments]
            header_coordinates_valid = all(
                any(text == label and abs(x - expected_x) <= 15
                    for text, x, _y in normalized_fragments)
                for label, expected_positions in expected_header_x.items()
                for expected_x in expected_positions
            )
            page_has_header = all(label in normalized_page for label in required_labels) and header_coordinates_valid
            page_has_header_text = all(label in normalized_page for label in required_labels)
            if page_has_header_text and not page_has_header:
                return []
            if page_has_header:
                has_table_header = True
            header_serial_y = max(
                (y for text, x, y in normalized_fragments if text == "순번" and x < 35),
                default=None,
            )
            page_fragments.append((fragments, page_has_header, header_serial_y))

        if not has_table_header:
            return []

        fields = (
            "serial", "regional_office", "local_government", "supply_category", "address", "building",
            "unit", "housing_name", "viewing_schedule", "supply_type", "gender_use", "exclusive_area",
            "common_area", "total_area", "room_count", "floor", "elevator", "housing_type",
            "api_deposit", "api_monthly_rent", "rank1_deposit", "rank1_monthly_rent",
            "rank1_max_deposit", "rank1_max_monthly_rent", "rank23_deposit", "rank23_monthly_rent",
            "rank23_max_deposit", "rank23_max_monthly_rent",
        )
        # 관리부서는 상세 표에 쓰지 않고, 나머지 열은 확인한 LH 표의 좌표로 대응합니다.
        column_ranges = (
            (32, 68, "regional_office"), (137, 172, "local_government"),
            (172, 208, "supply_category"), (208, 329, "address"), (329, 340, "building"),
            (340, 363, "unit"), (363, 390, "housing_name"), (390, 465, "viewing_schedule"),
            (465, 491, "supply_type"), (491, 520, "gender_use"), (520, 545, "exclusive_area"),
            (545, 578, "common_area"), (578, 608, "total_area"), (608, 629, "room_count"),
            (629, 648, "floor"), (648, 670, "elevator"), (670, 699, "housing_type"),
            (699, 735, "rank1_deposit"), (735, 761, "rank1_monthly_rent"),
            (761, 795, "rank23_deposit"), (795, 840, "rank23_monthly_rent"),
        )
        start_date = _display_notice_date(announcement.get("start_date"))
        end_date = _display_notice_date(announcement.get("end_date"))
        rows = []
        last_serial = None

        for fragments, page_has_header, header_serial_y in page_fragments:
            serials = []
            for x, y, value in fragments:
                below_header = header_serial_y is None or y < header_serial_y - 10
                if 15 <= x < 30 and below_header and re.fullmatch(r"\d{1,4}", value):
                    serials.append((y, value))
            serials = sorted(set(serials), reverse=True)
            if not serials:
                continue

            row_gaps = [upper[0] - lower[0] for upper, lower in zip(serials, serials[1:])]
            if any(gap < 10 or gap > 30 for gap in row_gaps):
                return []
            serial_numbers = [int(value) for _y, value in serials]
            if any(right != left + 1 for left, right in zip(serial_numbers, serial_numbers[1:])):
                return []
            if last_serial is not None and serial_numbers[0] != last_serial + 1:
                return []
            if not page_has_header and last_serial is None:
                return []

            anchors = [y for y, _ in serials]
            page_rows = []
            for serial_index, (anchor_y, serial_value) in enumerate(serials):
                if serial_index == 0:
                    row_gap = anchor_y - anchors[serial_index + 1] if len(anchors) > 1 else 20
                    upper_bound = anchor_y + row_gap / 2
                else:
                    upper_bound = (anchors[serial_index - 1] + anchor_y) / 2
                if serial_index == len(anchors) - 1:
                    row_gap = anchors[serial_index - 1] - anchor_y if len(anchors) > 1 else 20
                    lower_bound = anchor_y - row_gap / 2
                else:
                    lower_bound = (anchor_y + anchors[serial_index + 1]) / 2
                cells = {field: [] for field in fields}
                for x, y, value in fragments:
                    if not lower_bound < y <= upper_bound:
                        continue
                    field = next((name for start, end, name in column_ranges if start <= x < end), None)
                    if field is None:
                        continue
                    cells[field].append((y, x, value))

                row = {field: "확인 필요" for field in fields}
                for field, cell in cells.items():
                    pieces = [item[2] for item in sorted(cell, key=lambda item: (-item[0], item[1]))]
                    if field in {
                        "exclusive_area", "common_area", "total_area", "room_count",
                        "rank1_deposit", "rank1_monthly_rent", "rank23_deposit", "rank23_monthly_rent",
                    } and len(pieces) > 1:
                        return []
                    if pieces:
                        row[field] = _display_sheet_value(" ".join(pieces).strip())
                row["serial"] = serial_value
                row["start_date"] = start_date
                row["end_date"] = end_date
                row["household_count"] = "1"
                row["address"] = re.sub(r"\s+", " ", row["address"]).strip()
                # PDF에는 기본 임대조건만 있고, 전환 임대조건은 실려 있지 않습니다.
                row["rank1_max_deposit"] = "확인 필요"
                row["rank1_max_monthly_rent"] = "확인 필요"
                row["rank23_max_deposit"] = "확인 필요"
                row["rank23_max_monthly_rent"] = "확인 필요"
                signature_fields = (
                    "unit", "exclusive_area", "total_area", "housing_type", "rank1_deposit", "rank23_deposit",
                )
                if (
                    not re.fullmatch(r"\d{1,4}", row["serial"])
                    or row["address"] == "확인 필요"
                    or sum(row[field] != "확인 필요" for field in signature_fields) < 3
                ):
                    return []
                for field in (
                    "exclusive_area", "common_area", "total_area", "room_count", "rank1_deposit",
                    "rank1_monthly_rent", "rank23_deposit", "rank23_monthly_rent",
                ):
                    value = row[field]
                    if value != "확인 필요" and not re.fullmatch(r"[\d,]+(?:\.\d+)?", value.replace(" ", "")):
                        return []
                api_location = _api_location_for_supply_row(announcement, row["supply_category"])
                _set_schedule(row, api_location, announcement)
                page_rows.append(row)
            rows.extend(page_rows)
            last_serial = serial_numbers[-1]

        return rows if rows else []
    except Exception:
        # 스캔본·암호화·손상·미지원 표는 추측하지 않고 API 대체 정보에 맡깁니다.
        return []


def _is_lh_official_url(url):
    try:
        parsed = urlparse(str(url).strip())
        return (
            parsed.scheme == "https"
            and (parsed.hostname or "").lower() == LH_OFFICIAL_HOST
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def _fetch_lh_resource(url, max_bytes):
    # 같은 조회에서 공급목록과 공고문이 공유하는 페이지를 잠깐만 재사용합니다.
    if max_bytes == LH_PAGE_MAX_BYTES:
        return _cached_page(url, int(monotonic() // 300))
    return _download_lh(url, max_bytes)


@lru_cache(maxsize=32)
def _cached_page(url, interval):
    return _download_lh(url, LH_PAGE_MAX_BYTES)


def _download_lh(url, max_bytes):
    """LH 호스트만 따라가며 제한된 크기의 응답을 메모리로 가져옵니다."""
    current_url = str(url).strip()
    for _ in range(4):
        if not _is_lh_official_url(current_url):
            return None
        with send(
            requests.get,
            current_url,
            timeout=10,
            stream=True,
            allow_redirects=False,
            headers={"User-Agent": "Mozilla/5.0 (compatible; Salpyeojip/1.0)"},
        ) as response:
            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("Location")
                if not location:
                    return None
                current_url = urljoin(current_url, location)
                continue
            response.raise_for_status()
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > max_bytes:
                return None
            chunks = []
            total_bytes = 0
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    return None
                chunks.append(chunk)
            return b"".join(chunks), response.headers.get("Content-Type", ""), response.encoding
    return None


def _normalized_header(value):
    return re.sub(r"\s+", "", str(value or "")).strip()


def _is_house_list(name):
    """지역본부마다 다른 첨부 이름(공급주택목록, 공급대상주택목록, 주택내역 등)을 집 목록으로 봅니다."""
    return bool(re.search(r"주택(?:목록|내역)", _normalized_header(name)))


def _sheet_header(value):
    label = _normalized_header(value)
    label = re.sub(r"[（(](?:원|㎡|m²|m2)[)）]$", "", label)
    return {"공용면적": "주거공용면적", "승강기": "승강기유무"}.get(label, label)


def _forward_filled_row(values, width):
    result = []
    current = ""
    for index in range(width):
        value = values[index] if index < len(values) else None
        if value is not None and str(value).strip():
            current = str(value).strip()
        result.append(current)
    return result


def _find_supply_sheet_layout(worksheet):
    header_row = None
    header_values = None
    search_end = min(worksheet.max_row or 0, 30)
    for row_number, row in enumerate(
        worksheet.iter_rows(min_row=1, max_row=max(search_end, 1), values_only=True),
        start=1,
    ):
        normalized = [_sheet_header(value) for value in row]
        if {"주소", "호"}.issubset(normalized) and any(
            label in normalized for label in ("주택유형", "전용면적", "임대보증금", "월임대료")
        ):
            header_row = row_number
            header_values = list(row)
            break
    if header_row is None:
        return None

    width = max(len(header_values), worksheet.max_column or 0)
    normalized_headers = [_sheet_header(value) for value in header_values]
    column_indexes = {}
    for key, label in {
        "serial": "순번",
        "regional_office": "지역본부",
        "local_government": "지역",
        "supply_category": "명",
        "address": "주소",
        "building": "동",
        "unit": "호",
        "housing_name": "주택군이름",
        "viewing_schedule": "주택열람일정",
        "supply_type": "공급형",
        "gender_use": "성별용도구분",
        "exclusive_area": "전용면적",
        "common_area": "주거공용면적",
        "total_area": "면적계",
        "room_count": "방수",
        "floor": "층수",
        "elevator": "승강기유무",
        "housing_type": "주택유형",
    }.items():
        if label in normalized_headers:
            column_indexes[key] = normalized_headers.index(label)
    if "serial" not in column_indexes:
        for row_number in range(1, header_row):
            prior_values = next(
                worksheet.iter_rows(min_row=row_number, max_row=row_number, values_only=True),
                (),
            )
            for index, value in enumerate(prior_values):
                if _normalized_header(value) == "순번":
                    column_indexes["serial"] = index
                    break
            if "serial" in column_indexes:
                break
    rank_labels = []
    benefit_labels = []
    condition_labels = []
    for row_number in range(1, header_row):
        values = next(
            worksheet.iter_rows(min_row=row_number, max_row=row_number, values_only=True),
            (),
        )
        normalized = [_normalized_header(value) for value in values]
        if any("순위" in value for value in normalized):
            rank_labels = _forward_filled_row(values, width)
        if "수급자,지원대상한부모가족,차상위계층" in normalized and "그외(소득70%이하)" in normalized:
            benefit_labels = [_normalized_header(v) for v in _forward_filled_row(values, width)]
        if any("기본임대조건" in value or "최대전환시" in value for value in normalized):
            condition_labels = _forward_filled_row(values, width)

    rent_columns = {}
    ambiguous = set()
    for index, leaf in enumerate(normalized_headers):
        if leaf not in {"임대보증금", "월임대료"}:
            continue
        context = " ".join(
            [
                _normalized_header(rank_labels[index] if index < len(rank_labels) else ""),
                _normalized_header(condition_labels[index] if index < len(condition_labels) else ""),
            ]
        )
        if benefit_labels and benefit_labels[index] == "수급자,지원대상한부모가족,차상위계층":
            rank = "benefit"
        elif benefit_labels and benefit_labels[index] == "그외(소득70%이하)":
            rank = "other"
        elif "청년1순위" in context:
            rank = "rank1"
        elif "청년2순위,3순위" in context:
            rank = "rank23"
        elif not rank_labels and ("기본임대조건" in context or "최대전환시" in context):
            rank = "standard"
        else:
            continue
        condition = "max_" if "최대전환시" in context else ""
        suffix = "deposit" if leaf == "임대보증금" else "monthly_rent"
        field = f"{rank}_{condition}{suffix}"
        if field in rent_columns:
            ambiguous.add(field)
        rent_columns[field] = index

    # 가격 열이 빠졌거나 중복되어도 주소·면적 등 확인된 항목은 남깁니다.
    column_indexes.update({k: v for k, v in rent_columns.items() if k not in ambiguous})
    return header_row, column_indexes


def _display_sheet_value(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return "확인 필요"
    if isinstance(value, bool):
        return "있음" if value else "없음"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        # 전용면적이 소수점 셋째 자리까지 제공되는 경우 검색 전 반올림하지 않습니다.
        return f"{int(value):,}" if value.is_integer() else str(value)
    text = str(value).strip()
    return {"Y": "있음", "N": "없음"}.get(text, text)


def _display_notice_date(value):
    text = str(value or "").strip()
    if re.fullmatch(r"\d{8}", text):
        return f"{text[:4]}.{text[4:6]}.{text[6:8]}"
    return text or "확인 필요"


def _api_location_for_supply_row(announcement, supply_category):
    locations = announcement.get("locations") or []
    category = str(supply_category or "")
    matches = [
        location
        for location in locations
        if len(location.get("districts") or []) == 1
        and str((location.get("districts") or [""])[0]) in category
    ]
    if len(matches) == 1:
        return matches[0]
    if len(locations) == 1:
        return locations[0]
    return None


def _set_schedule(row, location, announcement):
    if location is not None:
        for field in ("start_date", "end_date"):
            row[field] = _display_notice_date(location.get(field))
    elif len({(loc["start_date"], loc["end_date"]) for loc in announcement["locations"]}) > 1:
        row["start_date"] = row["end_date"] = "확인 필요"


def _extract_lh_supply_xlsx_rows(xlsx_bytes, announcement):
    workbook = load_workbook(BytesIO(xlsx_bytes), read_only=True, data_only=True)
    start_date = _display_notice_date(announcement.get("start_date"))
    end_date = _display_notice_date(announcement.get("end_date"))
    field_names = (
        "serial", "regional_office", "local_government", "supply_category", "address", "building",
        "unit", "housing_name", "viewing_schedule", "supply_type", "gender_use", "exclusive_area",
        "common_area", "total_area", "room_count", "floor", "elevator", "housing_type",
        "api_deposit", "api_monthly_rent", "rank1_deposit", "rank1_monthly_rent", "rank1_max_deposit",
        "rank1_max_monthly_rent", "rank23_deposit", "rank23_monthly_rent", "rank23_max_deposit",
        "rank23_max_monthly_rent", "standard_deposit", "standard_monthly_rent",
        "standard_max_deposit", "standard_max_monthly_rent",
        "benefit_deposit", "benefit_monthly_rent", "benefit_max_deposit", "benefit_max_monthly_rent",
        "other_deposit", "other_monthly_rent", "other_max_deposit", "other_max_monthly_rent",
    )
    rows = []
    try:
        for worksheet in workbook.worksheets:
            layout = _find_supply_sheet_layout(worksheet)
            if layout is None:
                continue
            header_row, column_indexes = layout
            for values in worksheet.iter_rows(min_row=header_row + 1, values_only=True):
                serial = values[column_indexes["serial"]] if column_indexes.get("serial", len(values)) < len(values) else None
                address = values[column_indexes["address"]] if column_indexes["address"] < len(values) else None
                unit = values[column_indexes["unit"]] if column_indexes["unit"] < len(values) else None
                serial_text = str(serial or "").strip()
                has_sequence = bool(re.fullmatch(r"\d+(?:\.0)?", serial_text))
                has_unit_details = bool(str(address or "").strip() and str(unit or "").strip())
                if not (has_sequence or has_unit_details):
                    continue
                row = {
                    field: _display_sheet_value(
                        values[column_indexes[field]] if column_indexes.get(field, len(values)) < len(values) else None
                    )
                    for field in field_names
                }
                row["start_date"] = start_date
                row["end_date"] = end_date
                row["household_count"] = "1"
                api_location = _api_location_for_supply_row(announcement, row["supply_category"])
                _set_schedule(row, api_location, announcement)
                rows.append(row)
    finally:
        workbook.close()
    return rows


def fetch_lh_unit_rows(announcement):
    """LH 매입임대 또는 주소가 비어 있는 공고의 공급목록을 세대별로 변환합니다."""
    locations = announcement.get("locations") or []
    needs_sheet = "매입" in str(announcement.get("housing_type")) or "기숙사형" in str(announcement.get("title"))
    if not needs_sheet and locations and all(str(location.get("address") or "").strip() for location in locations):
        return []

    notice_url = announcement.get("notice_url") or ""
    if not _is_lh_official_url(notice_url):
        return []
    try:
        page_result = _fetch_lh_resource(notice_url, LH_PAGE_MAX_BYTES)
        if page_result is None:
            return []
        page_body, _, page_encoding = page_result
        parser = _LHAttachmentParser()
        parser.feed(page_body.decode(page_encoding or "utf-8", errors="replace"))
        attachments = sorted((a for a in parser.attachments if _is_house_list(a["name"])), key=lambda item: item["extension"] != "xlsx")
        for attachment in attachments:
            file_url = (
                f"https://{LH_OFFICIAL_HOST}/lhapply/lhFile.do?fileid="
                f"{quote(attachment['file_id'], safe='')}"
            )
            try:
                file_result = _fetch_lh_resource(file_url, LH_XLSX_MAX_BYTES)
            except requests.RequestException:
                continue
            if file_result is None:
                continue
            if attachment["extension"] == "xlsx":
                try:
                    rows = _extract_lh_supply_xlsx_rows(file_result[0], announcement)
                except Exception:
                    rows = []
            else:
                rows = _extract_lh_supply_pdf_rows(file_result[0], announcement)
            if rows:
                return rows
        return []
    except Exception:
        # 공식 페이지·첨부 파일이 바뀌거나 읽을 수 없으면 API 값과 확인 필요 안내를 유지합니다.
        return []


def announcement_location_rows(announcement):
    """마이홈 API가 제공한 주소별 항목을 같은 세대 표 형식으로 맞춥니다."""
    rows = []
    for location in announcement.get("locations") or []:
        row = {key: "확인 필요" for key in (
            "serial", "regional_office", "local_government", "supply_category", "address", "building", "unit",
            "housing_name", "viewing_schedule", "supply_type", "gender_use", "exclusive_area", "common_area",
            "total_area", "room_count", "floor", "elevator", "housing_type", "api_deposit", "api_monthly_rent",
            "rank1_deposit", "rank1_monthly_rent", "rank1_max_deposit", "rank1_max_monthly_rent",
            "rank23_deposit", "rank23_monthly_rent", "rank23_max_deposit", "rank23_max_monthly_rent",
        )}
        row.update({
            "address": _display_sheet_value(location.get("address")),
            "exclusive_area": _display_sheet_value(location.get("area")),
            "house_sn": location.get("house_sn"),
            "local_government": _display_sheet_value(location.get("region")),
            "housing_name": _display_sheet_value(location.get("housing_name")),
            "supply_type": _display_sheet_value(announcement.get("housing_type")),
            "api_deposit": _display_sheet_value(location.get("deposit")),
            "api_monthly_rent": _display_sheet_value(location.get("monthly_rent")),
            "start_date": _display_notice_date(location.get("start_date")),
            "end_date": _display_notice_date(location.get("end_date")),
            "household_count": _display_sheet_value(location.get("household_count")),
        })
        rows.append(row)
    return rows


# 본문 공고문이 아닌 첨부(Q&A, 팸플릿, 별첨 양식 등)는 자격 기준을 읽을 원문으로 고르지 않습니다.
NOT_NOTICE_PDF = re.compile(r"Q\s*&?\s*A|FAQ|질의|문답|팸플릿|팜플렛|리플렛|홍보|별첨|양식|서식|위임장|신청서|체크리스트")


def _notice_pdf_candidates(attachments):
    """모집공고 본문 PDF 후보를 고릅니다. 남은 후보가 여럿이면 '공고문'이 들어간 이름만 남깁니다."""
    pdfs = [a for a in attachments if a["extension"] == "pdf" and "공고" in a["name"]
            and not _is_house_list(a["name"]) and not NOT_NOTICE_PDF.search(a["name"].upper())]
    if len(pdfs) > 1:
        main = [a for a in pdfs if "공고문" in a["name"]]
        pdfs = main or pdfs
    return pdfs


def _fetch_notice_pdf(announcement):
    """LH 공식 페이지에서 모집공고 PDF 하나를 식별한 경우 내려받습니다."""
    url = announcement.get("notice_url")
    if not _is_lh_official_url(url):
        return None, ""
    try:
        page = _fetch_lh_resource(url, LH_PAGE_MAX_BYTES)
        if page is None:
            return None, ""
        parser = _LHAttachmentParser()
        parser.feed(page[0].decode(page[2] or "utf-8", errors="replace"))
        candidates = _notice_pdf_candidates(parser.attachments)
        if len(candidates) != 1:
            return None, ""
        link = f"https://{LH_OFFICIAL_HOST}/lhapply/lhFile.do?fileid={candidates[0]['file_id']}"
        file = _fetch_lh_resource(link, LH_XLSX_MAX_BYTES)
        return (file[0] if file else None), link
    except Exception:
        return None, ""


def _notice_pages(data):
    if data:
        try:
            pdf = PdfReader(BytesIO(data), strict=False)
            return [(p.extract_text() or "") for p in pdf.pages]
        except Exception:
            pass
    return []


def _normalize_pages(pages):
    return [re.sub(r"\s+", " ", page).strip() for page in pages]


def fetch_notice_document(announcement):
    """PDF 파일 기준 쪽 번호와 실제 다운로드한 파일의 해시를 보존합니다."""
    from saved_documents import load_stored_document
    stored = load_stored_document(announcement)
    if stored:
        return stored
    data, link = _fetch_notice_pdf(announcement)
    return _normalize_pages(_notice_pages(data)), link, sha256(data).hexdigest() if data else None


def _complex_key(name):
    name = re.sub(r"(?:행복주택|국민임대|주공아파트|아파트)$", "", compact(name))
    return name.removeprefix("서울")


def _complex_address(name, pages):
    if not name:
        return ""
    # 같은 줄에서 단지 이름과 도로명 주소가 함께 확인될 때만 사용합니다.
    road = r"(?:서울특별시|경기도)\s+[가-힣0-9.· ]{2,70}?(?:로|길)\s+\d+(?:-\d+)?"
    found = set()
    for page in pages[:4]:
        for line in page.splitlines():
            match = re.search(road, line)
            if match and _complex_key(name) in compact(line[:match.start()]):
                found.add(match[0])
    return next(iter(found)) if len(found) == 1 else ""


def _type_rows(notice, terms, pages, api_rows):
    blank = announcement_location_rows(dict(notice, locations=[{}]))[0]
    rows = []
    addresses = {t["complex"]: _complex_address(t["complex"], pages) for t in terms}
    schedules = {(r["start_date"], r["end_date"]) for r in api_rows}
    for term in terms:
        name = term["complex"]
        address = addresses[name]
        related = [row for row in api_rows if name and (
            _complex_key(name) == _complex_key(row["housing_name"]) or
            (address and row["address"].startswith(address))
        )]
        if not related and address:
            for location, row in zip(notice["locations"], api_rows):
                if any(district in address.split() for district in location["districts"]):
                    related.append(row)
        local_schedules = {(r["start_date"], r["end_date"]) for r in related} or schedules
        start, end = next(iter(local_schedules)) if len(local_schedules) == 1 else ("확인 필요", "확인 필요")
        if not address:
            known = {r["address"] for r in related if r["address"] != "확인 필요"}
            address = next(iter(known)) if len(known) == 1 else "확인 필요"
        sizes = term["sizes"]
        rows.append(dict(blank, address=address, start_date=start, end_date=end,
                         housing_name=name or "확인 필요", supply_type=f"{term['kind']}형",
                         target=term["target"], source_page=term["page"], standard_deposit=term["deposit"],
                         standard_monthly_rent=term["rent"], official_prices=True,
                         area_range=(min(sizes), max(sizes)) if len(sizes) > 1 else None,
                         exclusive_area=sizes[0] if len(sizes) == 1 else "확인 필요",
                         household_count=_display_sheet_value(term["count"])))
    return rows


def _unit_rows(notice, units, pages, api_rows):
    blank = announcement_location_rows(dict(notice, locations=[{}]))[0]
    rent30 = "시중시세30%수준" in compact("".join(pages))
    rows = []
    for unit in units:
        district = unit["district"]
        related = [row for row in api_rows if re.search(rf"(?<![가-힣]){district}(?![가-힣])", row["local_government"])]
        local = (related[0]["local_government"] if related else
                 f"{'서울특별시' if '서울' in notice.get('region', '') else notice.get('region', '')} {district}".strip())
        schedules = {(r["start_date"], r["end_date"]) for r in related or api_rows}
        start, end = next(iter(schedules)) if len(schedules) == 1 else ("확인 필요", "확인 필요")
        rows.append(dict(blank, address=local, local_government=local, start_date=start, end_date=end,
                         housing_name=f"{district} {unit['label']} 모집", supply_type=f"{unit['label']} ({unit['who']})",
                         household_count=str(unit["count"]), households=unit["households"],
                         area_range=unit["area_range"], area_text=unit["area_text"],
                         price_note="계약 때 개별 안내 · 시세 30% 수준" if rent30 else "계약 때 개별 안내"))
    return rows


def load_notice(notice):
    from saved_documents import load_stored_document
    stored = notice.get('_prefetched_document') or load_stored_document(notice)
    if stored:
        pages, link, digest = stored
        notice = dict(notice, pages=pages, pdf=link, pdf_sha256=digest)
    kind = notice.get("housing_type", "")
    api_rows = announcement_location_rows(notice)
    title = notice.get("title", "")
    if "전세임대" in compact(kind) or ("전세임대" in compact(title) and "매입" not in title):
        pages, link, digest = stored or fetch_notice_document(notice)
        terms = lease_terms(pages)
        for row in api_rows:
            row.update(address="확인 필요", household_count="확인 필요", exclusive_area="확인 필요",
                       api_deposit="", api_monthly_rent="")
        return dict(notice, rows=api_rows, detailed=False, terms_source="전세임대",
                    lease=terms, pages=pages, pdf=link,
                    pdf_sha256=digest,
                    terms_status="확인" if terms else "원문 확인" if any(pages) else "원문 미확보")

    rows = fetch_lh_unit_rows(notice)
    if rows:
        return dict(notice, rows=rows, detailed=True, terms_source="공급주택목록")
    if "일반매입임대주택" in compact(title) and "청년" not in title:
        # 예비입주자 공고는 집이 정해지지 않아, 원문의 자치구 × 가구 유형 모집 단위를 행으로 씁니다.
        pages, link, digest = stored or fetch_notice_document(notice)
        rows = _unit_rows(notice, recruitment_units(pages), pages, api_rows)
        if rows:
            return dict(notice, rows=rows, detailed=True, terms_source="모집단위", pages=pages, pdf=link,
                        pdf_sha256=digest)
    kind = next((v for v in ("행복주택","국민임대") if v in compact(kind) or v in compact(title)), kind)
    if kind in {"행복주택", "국민임대"}:
        # 주택형·금액 표의 좌표 분석은 기존 PDF 기능을 유지합니다.
        prefetched=notice.get('_prefetched_pdf_bytes')
        if '_prefetched_pdf_bytes' in notice and prefetched is None:
            data,link=None,stored[1] if stored else ''
        elif isinstance(prefetched,bytes) and stored and sha256(prefetched).hexdigest()==stored[2]:
            data,link=prefetched,stored[1]
        else:
            data, link = _fetch_notice_pdf(notice)
        raw_pages = _notice_pages(data)
        try:
            terms = pdf_housing_types(data, kind) if data else []
        except Exception:
            terms = []
        digest = sha256(data).hexdigest() if data else None
        pages = _normalize_pages(raw_pages)
        if stored and (not data or digest == stored[2]):
            pages, link, digest = stored
        elif data:
            notice.pop("document_source", None)
            notice.pop("stored_pdf_key", None)
        return dict(notice, rows=_type_rows(notice, terms, raw_pages, api_rows) if terms else api_rows,
                    detailed=False, terms_source="주택형" if terms else "마이홈",
                    terms_status="확인" if terms else "원문 확인" if any(raw_pages) else "원문 미확보",
                    pages=pages, pdf=link, pdf_sha256=digest)
    return dict(notice, rows=api_rows, detailed=False, terms_source="마이홈")
