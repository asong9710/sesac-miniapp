"""공고 청크를 Chroma 벡터 저장소에 Document 로 적재하고, 질문과 뜻이 가까운 청크를 찾습니다.

- 임베딩: HuggingFaceEmbeddings + hotchpotch/bekko-embedding-v1-a25m
  이 모델은 벡터 길이를 1로 맞춰 주지 않으므로 normalize_embeddings=True 로 정규화합니다.
- 거리: 컬렉션을 코사인 거리(hnsw:space=cosine)로 만들어, 유사도 = 1 - 거리 로 돌려줍니다.
  (정규화한 벡터라 코사인 유사도와 내적이 같습니다. -1~1, 클수록 가깝습니다.)
- 저장 위치: data/chroma/ (다시 만들 수 있는 파일이라 Git 에서 뺍니다.)
"""
from pathlib import Path

from langchain_core.documents import Document

from notice_embed import MODEL_NAME, signature

STORE_DIR = Path(__file__).resolve().parent / "data" / "chroma"
COLLECTION = "notice_chunks"
LOAD_BATCH = 64

_embeddings = None


def embeddings():
    """정규화한 bekko 임베딩을 한 번만 만들어 씁니다. 처음에는 Hugging Face 에서 모델 파일을 내려받습니다."""
    global _embeddings
    if _embeddings is None:
        from langchain_huggingface import HuggingFaceEmbeddings
        # Mac 의 GPU(MPS)에 긴 청크를 한꺼번에 올리면 메모리가 모자라 멈추므로 CPU 로 돌리고 묶음을 작게 둡니다.
        _embeddings = HuggingFaceEmbeddings(model_name=MODEL_NAME, model_kwargs={"device": "cpu"},
                                            encode_kwargs={"normalize_embeddings": True, "batch_size": 16})
    return _embeddings


def open_store(persist_directory=STORE_DIR, embedding=None):
    """코사인 거리로 만든 Chroma 컬렉션을 엽니다. 폴더가 없으면 새로 만듭니다."""
    from langchain_chroma import Chroma
    return Chroma(collection_name=COLLECTION, embedding_function=embedding or embeddings(),
                  persist_directory=str(persist_directory), collection_metadata={"hnsw:space": "cosine"})


def chunks_to_documents(chunks, notice):
    """notice_chunks 의 청크를 LangChain Document 로 바꿉니다.

    page_content 는 제목 경로를 붙인 임베딩용 글(embed_text)이고, metadata 에는 공고·청크·쪽 정보를 담습니다.
    Chroma 메타데이터는 글자·숫자만 받으므로 None 은 빈 글자나 0으로 바꿉니다.
    """
    version = signature(chunks)
    documents = []
    for chunk in chunks:
        first = (chunk.get("sources") or [{}])[0]
        metadata = dict(
            notice_id=str(notice.get("notice_id") or ""), title=notice.get("title") or "",
            notice_url=notice.get("notice_url") or "", pdf_url=notice.get("pdf") or "",
            pdf_sha256=notice.get("pdf_sha256") or "",
            version=version, chunk_id=int(chunk["id"]), kind=chunk.get("kind") or "text",
            path=chunk.get("path") or "", page_start=int(chunk.get("page_start") or 0),
            page_end=int(chunk.get("page_end") or 0), printed_page=int(first.get("printed_page") or 0),
            source_url=first.get("source_url") or "")
        documents.append(Document(page_content=chunk["embed_text"], metadata=metadata,
                                  id=f"{metadata['notice_id']}:{version}:{chunk['id']}"))
    return documents


def load_documents(documents, store=None):
    """Document 를 Chroma 에 적재하고 새로 넣은 개수를 돌려줍니다.

    - 같은 id(공고·청크 버전·청크 번호)가 이미 있으면 다시 임베딩하지 않습니다.
    - 같은 공고의 예전 버전 청크(PDF나 청크 나누기가 바뀐 경우)는 지워서 검색에 섞이지 않게 합니다.
    """
    if not documents:
        return 0
    store = store or open_store()
    ids = [d.id for d in documents]
    for notice_id in {d.metadata["notice_id"] for d in documents}:
        old = store.get(where={"notice_id": notice_id}, include=[])["ids"]
        stale = [i for i in old if i not in set(ids)]
        if stale:
            store.delete(ids=stale)
    existing = set(store.get(ids=ids, include=[])["ids"])
    new = [d for d in documents if d.id not in existing]
    for start in range(0, len(new), LOAD_BATCH):  # 한 번에 임베딩하는 양을 묶음으로 나눠 메모리를 아낍니다.
        part = new[start:start + LOAD_BATCH]
        store.add_documents(part, ids=[d.id for d in part])
    return len(new)


def _where(notice_id=None, kind=None):
    conditions = [{k: v} for k, v in (("notice_id", notice_id), ("kind", kind)) if v]
    return None if not conditions else conditions[0] if len(conditions) == 1 else {"$and": conditions}


def semantic_search(query, k=5, notice_id=None, kind=None, store=None):
    """질문과 뜻이 가까운 청크를 유사도가 높은 순서로 돌려줍니다.

    돌려주는 항목: similarity(코사인 유사도, 소수 넷째 자리), text(청크 글), 그리고 metadata 의 모든 값.
    notice_id 를 주면 그 공고 안에서만, kind 를 주면 'table' 이나 'text' 청크만 찾습니다.
    """
    query = (query or "").strip()
    if not query:
        return []
    store = store or open_store()
    found = store.similarity_search_with_score(query, k=k, filter=_where(notice_id, kind))
    return [dict(document.metadata, text=document.page_content, similarity=round(1 - float(distance), 4))
            for document, distance in found]
