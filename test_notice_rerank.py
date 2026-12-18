from unittest import TestCase
from unittest.mock import patch

from notice_rerank import batch_size, rerank, reranked_search


def by_word(word):
    """그 낱말이 들어 있으면 높은 점수를 주는 시험용 채점기."""
    return lambda pairs: [0.9 if word in text else 0.1 for _, text in pairs]


class RerankTests(TestCase):
    def setUp(self):
        self.results = [dict(chunk_id=i, text=text) for i, text in
                        enumerate(["소득 기준", "제출 서류", "일정 안내", "서류 양식"], 1)]

    def test_reorders_head_and_keeps_tail_order(self):
        ranked = rerank("서류", self.results, top_n=3, scorer=by_word("서류"))
        self.assertEqual([r["chunk_id"] for r in ranked], [2, 1, 3, 4])
        self.assertEqual(ranked[0]["search_rank"], 2)
        self.assertEqual(ranked[0]["rerank_score"], 0.9)
        self.assertIsNone(ranked[-1]["rerank_score"])  # 후보 밖은 다시 매기지 않음

    def test_ties_keep_search_order(self):
        ranked = rerank("서류", self.results, scorer=by_word("서류"))
        self.assertEqual([r["chunk_id"] for r in ranked], [2, 4, 1, 3])

    def test_empty(self):
        self.assertEqual(rerank("서류", [], scorer=by_word("서류")), [])

    def test_batch_size_shrinks_for_long_inputs(self):
        self.assertGreater(batch_size(512), batch_size(2048))

    def test_reranked_search_uses_candidates_then_cuts_to_k(self):
        with patch("notice_keyword.hybrid_search", return_value=self.results) as search:
            found = reranked_search("서류", k=2, candidates=4, store=object(), scorer=by_word("양식"))
        self.assertEqual(search.call_args.kwargs["k"], 4)
        self.assertEqual([r["chunk_id"] for r in found], [4, 1])


class BaseSearchTests(TestCase):
    def test_reranks_candidates_from_chosen_base(self):
        results = [dict(chunk_id=1, text="소득"), dict(chunk_id=2, text="서류")]
        with patch("notice_store.semantic_search", return_value=results) as search:
            found = reranked_search("서류", k=2, candidates=2, store=object(), scorer=by_word("서류"), base="semantic")
        search.assert_called_once()
        self.assertEqual([r["chunk_id"] for r in found], [2, 1])


class EvaluateRerankTests(TestCase):
    def test_runs_every_config_and_reports(self):
        from evaluate_rerank import CANDIDATES, LENGTHS, report, run_all
        goldens = [dict(input="질문", question_type="금액·수치")]

        def evaluate(goldens, store, search):
            search("질문", k=20, store=store)
            rows = [dict(number=1, scope=scope, first=1) for scope in ("공고 안", "전체")]
            stats = dict(n=1, hit1=1, hit3=1, hit5=1, mrr=1.0, recall5=1.0)
            return rows, {"공고 안": {"전체": stats}, "전체": {"전체": stats}}

        loaded = []
        rows = run_all(goldens, None, evaluate, lambda base: (lambda *a, **k: []), lambda *a, **k: [], warm_up=loaded.append)
        self.assertEqual(len(rows), 1 + len(LENGTHS) * len(CANDIDATES))
        self.assertEqual(sorted(set(loaded)), list(LENGTHS))
        text = report(rows, goldens, "cpu", 20)
        self.assertIn("리랭킹 후보 10 · 길이 1024", text)
        self.assertIn("| 1 | 질문 |", text)


class BaseComparisonTests(TestCase):
    def test_each_base_with_and_without_rerank(self):
        from evaluate_rerank import base_configs, report, run_all
        seen = []

        def evaluate(goldens, store, search):
            search("질문", k=20, store=store)
            rows = [dict(number=1, scope=scope, first=1) for scope in ("공고 안", "전체")]
            stats = dict(n=1, hit1=1, hit3=1, hit5=1, mrr=1.0, recall5=1.0)
            return rows, {"공고 안": {"전체": stats}, "전체": {"전체": stats}}

        plain = lambda base: (lambda *a, **k: seen.append(("plain", base)) or [])
        reranked = lambda *a, base, candidates, max_length, **k: seen.append(("rerank", base, candidates, max_length)) or []
        rows = run_all([dict(input="질문")], None, evaluate, plain, reranked, settings=base_configs(10, 1024))
        self.assertEqual(seen, [("plain", "semantic"), ("rerank", "semantic", 10, 1024), ("plain", "keyword"),
                                ("rerank", "keyword", 10, 1024), ("plain", "hybrid"), ("rerank", "hybrid", 10, 1024)])
        text = report(rows, [dict(input="질문")], "cpu", 20, bases=True)
        self.assertIn("# 검색기별 리랭킹 비교", text)
        self.assertIn("키워드 검색 + 리랭킹", text)
