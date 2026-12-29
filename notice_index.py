"""공고 버전별 PDF 원문을 표·각주와 함께 색인하고 키워드로 검색합니다."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata

import pdfplumber

from housing import LH_XLSX_MAX_BYTES, _download_lh


ROOT = Path(__file__).resolve().parent
DEFAULT_INDEX = ROOT / "data" / "notice_index.json"
SCHEMA_VERSION = 2
SOURCES = (
    dict(key="seoul", notice_id="2015122300018827", file_id="63583871",
         title="[정정공고][서울지역본부] 25년 3차 청년 매입임대주택 예비입주자 모집공고",
         published="2025-09-11", columns=1, page_count=25,
         sha256="cbc70282b6ab3275b0da5a38c03df14dab2049e12a81c49bcd00944e12aa3420"),
    dict(key="gyeonggi", notice_id="2015122300019211", file_id="64851002",
         title="[경기남부] 25년 4차 청년 매입임대주택 예비입주자 모집공고",
         published="2025-12-18", columns=2, page_count=14,
         sha256="96afb9156dc679dad9b5576b799a2949518fcfd6b59021bddb244fbd2952b1cd"),
    dict(key="seoul_2026_4", notice_id="2015122300021160", file_id="69762607",
         title="[서울지역본부] 26년 4차 청년 매입임대주택 예비입주자 모집공고",
         published="2026-12-03", columns=1, page_count=26,
         sha256="454afced0f15fac34941c411d98e1870eacb3e9bbbb18c5924b2843fe56955cd"),
    dict(key="gyeonggi_2026_3_original", notice_id="2015122300020621", file_id="68324887",
         title="[경기남부] 26년 3차 청년 매입임대주택 예비입주자 모집공고",
         published="2026-08-27", columns=1, page_count=27,
         sha256="5215a1b33df6051d352be7a678ccef3cf2590421dfc74773e232e96a4e5e1a4f",
         superseded_by="2015122300020688"),
    dict(key="gyeonggi_2026_3_corrected", notice_id="2015122300020688", file_id="68441895",
         title="[정정공고][경기남부] 26년 3차 청년 매입임대주택 예비입주자 모집공고",
         published="2026-08-27", columns=1, page_count=27,
         sha256="e327d37ee9cb641ede05c9387f9ddd3c2504ded8b8f603d9d1df1b548a65fecc",
         corrects="2015122300020621"),
)


def normalize(text):
    """띄어쓰기·숫자 쉼표·구두점 차이를 흡수하고 원문은 별도로 보존합니다."""
    return re.sub(r"[^\w%]", "", unicodedata.normalize("NFKC", text).lower())


def pdf_url(source):
    if source.get("source_url"):
        return source["source_url"]
    return f"https://apply.lh.or.kr/lhapply/lhFile.do?fileid={source['file_id']}"


def verify_pdf(data, source):
    if sha256(data).hexdigest() != source["sha256"]:
        raise ValueError(f"{source['key']} 원문 버전이 정답표와 다릅니다. 새 버전을 확인하세요.")


def location(parent, bbox):
    return dict(page_id=parent["id"], pdf_page=parent["pdf_page"],
                printed_page=parent["printed_page"], side=parent["side"],
                bbox=list(bbox), source_url=parent["source_url"])


def contains(outer, inner):
    return (outer[0] <= inner[0] and outer[1] <= inner[1]
            and outer[2] >= inner[2] and outer[3] >= inner[3])


def is_heading(text):
    return len(text) < 90 and bool(re.match(
        r"^[■□]|^\d+\s+[가-힣]|^※.*(?:산정방법|조회\s*안내|자료\s*출처)$|^•\s*(개요|요약|상세)$", text))


def text_blocks(region, tables):
    """표 밖의 글을 문단·제목·각주로 나누며 줄 좌표를 보존합니다."""
    def outside_table(obj):
        if obj.get("object_type") != "char":
            return True
        x = (obj["x0"] + obj["x1"]) / 2
        y = (obj["top"] + obj["bottom"]) / 2
        return not any(t.bbox[0] <= x <= t.bbox[2] and t.bbox[1] <= y <= t.bbox[3]
                       for t in tables)

    lines = region.filter(outside_table).extract_text_lines(return_chars=False)
    groups = []
    for line in lines:
        text = line["text"].strip()
        if not text or re.fullmatch(r"[-–]\s*\d+\s*[-–]", text):
            continue
        heading = is_heading(text)
        starts = heading or re.match(r"^[•●※*★①-⑳]|^[-－]\s|^\d+[.)]\s", text)
        separated = groups and groups[-1] and line["top"] - groups[-1][-1]["bottom"] > 8
        if not groups or starts or separated:
            groups.append([])
        groups[-1].append(line)
        # 제목 다음 줄은 항상 새로운 문단으로 시작합니다.
        if heading:
            groups.append([])
    blocks = []
    for group in filter(None, groups):
        text = "\n".join(line["text"] for line in group)
        bbox = [min(line["x0"] for line in group), group[0]["top"],
                max(line["x1"] for line in group), group[-1]["bottom"]]
        kind = "heading" if is_heading(text) else "paragraph"
        blocks.append(dict(kind=kind, text=text, bbox=bbox))
    return blocks


def page_elements(region, parent):
    found = sorted(region.find_tables(), key=lambda table: (table.bbox[1], table.bbox[0]))
    # 중첩 표는 바깥 표의 구성요소로 보관합니다.
    outer = [table for table in found if not any(
        other is not table and other.bbox != table.bbox and contains(other.bbox, table.bbox)
        for other in found)]
    blocks = text_blocks(region, outer)
    for table in outer:
        rows = table.extract()
        text = region.crop(table.bbox).extract_text() or ""
        heading = len(rows) == 1 and len(rows[0]) == 2 and (rows[0][0] or "").strip().isdigit()
        fragment = dict(location(parent, table.bbox), rows=rows, text=text,
                        row_bboxes=[list(row.bbox) for row in table.rows],
                        cell_bboxes=[[list(cell) if cell else None for cell in row.cells]
                                     for row in table.rows],
                        nested_tables=[dict(bbox=list(child.bbox), rows=child.extract())
                                       for child in found if child is not table
                                       and contains(table.bbox, child.bbox)], following_text="")
        blocks.append(dict(kind="heading" if heading else "table", text=text,
                           bbox=list(table.bbox), tables=[] if heading else [fragment]))
    blocks.sort(key=lambda block: (block["bbox"][1], block["bbox"][0]))
    elements = []
    for block in blocks:
        reference = location(parent, block["bbox"])
        if (elements and elements[-1]["kind"] == "table"
                and block["kind"] == "paragraph" and re.match(r"^[*※★]", block["text"])):
            note = dict(reference, text=block["text"])
            elements[-1]["footnotes"].append(note)
            elements[-1]["tables"][-1]["following_text"] += block["text"] + "\n"
            continue
        elements.append(dict(block, **{k: v for k, v in reference.items() if k != "bbox"},
                             sources=[reference], footnotes=[], tables=block.get("tables", [])))
    return elements


def continues_table(previous, current, pages):
    """인접 인쇄 쪽 경계에서 반복 머리글과 표 폭을 함께 확인합니다."""
    if previous["kind"] != "table" or current["kind"] != "table" or previous["footnotes"]:
        return False
    left, right = previous["tables"][-1], current["tables"][0]
    first, second = pages[left["page_id"]], pages[right["page_id"]]
    if first["next_id"] != second["id"]:
        return False
    header_left = [normalize(cell) for cell in left["rows"][0] if cell]
    header_right = [normalize(cell) for cell in right["rows"][0] if cell]
    if len(header_left) < 2 or header_left != header_right:
        return False
    width_left = (left["bbox"][2] - left["bbox"][0]) / (first["bbox"][2] - first["bbox"][0])
    width_right = (right["bbox"][2] - right["bbox"][0]) / (second["bbox"][2] - second["bbox"][0])
    return (left["bbox"][3] > first["bbox"][3] * .9
            and right["bbox"][1] < second["bbox"][3] * .12
            and abs(width_left - width_right) < .03)


def assemble_elements(elements, parents):
    pages = {page["id"]: page for page in parents}
    chunks = []
    heading = None
    for element in elements:
        if chunks and continues_table(chunks[-1], element, pages):
            target = chunks[-1]
            target["tables"].extend(element["tables"])
            target["sources"].extend(element["sources"])
            target["footnotes"].extend(element["footnotes"])
            target["text"] += "\n" + element["text"]
            continue
        if element["kind"] == "heading":
            heading = dict(text=element["text"], source=element["sources"][0])
        element["heading"] = heading
        element["id"] = f"{element['page_id']}:element:{len(chunks)}"
        chunks.append(element)
    for index, chunk in enumerate(chunks):
        notes = "\n".join(note["text"] for note in chunk["footnotes"])
        chunk["text"] = "\n".join(filter(None, [chunk["text"], notes]))
        heading_text = chunk["heading"]["text"] if chunk["heading"] else ""
        chunk["search_text"] = normalize(heading_text + "\n" + chunk["text"])
        chunk["status"] = "추출 완료"
        chunk["previous_id"] = chunks[index - 1]["id"] if index else None
        chunk["next_id"] = chunks[index + 1]["id"] if index + 1 < len(chunks) else None
    return chunks


def extract_document(data, source):
    """쪽 원문을 부모 문맥으로 유지하고 본문·제목·연속 표를 독립 청크로 만듭니다."""
    verify_pdf(data, source)
    parents, elements = [], []
    with pdfplumber.open(BytesIO(data)) as pdf:
        if len(pdf.pages) != source["page_count"]:
            raise ValueError("원문의 전체 PDF 쪽 수가 정답표와 다릅니다.")
        for number, page in enumerate(pdf.pages, 1):
            columns = source["columns"] if page.width > page.height else 1
            for column in range(columns):
                width = page.width / columns
                bbox = (column * width, 0, (column + 1) * width, page.height)
                region = page.crop(bbox)
                text = region.extract_text() or ""
                labels = re.findall(r"(?m)^\s*[-–]\s*(\d+)\s*[-–]\s*$", text)
                side = "전체" if columns == 1 else ("왼쪽", "오른쪽")[column]
                chunk_id = f"{source['notice_id']}:{source['sha256']}:{number}:{column}"
                parent = dict(
                    id=chunk_id, pdf_page=number, printed_page=int(labels[-1]) if labels else None,
                    side=side, bbox=list(bbox), text=text,
                    search_text=normalize(text),
                    status="추출 완료" if text.strip() else "텍스트 확인 필요",
                    source_url=f"{pdf_url(source)}#page={number}",
                )
                parents.append(parent)
                elements.extend(page_elements(region, parent))
            page.close()
    # PDF 쪽 경계를 넘어도 같은 문서 버전의 앞뒤 인쇄 쪽으로 이어집니다.
    for index, parent in enumerate(parents):
        parent["previous_id"] = parents[index - 1]["id"] if index else None
        parent["next_id"] = parents[index + 1]["id"] if index + 1 < len(parents) else None
    return dict(source, source_url=pdf_url(source), pages=parents,
                chunks=assemble_elements(elements, parents))


def atomic_write(path, data):
    """중단된 쓰기가 완성된 원문이나 색인으로 보이지 않게 합니다."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".notice-index-", delete=False) as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
        temporary = handle.name
    os.replace(temporary, path)


