"""검색 결과(기본: 하이브리드)를 교차 인코더 리랭커로 다시 매깁니다.

- 모델: dragonkue/bge-reranker-v2-m3-ko (BAAI/bge-reranker-v2-m3 를 한국어에 맞춘 리랭커, 최대 8192 토큰, Apache-2.0).
  질문과 청크를 함께 읽어 0~1 관련도(sigmoid)를 매깁니다.
- 흐름: 검색기(기본 hybrid_search, 의미·키워드만도 가능)로 후보를 candidates 개 가져와 리랭커로 다시 매기고, 그 뒤에 나머지 검색 순위를 이어 붙입니다.
- max_length: 질문+청크를 이 토큰 수에서 자릅니다. 표가 긴 청크(질문 포함 512 토큰 초과가 약 30%)를 얼마나 볼지 정합니다.
- 장치: Apple GPU(MPS)가 있으면 쓰고, 없으면 CPU 입니다. 긴 입력은 메모리를 많이 써서 묶음 크기를 줄입니다.
"""
from functools import lru_cache
import threading

MODEL = "dragonkue/bge-reranker-v2-m3-ko"
CANDIDATES = 10
MAX_LENGTH = 1024


def default_device():
    import torch
    return "mps" if torch.backends.mps.is_available() else "cpu"


_LOAD_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def _load_reranker(model, max_length, device):
    from sentence_transformers import CrossEncoder
    return CrossEncoder(model, device=device or default_device(), max_length=max_length)


def load_reranker(model=MODEL, max_length=MAX_LENGTH, device=None):
    """리랭커를 불러옵니다. 메모리를 아끼려고 마지막 한 설정만 들고 있습니다.
    앱이 시작할 때 백그라운드에서 미리 불러오는 중에 버튼을 눌러도 두 번 불러오지 않게 잠급니다."""
    with _LOAD_LOCK:
        return _load_reranker(model, max_length, device)


def batch_size(max_length):
    return 8 if max_length <= 512 else 4 if max_length <= 1024 else 2


def rerank(query, results, top_n=None, max_length=MAX_LENGTH, scorer=None):
    """검색 결과(dict 목록)를 리랭커 점수로 다시 매깁니다.

    앞 top_n 개(없으면 전부)만 다시 매기고 나머지는 원래 순서대로 뒤에 붙입니다.
    각 항목에 rerank_score(0~1)와 search_rank(리랭킹 전 순위)를 더합니다. scorer 는 시험용(쌍 목록 → 점수 목록)입니다.
    """
    results = [dict(r, search_rank=rank) for rank, r in enumerate(results, 1)]
    top_n = len(results) if top_n is None else top_n
    head, tail = results[:top_n], results[top_n:]
    if not head:
        return results
    pairs = [[query, r["text"]] for r in head]
    if scorer is None:
        model = load_reranker(max_length=max_length)
        scores = model.predict(pairs, batch_size=batch_size(max_length), show_progress_bar=False)
    else:
        scores = scorer(pairs)
    for r, score in zip(head, scores):
        r["rerank_score"] = round(float(score), 4)
    head.sort(key=lambda r: -r["rerank_score"])
    return head + [dict(r, rerank_score=None) for r in tail]


def base_search(name):
    """리랭킹할 후보를 찾을 검색기: hybrid(기본) · semantic(Chroma 의미) · keyword(Kiwi+BM25)."""
    import notice_keyword
    if name == "semantic":
        from notice_store import semantic_search
        return semantic_search
    return dict(hybrid=notice_keyword.hybrid_search, keyword=notice_keyword.keyword_search)[name]


def reranked_search(query, k=5, notice_id=None, kind=None, store=None, candidates=CANDIDATES,
                    max_length=MAX_LENGTH, scorer=None, base="hybrid"):
    """base 검색기의 후보를 리랭킹해 상위 k 개를 돌려줍니다. 모양은 그 검색 결과에 rerank_score·search_rank 를 더한 것."""
    found = base_search(base)(query, k=max(k, candidates), notice_id=notice_id, kind=kind, store=store)
    return rerank(query, found, top_n=candidates, max_length=max_length, scorer=scorer)[:k]
