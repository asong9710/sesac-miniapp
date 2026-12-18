"""검토를 마친 골든셋으로 Chroma 의미 검색(notice_store.semantic_search)을 평가합니다.

골든마다 질문(input)으로 검색해, 골든을 만들 때 쓴 청크(정답 청크)가 몇 위에 나오는지 봅니다.
- 정답 청크: 골든의 context 와 본문 줄(첫 줄 제목 경로 제외)이 가장 많이, 절반 이상 겹치는 Document 입니다.
  청크 번호나 제목 경로가 바뀌어도 본문으로 찾습니다.
- 두 범위로 잽니다. 공고 안: 그 공고(notice_id) 안에서만 검색 / 전체: 적재한 모든 공고에서 검색
- 지표: 1위·3위·5위 안 적중(정답 청크 하나라도), MRR(첫 정답 순위의 역수 평균),
  비교 유형처럼 정답 청크가 여럿이면 5위 안 재현율(정답 청크 중 5위 안에 든 비율)도 봅니다.

실행: uv run python evaluate_golden_search.py   (처음에는 저장 PDF 를 Chroma 에 적재하느라 몇 분 걸립니다)
검색 방식 바꾸기: --search keyword (Kiwi+BM25) / --search hybrid (BM25 + Chroma 를 RRF 로 합침)
보고서는 방식마다 따로 씁니다(docs/golden-search-evaluation[-keyword|-hybrid].md). 검색 평가끼리는 같은 지표라 서로 견줄 수 있습니다.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPORT = ROOT / "docs" / "golden-search-evaluation.md"
SEARCHES = dict(semantic="Chroma 의미 검색(bekko 임베딩, 코사인 유사도)",
                keyword="키워드 검색(Kiwi 명사·숫자 토큰 + BM25)",
                hybrid="하이브리드 검색(Kiwi+BM25 와 Chroma 의미 검색을 EnsembleRetriever RRF 로 합침)")


def search_function(name):
    if name == "semantic":
        from notice_store import semantic_search
        return semantic_search
    import notice_keyword
    return dict(keyword=notice_keyword.keyword_search, hybrid=notice_keyword.hybrid_search)[name]


def report_path(name):
    return REPORT if name == "semantic" else REPORT.with_name(f"golden-search-evaluation-{name}.md")
DEPTH = 20  # 정답이 이 순위 안에 없으면 '못 찾음'으로 셉니다.


def _body_lines(text):
    """청크 글의 첫 줄(제목 경로)을 빼고 남은 줄 집합. 제목 판별이 바뀌어 경로만 달라져도 같은 청크로 찾게 합니다."""
    return {line.strip() for line in text.split("\n")[1:] if line.strip()}


def gold_ids(golden, store):
    """골든 context 마다, 같은 공고에서 본문 줄이 가장 많이 겹치는 Document 를 정답으로 찾습니다.

    context 본문 줄의 절반 이상이 겹쳐야 정답으로 인정합니다(청크 경계가 크게 바뀌면 못 찾음으로 남습니다).
    """
    stored = store.get(where={"notice_id": golden["notice_id"]}, include=["documents"])
    found = []
    for context in golden["context"]:
        lines = _body_lines(context)
        if not lines:
            continue
        overlap, best = max(((len(lines & _body_lines(text)), id_) for id_, text in zip(stored["ids"], stored["documents"])),
                            default=(0, None))
        if best and overlap * 2 >= len(lines) and best not in found:
            found.append(best)
    return found


def rank_golden(golden, store, scope, search):
    gold = gold_ids(golden, store)
    found = search(golden["input"], k=DEPTH, store=store,
                   notice_id=golden["notice_id"] if scope == "공고 안" else None)
    ids = [f"{f['notice_id']}:{f['version']}:{f['chunk_id']}" for f in found]
    ranks = [ids.index(g) + 1 for g in gold if g in ids]
    return dict(gold=len(gold), first=min(ranks) if ranks else None,
                recall5=sum(r <= 5 for r in ranks) / len(gold) if gold else 0.0,
                top=found[0] if found else None, top_similarity=found[0]["similarity"] if found else None,
                gold_similarity=next((f.get("similarity") for f, i in zip(found, ids) if i in gold), None))


def summarize(rows):
    n = len(rows)
    hit = lambda k: sum(1 for r in rows if r["first"] and r["first"] <= k)
    return dict(n=n, hit1=hit(1), hit3=hit(3), hit5=hit(5),
                mrr=round(sum(1 / r["first"] for r in rows if r["first"]) / n, 3) if n else 0.0,
                recall5=round(sum(r["recall5"] for r in rows) / n, 3) if n else 0.0)


def evaluate(goldens, store, search=None):
    """골든마다 두 범위의 순위를 매기고, 범위·질문 유형별 요약을 돌려줍니다."""
    if search is None:
        from notice_store import semantic_search as search
    results = []
    for number, golden in enumerate(goldens, 1):
        for scope in ("공고 안", "전체"):
            results.append(dict(rank_golden(golden, store, scope, search), number=number, scope=scope,
                                question_type=golden["question_type"], input=golden["input"],
                                answerable=golden.get("answerable", True)))
    summary = {}
    for scope in ("공고 안", "전체"):
        rows = [r for r in results if r["scope"] == scope]
        summary[scope] = dict(전체=summarize(rows))
        for question_type in dict.fromkeys(r["question_type"] for r in rows):
            summary[scope][question_type] = summarize([r for r in rows if r["question_type"] == question_type])
    return results, summary


def report(results, summary, documents=0, notices=0, search="semantic"):
    title = "의미 검색" if search == "semantic" else dict(keyword="키워드 검색", hybrid="하이브리드 검색")[search]
    lines = [f"# 골든셋 {title} 평가", "",
             f"검토를 마친 골든 {len(results) // 2}개의 질문으로 {SEARCHES[search]}을 돌려 "
             f"정답 청크의 순위를 쟀다. 적재한 공고 {notices}개, 청크 {documents}개.", "",
             "## 요약", "", "| 범위 | 구분 | 골든 | 1위 | 3위 안 | 5위 안 | MRR | 5위 안 재현율 |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for scope, groups in summary.items():
        for name, s in groups.items():
            lines.append(f"| {scope} | {name} | {s['n']} | {s['hit1']} | {s['hit3']} | {s['hit5']} | {s['mrr']} | {s['recall5']} |")
    lines += ["", "## 골든별 순위", "", "| 번호 | 유형 | 질문 | 공고 안 순위 | 전체 순위 | 전체 1위 청크 |", "|---:|---|---|---:|---:|---|"]
    by_number = {}
    for r in results:
        by_number.setdefault(r["number"], {})[r["scope"]] = r
    for number, pair in by_number.items():
        inner, whole = pair["공고 안"], pair["전체"]
        top = whole["top"] or {}
        rank = lambda r: str(r["first"]) if r["first"] else f"{DEPTH}위 밖"
        note = "" if inner["answerable"] else " (답 없음)"
        lines.append(f"| {number} | {inner['question_type']}{note} | {inner['input']} | {rank(inner)} | {rank(whole)} | "
                     f"{top.get('notice_id', '')[:8]} #{top.get('chunk_id', '')} {(top.get('path') or '')[-30:]} |")
    option = "" if search == "semantic" else f" --search {search}"
    lines += ["", f"재실행: `uv run python evaluate_golden_search.py{option}`", ""]
    return "\n".join(lines)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="골든셋으로 공고 검색을 평가합니다.")
    parser.add_argument("--search", choices=list(SEARCHES), default="semantic")
    args = parser.parse_args()
    from notice_golden import GOLDEN_PATH, stored_documents
    from notice_store import load_documents, open_store
    goldens = json.loads(Path(GOLDEN_PATH).read_text(encoding="utf-8"))
    goldens = [g for g in goldens if g.get("review", "검토 전") != "검토 전"]
    store = open_store()
    documents = stored_documents()
    added = load_documents(documents, store)
    print(f"Chroma 적재: 청크 {len(documents)}개 중 새로 {added}개")
    results, summary = evaluate(goldens, store, search_function(args.search))
    text = report(results, summary, len(documents), len({d.metadata["notice_id"] for d in documents}), args.search)
    report_path(args.search).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
