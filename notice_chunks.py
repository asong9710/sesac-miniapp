"""공고 PDF를 제목 경로가 붙은 청크로 나눕니다.

찾기(임베딩) → 뽑기(Solar) → 검증 → 비교 방식의 첫 단계입니다.

chunk_pdf (기본): PDF 파일에서 요소(제목·문단·표)를 좌표와 함께 뽑아 나눕니다.
- 표는 표 하나가 청크 하나입니다. 행·셀 배열과 표 아래 각주를 함께 담고, 쪽을 넘는 연속 표는 하나로 묶습니다.
- 문단은 같은 제목 아래에서 이어지는 것끼리 MAX_CHARS 까지 묶습니다.
- 요소마다 큰 제목(1. 2. 3. …) > 소제목(3-1.) > 블록 제목(■) 경로를 붙입니다.

chunk_pages (대신 쓰는 길): PDF 파일이 없고 쪽 글만 있을 때 같은 제목 규칙으로 줄글을 나눕니다.
"""
import re
from bisect import bisect_right
from io import BytesIO

MAX_CHARS = 1200
MIN_CHARS = 120

PAGE_MARK = re.compile(r"^\s*-\s*\d+\s*-\s*")
# 앞이 숫자·점·하이픈·여는 괄호면 제목이 아닙니다(3-1.의 '1.', [5. 신청서류] 같은 참조).
SECTION = re.compile(r"(?<![\d.\-\[「『(])(\d{1,2})\.\s+(?=[가-힣【「])")
SUBSECTION = re.compile(r"(?<![\d.\[「『(])(\d{1,2})-(\d{1,2})\.\s*(?=[가-힣【「])")
BLOCK = re.compile(r"■\s*")
ITEM = re.compile(r"\s(?=[•▪※①②③④⑤⑥⑦⑧⑨⑩➀➁➂➃➄➅➆➇➈➉])")


def _join(pages):
    """쪽 머리의 '- 5 -' 쪽 번호를 지우고 한 줄로 이어 붙입니다. 각 쪽의 시작 위치를 함께 돌려줍니다."""
    text, starts = "", []
    for body in pages:
        body = PAGE_MARK.sub("", re.sub(r"\s+", " ", body or "")).strip()
        starts.append(len(text))
        text += body + " "
    return text, starts


def _title(text, start, limit=24):
    """제목 기호 뒤 글을 단어 경계에서 짧게 잘라 제목으로 씁니다."""
    words, size = [], 0
    for word in text[start:start + 80].split():
        if size + len(word) > limit or re.match(r"[•▪※■(（①②③④⑤⑥⑦⑧⑨⑩➀➁➂➃➄➅]|\d+-\d+\.", word):
            break
        words.append(word)
        size += len(word) + 1
    return " ".join(words)


def _headings(text):
    """(위치, 단계, 제목) 목록.

    번호 제목은 순서대로 올라갈 때만 제목으로 봅니다. 본문의 번호 목록(5. 실종선고 …)이나
    뒤에서 앞 절을 가리키는 참조(3-2 안의 '3-1. … 요건을 갖추고')와 구분하기 위해서입니다.
    큰 제목 1이 빠진 공고도 있어 처음에는 3까지 받아 줍니다.
    """
    found, top = [], 0
    for m in SECTION.finditer(text):
        number = int(m[1])
        # '5. 신청서류”에서', '[5. 신청서류]를'처럼 곧바로 닫는 따옴표·괄호가 오면 다른 절을 가리키는 참조입니다.
        if re.search(r"[\]”」』’\"]", text[m.end():m.end() + 12]):
            continue
        if number == top + 1 or (top == 0 and number <= 3):
            top = number
            found.append((m.start(), 1, f"{number}. " + _title(text, m.end())))
    last = (0, 0)
    for m in SUBSECTION.finditer(text):
        major, minor = int(m[1]), int(m[2])
        if (major == last[0] and minor == last[1] + 1) or (major > last[0] and minor == 1):
            last = (major, minor)
            found.append((m.start(), 2, f"{major}-{minor}. " + _title(text, m.end())))
    for m in BLOCK.finditer(text):
        found.append((m.start(), 3, _title(text, m.end())))
    return sorted(found)


