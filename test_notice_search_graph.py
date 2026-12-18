"""검색 그래프가 기존 공고별 검토 결과를 빠짐없이 모으는지 확인합니다."""

import time
import unittest
from datetime import date

from notice_search_graph import build_search_graph


class SearchGraphTests(unittest.TestCase):
    def test_select_prepare_process_and_collect_in_original_order(self):
        prepared = []

        def prepare(notices):
            prepared.append([notice["notice_id"] for notice in notices])
            for notice in notices:
                notice["pages"] = ["원문"]

        def compare(notice, profile):
            if notice["notice_id"] == "A":
                time.sleep(0.02)
            return {"status": "지원 가능", "source": notice["pages"][0],
                    "age": profile["age"]}

        graph = build_search_graph(lambda notice, _filters, _today: notice["matched"],
                                   prepare, compare)
        notices = [dict(notice_id="A", matched=True),
                   dict(notice_id="X", matched=False),
                   dict(notice_id="B", matched=True)]
        result = graph.invoke(dict(notices=notices, filters={}, today=date(2026, 12, 18),
                                   profile={"age": 29}))

        self.assertEqual(prepared, [["A", "B"]])
        self.assertEqual(list(result["reviews"]), ["A", "B"])
        self.assertEqual(result["reviews"]["A"],
                         {"status": "지원 가능", "source": "원문", "age": 29})
        self.assertNotIn("pages", notices[1])

    def test_empty_search_skips_preparation(self):
        graph = build_search_graph(lambda *_: False,
                                   lambda _: self.fail("원문을 읽으면 안 됩니다"),
                                   lambda *_: self.fail("자격을 비교하면 안 됩니다"))
        result = graph.invoke(dict(notices=[dict(notice_id="A")], filters={},
                                   today=date(2026, 12, 18), profile={}))
        self.assertEqual(result["reviews"], {})


if __name__ == "__main__":
    unittest.main()
