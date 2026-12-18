"""공고 청크를 임베딩하고, 질문과 가까운 청크를 찾습니다.

찾기(임베딩) → 뽑기(Solar) → 검증 → 비교 방식의 '찾기' 단계입니다.
- 모델: hotchpotch/bekko-embedding-v1-a25m (내 컴퓨터에서 돌리는 무료 모델, 384차원)
- 이 모델은 벡터 길이를 1로 맞춰 주지 않으므로 normalize_embeddings=True 로 정규화합니다.
  정규화하면 내적이 코사인 유사도와 같아집니다. 정규화하지 않으면 긴 벡터가 위로 올라와 검색이 틀어집니다.
- 같은 청크 글이면 다시 계산하지 않도록 data/notice_embeddings/ 에 벡터를 저장해 둡니다.
"""
from hashlib import sha256
import os
from pathlib import Path
import tempfile

import numpy as np

MODEL_NAME = "hotchpotch/bekko-embedding-v1-a25m"
CACHE_DIR = Path(__file__).resolve().parent / "data" / "notice_embeddings"
BATCH_SIZE = 16

_model = None


def load_model():
    """모델을 처음 쓸 때 한 번만 불러옵니다. 처음에는 Hugging Face 에서 모델 파일을 내려받습니다."""
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL_NAME)
    return _model


def embed(texts, encoder=None):
    """글 목록을 길이 1로 정규화한 float32 벡터 배열(글 수 × 차원)로 바꿉니다."""
    if not texts:
        return np.zeros((0, 0), dtype=np.float32)
    vectors = (encoder or load_model()).encode(list(texts), batch_size=BATCH_SIZE, normalize_embeddings=True)
    vectors = np.asarray(vectors, dtype=np.float32)
    # 모델이 정규화 옵션을 무시하더라도 검색 점수가 길이에 휘둘리지 않게 한 번 더 맞춥니다.
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(norms == 0, 1, norms)


def signature(chunks):
    """모델 이름과 청크 임베딩용 글이 같으면 같은 값을 돌려줍니다. 저장 파일 이름으로 씁니다."""
    digest = sha256(MODEL_NAME.encode())
    for chunk in chunks:
        digest.update(b"\0" + chunk["embed_text"].encode())
    return digest.hexdigest()[:32]


def _save(path, vectors):
    """쓰다 멈춘 파일이 완성된 벡터로 읽히지 않도록 임시 파일에 쓴 뒤 바꿔 넣습니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".emb-", suffix=".npy", delete=False) as handle:
        np.save(handle, vectors)
    os.replace(handle.name, path)


def index_chunks(chunks, encoder=None, cache_dir=CACHE_DIR):
    """청크 임베딩 벡터를 돌려줍니다. 저장해 둔 벡터가 있으면 그것을 씁니다."""
    if not chunks:
        return np.zeros((0, 0), dtype=np.float32)
    path = Path(cache_dir) / f"{signature(chunks)}.npy" if cache_dir else None
    if path and path.exists():
        vectors = np.load(path)
        if len(vectors) == len(chunks):
            return vectors
    vectors = embed([c["embed_text"] for c in chunks], encoder)
    if path:
        _save(path, vectors)
    return vectors


def search(chunks, vectors, query, limit=5, encoder=None, kind=None):
    """질문과 가까운 청크를 점수가 높은 순서로 돌려줍니다. kind 를 주면 'table' 이나 'text' 청크만 봅니다."""
    query = (query or "").strip()
    if not query or not len(chunks):
        return []
    scores = vectors @ embed([query], encoder)[0]
    order = np.argsort(-scores)
    found = []
    for index in order:
        chunk = chunks[int(index)]
        if kind and chunk.get("kind") != kind:
            continue
        found.append(dict(chunk, score=round(float(scores[index]), 4)))
        if len(found) == limit:
            break
    return found