def build_index(output=DEFAULT_INDEX, pdf_dir=None):
    """두 원문이 모두 검증·추출된 뒤 완성한 색인을 원자적으로 교체합니다."""
    output = Path(output)
    source_dir = output.parent / "notice_sources"
    source_dir.mkdir(parents=True, exist_ok=True)
    documents = []
    for source in SOURCES:
        stored = source_dir / f"{source['sha256']}.pdf"
        if pdf_dir is not None:
            data = (Path(pdf_dir) / f"{source['key']}.pdf").read_bytes()
        elif stored.exists():
            data = stored.read_bytes()
        else:
            downloaded = _download_lh(pdf_url(source), LH_XLSX_MAX_BYTES)
            if downloaded is None:
                raise ValueError(f"{source['key']} 공식 PDF를 확보하지 못했습니다.")
            data = downloaded[0]
        document = extract_document(data, source)
        # 원문 파일은 해시를 이름으로 쓰며, 같은 이름의 다른 내용은 허용하지 않습니다.
        if stored.exists():
            verify_pdf(stored.read_bytes(), source)
        else:
            atomic_write(stored, data)
        document["local_pdf"] = str(stored.relative_to(output.parent))
        documents.append(document)
    payload = dict(schema_version=SCHEMA_VERSION, documents=documents)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    atomic_write(output, serialized.encode("utf-8"))
    return payload