def _split_long(start, end, text):
    """긴 구간을 항목 기호 경계에서 MAX_CHARS 안으로 자릅니다. 경계가 없으면 문장 끝(다.)이나 글자 수로 자릅니다."""
    pieces = []
    while end - start > MAX_CHARS:
        window = text[start:start + MAX_CHARS]
        cuts = [m.start() for m in ITEM.finditer(window) if m.start() > MIN_CHARS]
        cuts = cuts or [m.end() for m in re.finditer(r"다\.\s", window) if m.end() > MIN_CHARS]
        cut = start + (cuts[-1] if cuts else MAX_CHARS)
        pieces.append((start, cut))
        start = cut
    pieces.append((start, end))
    return pieces


def chunk_pages(pages):
    """쪽 글 목록을 청크 dict 목록으로 바꿉니다.

    청크: id, path(제목 경로), text(본문), embed_text(제목 경로를 붙인 임베딩용 글), page_start, page_end(1부터)
    """
    text, starts = _join(pages)
    marks = _headings(text)
    bounds = [0] + [pos for pos, _, _ in marks] + [len(text)]
    path = {}
    raw = []
    for i in range(len(bounds) - 1):
        if i > 0:
            _, level, title = marks[i - 1]
            path = {k: v for k, v in path.items() if k < level}
            path[level] = title
        for start, end in _split_long(bounds[i], bounds[i + 1], text):
            body = text[start:end].strip()
            if body:
                raw.append(dict(path=" > ".join(path[k] for k in sorted(path)), start=start, end=end, text=body))
    # 제목만 있는 짧은 조각은 뒤 조각 앞에 붙이고(뒤 조각의 제목 경로를 씀),
    # 그 밖의 짧은 조각은 같은 제목 경로의 앞 조각에 붙입니다.
    merged, carry = [], None
    for piece in raw:
        piece = dict(piece)
        if carry:
            piece.update(start=carry["start"], text=carry["text"] + " " + piece["text"])
            carry = None
        last = merged[-1] if merged else None
        if len(piece["text"]) < MIN_CHARS and last and last["path"] == piece["path"] \
                and len(last["text"]) + len(piece["text"]) <= MAX_CHARS:
            last.update(end=piece["end"], text=last["text"] + " " + piece["text"])
        elif len(piece["text"]) < MIN_CHARS / 2:
            carry = piece
        else:
            merged.append(piece)
    if carry:
        merged.append(carry)
    chunks = []
    for n, piece in enumerate(merged, 1):
        page_start = bisect_right(starts, piece["start"])
        page_end = bisect_right(starts, max(piece["start"], piece["end"] - 2))
        chunks.append(dict(id=n, path=piece["path"], text=piece["text"],
                           embed_text=(piece["path"] + "\n" if piece["path"] else "") + piece["text"],
                           page_start=page_start, page_end=page_end))
    return chunks


# ── 요소 단위 청크 (PDF 파일이 있을 때) ─────────────────────────────

LEAD_SECTION = re.compile(r"^(\d{1,2})\.\s+([가-힣【「].*)")
FORM_TITLE = re.compile(r"(동의서|신청서|확인서|서약서|위임장|진술서)$")
# "1 공급개요"처럼 번호 뒤에 마침표 없이 큰 글씨로 쓴 절 제목. 글자 크기로 확인될 때만 씁니다.
LEAD_BARE = re.compile(r"^(\d{1,2})\s+([가-힣【「].{0,40})$")
LEAD_SUBSECTION = re.compile(r"^(\d{1,2})-(\d{1,2})\.\s*([가-힣【「].*)")
EMBED_LIMIT = 6000  # 임베딩 모델 입력 한도(8k 토큰)보다 넉넉히 작게 자릅니다.


