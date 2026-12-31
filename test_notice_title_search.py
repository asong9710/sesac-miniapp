from test_ui_helpers import input_app
"""공고명 검색은 공백·기호를 무시하고 입력한 모든 단어를 찾습니다."""
from datetime import date
from unittest import TestCase


class NoticeTitleSearchTests(TestCase):
    def test_title_search_shows_in_app_list_from_results_screen(self):
        from unittest.mock import patch
        from streamlit.testing.v1 import AppTest
        from copy import deepcopy
        from test_notice_cards import card_data, markup
        sample = card_data("single")[0]
        # 고정 날짜를 쓰면 접수가 끝난 공고로 걸러져 시간이 지날수록 시험이 썩습니다.
        # 늘 접수 중이도록 오늘을 기준으로 기간을 잡습니다.
        from datetime import timedelta
        opened = (date.today() - timedelta(days=7)).strftime("%Y.%m.%d")
        closes = (date.today() + timedelta(days=30)).strftime("%Y.%m.%d")
        notices = []
        for i in (1, 2):
            notice = deepcopy(sample)
            notice.update(notice_id=str(i), title=f"공고명 검색 {i}차 공고", pages=["별도 기준 원문 확인"],
                          locations=[dict(place, start_date=opened, end_date=closes)
                                     for place in sample.get("locations", [])],
                          rows=[dict(row, start_date=opened, end_date=closes)
                                for row in sample.get("rows", [])])
            notices.append(notice)
        # 저장소가 설정되어 있으면 앱이 그것을 먼저 써서 아래 목까지 가지 않습니다.
        # 이 시험은 받아온 공고가 목록에 뜨는지만 보므로 저장소를 없는 것으로 둡니다.
        from unittest.mock import patch as _patch
        with _patch.dict("os.environ", {"SUPABASE_DB_URL": ""}), \
                patch("housing.fetch_myhome_announcements", return_value=(notices, [])) as fetch:
            # 공고명 찾기는 결과 화면으로 옮겼습니다. 목록을 보고 "그 공고가 왜 없지?" 하는
            # 자리에 두었으므로, 먼저 조건으로 한 번 찾아 결과 화면에 닿아야 합니다.
            app = input_app(default_timeout=20)
            # 여섯 칸이 모두 필수이므로 생년월일과 소득도 채워 두어야 조건 검색이 돕니다.
            app.session_state.birth = date(1997, 1, 15)
            app.session_state.income_range = "월 250만 원 이하"
            app.run()
            app.segmented_control(key="household_choice").set_value("1인")
            app.segmented_control(key="marriage_choice").set_value("미혼")
            app.segmented_control(key="children_choice").set_value("없음").run()
            next(b for b in app.button if b.label == "지원 가능한 공고 찾기").click().run()
            self.assertFalse(app.exception)
            called_once = fetch.call_count
            app.button(key="open_title_search").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.get("dialog"))
            # 칸을 여는 것만으로는 다시 받아오지 않습니다.
            self.assertEqual(fetch.call_count, called_once)
            app.text_input(key="notice_title_query").set_value("공고명 검색")
            app.button(key="submit_title_search").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.get("dialog"))
            self.assertIn("공고명 검색 1차 공고", markup(app))
            self.assertIn("공고명 검색 2차 공고", markup(app))
            self.assertEqual(app.session_state.filters["title"], "공고명 검색")
            self.assertEqual(len([b for b in app.button if b.label.startswith("상세 · ")]), 2)
            self.assertTrue(app.segmented_control(key="status_filter"))
            # 찾기가 푸는 것은 희망 조건뿐입니다. 넣어 둔 자격은 그대로 남아 판정이 뜻을 잃지 않습니다.
            self.assertEqual(app.session_state.base_profile["birth"], date(1997, 1, 15))
            self.assertTrue(app.session_state.reviews)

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
