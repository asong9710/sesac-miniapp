"""검색 그래프의 갈림길(저장본·직접 조회, 재비교, 입주 시기, 후보 없음, 자동 판단 불가)을 확인합니다."""

import time
import unittest
from datetime import date

from notice_search_graph import SearchSteps, build_search_graph

TODAY = date(2026, 12, 18)


class Recorder:
    """노드가 부른 앱 함수와 순서를 적어 두는 가짜 앱."""

    def __init__(self, stored=None, live=(), manual_ids=()):
        self.stored, self.live, self.manual_ids, self.calls = stored, list(live), set(manual_ids), []

    def steps(self):
        return SearchSteps(load_stored=self.load_stored, fetch_live=self.fetch_live, load_detail=self.load_detail,
                           keep=lambda n, filters, today: not n.get("closed"), read_move=self.read_move,
                           select=lambda n, filters, today: n.get("matched", True), prepare=self.prepare,
                           screen=self.screen, type_result=self.type_result, finish=self.finish)

    def load_stored(self, regions, today):
        self.calls.append(("load_stored", regions))
        return self.stored

    def fetch_live(self, regions):
        self.calls.append(("fetch_live", tuple(regions)))
        return [dict(n) for n in self.live], ["경기 일부만 조회"]

    def load_detail(self, notice):
        if notice["notice_id"] == "A":
            time.sleep(0.02)  # 먼저 보낸 공고가 늦게 끝나도 순서는 원래대로
        self.calls.append(("load_detail", notice["notice_id"]))
        return dict(notice, rows=["행"])

    def read_move(self, notices, from_store):
        self.calls.append(("read_move", tuple(n["notice_id"] for n in notices)))
        for n in notices:
            n["move"] = "2027년 3월"

    def prepare(self, notices, from_store):
        self.calls.append(("prepare", notices[0]["notice_id"], from_store))
        notices[0]["pages"] = ["원문"]

    def screen(self, notice):
        self.calls.append(("screen", notice["notice_id"]))
        return dict(result={"status": "자동 판단 불가"}) if notice["notice_id"] in self.manual_ids else dict(rules=None)

    def type_result(self, notice, profile, rules):
        self.calls.append(("type_result", notice["notice_id"]))
        return {"status": "지원 가능", "source": notice["pages"][0]}

    def finish(self, notice, profile, result, rules):
        return dict(result, age=profile["age"])

    def names(self, name):
        return [call for call in self.calls if call[0] == name]


def search(app, **state):
    graph = build_search_graph(app.steps())
    return graph.invoke(dict(dict(regions=["서울"], filters={}, today=TODAY, profile={"age": 29}), **state),
                        config={"max_concurrency": 3})


class SearchGraphTests(unittest.TestCase):
    def test_fresh_store_skips_myhome_and_reviews_in_order(self):
        stored = [dict(notice_id="A"), dict(notice_id="X", matched=False), dict(notice_id="C", closed=True),
                  dict(notice_id="B")]
        app = Recorder(stored=(stored, "12-18 13:10"))
        result = search(app)
        self.assertEqual(app.names("fetch_live"), [])
        self.assertEqual([n["notice_id"] for n in result["notices"]], ["A", "X", "B"])  # 마감 공고 뺌
        self.assertEqual(list(result["reviews"]), ["A", "B"])
        self.assertEqual(result["reviews"]["A"], {"status": "지원 가능", "source": "원문", "age": 29})
        self.assertEqual((result["synced"], result["issues"]), ("12-18 13:10", []))
        self.assertEqual(sorted(app.names("prepare")), [("prepare", "A", True), ("prepare", "B", True)])

    def test_stale_store_fetches_myhome_and_loads_each_notice(self):
        live = [dict(notice_id="A"), dict(notice_id="B"), dict(notice_id="C", closed=True)]
        app = Recorder(stored=None, live=live)
        result = search(app, regions=["서울", "경기"])
        self.assertEqual(app.names("fetch_live"), [("fetch_live", ("서울", "경기"))])
        self.assertEqual(sorted(app.names("load_detail")), [("load_detail", "A"), ("load_detail", "B")])
        self.assertEqual([(n["notice_id"], n["rows"]) for n in result["notices"]], [("A", ["행"]), ("B", ["행"])])
        self.assertEqual(list(result["reviews"]), ["A", "B"])
        self.assertIsNone(result["synced"])
        self.assertEqual(result["issues"], ["경기 일부만 조회"])
        self.assertEqual(sorted(app.names("prepare")), [("prepare", "A", False), ("prepare", "B", False)])

    def test_empty_live_result_still_finishes(self):
        app = Recorder(stored=None, live=[])
        result = search(app)
        self.assertEqual((result["notices"], result["reviews"]), ([], {}))
        self.assertEqual(app.names("screen"), [])

    def test_rereview_uses_given_notices_without_loading(self):
        app = Recorder(stored=([dict(notice_id="Z")], "x"))
        notices = [dict(notice_id="A", pages=["원문"]), dict(notice_id="B")]
        result = search(app, notices=notices, synced="12-18 09:10", filters={"move": 6})
        self.assertEqual(app.names("load_stored") + app.names("fetch_live") + app.names("read_move"), [])
        self.assertEqual(list(result["reviews"]), ["A", "B"])
        self.assertIn(("prepare", "B", True), app.names("prepare"))

    def test_move_filter_reads_move_dates_before_selecting(self):
        app = Recorder(stored=([dict(notice_id="A"), dict(notice_id="B")], "t"))
        result = search(app, filters={"move": 6})
        self.assertEqual(app.names("read_move"), [("read_move", ("A", "B"))])
        self.assertEqual(result["notices"][0]["move"], "2027년 3월")

    def test_current_month_is_a_real_move_filter(self):
        app = Recorder(stored=([dict(notice_id="A")], "t"))
        search(app, filters={"move": 0})
        self.assertEqual(app.names("read_move"), [("read_move", ("A",))])

    def test_no_candidates_skips_preparation_and_comparison(self):
        app = Recorder(stored=([dict(notice_id="A", matched=False)], "t"))
        result = search(app)
        self.assertEqual(result["reviews"], {})
        self.assertEqual(app.names("prepare") + app.names("screen"), [])

    def test_manual_result_skips_type_rules(self):
        app = Recorder(stored=([dict(notice_id="A"), dict(notice_id="B")], "t"), manual_ids={"A"})
        result = search(app)
        self.assertEqual(result["reviews"]["A"], {"status": "자동 판단 불가", "age": 29})
        self.assertEqual(app.names("type_result"), [("type_result", "B")])

    def test_drawing_shows_every_node_and_branch(self):
        drawing = build_search_graph(Recorder().steps()).get_graph(xray=1).draw_mermaid()
        for edge in ("__start__ -.-> load_stored", "__start__ -.-> select_candidates", "load_stored -.-> fetch_live",
                     "fetch_live -.-> load_detail", "select_candidates -.-> collect_results",
                     "review_notice\\3acheck_source -.-> review_notice\\3amanual_result",
                     "review_notice\\3acheck_source -.-> review_notice\\3atype_rules"):
            self.assertIn(edge, drawing)


if __name__ == "__main__":
    unittest.main()
