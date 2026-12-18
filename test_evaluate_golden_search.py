from unittest import TestCase

from evaluate_golden_search import DEPTH, evaluate, report


class FakeStore:
    """notice_id 마다 (id, 본문) 목록을 가진 가짜 Chroma 입니다."""

    def __init__(self, docs):
        self.docs = docs

    def get(self, where, include):
        rows = self.docs[where["notice_id"]]
        return dict(ids=[i for i, _ in rows], documents=[t for _, t in rows])


# 본문 첫 줄은 제목 경로입니다. 골든을 만든 뒤 경로가 바뀌어도(옛 경로 → 새 경로) 본문으로 정답을 찾습니다.
STORE = FakeStore({"A": [("A:v:1", "새 경로\n소득표\n1인 100원"), ("A:v:2", "새 경로\n자산표"), ("A:v:3", "새 경로\n일정")],
                   "B": [("B:v:1", "경로\n서류")]})


def hit(notice, chunk, similarity=0.5):
    return dict(notice_id=notice, version="v", chunk_id=chunk, similarity=similarity, path="경로")


def fake_search(query, k, store, notice_id=None):
    # 공고 안에서는 정답이 1위, 전체에서는 다른 공고 청크가 앞에 끼어 2위가 됩니다.
    order = {"소득": [hit("A", 1), hit("A", 3)], "비교": [hit("A", 3), hit("A", 2), hit("A", 1)],
             "없음": [hit("A", 3)]}[query]
    return order if notice_id else [hit("B", 1)] + order


GOLDENS = [dict(question_type="금액·수치", input="소득", notice_id="A", context=["옛 경로\n소득표\n1인 100원"]),
           dict(question_type="비교", input="비교", notice_id="A", context=["옛 경로\n소득표", "옛 경로\n자산표"]),
           dict(question_type="일정·절차", input="없음", notice_id="A", context=["옛 경로\n소득표"], answerable=False)]


class EvaluateTests(TestCase):
    def test_ranks_by_scope_and_type(self):
        results, summary = evaluate(GOLDENS, STORE, search=fake_search)
        firsts = {(r["number"], r["scope"]): r["first"] for r in results}
        self.assertEqual(firsts[(1, "공고 안")], 1)
        self.assertEqual(firsts[(1, "전체")], 2)
        self.assertEqual(firsts[(2, "공고 안")], 2)  # 정답 둘 중 먼저 나온 자산표가 2위
        self.assertIsNone(firsts[(3, "공고 안")])  # 정답 청크가 결과에 없음
        inner = summary["공고 안"]["전체"]
        self.assertEqual((inner["hit1"], inner["hit3"]), (1, 2))
        self.assertEqual(inner["mrr"], round((1 + 1 / 2) / 3, 3))
        self.assertEqual(summary["공고 안"]["비교"]["recall5"], 1.0)

    def test_report_marks_misses_and_unanswerable(self):
        text = report(*evaluate(GOLDENS, STORE, search=fake_search), documents=4, notices=2)
        self.assertIn(f"{DEPTH}위 밖", text)
        self.assertIn("일정·절차 (답 없음)", text)
        self.assertIn("| 공고 안 | 전체 | 3 | 1 | 2 | 2 |", text)