def _clean(cell):
    return re.sub(r"\s+", " ", cell or "").strip()


def layout_elements(data, source_url=""):
    """공고 PDF에서 제목·문단·표 요소를 순서대로 뽑습니다. 정답표에 없는 새 공고에도 씁니다.

    notice_index 의 요소 추출(표 셀·각주·연속 표 묶기)을 그대로 쓰고, 해시·쪽 수 대조만 뺍니다.
    가로로 긴 쪽은 좌우 2단 편집으로 보고 나눠 읽습니다.
    """
    import pdfplumber
    from notice_index import assemble_elements, page_elements

    parents, elements = [], []
    with pdfplumber.open(BytesIO(data)) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            columns = 2 if page.width > page.height * 1.2 else 1
            for column in range(columns):
                width = page.width / columns
                bbox = (column * width, 0, (column + 1) * width, page.height)
                region = page.crop(bbox)
                text = region.extract_text() or ""
                labels = re.findall(r"(?m)^\s*[-–]\s*(\d+)\s*[-–]\s*$", text)
                parent = dict(id=f"{number}:{column}", pdf_page=number,
                              printed_page=int(labels[-1]) if labels else None,
                              side="전체" if columns == 1 else ("왼쪽", "오른쪽")[column], bbox=list(bbox),
                              source_url=f"{source_url}#page={number}" if source_url else "")
                parents.append(parent)
                found = page_elements(region, parent)
                for element in found:
                    element["size"] = _first_line_size(region.chars, element["bbox"])
                if any(element["tables"] for element in found):
                    chars = region.chars
                    for element in found:
                        for table in element["tables"]:
                            _repair_cells(table, chars)
                elements.extend(found)
            page.close()
    for index, parent in enumerate(parents):
        parent["previous_id"] = parents[index - 1]["id"] if index else None
        parent["next_id"] = parents[index + 1]["id"] if index + 1 < len(parents) else None
    by_id = {parent["id"]: parent for parent in parents}
    elements = assemble_elements(elements, parents)
    # 쪽 넘김 표 판별에 쓰도록 표 조각마다 쪽 영역 높이와 다음 쪽(단) id를 남깁니다.
    for element in elements:
        for table in element["tables"]:
            parent = by_id[table["page_id"]]
            table.update(page_top=parent["bbox"][1], page_bottom=parent["bbox"][3], next_page_id=parent["next_id"])
    return elements


def _first_line_size(chars, bbox):
    """요소 영역 안 첫 줄 글자들의 가장 흔한 글자 크기(0.5 단위)를 돌려줍니다. 글자가 없으면 None 입니다."""
    inside = [c for c in chars if c["text"].strip() and bbox[0] - 1 <= c["x0"] <= bbox[2] + 1
              and bbox[1] - 1 <= c["top"] <= bbox[3] + 1]
    if not inside:
        return None
    top = min(c["top"] for c in inside)
    sizes = [round(c["size"] * 2) / 2 for c in inside if c["top"] < top + 3]
    return max(set(sizes), key=sizes.count)


MERGED_LABEL = 30  # 세로로 병합된 셀 글을 아래 행에 복사하는 최대 길이. 긴 설명 셀은 되풀이하지 않습니다.


def _chars_text(chars):
    """글자들을 줄(위치) 순서로 이어 붙입니다. 글자 사이가 글자 폭의 절반보다 벌어지면 띄어 씁니다."""
    lines = []
    for char in sorted(chars, key=lambda c: (round(c["top"]), c["x0"])):
        if lines and abs(char["top"] - lines[-1][-1]["top"]) < 2:
            lines[-1].append(char)
        else:
            lines.append([char])
    text = []
    for line in lines:
        out = line[0]["text"]
        for before, char in zip(line, line[1:]):
            gap = char["x0"] - before["x1"]
            out += (" " if gap > (char["x1"] - char["x0"]) / 2 else "") + char["text"]
        text.append(out.strip())
    return " ".join(t for t in text if t)


