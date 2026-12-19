from test_ui_helpers import input_app
"""공고명 검색은 공백·기호를 무시하고 입력한 모든 단어를 찾습니다."""
from datetime import date
from unittest import TestCase


class NoticeTitleSearchTests(TestCase):
    def test_title_search_shows_in_app_list_without_profile_or_redirect(self):
        from unittest.mock import patch
        from streamlit.testing.v1 import AppTest
        from copy import deepcopy
        from test_notice_cards import card_data, markup
        sample = card_data("single")[0]
        notices = []
        for i in (1, 2):
            notice = deepcopy(sample)
            notice.update(notice_id=str(i), title=f"공고명 검색 {i}차 공고", pages=["별도 기준 원문 확인"])
            notices.append(notice)
        with patch("housing.fetch_myhome_announcements", return_value=(notices, [])) as fetch:
            app = input_app(default_timeout=20).run()
            app.button(key="open_title_search").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.get("dialog"))
            fetch.assert_not_called()
            app.text_input(key="notice_title_query").set_value("공고명 검색")
            app.button(key="submit_title_search").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.get("dialog"))
            self.assertIn("공고명 검색 1차 공고", markup(app))
            self.assertIn("공고명 검색 2차 공고", markup(app))
            self.assertEqual(app.session_state.filters["title"], "공고명 검색")
            self.assertEqual(len([b for b in app.button if b.label == "자세히"]), 2)
            self.assertTrue(app.segmented_control(key="status_filter"))
            self.assertIsNone(app.session_state.base_profile["birth"])
            self.assertTrue(all("생년월일" in review["summary"] for review in app.session_state.reviews.values()))

    def test_keywords_match_regardless_of_spacing_and_order(self):
        from notice_title_search import find_title_notices
        notice = dict(title="[경기북부] 2026년 3차 청년 매입임대주택 예비입주자 모집공고",
                      locations=[dict(end_date="2026.12.31")])
        self.assertEqual(find_title_notices([notice], "청년 경기북부 매입임대", date(2026, 12, 19)), [notice])
        self.assertEqual(find_title_notices([notice], "고령자", date(2026, 12, 19)), [])

    def test_blank_and_closed_notices_are_excluded(self):
        from notice_title_search import find_title_notices
        notices = [dict(title="청년 공고", locations=[dict(end_date="2026.12.01")]),
                   dict(title="청년 공고 예정", locations=[dict(end_date="2027.01.01")])]
        self.assertEqual(find_title_notices(notices, " ", date(2026, 12, 19)), [])
        self.assertEqual(find_title_notices(notices, "청년", date(2026, 12, 19)), notices[1:])
