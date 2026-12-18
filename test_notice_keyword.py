import tempfile
from unittest import TestCase

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

import notice_keyword
from notice_keyword import hybrid_search, keyword_search, kiwi_tokens


class KiwiTokenTests(TestCase):
    def test_keeps_nouns_numbers_and_number_units(self):
        tokens = kiwi_tokens("1인가구 소득은 월평균소득의 105% 이하, 2,669,354원이고 만 19세입니다")
        for expected in ["1", "1인", "가구", "소득", "105", "105%", "이하", "2669354", "2669354원", "19세"]:
            self.assertIn(expected, tokens)
        for dropped in ["은", "의", "이고", "입니다", ","]:
            self.assertNotIn(dropped, tokens)

    def test_empty_text(self):
        self.assertEqual(kiwi_tokens(""), [])


class WordEmbeddings(Embeddings):
    """글자 수가 아닌 몇몇 낱말의 유무로 만든 시험용 임베딩."""
    WORDS = ["소득", "서류", "일정", "임대료", "자산"]

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text):
        return [1.0 if word in text else 0.0 for word in self.WORDS] + [0.1]


def make_store(documents):
    from langchain_chroma import Chroma
    directory = tempfile.mkdtemp()
    store = Chroma(collection_name="test_chunks", embedding_function=WordEmbeddings(), persist_directory=directory,
                   collection_metadata={"hnsw:space": "cosine"})
    store.add_documents(documents, ids=[d.id for d in documents])
    return store


def doc(notice, number, text, kind="text"):
    return Document(page_content=text, id=f"{notice}:v:{number}",
                    metadata=dict(notice_id=notice, version="v", chunk_id=number, kind=kind, path=f"경로 {number}"))


class HybridSearchTests(TestCase):
    def setUp(self):
        notice_keyword._BM25_CACHE.clear()
        self.store = make_store([
            doc("A", 1, "소득 기준은 월평균소득의 105% 이하입니다"),
            doc("A", 2, "제출 서류는 주민등록표등본입니다"),
            doc("A", 3, "임대료 할증은 73.5% 초과 77% 이하 10%입니다"),
            doc("B", 1, "제출 서류는 주민등록표등본입니다"),  # 다른 공고의 같은 글
            doc("B", 2, "일정은 12월 10일입니다"),
        ])

    def test_keyword_search_finds_exact_number(self):
        found = keyword_search("73.5% 초과 구간 할증률", k=2, store=self.store)
        self.assertEqual((found[0]["notice_id"], found[0]["chunk_id"]), ("A", 3))
        self.assertEqual(found[0]["keyword_rank"], 1)

    def test_hybrid_keeps_same_text_from_different_notices_apart(self):
        found = hybrid_search("제출 서류", k=5, store=self.store)
        keys = [(f["notice_id"], f["chunk_id"]) for f in found]
        self.assertIn(("A", 2), keys)
        self.assertIn(("B", 1), keys)
        self.assertEqual(len(keys), len(set(keys)))

    def test_hybrid_result_shape_and_ranks(self):
        top = hybrid_search("105% 소득 기준", k=1, store=self.store)[0]
        self.assertEqual((top["notice_id"], top["chunk_id"]), ("A", 1))
        for key in ["text", "path", "version", "rrf", "keyword_rank", "semantic_rank", "similarity"]:
            self.assertIn(key, top)
        self.assertNotIn("doc_id", top)
        self.assertEqual(top["keyword_rank"], 1)
        self.assertAlmostEqual(top["rrf"], 0.5 / 61 + 0.5 / (top["semantic_rank"] + 60), places=5)

    def test_notice_filter(self):
        found = hybrid_search("서류 일정", k=5, notice_id="B", store=self.store)
        self.assertTrue(found)
        self.assertEqual({f["notice_id"] for f in found}, {"B"})

    def test_empty_query(self):
        self.assertEqual(hybrid_search("  ", store=self.store), [])
