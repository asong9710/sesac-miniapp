"""골든셋으로 리랭킹(dragonkue/bge-reranker-v2-m3-ko)의 입력 길이·후보 수 조합을 비교합니다.

하이브리드 검색(리랭킹 없음)을 기준으로 두고, 후보 수(하이브리드 상위 몇 개를 다시 매길지)와
입력 길이(질문+청크를 몇 토큰에서 자를지)를 바꿔 가며 정답 청크 순위(1위·3위·5위 안 적중, MRR)와
질문 하나당 걸린 시간을 잽니다. 검색 평가 지표는 evaluate_golden_search 와 같아 서로 견줄 수 있습니다.

실행: uv run python evaluate_rerank.py   (결과: docs/rerank-evaluation.md)
검색기별 비교: uv run python evaluate_rerank.py --bases
  의미·키워드·하이브리드 검색을 각각 리랭킹 없이, 그리고 기본 리랭킹(후보 10 · 길이 1024)을 붙여 잽니다
  (결과: docs/rerank-base-comparison.md).
"""
import json
import statistics
import time
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPORT = ROOT / "docs" / "rerank-evaluation.md"
BASE_REPORT = ROOT / "docs" / "rerank-base-comparison.md"
BASES = dict(semantic="의미 검색", keyword="키워드 검색", hybrid="하이브리드")
LENGTHS = (512, 1024, 2048)
CANDIDATES = (10, 20)


def timed(search):
    """검색 함수를 감싸 부를 때마다 걸린 초를 모읍니다."""
    seconds = []

    def run(*args, **kwargs):
        start = time.perf_counter()
        found = search(*args, **kwargs)
        seconds.append(time.perf_counter() - start)
        return found
    run.seconds = seconds
    return run


def configs():
    yield "하이브리드(리랭킹 없음)", None, None, "hybrid"
    for length in LENGTHS:
        for candidates in CANDIDATES:
            yield f"리랭킹 후보 {candidates} · 길이 {length}", candidates, length, "hybrid"


def base_configs(candidates=10, length=1024):
    """검색기마다 리랭킹 없음 / 기본 리랭킹 두 줄."""
    for base, label in BASES.items():
        yield label, None, None, base
        yield f"{label} + 리랭킹", candidates, length, base


def run_all(goldens, store, evaluate, plain, reranked, warm_up=None, settings=None):
    """plain(base) → 리랭킹 없는 검색 함수, reranked → 리랭킹 검색 함수(base 인자를 받음)."""
    rows = []
    for name, candidates, length, base in (settings or configs()):
        if candidates is None:
            search = timed(plain(base))
        else:
            if warm_up:
                warm_up(length)  # 모델 불러오기는 시간에서 뺍니다
            search = timed(partial(reranked, candidates=candidates, max_length=length, base=base))
        results, summary = evaluate(goldens, store, search)
        rows.append(dict(name=name, candidates=candidates, max_length=length, base=base, summary=summary,
                         ranks={(r["number"], r["scope"]): r["first"] for r in results},
                         seconds=statistics.mean(search.seconds) if search.seconds else 0.0,
                         slowest=max(search.seconds, default=0.0)))
        print(name, {s: (v["전체"]["hit1"], v["전체"]["mrr"]) for s, v in summary.items()},
              f"{rows[-1]['seconds']:.2f}초", flush=True)
    return rows


def report(rows, goldens, device, depth, bases=False):
    intro = (f"검토를 마친 골든 {len(goldens)}개로, 의미·키워드·하이브리드 검색 각각에 리랭커(dragonkue/bge-reranker-v2-m3-ko, "
             f"후보 {rows[1]['candidates']} · 길이 {rows[1]['max_length']})를 붙였을 때와 안 붙였을 때의 정답 청크 순위를 쟀다."
             if bases else
             f"검토를 마친 골든 {len(goldens)}개로, 하이브리드 검색 뒤에 리랭커(dragonkue/bge-reranker-v2-m3-ko)를 붙여 "
             f"후보 수와 입력 길이를 바꿔 가며 정답 청크 순위를 쟀다.")
    lines = ["# 검색기별 리랭킹 비교 (골든셋)" if bases else "# 리랭킹 비교 (골든셋)", "",
             f"{intro} 장치: {device}. 순위는 {depth}위까지 본다.",
             "후보 밖(후보 수보다 뒤)은 그 검색기의 순서를 그대로 이어 붙인다. 시간은 질문 하나의 검색+리랭킹 평균(모델 불러오기 제외).", "",
             "## 요약", "", "| 설정 | 공고 안 1위 | 3위 안 | MRR | 전체 1위 | 3위 안 | 5위 안 | MRR | 평균 시간 | 가장 느린 질문 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        inner, whole = row["summary"]["공고 안"]["전체"], row["summary"]["전체"]["전체"]
        lines.append(f"| {row['name']} | {inner['hit1']} | {inner['hit3']} | {inner['mrr']} | {whole['hit1']} | "
                     f"{whole['hit3']} | {whole['hit5']} | {whole['mrr']} | {row['seconds']:.2f}초 | {row['slowest']:.2f}초 |")
    lines += ["", "## 골든별 정답 순위 (공고 안 / 전체)", "",
              "| 번호 | 질문 | " + " | ".join(r["name"] for r in rows) + " |",
              "|---:|---|" + "---|" * len(rows)]
    show = lambda rank: str(rank) if rank else "밖"
    for number, golden in enumerate(goldens, 1):
        cells = [f"{show(r['ranks'][(number, '공고 안')])} / {show(r['ranks'][(number, '전체')])}" for r in rows]
        lines.append(f"| {number} | {golden['input'][:40]} | " + " | ".join(cells) + " |")
    lines += ["", f"재실행: `uv run python evaluate_rerank.py{' --bases' if bases else ''}`", ""]
    return "\n".join(lines)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="골든셋으로 리랭킹을 비교합니다.")
    parser.add_argument("--bases", action="store_true", help="의미·키워드·하이브리드 각각에 기본 리랭킹을 붙여 비교")
    args = parser.parse_args()
    import notice_golden
    from evaluate_golden_search import DEPTH, evaluate
    from notice_keyword import hybrid_search
    from notice_rerank import CANDIDATES as DEFAULT_CANDIDATES, MAX_LENGTH, base_search, default_device, load_reranker, reranked_search
    from notice_store import open_store
    goldens = [g for g in json.loads(notice_golden.GOLDEN_PATH.read_text(encoding="utf-8"))
               if g.get("review", "검토 전") != "검토 전"]
    store = open_store()
    hybrid_search("예열", k=1, store=store)

    def warm_up(length):
        load_reranker(max_length=length).predict([["예열", "예열"]], show_progress_bar=False)
    settings = base_configs(DEFAULT_CANDIDATES, MAX_LENGTH) if args.bases else configs()
    rows = run_all(goldens, store, evaluate, base_search, reranked_search, warm_up, settings)
    path = BASE_REPORT if args.bases else REPORT
    path.write_text(report(rows, goldens, default_device(), DEPTH, bases=args.bases), encoding="utf-8")
    print(f"저장: {path}")


if __name__ == "__main__":
    main()
