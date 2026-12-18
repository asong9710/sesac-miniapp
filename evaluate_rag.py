"""검토를 마친 골든셋으로 공고 RAG(notice_rag.answer)를 DeepEval 의 RAG 지표 6개로 잽니다.

RAGAS 지표와 DeepEval 지표의 짝
| RAGAS               | DeepEval                      | 보는 것 |
|---------------------|-------------------------------|---------|
| faithfulness        | FaithfulnessMetric            | 답의 주장이 검색한 근거와 어긋나지 않는가 |
| answer relevancy    | AnswerRelevancyMetric         | 답이 질문에 맞는 내용인가 |
| context precision   | ContextualPrecisionMetric     | 정답에 필요한 근거가 검색 결과 위쪽에 있는가 |
| context recall      | ContextualRecallMetric        | 정답(expected_output)의 내용이 검색한 근거에 다 있는가 |
| context relevancy   | ContextualRelevancyMetric     | 검색한 근거 가운데 질문과 관련된 내용의 비율 |
| answer correctness  | GEval '답 정확도'              | 답이 정답과 사실(금액·날짜·조건)이 같은가 |

심판 모델은 AGENTS.md 규칙대로 solar.py 의 chat 을 쓰는 notice_golden.SolarModel 이고, 판정 이유는 한국어로 받습니다.
결과: 문항별 점수·판정 이유·평균을 data/evaluations/rag_eval.json 과 docs/rag-evaluation.md 에 저장합니다.
실행: uv run python evaluate_rag.py   (Solar 를 문항마다 여러 번 부르므로 몇 분 걸리고 API 사용량이 듭니다)
심판 바꾸기: uv run python evaluate_rag.py --judge-model solar-pro-4 --answers-from data/evaluations/rag_eval.json
Jev 로 재기: uv run python evaluate_rag.py --method jev --answers-from data/evaluations/rag_eval.json
프롬프트 비교: uv run python evaluate_rag.py --method jev --retriever rerank --prompt v2 --answer-metrics-only \
              --contexts-from data/evaluations/rag_eval_jev_rerank.json --repeat 2
  (근거 지표 3개는 찾아온 근거만 보고 매기므로 프롬프트와 상관이 없어, 같은 검색기의 이전 결과에서 가져옵니다)
결과는 같은 평가 방식끼리만 견줍니다(Jev 는 Jev 와, 판사 모델은 판사 모델과).
"""
import argparse
import json
from pathlib import Path

import notice_golden  # deepeval 보다 먼저 불러와 .env 자동 읽기와 사용 통계 전송을 끕니다.
from deepeval.metrics import (AnswerRelevancyMetric, ContextualPrecisionMetric, ContextualRecallMetric,
                              ContextualRelevancyMetric, FaithfulnessMetric, GEval, JevEval)
from deepeval.metrics.jev_eval.questions import Noul, Score
from deepeval.test_case import LLMTestCase, SingleTurnParams

ROOT = Path(__file__).resolve().parent
RESULT_PATH = ROOT / "data" / "evaluations" / "rag_eval.json"
REPORT = ROOT / "docs" / "rag-evaluation.md"
METRICS = ["faithfulness", "answer_relevancy", "context_precision", "context_recall", "context_relevancy",
           "answer_correctness"]
ANSWER_METRICS = ["faithfulness", "answer_relevancy", "answer_correctness"]  # 답에 따라 바뀌는 지표
LABELS = dict(faithfulness="충실도", answer_relevancy="답변 관련성", context_precision="근거 정밀도",
              context_recall="근거 재현율", context_relevancy="근거 관련성", answer_correctness="답 정확도")


DEFAULT_JUDGE = "solar-mini-4-5"


RETRIEVERS = dict(semantic="Chroma 의미 검색", hybrid="하이브리드 검색(Kiwi+BM25 와 Chroma 를 RRF 로 합침)",
                  keyword="키워드 검색(Kiwi 명사·숫자 + BM25)",
                  rerank="하이브리드 검색 + 리랭킹(dragonkue/bge-reranker-v2-m3-ko, 후보 10 · 길이 1024)")


def output_paths(judge_model, retriever="semantic", prompt="v1"):
    """기본 심판이면 rag_eval.json·rag-evaluation.md, 다른 심판이면 이름 뒤에 모델 이름을 붙여 따로 저장합니다.
    의미 검색이 아닌 검색기로 잰 결과는 이름 뒤에 검색기 이름을 더 붙입니다(rag_eval_jev_hybrid.json)."""
    if judge_model == DEFAULT_JUDGE and retriever == "semantic" and prompt == "v1":
        return RESULT_PATH, REPORT
    tail = "" if judge_model == DEFAULT_JUDGE else judge_model
    tail = "_".join(t for t in (tail, "" if retriever == "semantic" else retriever, "" if prompt == "v1" else prompt) if t)
    return (RESULT_PATH.with_name(f"{RESULT_PATH.stem}_{tail}.json"),
            REPORT.with_name(f"{REPORT.stem}-{tail.replace('_', '-')}.md"))


