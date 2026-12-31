"""메인 화면은 확정된 시안을 그대로 띄우고, 두 선택지로 화면을 옮깁니다."""
from unittest import TestCase
from unittest.mock import patch

from test_ui_helpers import input_app


def home_app():
    app = input_app()
    app.session_state.view = "홈"
    return app


def markup(app):
    return " ".join(h.proto.body for h in app.get("html"))


class HomePageTests(TestCase):
    def setUp(self):
        import streamlit as st
        st.cache_data.clear()

    def tearDown(self):
        import streamlit as st
        st.cache_data.clear()

    def test_home_shows_both_ways_and_invents_no_numbers(self):
        app = home_app().run()
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("내게 맞는 집, 조건과 근거로 찾아요.", html)
        self.assertIn("공공임대 찾아보기", html)
        self.assertIn("주택청약 분석 보기", html)
        # 시안이 예시로 적어 둔 숫자는 앱에 그대로 옮기지 않습니다.
        self.assertNotIn("128<i>건</i>", html)
        self.assertNotIn("42<i>곳</i>", html)
        self.assertIn('<span class="num">—</span>', html)
        # 시안 스타일은 메인 안에만 듭니다.
        self.assertIn(".salpyujip-home", html)

    def test_links_move_to_each_screen(self):
        app = home_app().run()
        html = markup(app)
        self.assertIn('href="?view=rent"', html)
        self.assertIn('href="?view=sub"', html)

    def test_query_parameter_opens_that_screen(self):
        for value, view in (("rent", "공공임대"), ("sub", "분양 청약")):
            app = home_app()
            app.query_params["view"] = value
            # 이 시험은 화면 이동만 봅니다. 분양 화면이 실제·가짜 저장소에 붙지 않게 연결 실패로 둡니다.
            with patch("subscription_view.open_repository", side_effect=RuntimeError("시험")):
                app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state.view, view)

    def test_no_data_says_so_instead_of_showing_an_example(self):
        """저장소를 읽지 못하면 숫자 대신 줄표를, 분석 자리에는 없다고 적습니다."""
        import streamlit as st
        st.cache_data.clear()
        app = home_app().run()
        self.assertFalse(app.exception)
        html = markup(app)
        self.assertIn("아직 승인을 마친 청약 분석이 없습니다", html)
        # 시안이 예시로 적어 둔 단지는 앱에 옮기지 않습니다.
        self.assertNotIn("서대문포레스트힐", html)

    def test_published_analysis_fills_the_number_and_the_card(self):
        """승인을 마친 분석이 있으면 그 수와 가장 늦은 공고의 결론을 보여 줍니다."""
        from unittest.mock import patch
        import streamlit as st

        class FakeRepository:
            def current_list(self):
                return [{"provider": "청약홈", "source_id": "1", "status": "published", "published": "a1"},
                        {"provider": "청약홈", "source_id": "2", "status": "published", "published": "a2"},
                        {"provider": "청약홈", "source_id": "3", "status": "needs_review", "published": None}]

            def get_record(self, kind, record_id):
                older = {"facts": {"name": "먼저 나온 단지", "region": "경기", "published": "20260101",
                                   "routes": [{"kind": "general", "label": "일반공급"}]},
                         "rating": 3, "verdict": "따져볼 점이 많음", "summary": "먼저 나온 단지입니다."}
                newer = {"facts": {"name": "나중 나온 단지", "region": "서울", "published": "20261201",
                                   "routes": [{"kind": "special", "label": "특별공급"}]},
                         "rating": 4, "verdict": "고민해볼 만함",
                         "summary": "나중 나온 단지는 값이 높습니다. 두 번째 문장은 카드에 싣지 않습니다."}
                return {"a1": older, "a2": newer}.get(record_id)

        st.cache_data.clear()
        with patch("notice_repository.open_repository", return_value=FakeRepository()):
            app = home_app().run()
        st.cache_data.clear()
        self.assertFalse(app.exception)
        html = markup(app)
        # 승인된 것만 셉니다. 검토가 남은 공고는 빼고 둘입니다.
        self.assertIn('<span class="num">2<i>개</i></span>', html)
        # 공고일이 가장 늦은 것을 올립니다.
        self.assertIn("나중 나온 단지", html)
        self.assertNotIn("먼저 나온 단지", html)
        self.assertIn("특별공급 · 서울", html)
        # 판정 한 마디는 점수 밑에, 왜 그렇게 봤는지는 단지명 아래에 둡니다.
        self.assertIn("고민해볼 만함", html)
        self.assertIn("나중 나온 단지는 값이 높습니다.", html)
        self.assertNotIn("두 번째 문장은 카드에 싣지 않습니다", html)
        # 공통 결과 표시: 채운 별 넷과 빈 별 하나(<i>)입니다.
        self.assertIn("★★★★<i>★</i>", html)