def load_index(path=DEFAULT_INDEX):
    with Path(path).open(encoding="utf-8") as handle:
        index = json.load(handle)
    if index.get("schema_version") == 1:
        documents = [extract_document((Path(path).parent / doc["local_pdf"]).read_bytes(), doc)
                     for doc in index["documents"]]
        return dict(schema_version=SCHEMA_VERSION, documents=documents)
    if index.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("지원하지 않는 색인 형식입니다. 색인을 다시 생성하세요.")
    return index


def search_index(query, notice=None, limit=5, context=1, path=DEFAULT_INDEX):
    """모든 검색어가 있는 요소를 찾고 요청 시 부모·인접 쪽을 함께 반환합니다."""
    if limit < 1 or context < 0:
        raise ValueError("검색 개수는 1 이상, 인접 쪽 수는 0 이상이어야 합니다.")
    terms = list(dict.fromkeys(filter(None, (normalize(word) for word in query.split()))))
    if not terms:
        return []
    documents = load_index(path)["documents"]
    if notice is not None:
        documents = [doc for doc in documents if notice in (doc["key"], doc["notice_id"])]
        if not documents:
            raise ValueError("색인에 없는 공고입니다. seoul 또는 gyeonggi를 지정하세요.")
    results = []
    for document in documents:
        page_positions = {page["id"]: i for i, page in enumerate(document["pages"])}
        for chunk in document["chunks"]:
            body = chunk["search_text"]
            if not all(term in body for term in terms):
                continue
            # 같은 표에 모든 검색어가 있으면 본문 곳곳에 흩어진 일치보다 우선합니다.
            table_text = normalize("\n".join(table["text"] for table in chunk["tables"]))
            table_match = chunk["kind"] == "table" and all(term in table_text for term in terms)
            score = 10 * table_match + sum(min(body.count(term), 5) for term in terms)
            positions = [page_positions[ref["page_id"]] for ref in chunk["sources"]]
            start = max(0, min(positions) - context)
            end = max(positions) + context + 1
            neighbors = document["pages"][start:end] if context else []
            results.append(dict(notice_id=document["notice_id"], title=document["title"],
                                sha256=document["sha256"], local_pdf=document["local_pdf"],
                                score=score, chunk=chunk, context=neighbors))
    results.sort(key=lambda result: (-result["score"], result["notice_id"], result["chunk"]["pdf_page"],
                                     result["chunk"]["bbox"][0]))
    return results[:limit]