JEV_BASE_URL = "https://api.timelyrouter.ai"
JEV_MODEL = "jev"
# 평가 방식이 다르면 점수 척도도 달라서, 결과는 같은 방식끼리만 견줍니다(Jev 는 Jev 와, 판사 모델은 판사 모델과).
METHODS = dict(llm="판사 모델(LLM)", jev="Jev(System One)")


def make_jev():
    """Jev 결정 모델. TypeSafeModel 로 부르고, 키는 환경 변수 TIMELY_API_KEY 에서 읽습니다(값은 출력하지 않음)."""
    import os
    from deepeval.models.system_one.typesafe_model import TypeSafeModel
    key = os.getenv("TIMELY_API_KEY")
    if not key:
        raise SystemExit("환경 변수 TIMELY_API_KEY 가 없어 Jev 를 부를 수 없습니다.")
    return TypeSafeModel(model=JEV_MODEL, api_key=key, base_url=JEV_BASE_URL)


def jev_metrics(jev, threshold=0.5):
    """Jev 로 재는 6지표. RAG 지표 5개는 eval_mode='system_one'(LLM 없이 Jev 가 판정)으로 돌리고,
    GEval 에는 Jev 방식이 없으므로 답 정확도는 같은 기준을 Jev 결정 질문으로 쓴 JevEval 로 잽니다.
    이유는 LLM 이 쓰지 않고 DeepEval 이 Jev 의 답과 확신도로 만든 정해진 형식의 글입니다."""
    common = dict(system_one_model=jev, eval_mode="system_one", threshold=threshold, async_mode=False)
    return dict(
        faithfulness=FaithfulnessMetric(include_reason=True, **common),
        answer_relevancy=AnswerRelevancyMetric(include_reason=True, **common),
        context_precision=ContextualPrecisionMetric(include_reason=True, **common),
        context_recall=ContextualRecallMetric(include_reason=True, **common),
        context_relevancy=ContextualRelevancyMetric(include_reason=True, **common),
        answer_correctness=JevEval(
            name="답 정확도",
            evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.EXPECTED_OUTPUT],
            questions=[
                Noul("실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 "
                     "어긋나는 값이나 단정이 없다."),
                Score("실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 "
                      "얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다.",
                      levels=["핵심 사실이 거의 없거나 정답과 다르다", "핵심 사실의 일부만 맞다",
                              "핵심 사실은 대부분 맞고 일부가 빠졌다", "핵심 사실을 모두 같은 값으로 담았다"])],
            system_one_model=jev, threshold=threshold, async_mode=False))


def make_metrics(model, threshold=0.5, jev=None):
    """지표 이름 → DeepEval 지표. 문항마다 새로 만들어 이전 문항의 점수·이유가 남지 않게 합니다.
    jev 를 주면 Jev 방식(jev_metrics)으로, 아니면 판사 모델(model) 방식으로 잽니다."""
    if jev is not None:
        return jev_metrics(jev, threshold)
    common = dict(model=model, threshold=threshold, async_mode=False)
    return dict(
        faithfulness=FaithfulnessMetric(include_reason=True, **common),
        answer_relevancy=AnswerRelevancyMetric(include_reason=True, **common),
        context_precision=ContextualPrecisionMetric(include_reason=True, **common),
        context_recall=ContextualRecallMetric(include_reason=True, **common),
        context_relevancy=ContextualRelevancyMetric(include_reason=True, **common),
        answer_correctness=GEval(
            name="답 정확도",
            evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.EXPECTED_OUTPUT],
            evaluation_steps=[
                "정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 뽑습니다.",
                "실제 답(actual output)이 그 사실을 같은 값으로 말하는지 하나씩 대조합니다. 표기가 달라도 값이 같으면 같다고 봅니다.",
                "정답과 다른 값이나 정답에 없는 단정이 있으면 크게 감점하고, 핵심 사실이 빠지면 빠진 만큼 감점합니다.",
                "정답이 '판단할 수 없다'는 답이면, 실제 답도 판단할 수 없다고 말하는지를 봅니다.",
                "판정 이유는 한국어로 씁니다."],
            **common))


def _measure(metric, case):
    try:
        metric.measure(case)
        return dict(score=round(float(metric.score), 3), passed=bool(metric.success), reason=metric.reason)
    except Exception as problem:  # 심판 응답을 못 읽는 등. 평균에서는 빼고 이유에 남깁니다.
        return dict(score=None, passed=False, reason=f"측정 실패: {problem}")


