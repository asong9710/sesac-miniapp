"""주택 비교 목록을 브라우저에 보관했다가 되살리고, 최신 공고와 맞춰 보는 동작을 검사합니다."""
import copy
import json
import os
os.environ["SALPYEOJIP_WARM_UP"] = "0"
from datetime import date
from unittest import TestCase

from saved_comparison import CHANGED, CLOSED, FRESH, LIMIT, MISSING, dump, freshness, load
from test_notice_cards import card_data
from test_ui_helpers import input_app

NOW = date(2026, 12, 18)


def saved_items():
    items = {}
    for kind in ("general", "lease", "many"):
        n, rows, review, _ = card_data(kind)
        row = dict(rows[0], review=review)
        items[f"{kind}-0"] = (n["notice_id"], n["title"], n["notice_url"], row)
    return items


class SavedComparisonTests(TestCase):
    def test_round_trip_through_json_keeps_dates_tuples_and_review(self):
        saved = saved_items()
        restored = load(json.loads(json.dumps(dump(saved))))
        self.assertEqual(restored, saved)
        row = restored["lease-0"][3]
        self.assertIsInstance(row["start"], date)
        self.assertEqual(row["lease"]["support"], (120000000, 1))
        self.assertEqual(row["review"]["checks"][0]["결과"], saved["lease-0"][3]["review"]["checks"][0]["결과"])

    def test_broken_or_foreign_items_are_skipped(self):
        good = dump(saved_items())[0]
        items = [good, "글자", dict(good, id=3), dict(good, row={"place": "서울"}), dict(good, url=["x"])]
        self.assertEqual(list(load(items)), [good["id"]])
        self.assertEqual(load({"id": "x"}), {})
        self.assertEqual(load(None), {})

    def test_storage_is_capped(self):
        nid, title, url, row = next(iter(saved_items().values()))
        many = {f"집{i}": (nid, title, url, row) for i in range(LIMIT + 5)}
        self.assertEqual(len(dump(many)), LIMIT)

    def test_freshness_against_latest_notices(self):
        n, rows, _, _ = card_data("many")
        row = rows[0]
        latest = {n["notice_id"]: copy.deepcopy(n)}
        self.assertEqual(freshness(n["notice_id"], n["title"], row, latest, NOW), FRESH)
        # 정정 공고로 월 임대료가 바뀌면 알려 줘요.
        latest[n["notice_id"]]["rows"][row["row_id"]]["api_monthly_rent"] = "170000"
        self.assertEqual(freshness(n["notice_id"], n["title"], row, latest, NOW), CHANGED)
        self.assertEqual(freshness(n["notice_id"], n["title"], row, {}, NOW), MISSING)
        # 저장본을 못 읽으면 표시하지 않지만, 접수가 끝난 집은 저장본 없이도 마감이에요.
        self.assertIsNone(freshness(n["notice_id"], n["title"], row, None, NOW))
        self.assertEqual(freshness(n["notice_id"], n["title"], row, None, date(2027, 1, 5)), CLOSED)


class SavedComparisonScreenTests(TestCase):
    def test_restored_list_shows_storage_note_and_clears(self):
        app = input_app(default_timeout=30)
        app.session_state.saved = saved_items()
        app.session_state.saved_hydrated = True
        app.run()
        app.segmented_control(key="view").set_value("주택 비교").run()
        # 새로고침 직후라 검색 조건이 없어도 비교 표가 그려져야 해요.
        self.assertFalse(app.exception)
        self.assertNotIn("filters", app.session_state)
        self.assertTrue(any("한눈에 보기" in h.proto.body for h in app.get("html")))
        self.assertTrue(any("이 브라우저에만 저장돼요" in c.value for c in app.caption))
        self.assertEqual(len(app.session_state.saved), 3)
        app.button(key="compare_clear").click().run()
        self.assertEqual(app.session_state.saved, {})
        self.assertTrue(any("이 브라우저에 남아요" in m.value for m in app.info))