def _repair_cells(table, chars):
    """pdfplumber 가 놓친 셀 내용을 채웁니다. notice_index 의 정답 대조 경로는 건드리지 않도록 청크 쪽에서만 고칩니다.

    1. 테두리가 빠진 칸: 표 바깥 세로선이 머리글 행에만 그려진 표는 그 열의 아래 행 셀을 못 찾아 글(예: 50%·70%·100%
       행 이름, 마지막 7인 열 금액)이 통째로 빠집니다. 다른 행에서 잡힌 열 범위 × 이 행의 높이 안에 중심이 있고,
       이미 잡힌 어느 셀에도 속하지 않는 글자를 모아 빈 셀에 넣습니다. 낱말 단위로 모으면 옆 칸과 붙어 쓰인 글
       (예: '9,906,263원10,485,541원')이 통째로 딸려 오므로 글자 단위로 봅니다.
    2. 세로로 병합된 칸: 위 행의 셀이 이 행까지 내려와 있으면(병합) 그 글을 복사해, 행마다 이름(구분)이 붙게 합니다.
       글이 MERGED_LABEL 보다 길면 복사하지 않습니다.
    """
    rows, boxes, row_boxes = table["rows"], table.get("cell_bboxes") or [], table.get("row_bboxes") or []
    if not rows or len(boxes) != len(rows) or len(row_boxes) != len(rows):
        return
    width = max(len(row) for row in rows)
    columns = []
    for j in range(width):
        cells = [row[j] for row in boxes if j < len(row) and row[j]]
        # 가로 병합 셀은 폭이 넓으므로, 열의 오른쪽 끝은 가장 좁은 셀 기준으로 잡습니다.
        columns.append((min(c[0] for c in cells), min(c[2] for c in cells)) if cells else None)
    taken = [c for row in boxes for c in row if c]
    inside = lambda box, x, y: box[0] - 1 <= x <= box[2] + 1 and box[1] - 1 <= y <= box[3] + 1
    for i, row in enumerate(rows):
        top, bottom = row_boxes[i][1], row_boxes[i][3]
        for j in range(len(row)):
            if row[j] is not None or j >= len(boxes[i]) or boxes[i][j] is not None or not columns[j]:
                continue
            above = next((k for k in range(i - 1, -1, -1) if j < len(boxes[k]) and boxes[k][j]), None)
            if above is not None and boxes[above][j][3] > (top + bottom) / 2:
                label = _clean(rows[above][j])
                if label and len(label) <= MERGED_LABEL:
                    row[j] = label
                continue
            if any(c[0] < columns[j][0] + 1 and c[2] > (columns[j][0] + columns[j][1]) / 2
                   for c in boxes[i][:j] if c):
                continue  # 왼쪽 셀이 이 열까지 가로로 병합된 칸입니다.
            x0, x1 = columns[j]
            center = lambda c: ((c["x0"] + c["x1"]) / 2, (c["top"] + c["bottom"]) / 2)
            found = [c for c in chars if x0 <= center(c)[0] <= x1 and top <= center(c)[1] <= bottom
                     and not any(inside(box, *center(c)) for box in taken)]
            text = _chars_text(found)
            if text:
                row[j] = text
                boxes[i][j] = [x0, top, x1, bottom]