def evaluate_golden(golden, rag, model, saved_answer=None, jev=None, only=None, copied=None, repeat=1, threshold=0.5):
    """골든 하나에 RAG 로 답하고 6지표를 잽니다. 지표 하나가 실패해도 나머지는 계속 잽니다.

    saved_answer 를 주면 RAG 답은 그 글을 그대로 쓰고(근거 청크는 다시 검색), 심판만 바꿔 비교할 때 씁니다.
    only 를 주면 그 지표만 재고, 나머지는 copied(지표 이름 → 이전 점수)에서 가져옵니다.
    repeat 가 2 이상이면 같은 답을 그 횟수만큼 재서 평균을 냅니다(Jev 판정의 흔들림을 줄임). 회차별 점수는 runs 에 남깁니다.
    """
    reply = rag(golden["input"], notice_id=golden.get("notice_id"))
    if saved_answer is not None:
        reply = dict(reply, answer=saved_answer)
    case = LLMTestCase(input=golden["input"], actual_output=reply["answer"], expected_output=golden["expected_output"],
                       retrieval_context=reply["contexts"] or [""], context=golden.get("context"))
    names = list(only or METRICS)
    runs = {name: [] for name in names}
    for _ in range(max(1, repeat)):
        metrics = make_metrics(model, jev=jev)  # 회차마다 새로 만들어 앞 회차 점수가 남지 않게 합니다
        for name in names:
            runs[name].append(_measure(metrics[name], case))
    scores = {}
    for name in METRICS:
        if name not in runs:
            scores[name] = dict((copied or {}).get(name) or dict(score=None, passed=False, reason="재지 않음"), copied=True)
            continue
        values = [r["score"] for r in runs[name] if r["score"] is not None]
        if len(runs[name]) == 1:
            scores[name] = runs[name][0]
        else:
            mean = round(sum(values) / len(values), 3) if values else None
            scores[name] = dict(score=mean, passed=mean is not None and mean >= threshold, reason=runs[name][-1]["reason"],
                                runs=[r["score"] for r in runs[name]])
    return dict(question_type=golden["question_type"], input=golden["input"], expected_output=golden["expected_output"],
                answer=reply["answer"], sources=reply["sources"], contexts=reply["contexts"], answerable=golden.get("answerable", True),
                scores=scores)


def averages(results):
    """지표별 평균(측정 실패는 빼고)과 측정한 문항 수, 통과(0.5 이상) 수를 돌려줍니다."""
    table = {}
    for name in METRICS:
        values = [r["scores"][name]["score"] for r in results if r["scores"][name]["score"] is not None]
        table[name] = dict(mean=round(sum(values) / len(values), 3) if values else None, n=len(values),
                           passed=sum(r["scores"][name]["passed"] for r in results))
    return table


