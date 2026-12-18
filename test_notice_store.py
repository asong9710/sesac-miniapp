import tempfile
from unittest import TestCase

from langchain_core.embeddings import Embeddings
import numpy as np

from notice_store import chunks_to_documents, load_documents, open_store, semantic_search


class FakeEmbeddings(Embeddings):
    """낱말 수를 센 벡터를 길이 1로 맞춰 돌려주는 가짜 임베딩입니다. 몇 번 불렀는지 셉니다."""
    WORDS = ["소득", "자산", "청년", "신혼", "일정"]

    def __init__(self):
        self.embedded = 0

    def _vector(self, text):
        vector = np.array([text.count(w) + 0.01 for w in self.WORDS])
        return (vector / np.linalg.norm(vector)).tolist()

    def embed_documents(self, texts):
        self.embedded += len(texts)
        return [self._vector(t) for t in texts]

    def embed_query(self, text):
        return self._vector(text)


def chunk(n, kind, path, text, page):
    return dict(id=n, kind=kind, path=path, embed_text=f"{path}\n{text}", page_start=page, page_end=page,
                sources=[dict(pdf_page=page, printed_page=page, source_url=f"https://example.test/a.pdf#page={page}")])


CHUNKS = [chunk(1, "text", "4. 공급일정", "일정 일정 안내", 9),
          chunk(2, "table", "3-2. 청년 계층", "청년 소득 소득 기준표", 8),
          chunk(3, "text", "3-3. 신혼부부 계층", "신혼 자산 기준", 11)]
NOTICE = dict(notice_id="A1", title="시험 공고", notice_url="https://example.test/notice", pdf="https://example.test/a.pdf")


class StoreTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.embedding = FakeEmbeddings()
        self.store = open_store(self.folder.name, self.embedding)

    def tearDown(self):
        self.folder.cleanup()

    def test_documents_carry_chunk_and_notice_metadata(self):
        document = chunks_to_documents(CHUNKS, NOTICE)[1]
        self.assertTrue(document.page_content.startswith("3-2. 청년 계층\n"))
        self.assertEqual({k: document.metadata[k] for k in ("notice_id", "chunk_id", "kind", "page_start", "printed_page")},
                         dict(notice_id="A1", chunk_id=2, kind="table", page_start=8, printed_page=8))
        self.assertTrue(document.id.startswith("A1:"))

    def test_search_returns_similarity_in_order(self):
        self.assertEqual(load_documents(chunks_to_documents(CHUNKS, NOTICE), self.store), 3)
        found = semantic_search("청년 소득 기준", k=2, store=self.store)
        self.assertEqual([f["chunk_id"] for f in found], [2, 3])
        self.assertGreater(found[0]["similarity"], found[1]["similarity"])
        # 코사인 거리로 만든 컬렉션이라 같은 방향이면 유사도가 1에 가깝습니다.
        self.assertGreater(found[0]["similarity"], 0.9)
        self.assertLessEqual(found[0]["similarity"], 1.0001)
        self.assertEqual(found[0]["source_url"], "https://example.test/a.pdf#page=8")
        self.assertIn("청년 소득", found[0]["text"])

    def test_filters_and_empty_query(self):
        other = dict(NOTICE, notice_id="B2", title="다른 공고")
        load_documents(chunks_to_documents(CHUNKS, NOTICE) + chunks_to_documents(CHUNKS, other), self.store)
        self.assertEqual({f["notice_id"] for f in semantic_search("소득", k=6, notice_id="B2", store=self.store)}, {"B2"})
        self.assertEqual({f["kind"] for f in semantic_search("소득", k=6, kind="text", notice_id="A1", store=self.store)}, {"text"})
        self.assertEqual(semantic_search("  ", store=self.store), [])

    def test_reload_skips_same_and_replaces_old_version(self):
        load_documents(chunks_to_documents(CHUNKS, NOTICE), self.store)
        before = self.embedding.embedded
        self.assertEqual(load_documents(chunks_to_documents(CHUNKS, NOTICE), self.store), 0)
        self.assertEqual(self.embedding.embedded, before)
        # 청크 글이 바뀌면 새 버전만 남기고 예전 버전은 지웁니다.
        changed = [dict(CHUNKS[0], embed_text="4. 공급일정\n바뀐 일정")] + CHUNKS[1:]
        self.assertEqual(load_documents(chunks_to_documents(changed, NOTICE), self.store), 3)
        self.assertEqual(len(self.store.get(where={"notice_id": "A1"})["ids"]), 3)
