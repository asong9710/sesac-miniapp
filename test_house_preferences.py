"""희망 조건이 다른 주택도 목록에 남고 지역 칩으로 탐색되는지 검사합니다."""
from unittest import TestCase
from test_notice_cards import card_app, card_data, markup


class HousePreferencesTests(TestCase):
    def test_city_chips_filter_houses_without_old_sort(self):
        app = card_app("many", filters_override=dict(regions=["경기"]), row_overrides=[dict(address="경기도 고양시 덕양구 중앙로 1"),
                                              dict(address="경기도 파주시 문산읍 2")])
        key = app.session_state.fixture_key
        app.button(key="houses"+key).click().run()
        app.pills(key="hregion"+key).set_value("파주시").run()
        self.assertFalse(app.exception)
        self.assertIn("302호", markup(app))
        self.assertNotIn("301호", markup(app))

    def test_converted_house_is_yellow_and_keeps_the_calculated_price(self):
        app = card_app("many", filters_override=dict(deposit=6100000, rent=249100), row_overrides=[
            dict(rank1_deposit="1000000", rank1_monthly_rent="300000", rank1_max_deposit="11000000",
                 rank1_max_monthly_rent="200000")])
        key = app.session_state.fixture_key
        app.button(key="houses"+key).click().run()
        self.assertFalse(app.exception)
        self.assertIn("보증금 전환 시 희망 조건 충족", markup(app))
        self.assertIn('class="home-fit convert"', markup(app))
        self.assertIn("보증금 전환 계산", markup(app))
        # 비교에 담아 확인하던 값들을, 그 값을 만드는 함수에서 바로 봅니다.
        from house_preferences import all_house_rows
        from search import today
        notice = app.session_state.listings[0]
        rows = all_house_rows(notice, app.session_state.filters, today(),
                              app.session_state.reviews.get(notice["notice_id"]))
        row = next(r for r in rows if r.get("calculated"))
        self.assertEqual((row["deposit"], row["rent"]), (6100000, 249000))
        self.assertEqual(row["review"]["qualification_status"], "신청 가능성 있음")

    def test_nonmatching_house_remains_visible_and_old_sort_is_removed(self):
        app = card_app("many", filters_override=dict(rent=100000))
        self.assertFalse(app.exception)
        app.button(key="houses"+app.session_state.fixture_key).click().run()
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("301호", html)
        self.assertIn("302호", html)
        self.assertIn("월세 초과", html)
        self.assertFalse([g for g in app.segmented_control if str(g.key).startswith("hsort")])
        self.assertIn("동대문구", next(p for p in app.pills if str(p.key).startswith("hregion")).options)

    def test_city_grouping_and_fit_labels(self):
        from house_preferences import house_region, preference_fit
        from search import options
        from datetime import date
        self.assertEqual(house_region(dict(place="경기도 고양시 덕양구 중앙로")), "고양시")
        self.assertEqual(house_region(dict(place="서울특별시 중구 세종대로")), "중구")
        n, _, _, f = card_data("many")
        rows = list(options(n, date(2026, 12, 18)))
        tone, reasons = preference_fit(rows[0], dict(f, area=30, rent=100000), n, date(2026, 12, 18))
        self.assertEqual(tone, "miss")
        self.assertIn("면적 부족", reasons)
        self.assertIn("월세 초과", reasons)
