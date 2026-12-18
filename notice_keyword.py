"""공고 청크의 키워드 검색(BM25)과, 의미 검색(Chroma)과 합친 하이브리드 검색.

- 키워드: Kiwi(kiwipiepy) 형태소 분석으로 명사(NNG·NNP·NR)와 숫자(SN), 외국어(SL)·한자(SH)만 남겨
  BM25Retriever(rank-bm25)의 preprocess_func 로 씁니다.
  숫자는 바로 뒤에 붙은 단위와 이은 토큰도 함께 넣습니다('105'+'%' → '105%', '19'+'세' → '19세', '1'+'인' → '1인').
  금액의 쉼표는 지웁니다('2,669,354' → '2669354').
- 하이브리드: 키워드 검색기와 Chroma 검색기를 EnsembleRetriever 에 넣고, 그 RRF(Reciprocal Rank Fusion)로 순위를 합칩니다.
  같은 글이 여러 공고에 있어도 섞이지 않게 id_key 로 Chroma 문서 id(doc_id)를 씁니다.
- 돌려주는 모양은 notice_store.semantic_search 와 같아서 RAG·평가에 그대로 바꿔 끼울 수 있습니다.
"""
from functools import lru_cache

from langchain_classic.retrievers import EnsembleRetriever
from langchain_community.retrievers import BM25Retriever
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

KEEP_TAGS = {"NNG", "NNP", "NR", "SN", "SL", "SH"}
UNIT_TAGS = {"NNB", "SW", "NNG"}  # 숫자 바로 뒤에 붙으면 이어 붙일 단위(원·세·%·인·순위 등)
FETCH = 20  # 두 검색기가 각각 가져오는 수. 합친 뒤 k 개만 남깁니다.
WEIGHTS = (0.5, 0.5)  # (키워드, 의미)
RRF_C = 60


@lru_cache(maxsize=1)
def _kiwi():
    from kiwipiepy import Kiwi
    return Kiwi()


def kiwi_tokens(text):
    """BM25 용 토큰: 명사·숫자(와 숫자+단위)만 남깁니다."""
    tokens = []
    found = _kiwi().tokenize(text or "")
    for index, token in enumerate(found):
        if token.tag not in KEEP_TAGS:
            continue
        form = token.form.replace(",", "") if token.tag == "SN" else token.form
        tokens.append(form)
        if token.tag == "SN" and index + 1 < len(found):
            unit = found[index + 1]
            if unit.tag in UNIT_TAGS and unit.start == token.start + token.len:
                tokens.append(form + unit.form)
    return tokens


def _stored_documents(store, notice_id=None, kind=None):
    from notice_store import _where
    stored = store.get(where=_where(notice_id, kind), include=["documents", "metadatas"])
    return [Document(page_content=text, metadata=dict(metadata, doc_id=id_), id=id_)
            for id_, text, metadata in zip(stored["ids"], stored["documents"], stored["metadatas"])]


_BM25_CACHE = {}


def _count(store, notice_id=None, kind=None):
    """문서 수. Supabase 저장소(notice_pg.PgStore)는 범위 안의 수를, Chroma 는 전체 수를 셉니다."""
    from notice_store import _where
    if hasattr(store, "claim_sync"):
        return store.count(where=_where(notice_id, kind))
    return store._collection.count()


def keyword_retriever(store, notice_id=None, kind=None, k=FETCH):
    """범위(공고·청크 종류)별 BM25 검색기. 저장소의 문서 수가 바뀌면 새로 만듭니다."""
    key = (id(store), notice_id, kind, _count(store, notice_id, kind))
    if key not in _BM25_CACHE:
        documents = _stored_documents(store, notice_id, kind)
        _BM25_CACHE[key] = BM25Retriever.from_documents(documents, preprocess_func=kiwi_tokens) if documents else None
    retriever = _BM25_CACHE[key]
    if retriever is not None:
        retriever.k = k
    return retriever


class _NoDocuments(BaseRetriever):
    def _get_relevant_documents(self, query, *, run_manager: CallbackManagerForRetrieverRun):
        return []


class ChromaRetriever(BaseRetriever):
    """Chroma 의미 검색기. 결과 metadata 에 doc_id 와 유사도를 넣어 RRF 에서 문서를 id 로 구분하게 합니다."""
    store: object
    k: int = FETCH
    notice_id: str | None = None
    kind: str | None = None

    def _get_relevant_documents(self, query, *, run_manager: CallbackManagerForRetrieverRun):
        from notice_store import _where
        found = self.store.similarity_search_with_score(query, k=self.k, filter=_where(self.notice_id, self.kind))
        return [Document(page_content=document.page_content, id=document.id,
                         metadata=dict(document.metadata, doc_id=document.id, similarity=round(1 - float(distance), 4)))
                for document, distance in found]


def _result(document, **extra):
    metadata = {key: value for key, value in document.metadata.items() if key != "doc_id"}
    return dict(metadata, text=document.page_content, **extra)


def keyword_search(query, k=5, notice_id=None, kind=None, store=None):
    """BM25 키워드 검색만. 점수 대신 keyword_rank(1부터)를 돌려줍니다."""
    query = (query or "").strip()
    if not query:
        return []
    from notice_store import open_store
    store = store or open_store()
    retriever = keyword_retriever(store, notice_id, kind, k)
    found = retriever.invoke(query) if retriever else []
    return [_result(document, keyword_rank=rank, similarity=None) for rank, document in enumerate(found, 1)]


def hybrid_search(query, k=5, notice_id=None, kind=None, store=None, weights=WEIGHTS, fetch=FETCH):
    """키워드(BM25)와 의미(Chroma) 검색을 EnsembleRetriever 의 RRF 로 합쳐 상위 k 개를 돌려줍니다.

    돌려주는 항목: semantic_search 와 같은 metadata·text 에 더해
    rrf(합친 점수), keyword_rank·semantic_rank(각 검색기 순위, 안 나왔으면 None),
    similarity(의미 검색에 나온 경우의 코사인 유사도, 아니면 None).
    """
    query = (query or "").strip()
    if not query:
        return []
    from notice_store import open_store
    store = store or open_store()
    depth = max(fetch, k)
    keyword = keyword_retriever(store, notice_id, kind, depth) or _NoDocuments()
    semantic = ChromaRetriever(store=store, k=depth, notice_id=notice_id, kind=kind)
    ensemble = EnsembleRetriever(retrievers=[keyword, semantic], weights=list(weights), c=RRF_C, id_key="doc_id")
    lists = [retriever.invoke(query) for retriever in ensemble.retrievers]
    fused = ensemble.weighted_reciprocal_rank(lists)
    ranks = [{document.metadata["doc_id"]: rank for rank, document in enumerate(found, 1)} for found in lists]
    similarity = {document.metadata["doc_id"]: document.metadata["similarity"] for document in lists[1]}
    results = []
    for document in fused[:k]:
        doc_id = document.metadata["doc_id"]
        score = sum(weight / (rank[doc_id] + RRF_C) for weight, rank in zip(weights, ranks) if doc_id in rank)
        clean = Document(page_content=document.page_content,
                         metadata={key: value for key, value in document.metadata.items() if key != "similarity"})
        results.append(_result(clean, rrf=round(score, 5), keyword_rank=ranks[0].get(doc_id),
                               semantic_rank=ranks[1].get(doc_id), similarity=similarity.get(doc_id)))
    return results