def _section_size(elements):
    """공고의 절 제목 글자 크기를 정합니다.

    번호로 시작하는 첫 줄('1. 공급호수', '1 공급개요')을 글자 크기별로 모아, 서로 다른 번호가 3개 이상인 가장 큰 크기를
    절 제목 크기로 봅니다. 서식 속 번호 목록이나 본문의 번호 안내문은 절 제목보다 작은 글씨라 걸러집니다.
    찾지 못하면(글자 크기 정보가 없거나 번호 절이 없는 공고) None 을 돌려주고, 이때는 번호 순서만으로 판별합니다.
    """
    numbers = {}
    for element in elements:
        # 한 행짜리 표로 그린 절 제목(예: 상자 안 '2 신청자격 …')도 chunk_pdf 처럼 제목 후보로 셉니다.
        rows = [row for table in element["tables"] for row in table["rows"]]
        if element.get("size") is None or (element["kind"] == "table" and len(rows) > 1):
            continue
        first = _clean(PAGE_MARK.sub("", element["text"].strip().split("\n")[0]))
        m = LEAD_SECTION.match(first) or LEAD_BARE.match(first)
        if m:
            numbers.setdefault(element["size"], set()).add(int(m[1]))
    sizes = [size for size, found in numbers.items() if len(found) >= 3]
    return max(sizes) if sizes else None


def _element_heading(text, state, size=None):
    """요소 첫 줄이 제목이면 (단계, 제목)을, 아니면 None 을 돌려줍니다. state 는 번호 순서를 기억합니다.

    state["section_size"] 가 있으면 1단계 번호 절은 그 글자 크기(±0.5)일 때만 제목으로 봅니다."""
    first = _clean(PAGE_MARK.sub("", text.strip().split("\n")[0]))
    if first.startswith("■"):
        title = first.lstrip("■ ").strip()
        return (3, title[:40]) if title else None
    # 공고 뒤에 붙은 서식(동의서·확인서 등)은 제목 줄이 번호 없이 서식 이름만 있습니다. 3단계 제목으로 잡아,
    # 앞 절(예: '6. 문의처') 밑에 붙더라도 경로에 서식 이름이 남게 합니다.
    title = first.replace("\x00", " ")
    if FORM_TITLE.search(title) and len(title) <= 50 and not re.match(r"^[\-•·①-⑳\d(※*]", title) and ":" not in title:
        return 3, f"[서식] {re.sub(r'\s+', ' ', title)}"
    m = LEAD_SUBSECTION.match(first)
    if m:
        major, minor = int(m[1]), int(m[2])
        last = state["sub"]
        if (major == last[0] and minor == last[1] + 1) or (major > last[0] and minor == 1):
            state["sub"] = (major, minor)
            return 2, f"{major}-{minor}. {m[3][:40].strip()}"
        return None
    section_size = state.get("section_size")
    m = LEAD_SECTION.match(first)
    if section_size is not None:
        sized = size is not None and abs(size - section_size) <= 0.5
        m = (m or LEAD_BARE.match(first)) if sized else None
    if m and not re.search(r"[\]”」』’\"]", m[2][:12]):
        number = int(m[1])
        if number == state["top"] + 1 or (state["top"] == 0 and number <= 3):
            state["top"] = number
            return 1, f"{number}. {m[2][:40].strip()}"
    return None


def _row_text(row):
    return " | ".join(_clean(c) for c in row if _clean(c))


def _column_edges(table):
    """표 조각의 열 경계(셀 왼쪽 x 좌표)를 모아, 3pt 안으로 붙은 값은 하나로 봅니다."""
    xs = sorted(round(cell[0]) for row in table.get("cell_bboxes") or [] for cell in row if cell)
    edges = []
    for x in xs:
        if not edges or x - edges[-1] > 3:
            edges.append(x)
    return edges


