"""LH 공공분양 공고문의 납부표·제한표를 읽고, 테두리 밖으로 밀린 잔금 칸을 채웁니다.

LH 공고문은 청약홈 민영 공고와 표 모양이 다릅니다. 금액이 천원 단위이고, 주택형 아래에
세부평형이 있으며, 기본형과 마이너스옵션이 한 줄씩 번갈아 나오고, 융자금 열이 따로 있습니다.
모두 저장된 파싱 결과에서 읽으므로 문서 판독 버전을 올리지 않습니다.
"""
from copy import deepcopy
from datetime import date
import re

EDGE_LIMIT = 12
EDGE_VERSION = "edge-amounts-v2"
LH_VERSION = "lh-sale-v3"
MONEY = re.compile(r"\d{1,3}(?:,\d{3})+")


def _squeeze(value):
    return re.sub(r"\s+", "", str(value or ""))


def _money(cell):
    text = str(cell or "").strip()
    return int(text.replace(",", "")) if MONEY.fullmatch(text) else None


def _short_date(text):
    """(’28.11.15) 처럼 두 자리 해를 쓰는 날짜를 읽습니다."""
    found = re.search(r"[‘’'](\d{2})\.(\d{1,2})\.(\d{1,2})", text)
    if not found:
        return ""
    try:
        return date(2000 + int(found.group(1)), int(found.group(2)), int(found.group(3))).isoformat()
    except ValueError:
        return ""


def _columns(table):
    """LH 분양가격 표면 열 자리를 돌려줍니다. 지분적립형처럼 납부 방식이 다른 표는 읽지 않습니다."""
    if not isinstance(table, list) or len(table) < 3 or not isinstance(table[0], list):
        return None
    head = [_squeeze(cell) for cell in table[0]]
    below = [_squeeze(cell) for cell in table[1]]
    if len(below) != len(head) or not head[0].startswith("주택형"):
        return None
    names = ("세부평형", "층별", "구분", "주택가격")
    if any(head.count(name) != 1 for name in names):
        return None
    unit, floor, option, price = (head.index(name) for name in names)
    payments = list(range(price + 1, len(head)))
    if not payments or any(not re.search(r"계약금|중도금|잔금|융자금", head[index]) for index in payments):
        return None
    if not head[payments[0]].startswith("계약금") or not any(head[i].startswith("잔금") for i in payments):
        return None
    dates, periods = [], []
    for index in payments:
        due = _short_date(str(table[1][index] or ""))
        dates.append(due)
        if head[index].startswith("계약금"):
            periods.append("계약 시")
        elif head[index].startswith("잔금"):
            periods.append("입주 지정일")
        elif head[index].startswith("융자금"):
            periods.append("입주 지정일 (주택도시기금 융자금)")
        elif due:
            periods.append("")
        else:
            return None  # 날짜를 못 읽은 중도금이 있으면 표 전체를 믿지 않습니다.
    return {"unit": unit, "floor": floor, "option": option, "price": price, "payments": payments,
            "dates": dates, "periods": periods, "key": (tuple(head), tuple(below))}


def payment_rows(document):
    """일반 신청자에게 적용되는 기본형 분양가격 줄만 읽습니다.

    사전청약 당첨자용 표는 지금 신청하는 사람의 조건이 아니므로 뺍니다. 마이너스옵션은
    선택 품목을 뺀 가격이라 청약홈 최고 분양가와 맞지 않아 뺍니다."""
    rows, previous = [], None
    for page in document.get("pages", []):
        number = int(page.get("pdf_page") or 0)
        titles = page.get("supply_row_titles") or []
        in_thousands = bool(re.search(r"단위:?천원", _squeeze(page.get("layout_text") or page.get("text"))))
        last = None
        for table_index, table in enumerate(page.get("supply_tables") or []):
            columns = _columns(table)
            if not columns:
                continue
            title = next((t for t in (titles[table_index] if table_index < len(titles) else []) if t), "")
            unit = floor = ""
            thousands = in_thousands
            # 쪽이 넘어가면 제목과 주택형이 앞쪽에만 있습니다. 바로 앞쪽 마지막 표와 머리글이
            # 똑같을 때만 이어받습니다.
            if not title and previous and previous["page"] == number - 1 and previous["key"] == columns["key"]:
                title, unit, thousands = previous["title"], previous["unit"], previous["thousands"]
            compact = _squeeze(title)
            usable = (thousands and "분양가격" in compact
                      and not re.search(r"사전청약당첨자대상|발코니|추가선택", compact))
            for row_index, cells in enumerate(table[2:], start=2):
                if len(cells) != len(table[0]):
                    continue
                if re.fullmatch(r"\d{2,3}[A-Z]\d?", _squeeze(cells[columns["unit"]])):
                    unit, floor = _squeeze(cells[columns["unit"]]), ""
                if "층" in _squeeze(cells[columns["floor"]]):
                    floor = _squeeze(cells[columns["floor"]])
                if not usable or _squeeze(cells[columns["option"]]) != "기본형" or not unit or not floor:
                    continue
                price = _money(cells[columns["price"]])
                payments = [_money(cells[index]) for index in columns["payments"]]
                if price is None or any(value is None for value in payments) or sum(payments) != price:
                    continue
                # 금액마다 열 이름을 붙입니다. 숫자만 늘어놓으면 융자금을 필수 옵션비로 오해합니다.
                named = [f"{_squeeze(table[0][index])} {str(cells[index]).strip()}"
                         for index in (columns["price"], *columns["payments"])]
                quote = "[단위 : 천원] " + " | ".join([f"{unit} {floor} 기본형", *named])
                rows.append({"page": number, "line": row_index,
                             "table_id": f"applyhome-payment-schedule:lh:{table_index}",
                             "quote": quote, "unit_scope": f"{unit} {floor}", "price": price * 1000,
                             "payments": [value * 1000 for value in payments],
                             "dates": [day for day in columns["dates"] if day],
                             "reference_dates": columns["dates"], "periods": columns["periods"]})
            last = {"page": number, "key": columns["key"], "title": title, "unit": unit, "thousands": thousands}
        previous = last
    return rows


