"""답 생성 프롬프트(v1 · v2)를 검색 4가지(의미 · 키워드 · 하이브리드 · 하이브리드+리랭킹)에서 견줍니다.

evaluate_rag.py 로 만든 Jev 결과 8개를 모아 표로 만듭니다.
- 답 지표: 충실도 · 답변 관련성 · 답 정확도 (Jev). v2 는 같은 답을 두 번 재 평균낸 값입니다.
- 근거 지표: 근거 정밀도 · 재현율 · 관련성. 프롬프트와 상관이 없어 검색기별로 한 번 잰 값입니다.
- 핵심 사실 포함률: 골든마다 정답에 꼭 들어가야 할 사실(data/goldens/notice_facts.json)이 답에 들어 있는 비율.
  판사 모델 없이 글자로 확인합니다(띄어쓰기 · 쉼표 · 물결표는 무시, '|' 로 나눈 표기 중 하나만 있으면 포함).

실행: uv run python evaluate_prompt.py   (결과: docs/prompt-evaluation.md)
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EVAL_DIR = ROOT / "data" / "evaluations"
FACTS_PATH = ROOT / "data" / "goldens" / "notice_facts.json"
REPORT = ROOT / "docs" / "prompt-evaluation.md"
RETRIEVERS = dict(semantic="의미", keyword="키워드", hybrid="하이브리드", rerank="하이브리드+리랭킹")
PROMPTS = ("v1", "v2", "v3", "v4", "v5", "v5b", "v6")
ANSWER = ["faithfulness", "answer_relevancy", "answer_correctness"]
CONTEXT = ["context_precision", "context_recall", "context_relevancy"]
LABELS = dict(faithfulness="충실도", answer_relevancy="답변 관련성", answer_correctness="답 정확도",
              context_precision="근거 정밀도", context_recall="근거 재현율", context_relevancy="근거 관련성")


def result_file(retriever, prompt):
    tail = "_".join(t for t in ("jev", "" if retriever == "semantic" else retriever, "" if prompt == "v1" else prompt) if t)
    return EVAL_DIR / f"rag_eval_{tail}.json"


def _plain(text):
    return re.sub(r"[\s,~]", "", text or "")


def fact_check(answer, facts):
    """(들어 있는 사실, 빠진 사실). 사실 하나는 '|' 로 나눈 표기 중 하나만 답에 있으면 들어 있는 것으로 봅니다."""
    plain = _plain(answer)
    found, missing = [], []
    for fact in facts:
        (found if any(_plain(option) in plain for option in fact.split("|")) else missing).append(fact)
    return found, missing


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 3) if values else None


def summarize(results, facts):
    """결과 목록 → 지표별 평균, 핵심 사실 포함률, 문항별 빠진 사실."""
    row = {name: _mean(r["scores"][name]["score"] for r in results) for name in ANSWER + CONTEXT}
    checks = [fact_check(r["answer"], facts.get(r["input"], [])) for r in results]
    row["fact_recall"] = _mean(len(f) / (len(f) + len(m)) for f, m in checks if f or m)
    row["missing"] = [m for _, m in checks]
    lengths = [len(r["answer"]) for r in results]
    row["length"] = round(sum(lengths) / len(lengths)) if lengths else None
    row["longest"] = max(lengths, default=None)
    return row


def report(table, goldens):
    lines = ["# 답 생성 프롬프트 비교 (검색 4가지 × 프롬프트, Jev)", "",
             f"검토를 마친 골든 {len(goldens)}개. 답 지표는 Jev 로 쟀고 v2 부터는 같은 답을 두 번 재 평균냈다(v1 은 한 번). "
             "근거 지표는 프롬프트와 상관이 없어 검색기별로 한 번 잰 값이다. "
             "핵심 사실 포함률은 판사 모델 없이 글자로 확인했다. 답 길이는 글자 수(정답 평균 170자).  골든이 10개뿐이라 평균 차이 0.05 미만은 차이 없음으로 본다.", "",
             "## 답 지표와 핵심 사실 포함률", "",
             "| 검색 | 프롬프트 | 충실도 | 답변 관련성 | 답 정확도 | 핵심 사실 포함률 | 평균 답 길이 | 가장 긴 답 |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for retriever, label in RETRIEVERS.items():
        for prompt in PROMPTS:
            row = table.get((retriever, prompt))
            if row:
                lines.append(f"| {label} | {prompt} | {row['faithfulness']} | {row['answer_relevancy']} | "
                             f"{row['answer_correctness']} | {row['fact_recall']} | {row['length']}자 | {row['longest']}자 |")
    lines += ["", "## 근거 지표 (검색기별)", "", "| 검색 | 근거 정밀도 | 근거 재현율 | 근거 관련성 |", "|---|---:|---:|---:|"]
    for retriever, label in RETRIEVERS.items():
        row = table.get((retriever, "v1"))
        if row:
            lines.append(f"| {label} | {row['context_precision']} | {row['context_recall']} | {row['context_relevancy']} |")
    lines += ["", "## 문항별 빠진 핵심 사실", "", "| 번호 | 질문 | " + " | ".join(
        f"{RETRIEVERS[r]} {p}" for r in RETRIEVERS for p in PROMPTS if (r, p) in table) + " |",
              "|---:|---|" + "---|" * len(table)]
    for number, golden in enumerate(goldens):
        cells = [", ".join(table[(r, p)]["missing"][number]) or "없음" for r in RETRIEVERS for p in PROMPTS if (r, p) in table]
        lines.append(f"| {number + 1} | {golden['input'][:30]} | " + " | ".join(cells) + " |")
    lines += ["", "재실행: `uv run python evaluate_prompt.py`", ""]
    return "\n".join(lines)


def main():
    facts = {f["input"]: f["facts"] for f in json.loads(FACTS_PATH.read_text(encoding="utf-8"))}
    table, goldens = {}, []
    for retriever in RETRIEVERS:
        for prompt in PROMPTS:
            path = result_file(retriever, prompt)
            if not path.exists():
                print(f"없음: {path.name}")
                continue
            results = json.loads(path.read_text(encoding="utf-8"))["results"]
            goldens = goldens or results
            table[(retriever, prompt)] = summarize(results, facts)
    REPORT.write_text(report(table, goldens), encoding="utf-8")
    for (retriever, prompt), row in table.items():
        print(RETRIEVERS[retriever], prompt, {LABELS.get(k, k): v for k, v in row.items() if k != "missing"})
    print(f"저장: {REPORT}")


if __name__ == "__main__":
    main()
