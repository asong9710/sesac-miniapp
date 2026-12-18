"""실제 LH PDF·정답표로 검색→구조화→자격 비교를 오프라인 평가합니다."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from eligibility import CHECK, NO, OK, REVIEW, compare
from housing import _normalize_pages, _notice_pages
from notice_index import DEFAULT_INDEX, SOURCES, load_index, verify_pdf
from notice_rules import DEFAULT_RULES, extract_notice_rules, verified_table


ROOT = Path(__file__).resolve().parent
GOLD_FILES = ("lh-youth-income-ground-truth.md", "lh-youth-asset-ground-truth.md",
              "lh-youth-2026-income-ground-truth.md", "lh-youth-2026-asset-ground-truth.md")


def gold_rules():
    """구조화 결과와 독립된 사람이 작성한 연도별 정답표를 읽습니다."""
    expected = {}
    for filename in GOLD_FILES:
        for line in (ROOT / "docs" / filename).read_text(encoding="utf-8").splitlines():
            if not line.startswith(("| 서울-", "| 경기남부-", "| seoul_2026_", "| gyeonggi_2026_")):
                continue
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if "income" in filename:
                name, region, rank, subjects, people, amount, pdf_page, location = cells
                kind, verified_people = "월평균소득", int(people[0])
            else:
                name, region, rank, _, kind, _, amount, pdf_page, location = cells
                subjects, verified_people = None, None
            if name.startswith("seoul_2026_4-"):
                key = "seoul_2026_4"
            elif name.startswith("gyeonggi_2026_3_original-"):
                key = "gyeonggi_2026_3_original"
            elif name.startswith("gyeonggi_2026_3_corrected-"):
                key = "gyeonggi_2026_3_corrected"
            else:
                key = "seoul" if region == "서울" else "gyeonggi"
            source = next(source for source in SOURCES if source["key"] == key)
            printed = re.search(r"인쇄\s*(\d+)쪽", location)
            rule_id = name.replace("서울-", "seoul-").replace("경기남부-", "gyeonggi-")
            if kind == "자동차가액" and rule_id.endswith("-자동차"):
                rule_id = rule_id.replace("-자동차", "-자동차가액")
            expected[rule_id] = dict(
                key=key, region=region, notice_id=source["notice_id"], pdf_sha256=source["sha256"],
                file_id=source["file_id"], rank=int(rank), kind=kind, subjects=subjects,
                verified_people=verified_people, ceiling_won=int(amount.replace(",", "")),
                pdf_page=int(pdf_page), printed_page=int(printed[1]) if printed else int(pdf_page),
                side="오른쪽" if "오른쪽" in location else "전체",
            )
    if len(expected) != len(SOURCES) * 8:
        raise ValueError(f"정답표에 {len(SOURCES) * 8}건이 있어야 합니다: {len(expected)}건")
    return expected


def notice_from_pdf(source):
    path = ROOT / "data" / "notice_sources" / f"{source['sha256']}.pdf"
    data = path.read_bytes()
    verify_pdf(data, source)
    return dict(notice_id=f"LH:{source['notice_id']}", title=source["title"],
                notice_url=("https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/"
                            f"selectWrtancInfo.do?panId={source['notice_id']}"),
                pdf=f"https://apply.lh.or.kr/lhapply/lhFile.do?fileid={source['file_id']}",
                pdf_sha256=sha256(data).hexdigest(), pages=_normalize_pages(_notice_pages(data)))


def profile(**changes):
    values = dict(age=29, home="무주택", marriage="미혼", national="대한민국 국적",
                  alternative="해당 없음", priority="해당 없음", monthly=400,
                  assets=0, car=0, members=2, family_monthly=0, family_assets=0, family_car=0)
    values.update(changes)
    return values


def check_for(result, expected):
    rank, kind = expected["rank"], expected["kind"]
    phrase = "차량가액" if kind == "자동차가액" else kind
    matches = [check for check in result["checks"] if check["확인 항목"].startswith(f"{rank}순위 ")
               and phrase in check["확인 항목"]]
    if len(matches) != 1:
        raise ValueError(f"{rank}순위 {kind} 비교 항목 {len(matches)}개")
    return matches[0]


def input_for(expected, won):
    rank, kind = expected["rank"], expected["kind"]
    key = ("family_" if rank == 2 else "") + {
        "월평균소득": "monthly", "총자산": "assets", "자동차가액": "car"}[kind]
    values = {key: won / 10000}
    if rank == 2:
        values["members"] = expected["verified_people"] if kind == "월평균소득" else 2
    return values


def record(cases, name, expected, actual):
    cases.append(dict(name=name, passed=actual == expected, expected=expected, actual=actual))


def evaluate():
    gold = gold_rules()
    index = load_index(DEFAULT_INDEX)
    documents = {doc["notice_id"]: doc for doc in index["documents"]}
    extracted = extract_notice_rules(DEFAULT_INDEX)["rules"]
    saved = json.loads(DEFAULT_RULES.read_text(encoding="utf-8"))["rules"]
    found = {row["id"]: row for row in extracted}
    cases, rows, notices = [], [], {}

    record(cases, "색인 공고 건수", len(SOURCES), len(documents))
    record(cases, "검색·구조화 기준 건수", len(SOURCES) * 8, len(extracted))
    record(cases, "저장 기준과 재추출 결과 일치", extracted, saved)
    for source in SOURCES:
        notice = notice_from_pdf(source)
        notices[source["key"]] = notice
        doc = documents[source["notice_id"]]
        record(cases, f"{source['key']} 원문·색인 해시", source["sha256"], doc["sha256"])
        for rank in (2, 3):
            result, table_number, row_number = verified_table(DEFAULT_INDEX, source["key"], rank)
            table = result["chunk"]["tables"][table_number]
            record(cases, f"{source['key']} {rank}순위 표 검색", (source["notice_id"], f"{rank}순위"),
                   (result["notice_id"], table["rows"][row_number][0]))

    for id, expected in gold.items():
        row = found.get(id)
        if row is None:
            record(cases, f"{id} 구조화", "정답 행", "검색 실패")
            continue
        source = row["source"]
        observed = {key: row.get(key) for key in
                    ("notice_id", "pdf_sha256", "rank", "kind", "subjects", "verified_people", "ceiling_won")}
        wanted = {key: expected[key] for key in observed}
        record(cases, f"{id} 구조화", wanted, observed)
        page = {key: source[key] for key in ("pdf_page", "printed_page", "side")}
        expected_page = {key: expected[key] for key in page}
        record(cases, f"{id} 쪽·영역", expected_page, page)
        document = documents[expected["notice_id"]]
        chunk = next(item for item in document["chunks"] if item["id"] == source["chunk_id"])
        table = chunk["tables"][source["table_number"]]
        column = 1 if expected["kind"] == "월평균소득" else 2
        expected_cell = (f"{expected['rank']}순위", column, "소득기준" if column == 1 else "자산기준",
                         source["cell_text"], source["cell_bbox"])
        observed_cell = (table["rows"][source["row_number"]][0], source["column_number"],
                         table["rows"][0][source["column_number"]],
                         table["rows"][source["row_number"]][source["column_number"]],
                         table["cell_bboxes"][source["row_number"]][source["column_number"]])
        record(cases, f"{id} 원문 행·열·셀", expected_cell, observed_cell)
        url = f"https://apply.lh.or.kr/lhapply/lhFile.do?fileid={expected['file_id']}#page={expected['pdf_page']}"
        record(cases, f"{id} 원문 링크", url, source["source_url"])
        notice = notices[expected["key"]]
        if next(source for source in SOURCES if source["key"] == expected["key"]).get("superseded_by"):
            rows.append(dict(id=id, kind=expected["kind"], rank=expected["rank"],
                             ceiling_won=expected["ceiling_won"], pdf_page=expected["pdf_page"],
                             printed_page=expected["printed_page"], at="정정본 적용", over="정정본 적용",
                             evidence=f"PDF {expected['pdf_page']}쪽 · 인쇄 {expected['printed_page']}쪽"))
            continue
        at = check_for(compare(notice, profile(**input_for(expected, expected["ceiling_won"]))), expected)
        over = check_for(compare(notice, profile(**input_for(expected, expected["ceiling_won"] + 1))), expected)
        record(cases, f"{id} 상한과 동일", OK, at["결과"])
        record(cases, f"{id} 상한 +1원", NO, over["결과"])
        evidence = f"PDF {expected['pdf_page']}쪽 · 인쇄 {expected['printed_page']}쪽"
        if expected["side"] != "전체":
            evidence += f" {expected['side']}"
        record(cases, f"{id} 비교 근거", evidence, at["근거"])
        rows.append(dict(id=id, kind=expected["kind"], rank=expected["rank"],
                         ceiling_won=expected["ceiling_won"], pdf_page=expected["pdf_page"],
                         printed_page=expected["printed_page"], at=at["결과"], over=over["결과"],
                         evidence=at["근거"]))

    seoul, gyeonggi = notices["seoul"], notices["gyeonggi"]
    seoul_2026 = notices["seoul_2026_4"]
    original_2026 = notices["gyeonggi_2026_3_original"]
    corrected_2026 = notices["gyeonggi_2026_3_corrected"]
    scenarios = [
        ("2순위 검증 인원 누락", seoul, profile(members=None),
         lambda r: check_for(r, gold["seoul-2-2"])["결과"], CHECK),
        ("2순위 합산 소득 누락", seoul, profile(family_monthly=None),
         lambda r: check_for(r, gold["seoul-2-2"])["결과"], CHECK),
        ("3순위 자산 누락", seoul, profile(assets=None),
         lambda r: check_for(r, gold["seoul-3-총자산"])["결과"], CHECK),
        ("3순위 소득 구간이 상한을 걸침", seoul, profile(monthly=(430, 440)),
         lambda r: check_for(r, gold["seoul-3-1"])["결과"], CHECK),
        ("2순위 부모 범위 미검증", seoul, profile(monthly=500, family_monthly=600),
         lambda r: (r["status"], next(c["결과"] for c in r["checks"] if c["확인 항목"] == "2순위 부모 검증 범위")),
         (REVIEW, CHECK)),
        ("2순위 탈락과 3순위 통과 분리", seoul, profile(members=3, family_monthly=800, monthly=300),
         lambda r: (r["rank"], check_for(r, gold["seoul-2-3"])["결과"]), (3, NO)),
        ("서울 자동차 4천만 원", seoul, profile(car=4000),
         lambda r: check_for(r, gold["seoul-3-자동차가액"])["결과"], NO),
        ("경기남부 자동차 4천만 원", gyeonggi, profile(car=4000),
         lambda r: check_for(r, gold["gyeonggi-3-자동차가액"])["결과"], OK),
        ("서울 PDF 해시 변경", dict(seoul, pdf_sha256="0" * 64), profile(),
         lambda r: (r["status"], bool(r.get("verified_limits"))), ("자동 판단 불가", False)),
        ("서울·경기남부 PDF ID 교차", dict(seoul, pdf=gyeonggi["pdf"]), profile(),
         lambda r: (r["status"], bool(r.get("verified_limits"))), ("자동 판단 불가", False)),
        ("서울·경기남부 공고 ID 교차", dict(seoul, notice_url=gyeonggi["notice_url"]), profile(),
         lambda r: (r["status"], bool(r.get("verified_limits"))), ("자동 판단 불가", False)),
        ("2026년 새 소득 상한 적용", seoul_2026, profile(monthly=440),
         lambda r: (r["rank"], check_for(r, gold["seoul_2026_4-3-1"])["결과"]), (3, OK)),
        ("2025년 금액을 2026년에 혼용하지 않음", seoul_2026, profile(car=4400),
         lambda r: check_for(r, gold["seoul_2026_4-3-자동차가액"])["결과"], OK),
        ("2026년 경기남부 원본 사용 중단", original_2026, profile(),
         lambda r: (r["status"], bool(r.get("verified_limits"))), ("자동 판단 불가", False)),
        ("2026년 경기남부 정정본 적용", corrected_2026, profile(monthly=440),
         lambda r: (r["rank"], check_for(r, gold["gyeonggi_2026_3_corrected-3-1"])["근거"]),
         (3, "PDF 4쪽 · 인쇄 4쪽")),
        ("2026년 원본 ID와 정정 PDF 혼합 차단", dict(original_2026, pdf=corrected_2026["pdf"],
                                               pdf_sha256=corrected_2026["pdf_sha256"]), profile(),
         lambda r: r["status"], "자동 판단 불가"),
    ]
    for name, notice, values, observe, expected in scenarios:
        record(cases, name, expected, observe(compare(notice, values)))

    return dict(schema_version=1, sample_count=len(SOURCES), rule_count=len(rows),
                case_count=len(cases), passed=sum(case["passed"] for case in cases),
                failed=[case for case in cases if not case["passed"]],
                rows=rows, scenarios=[case for case in cases if case["name"] in {x[0] for x in scenarios}])


def markdown(report):
    lines = ["# LH 청년매입임대 검색·자격 비교 통합 평가", "",
             "저장된 2025·2026년 LH 청년매입임대 공식 PDF를 사용한 오프라인 평가다. PDF 해시를 확인하고 원문 색인에서 2·3순위 표를 검색·재추출해 정답표 및 자격 비교 결과와 대조했다. 경기남부 2026년 원본과 정정본은 별도 버전으로 색인하고 운영 비교에는 정정본만 사용한다.", "",
             f"**결과: {report['passed']}/{report['case_count']}개 검사항목 통과.** PDF {report['sample_count']}건, 기준 {report['rule_count']}건, 예외 사례 {len(report['scenarios'])}건을 포함한다.", "",
             "| 정답 ID | 항목 | 상한(원) | PDF/인쇄 쪽 | 상한과 동일 | +1원 |", "|---|---|---:|---|---|---|"]
    for row in report["rows"]:
        lines.append(f"| {row['id']} | {row['kind']} | {row['ceiling_won']:,} | {row['pdf_page']}/{row['printed_page']} | {row['at']} | {row['over']} |")
    lines += ["", "## 예외 사례", "", "| 사례 | 결과 |", "|---|---|"]
    for case in report["scenarios"]:
        lines.append(f"| {case['name']} | {'통과' if case['passed'] else '실패'} |")
    lines += ["", "## 평가 범위", "",
              "- 검색·구조화 정답은 2025·2026년 소득·자산 정답표 4개의 금액·인원·PDF 쪽·인쇄 쪽·영역이다. 저장 기준과 재추출 결과도 비교했다.",
              "- 기준값에 대한 항목별 비교를 평가했다. 실제 신청자의 공적 월평균소득·자산 평가액과 부모 검증 대상 범위는 이 평가에서 확정하지 않는다. 2순위 부모 범위는 계속 확인 필요로 표시한다.",
              "- 다섯 PDF 버전에 대한 오프라인 결과다. 이 표본 밖의 새 공고, OCR 문서 및 실제 운영 중 외부 API 응답의 정확도를 뜻하지 않는다.", "",
              "재실행: `uv run python evaluate_notice_pipeline.py`", ""]
    if report["failed"]:
        lines += ["## 실패 항목", ""]
        for case in report["failed"]:
            lines.append(f"- {case['name']}: 기대 {case['expected']}, 실제 {case['actual']}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="LH 공고 검색·비교 통합 평가")
    parser.add_argument("--json", type=Path, default=ROOT / "data" / "notice_evaluation.json")
    parser.add_argument("--markdown", type=Path, default=ROOT / "docs" / "notice-evaluation.md")
    args = parser.parse_args()
    result = evaluate()
    args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.markdown.write_text(markdown(result), encoding="utf-8")
    print(f"검사항목 {result['passed']}/{result['case_count']}개 통과 · {args.markdown}")
    if result["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