RESTRICTIONS = {"재당첨제한": "rewinning_restriction", "전매제한": "resale_restriction",
                "거주의무": "residence_obligation"}


def restriction_rows(document):
    """구분·기준일·기간 표에서 제한 기간을 읽습니다. 표에 없는 항목은 만들지 않습니다.

    왼쪽 테두리가 열려 있어 표로 자르면 항목 이름이 비므로, 머리글 바로 아래 줄글에서 읽습니다."""
    found = {}
    for page in document.get("pages", []):
        text = str(page.get("text") or "")
        head = re.search(r"구\s*분\s+기준일\s*\([^)]*로부터\)\s+기간", text)
        if not head:
            continue
        body = text[head.end():head.end() + 600].split("■")[0]
        for line, row in enumerate(re.finditer(
                r"(재당첨\s*제한|전매\s*제한|거주\s*의무)\s+((?:당첨자\s*발표일|거주의무\s*개시일|최초\s*입주가능일)\s+"
                r"(\d+\s*(?:년|개월)))(?=\s)", body), start=1):
            field = RESTRICTIONS[_squeeze(row.group(1))]
            found.setdefault(field, []).append({
                "page": int(page.get("pdf_page") or 0), "line": line, "field": field,
                "value": row.group(3), "quote": row.group(0)})
    # 같은 항목이 서로 다른 값으로 두 번 나오면 고르지 않습니다.
    return [items[0] for items in found.values() if len({_squeeze(i["value"]) for i in items}) == 1]


def fill_edge_amounts(document, source_pdf):
    """맨 오른쪽 테두리가 어긋나 비어 버린 금액 칸을 같은 줄의 원문 글자로 채웁니다.

    비어 있는 마지막 칸에만, 그 줄에서 표의 오른쪽 끝에 걸친 금액이 딱 하나일 때 넣습니다.
    회차 합이 분양가와 맞는지는 뒤의 표 읽기가 그대로 확인합니다."""
    targets = []
    for index, page in enumerate(document.get("pages", [])):
        for table in page.get("supply_tables") or []:
            head = " ".join(_squeeze(row[-1]) for row in table[:3] if row)
            if "잔금" in head and any(row and row[-1] is None and sum(_money(c) is not None for c in row) >= 3
                                     for row in table):
                targets.append(index)
                break
    if not targets or not isinstance(source_pdf, bytes) or not source_pdf.startswith(b"%PDF-"):
        return document, 0
    from io import BytesIO
    import pdfplumber
    filled, repaired = 0, deepcopy(document)
    with pdfplumber.open(BytesIO(source_pdf)) as pdf:
        for index in targets:
            pdf_page = pdf.pages[index]
            tables = pdf_page.find_tables({"vertical_strategy": "lines", "horizontal_strategy": "lines"})
            saved = repaired["pages"][index]["supply_tables"]
            if len(tables) != len(saved):
                continue
            words = [word for word in pdf_page.extract_words() if MONEY.fullmatch(word["text"])]
            for table, rows in zip(tables, saved):
                if len(table.rows) != len(rows) or "잔금" not in " ".join(_squeeze(r[-1]) for r in rows[:3] if r):
                    continue
                right = table.bbox[2]
                for line, cells in zip(table.rows, rows):
                    if not cells or cells[-1] is not None or sum(_money(c) is not None for c in cells) < 3:
                        continue
                    # 첫 줄에는 여러 줄을 묶은 주택형 칸이 끼므로, 줄 높이는 맨 오른쪽 칸에서 잽니다.
                    edge = max((cell for cell in line.cells if cell), key=lambda cell: cell[2])
                    inner = edge[2]
                    near = [word["text"] for word in words
                            if edge[1] <= (word["top"] + word["bottom"]) / 2 <= edge[3]
                            and word["x0"] >= inner - 1 and word["x1"] <= right + EDGE_LIMIT]
                    if len(near) == 1:
                        cells[-1] = near[0]
                        filled += 1
    return repaired, filled


def repair_tables(document, source_pdf):
    """표를 보완해 읽어야 하는 문서에 표시를 남깁니다. 규칙 저장 이름이 이 표시를 써서,
    이미 저장된 다른 공고의 결과는 건드리지 않고 해당 공고만 새로 읽습니다."""
    document, filled = fill_edge_amounts(document, source_pdf)
    marks = ([EDGE_VERSION] if filled else []) + ([LH_VERSION] if payment_rows(document) else [])
    return {**document, "payment_table_repair": "+".join(marks)} if marks else document
