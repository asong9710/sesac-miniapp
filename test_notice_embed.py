from pathlib import Path
import tempfile
from unittest import TestCase

import numpy as np

from notice_embed import index_chunks, search, signature


class FakeEncoder:
    """글에 든 낱말 수를 세는 작은 가짜 모델입니다. 정규화하지 않은 길이를 일부러 크게 돌려줍니다."""
    WORDS = ["소득", "자산", "청년", "신혼", "일정"]

    def __init__(self):
        self.calls = []

    def encode(self, texts, batch_size, normalize_embeddings):
        self.calls.append((list(texts), normalize_embeddings))
        return np.array([[10.0 * t.count(w) + 0.1 for w in self.WORDS] for t in texts])


CHUNKS = [
    dict(id=1, kind="text", path="4. 공급일정", embed_text="4. 공급일정\n일정 일정 일정 안내"),
    dict(id=2, kind="table", path="3-2. 청년 계층", embed_text="3-2. 청년 계층\n청년 소득 기준표"),
    dict(id=3, kind="text", path="3-3. 신혼부부 계층", embed_text="3-3. 신혼부부 계층\n신혼 자산 기준"),
]


class EmbedTests(TestCase):
    def test_vectors_are_normalized_and_search_ranks_by_meaning(self):
        encoder = FakeEncoder()
        vectors = index_chunks(CHUNKS, encoder, cache_dir=None)
        # 정규화 옵션을 넘기고, 돌려받은 벡터 길이도 1로 맞춥니다.
        self.assertTrue(all(flag for _, flag in encoder.calls))
        self.assertTrue(np.allclose(np.linalg.norm(vectors, axis=1), 1))
        found = search(CHUNKS, vectors, "청년 소득", limit=2, encoder=encoder)
        self.assertEqual([c["id"] for c in found], [2, 3])
        self.assertGreater(found[0]["score"], found[1]["score"])
        self.assertEqual([c["id"] for c in search(CHUNKS, vectors, "소득", encoder=encoder, kind="text")], [3, 1])

    def test_saved_vectors_are_reused_until_text_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            first = FakeEncoder()
            vectors = index_chunks(CHUNKS, first, cache_dir=folder)
            self.assertEqual(len(list(Path(folder).glob("*.npy"))), 1)
            again = FakeEncoder()
            self.assertTrue(np.array_equal(index_chunks(CHUNKS, again, cache_dir=folder), vectors))
            self.assertEqual(again.calls, [])
            changed = [dict(CHUNKS[0], embed_text="바뀐 글")] + CHUNKS[1:]
            self.assertNotEqual(signature(changed), signature(CHUNKS))
            index_chunks(changed, again, cache_dir=folder)
            self.assertEqual(len(again.calls), 1)

    def test_empty_inputs(self):
        encoder = FakeEncoder()
        vectors = index_chunks(CHUNKS, encoder, cache_dir=None)
        self.assertEqual(search(CHUNKS, vectors, "  ", encoder=encoder), [])
        self.assertEqual(index_chunks([], encoder).shape[0], 0)