def _continues(previous, element):
    """앞 표가 쪽(단) 아래 끝까지 오고, 이 표가 바로 다음 쪽(단) 위에서 같은 열 수로 시작하면 이어진 표로 봅니다.

    notice_index 의 연속 표 판별은 머리글이 반복될 때만 묶습니다. 공고문에는 머리글 없이
    행만 이어지는 표(과천 소득표 2~4인 → 5~6인)가 많아 열 수가 같으면 함께 묶습니다.
    """
    if not previous or element["kind"] != "table" or not element["tables"]:
        return False
    before, after = previous["tables"][-1], element["tables"][0]
    if not before["rows"] or not after["rows"] or previous["footnotes"]:
        return False
    height = lambda t: t["page_bottom"] - t["page_top"]
    # 같은 표라면 표 좌우 끝과 열 경계(셀 왼쪽 x)가 쪽이 바뀌어도 그대로입니다. 열 수만 같은 다른 표를 거릅니다.
    # 병합 셀이 있는 행은 경계 일부가 빠지므로 표 전체 행의 경계를 모아 비교합니다.
    edges_before, edges_after = _column_edges(before), _column_edges(after)
    same_shape = (abs(before["bbox"][0] - after["bbox"][0]) < 4 and abs(before["bbox"][2] - after["bbox"][2]) < 4
                  and len(edges_before) == len(edges_after)
                  and all(abs(a - b) < 4 for a, b in zip(edges_before, edges_after)))
    return (same_shape and before["next_page_id"] == after["page_id"]
            and before["bbox"][3] > before["page_top"] + height(before) * .8
            and after["bbox"][1] < after["page_top"] + height(after) * .2
            and (len(before["rows"][-1]) == len(after["rows"][0])
                 or _row_text(after["rows"][0]) == _row_text(previous["tables"][0]["rows"][0])))


def _table_lines(element, skip_header=None):
    """표 조각들의 행을 '셀 | 셀 | …' 줄로 풉니다. 빈 셀은 빼고, 각주는 뒤에 붙입니다.

    skip_header 와 같은 첫 행(다음 쪽에 반복된 머리글)은 뺍니다.
    """
    lines = []
    for number, table in enumerate(element["tables"]):
        for index, row in enumerate(table["rows"]):
            if number == 0 and index == 0 and skip_header and _row_text(row) == skip_header:
                continue
            cells = [_clean(c) for c in row if _clean(c)]
            if cells:
                lines.append(" | ".join(cells))
    lines += [_clean(note["text"]) for note in element["footnotes"]]
    return "\n".join(lines)


def _pages_of(sources):
    pages = [s["pdf_page"] for s in sources]
    return min(pages), max(pages)


