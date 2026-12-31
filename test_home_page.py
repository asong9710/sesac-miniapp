"""홈은 오늘 볼 공고를 실제 값으로 보여 주고, 두 카드에서 각 화면으로 옮깁니다."""
from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch

import streamlit as st

from search import today
from test_ui_helpers import input_app


def home_app():
    app = input_app()
    app.session_state.view = "홈"
    return app


def markup(app):
    return " ".join(h.proto.body for h in app.get("html"))


def rental(title, kind, start, end):
    ymd = lambda days: (today() + timedelta(days=days)).strftime("%Y%m%d")
    return dict(title=title, housing_type=kind, provider="LH", regions=["서울특별시 중랑구"],
                locations=[dict(start_date=ymd(start), end_date=ymd(end))])


def subscription(number, name, start, end):
    iso = lambda days: (today() + timedelta(days=days)).isoformat()
    return dict(provider="청약홈", notice_id=number, name=name, region="서울",
                routes=[dict(kind="general", group="rank1", label="1순위", start=iso(start), end=iso(end))])


class HomePageTests(TestCase):
    def setUp(self):
        # 시험이 청약홈을 실제로 부르지 않게 둡니다.
        st.cache_data.clear()
        self.addCleanup(st.cache_data.clear)
        fetch = patch("subscription_view.fetch_subscription_notices", side_effect=RuntimeError("시험"))
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)

    def test_unread_sources_say_so_and_invent_no_numbers(self):
        app = home_app().run()
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("내게 맞는 집,<br>조건과 근거로 찾아요.", html)
        self.assertIn("공고를 불러오지 못했습니다. 조건을 넣으면", html)
        self.assertIn("청약홈에서 공고를 불러오지 못했습니다", html)
        self.assertNotRegex(html, r"<i>[^<]*\d+건</i>")
        # 그림 둘레의 값은 예시라고 적어 둡니다.
        self.assertIn("점선 표시는 예시 값입니다", html)
        # 스타일은 홈 안에만 듭니다.
        self.assertIn(".salpyujip-home", html)

    def test_links_move_to_each_screen(self):
        html = markup(home_app().run())
        self.assertIn('href="?view=form"', html)
        self.assertIn('href="?view=sub"', html)

    def test_query_parameter_opens_that_screen(self):
        for value, view in (("rent", "공공임대"), ("form", "공공임대"), ("sub", "분양 청약")):
            app = home_app()
            app.query_params["view"] = value
            # 이 시험은 화면 이동만 봅니다. 분양 화면이 실제·가짜 저장소에 붙지 않게 연결 실패로 둡니다.
            with patch("subscription_view.open_repository", side_effect=RuntimeError("시험")):
                app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state.view, view)

    def test_rental_card_counts_open_notices_and_mixes_kinds(self):
        """지난 공고는 빼고 세며, 마감이 가까운 순서로 유형이 겹치지 않게 셋을 고릅니다."""
        notices = [rental("먼 행복주택", "행복주택", 4, 6), rental("전세 하나", "전세임대", -30, 0),
                   rental("전세 둘", "전세임대", -30, 0), rental("지난 공고", "매입임대", -30, -1),
                   rental("[서울지역본부] <매입> 공고", "매입임대", 11, 13)]
        with patch("notice_pg.database_url", return_value="x"), \
                patch("notice_listing.stored_listings", return_value=(notices, today())):
            app = home_app().run()
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("<i>4건</i>", html)
        self.assertNotIn("지난 공고", html)
        self.assertNotIn("전세 둘", html)
        self.assertIn("오늘 마감", html)
        self.assertIn("행복주택 · LH · 서울 중랑구", html)
        # 앞머리 기관명은 떼고, 이름은 화면 코드로 읽히지 않게 바꿉니다.
        self.assertIn("<b>&lt;매입&gt; 공고</b>", html)
        self.assertLess(html.index("전세 하나"), html.index("먼 행복주택"))

    def test_subscription_card_orders_by_date_and_shows_stars_only_when_published(self):
        class FakeRepository:
            def get_published(self, key):
                return {"rating": 4, "verdict": "고민해볼 만함"} if key.source_id == "1" else None

            def close(self):
                pass

        self.fetch.side_effect = None
        self.fetch.return_value = [subscription("2", "나중 단지", 7, 8), subscription("1", "먼저 단지", 4, 4)]
        with patch("subscription_view.open_repository", return_value=FakeRepository()), \
                patch("subscription_view.correct_figures", side_effect=lambda a: a), \
                patch("subscription_view.showable", return_value=True):
            app = home_app().run()
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("<i>3주 안 2건</i>", html)
        self.assertLess(html.index("먼저 단지"), html.index("나중 단지"))
        self.assertIn("D-4", html)
        self.assertEqual(html.count("★★★★<i>★</i>"), 1)
