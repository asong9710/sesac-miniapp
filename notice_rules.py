"""색인된 LH 청년매입임대 표의 2·3순위 소득·자산 기준을 검증해 저장합니다."""
import argparse
import json
from pathlib import Path
import re

from notice_index import DEFAULT_INDEX, atomic_write, load_index, normalize, search_index


DEFAULT_RULES = Path(__file__).resolve().parent / "data" / "notice_rules.json"
HEADERS = ["순위", "소득기준", "자산기준"]


def verified_table(index_path, notice, rank):
    """검색 결과 중 자격 기준표의 정확한 머리글·순위 행 하나만 받습니다."""
    query = f"{rank}순위 소득기준 자산기준"
    candidates = search_index(query, notice, limit=20, context=0, path=index_path)
    matches = []
    for result in candidates:
        chunk = result["chunk"]
        if chunk["kind"] != "table" or not chunk.get("heading"):
            continue
        if "소득자산기준" not in normalize(chunk["heading"]["text"]):
            continue
        for table_number, table in enumerate(chunk["tables"]):
            if table["rows"][0] != HEADERS:
                continue
            for row_number, row in enumerate(table["rows"][1:], 1):
                if row[0] == f"{rank}순위":
                    matches.append((result, table_number, row_number))
    if len(matches) != 1:
        raise ValueError(f"{notice} {rank}순위의 자격 기준표가 {len(matches)}개 검색됐습니다.")
    return matches[0]


def source_location(result, table_number, row_number, column_number):
    chunk = result["chunk"]
    table = chunk["tables"][table_number]
    cell = table["cell_bboxes"][row_number][column_number]
    if (cell is None or cell[0] < table["bbox"][0] or cell[1] < table["bbox"][1]
            or cell[2] > table["bbox"][2] or cell[3] > table["bbox"][3]
            or not table["row_bboxes"][row_number][1] <= cell[1] < cell[3]
            <= table["row_bboxes"][row_number][3]):
        raise ValueError("원문 셀의 위치를 검증할 수 없습니다.")
    return dict(chunk_id=chunk["id"], table_number=table_number,
                row_number=row_number, column_number=column_number,
                column_label=HEADERS[column_number], row_label=table["rows"][row_number][0],
                cell_text=table["rows"][row_number][column_number],
                cell_bbox=cell, row_bbox=table["row_bboxes"][row_number],
                table_bbox=table["bbox"], pdf_page=table["pdf_page"],
                printed_page=table["printed_page"], side=table["side"],
                source_url=table["source_url"])


def income_subject(rank, cell):
    compact = normalize(cell)
    marker = "본인과부모의월평균소득" if rank == 2 else "본인의월평균소득"
    if marker not in compact or "100%이하" not in compact:
        raise ValueError(f"{rank}순위 소득 합산 대상이나 비교 연산자를 확인할 수 없습니다.")
    return "본인과 검증 대상 부모" if rank == 2 else "본인"


def income_rules(document, result, table_number, row_number):
    rank = int(result["chunk"]["tables"][table_number]["rows"][row_number][0][0])
    source = source_location(result, table_number, row_number, 1)
    subject = income_subject(rank, source["cell_text"])
    amounts = re.findall(r"\((\d+)인\)\s*([\d,]+)원", source["cell_text"])
    expected_people = {1, 2, 3} if rank == 2 else {1}
    if len(amounts) != len(expected_people) or {int(n) for n, _ in amounts} != expected_people:
        raise ValueError(f"{rank}순위 소득 기준표의 검증 인원이 불완전합니다.")
    notes = [dict(text=note["text"], pdf_page=note["pdf_page"],
                  printed_page=note["printed_page"], bbox=note["bbox"],
                  source_url=note["source_url"])
             for note in result["chunk"]["footnotes"]]
    if not any("가산 적용한 금액" in note["text"] for note in notes):
        raise ValueError("소득 가산 각주가 표에 연결되지 않았습니다.")
    if rank == 2 and not any("부모의 범위" in note["text"] for note in notes):
        raise ValueError("2순위 부모 검증 범위 각주가 없습니다.")
    return [dict(id=f"{document['key']}-{rank}-{people}", notice_id=document["notice_id"],
                 pdf_sha256=document["sha256"], kind="월평균소득", rank=rank,
                 subjects=subject, verified_people=int(people), ceiling_won=int(amount.replace(",", "")),
                 operator="<=", source=source, footnotes=notes)
            for people, amount in amounts]


def asset_rules(document, result, table_number, row_number):
    rank = int(result["chunk"]["tables"][table_number]["rows"][row_number][0][0])
    source = source_location(result, table_number, row_number, 2)
    cell = source["cell_text"]
    expected_program = "국민임대주택" if rank == 2 else "행복주택(청년)"
    if expected_program not in cell:
        raise ValueError(f"{rank}순위의 자산 기준 유형이 일치하지 않습니다.")
    notes = [dict(text=note["text"], pdf_page=note["pdf_page"],
                  printed_page=note["printed_page"], bbox=note["bbox"],
                  source_url=note["source_url"])
             for note in result["chunk"]["footnotes"]]
    rules = []
    for kind, pattern in (("총자산", r"총자산\s*([\d,]+)\s*만원\s*이하"),
                          ("자동차가액", r"자동차\s*([\d,]+)\s*만원\s*이하")):
        amounts = re.findall(pattern, cell)
        if len(amounts) != 1:
            raise ValueError(f"{rank}순위 {kind} 상한이 원문 자산 열에 하나로 확인되지 않습니다.")
        rules.append(dict(id=f"{document['key']}-{rank}-{kind}", notice_id=document["notice_id"],
                          pdf_sha256=document["sha256"], kind=kind, rank=rank,
                          subjects=None, verified_people=None,
                          ceiling_won=int(amounts[0].replace(",", "")) * 10000,
                          operator="<=", source=source, footnotes=notes))
    return rules


def extract_notice_rules(index_path=DEFAULT_INDEX):
    """검색된 각 공고·순위의 자격 표가 불명확하면 전체 생성 작업을 실패시킵니다."""
    index = load_index(index_path)
    rules = []
    for document in index["documents"]:
        rules.extend(extract_document_rules(index_path, document))
    return dict(schema_version=1, rules=rules)


def extract_document_rules(index_path, document):
    """한 PDF 버전의 기준만 재추출해 승인 검토에 사용합니다."""
    rules = []
    for rank in (2, 3):
        result, table_number, row_number = verified_table(index_path, document["key"], rank)
        if result["notice_id"] != document["notice_id"] or result["sha256"] != document["sha256"]:
            raise ValueError("검색된 표의 공고 또는 PDF 버전이 일치하지 않습니다.")
        rules.extend(income_rules(document, result, table_number, row_number))
        rules.extend(asset_rules(document, result, table_number, row_number))
    return rules


def build_rules(output=DEFAULT_RULES, index_path=DEFAULT_INDEX):
    payload = extract_notice_rules(index_path)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(output, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode())
    return payload


def main():
    parser = argparse.ArgumentParser(description="LH 청년매입임대 2·3순위 기준표 구조화")
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX, help="원문 색인 경로")
    parser.add_argument("--output", type=Path, default=DEFAULT_RULES, help="검증된 기준 저장 경로")
    args = parser.parse_args()
    try:
        result = build_rules(args.output, args.index)
    except (OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, f"기준을 구조화하지 못했습니다 · {error}\n")
    print(f"공고 {len({rule['notice_id'] for rule in result['rules']})}건의 소득·자산 기준 {len(result['rules'])}건을 검증해 저장했습니다 · {args.output}")


if __name__ == "__main__":
    main()