def chunk_pdf(data, source_url=""):
    """PDF 파일을 요소 단위 청크 dict 목록으로 바꿉니다.

    청크: id, kind('table' 또는 'text'), path, text, embed_text, page_start, page_end,
          sources(요소마다 PDF 쪽·인쇄 쪽·좌표·링크), tables(표 청크의 쪽별 행·셀 배열)
    """
    elements = layout_elements(data, source_url)
    state = dict(top=0, sub=(0, 0), section_size=_section_size(elements))
    path, chunks, pending = {}, [], []
    open_table = None  # 마지막으로 더한 표 청크와 그 표 요소. 다른 요소가 끼면 비웁니다.

    def add(kind, text, sources, tables=()):
        label = " > ".join(path[k] for k in sorted(path))
        last = chunks[-1] if chunks else None
        if (kind == "text" and last and last["kind"] == "text" and last["path"] == label and not pending
                and len(last["text"]) + len(text) < MAX_CHARS):
            last["text"] += "\n" + text
            last["sources"] += sources
            return
        head = [p["text"] for p in pending]
        sources = [s for p in pending for s in p["sources"]] + sources
        pending.clear()
        chunks.append(dict(kind=kind, path=label, text="\n".join(head + [text]), sources=list(sources),
                           tables=[dict(pdf_page=t["pdf_page"], bbox=t["bbox"], rows=t["rows"]) for t in tables]))

    for element in elements:
        text = PAGE_MARK.sub("", element["text"].strip())
        if not text or re.fullmatch(r"[-–]\s*\d+\s*[-–]", text):
            continue
        sources = [dict(pdf_page=s["pdf_page"], printed_page=s["printed_page"], bbox=s["bbox"],
                        source_url=s["source_url"]) for s in element["sources"]]
        if open_table and _continues(open_table["element"], element):
            # 쪽을 넘어 이어지는 표는 앞 표 청크에 행을 이어 붙입니다.
            chunk, first = open_table["chunk"], open_table["element"]["tables"][0]["rows"][0]
            chunk["text"] += "\n" + _table_lines(element, skip_header=_row_text(first))
            chunk["sources"] += sources
            chunk["tables"] += [dict(pdf_page=t["pdf_page"], bbox=t["bbox"], rows=t["rows"]) for t in element["tables"]]
            open_table["element"] = dict(element, tables=open_table["element"]["tables"][:1] + element["tables"])
            continue
        open_table = None
        rows = [r for t in element["tables"] for r in t["rows"]]
        # 한 줄짜리 표로 그려진 제목('3-1 | 대학생 계층')은 제목으로 봅니다.
        small_table = element["kind"] == "table" and len(rows) <= 1
        heading = (_element_heading(text, state, element.get("size"))
                   if element["kind"] != "table" or small_table else None)
        if element["kind"] == "table" and not heading:
            table = _table_lines(element) or text
            if len(table) < MIN_CHARS:
                # 머리글 한 줄 같은 작은 표는 문단처럼 앞뒤 글과 묶습니다.
                add("text", _clean(table), sources)
            else:
                add("table", table, sources, element["tables"])
                open_table = dict(chunk=chunks[-1], element=element)
            continue
        if heading:
            level, title = heading
            path = {k: v for k, v in path.items() if k < level}
            path[level] = title
            body = text.split("\n", 1)[1].strip() if "\n" in text else ""
            # 제목만 있는 요소는 다음 요소 앞에 붙입니다.
            if len(body) < MIN_CHARS / 2:
                pending.append(dict(text=_clean(text), sources=sources))
                continue
        lines = _clean(text)
        for start, end in _split_long(0, len(lines), lines):
            add("text", lines[start:end].strip(), sources)
    if pending:
        add("text", "", [])
    # 짧은 청크는 같은 제목 경로의 앞 청크(없으면 뒤 청크)에 붙입니다.
    merged = []
    for chunk in chunks:
        last = merged[-1] if merged else None
        if (last and len(chunk["text"]) < MIN_CHARS and last["path"] == chunk["path"]
                and len(last["text"]) + len(chunk["text"]) < max(MAX_CHARS, len(last["text"]) + MIN_CHARS)):
            last["text"] += "\n" + chunk["text"]
            last["sources"] += chunk["sources"]
        elif last and len(last["text"]) < MIN_CHARS and last["path"] == chunk["path"]:
            chunk = dict(chunk, text=last["text"] + "\n" + chunk["text"], sources=last["sources"] + chunk["sources"])
            merged[-1] = chunk
        else:
            merged.append(chunk)
    chunks = merged
    result = []
    for n, chunk in enumerate(chunks, 1):
        page_start, page_end = _pages_of(chunk["sources"]) if chunk["sources"] else (None, None)
        embed = (chunk["path"] + "\n" if chunk["path"] else "") + chunk["text"]
        result.append(dict(chunk, id=n, text=chunk["text"].strip(), embed_text=embed[:EMBED_LIMIT],
                           page_start=page_start, page_end=page_end))
    return result


def chunk_notice(data=None, pages=None, source_url=""):
    """PDF 파일이 있으면 요소 단위로, 없거나 읽지 못하면 쪽 글로 나눕니다."""
    if data:
        try:
            chunks = chunk_pdf(data, source_url)
            if chunks:
                return chunks
        except Exception:
            pass
    return [dict(chunk, kind="text", sources=[], tables=[]) for chunk in chunk_pages(pages or [])]