def display_text(text):
    """원문은 보존하고 터미널 표시에서는 연락처를 생략합니다."""
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[연락처 생략]", text)
    return re.sub(r"(?<!\d)(?:0\d{1,2}[-)\s]+\d{3,4}[-\s]+\d{4}|1\d{3}[-\s]+\d{4})(?!\d)",
                  "[연락처 생략]", text)


def main():
    parser = argparse.ArgumentParser(description="LH 공고 원문 색인 생성과 키워드 검색")
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX, help="색인 파일 경로")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="정답표의 두 공고를 색인")
    build.add_argument("--pdf-dir", type=Path, help="각 공고 키 이름의 PDF가 있는 폴더")
    search = commands.add_parser("search", help="공고 원문 검색")
    search.add_argument("query", help="띄어쓰기로 구분한 검색어")
    search.add_argument("--notice", help="seoul, gyeonggi 또는 LH 공고 ID")
    search.add_argument("--limit", type=int, default=3, help="최대 검색 결과 수")
    search.add_argument("--context", type=int, default=1, help="부모 문맥에 더할 앞뒤 인쇄 쪽 개수, 0이면 요소만 표시")
    args = parser.parse_args()
    try:
        if args.command == "build":
            index = build_index(args.index, args.pdf_dir)
            for doc in index["documents"]:
                print(f"{doc['title']} · PDF {doc['page_count']}쪽 · 검색 단위 {len(doc['chunks'])}개")
            print(f"색인 저장 완료 · {args.index}")
            return
        results = search_index(args.query, args.notice, args.limit, args.context, args.index)
        if not results:
            print("검색어를 모두 포함한 원문이 없습니다.")
        for result in results:
            chunk = result["chunk"]
            print(f"\n{result['title']}")
            for item in [chunk, *result["context"]]:
                label = "검색 결과" if item["id"] == chunk["id"] else "부모·인접 문맥"
                print(label)
                for ref in item.get("sources", [item]):
                    printed = ref['printed_page'] if ref['printed_page'] is not None else '확인 필요'
                    print(f"PDF {ref['pdf_page']}쪽 {ref['side']} · 인쇄 {printed}쪽")
                    print(ref["source_url"])
                if item.get("heading"):
                    print(display_text(item["heading"]["text"]))
                print(display_text(item["text"]))
    except Exception as error:
        parser.exit(1, f"처리하지 못했습니다 · {display_text(str(error))}\n")


if __name__ == "__main__":
    main()