def report(results, judge, method="llm", retriever="semantic", prompt="v1"):
    means = averages(results)
    lines = ["# 공고 RAG 평가 (DeepEval · RAGAS 6지표)", "",
             f"검토를 마친 골든 {len(results)}개에 공고 RAG({RETRIEVERS[retriever]} 상위 4개 청크 + Solar 답변, 골든의 공고 안에서 검색)로 "
             f"답하게 하고, DeepEval 지표 6개로 쟀다. 답 생성 프롬프트: {prompt}. 평가 방식: {METHODS[method]}, 판정: {judge}. 통과 기준 0.5.",
             "", "> 평가 방식이 다른 결과(Jev ↔ 판사 모델)와는 점수를 견주지 않는다.", "",
             "## 지표별 평균", "", "| 지표 | DeepEval | 평균 | 통과 |", "|---|---|---:|---:|"]
    names = dict(faithfulness="Faithfulness", answer_relevancy="AnswerRelevancy", context_precision="ContextualPrecision",
                 context_recall="ContextualRecall", context_relevancy="ContextualRelevancy",
                 answer_correctness="JevEval(답 정확도)" if method == "jev" else "GEval(답 정확도)")
    for name in METRICS:
        m = means[name]
        lines.append(f"| {LABELS[name]} | {names[name]} | {m['mean'] if m['mean'] is not None else '-'} | {m['passed']}/{len(results)} |")
    lines += ["", "## 문항별 점수", "",
              "| 번호 | 유형 | " + " | ".join(LABELS[n] for n in METRICS) + " |", "|---:|---|" + "---:|" * len(METRICS)]
    for number, r in enumerate(results, 1):
        cells = [("-" if r["scores"][n]["score"] is None else f"{r['scores'][n]['score']:.2f}") for n in METRICS]
        note = "" if r["answerable"] else " (답 없음)"
        lines.append(f"| {number} | {r['question_type']}{note} | " + " | ".join(cells) + " |")
    lines += ["", "## 문항별 답과 판정 이유", ""]
    for number, r in enumerate(results, 1):
        lines += [f"### {number}. [{r['question_type']}] {r['input']}", "",
                  f"- 정답: {r['expected_output']}", f"- RAG 답: {r['answer']}",
                  "- 근거 청크: " + ", ".join(f"#{s['chunk_id']} {(s['path'] or '')[-25:]} ({s['similarity']})"
                                              for s in r["sources"]), ""]
        for name in METRICS:
            s = r["scores"][name]
            score = "-" if s["score"] is None else f"{s['score']:.2f}"
            lines.append(f"- **{LABELS[name]} {score}**: {(s['reason'] or '').strip()}")
        lines.append("")
    lines += ["재실행: `uv run python evaluate_rag.py`", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="골든셋으로 공고 RAG 를 RAGAS 6지표로 잽니다.")
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE, help="심판으로 쓸 Solar 모델(예: solar-pro-4)")
    parser.add_argument("--limit", type=int, help="앞에서부터 이 수만큼만 잽니다(시험용)")
    parser.add_argument("--answers-from", help="이전 결과 JSON 의 RAG 답을 그대로 쓰고 심판만 바꿔 잽니다")
    parser.add_argument("--retriever", choices=list(RETRIEVERS), default="semantic",
                        help="RAG 가 근거를 찾을 검색기")
    parser.add_argument("--method", choices=list(METHODS), default="llm",
                        help="llm: Solar 판사 모델 / jev: Jev 결정 모델(TypeSafeModel)")
    parser.add_argument("--prompt", choices=["v1", "v2", "v3", "v4", "v5", "v5b", "v6"], default="v1", help="RAG 답 생성 프롬프트")
    parser.add_argument("--answer-metrics-only", action="store_true",
                        help="답 지표 3개(충실도·답변 관련성·답 정확도)만 재고 근거 지표는 --contexts-from 에서 가져옵니다")
    parser.add_argument("--contexts-from", help="근거 지표를 가져올 같은 검색기의 이전 결과 JSON")
    parser.add_argument("--repeat", type=int, default=1, help="같은 답을 몇 번 재서 평균낼지")
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from notice_rag import answer
    from notice_store import open_store
    goldens = [g for g in json.loads(notice_golden.GOLDEN_PATH.read_text(encoding="utf-8"))
               if g.get("review", "검토 전") != "검토 전"][:args.limit]
    store = open_store()
    jev = make_jev() if args.method == "jev" else None
    judge = jev if jev is not None else notice_golden.SolarModel(model=args.judge_model)
    saved = {}
    if args.answers_from:
        saved = {r["input"]: r["answer"] for r in json.loads(Path(args.answers_from).read_text(encoding="utf-8"))["results"]}
    result_path, report_path = output_paths("jev" if jev is not None else args.judge_model, args.retriever, args.prompt)
    copied = {}
    if args.answer_metrics_only:
        if not args.contexts_from:
            raise SystemExit("--answer-metrics-only 에는 --contexts-from 이 필요합니다.")
        copied = {r["input"]: r["scores"] for r in json.loads(Path(args.contexts_from).read_text(encoding="utf-8"))["results"]}
    if args.retriever == "hybrid":
        from notice_keyword import hybrid_search as search
    elif args.retriever == "keyword":
        from notice_keyword import keyword_search as search
    elif args.retriever == "rerank":
        from notice_rerank import reranked_search as search
    else:
        from notice_store import semantic_search as search
    results = []
    for number, golden in enumerate(goldens, 1):
        results.append(evaluate_golden(golden, lambda q, notice_id: answer(q, notice_id=notice_id, store=store, search=search,
                                                                                prompt=args.prompt), judge,
                                       saved_answer=saved.get(golden["input"]), jev=jev, repeat=args.repeat,
                                       only=ANSWER_METRICS if args.answer_metrics_only else None,
                                       copied=copied.get(golden["input"])))
        print(f"{number}/{len(goldens)} " + " ".join(
            f"{LABELS[n]} {results[-1]['scores'][n]['score']}" for n in METRICS), flush=True)
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(dict(eval_method=args.method, retriever=args.retriever, prompt=args.prompt, repeat=args.repeat,
                                           contexts_from=args.contexts_from, judge=judge.get_model_name(), averages=averages(results), results=results),
                                      ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(report(results, judge.get_model_name(), args.method, args.retriever, args.prompt), encoding="utf-8")
    print("\n".join(f"{LABELS[n]} 평균 {m['mean']} (통과 {m['passed']}/{len(results)})" for n, m in averages(results).items()))
    print(f"저장: {result_path}, {report_path}")


if __name__ == "__main__":
    main()
