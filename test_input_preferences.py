from test_ui_helpers import input_app
"""브라우저 입력 복원과 주택 목록의 희망 조건 표시를 검사합니다."""
from datetime import date
from unittest import TestCase


class InputPreferenceTests(TestCase):
    def test_native_inputs_wait_for_browser_restore(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file("app.py", default_timeout=20).run()
        self.assertFalse(app.exception)
        self.assertFalse(app.date_input)
        self.assertFalse(app.text_input)

    def test_browser_restore_validates_values_and_dates(self):
        from browser_inputs import clean_inputs
        values = clean_inputs(dict(birth="1997-03-15", home_province="경기", home_district="의정부시",
                                   area=30, regions=["서울", "경기"], deposit=1000))
        self.assertEqual(values["birth"], date(1997, 3, 15))
        self.assertEqual(values["home_district"], "의정부시")
        self.assertEqual(values["area"], 30)
        self.assertNotIn("birth", clean_inputs(dict(birth="잘못된 날짜")))
        self.assertNotIn("deposit", clean_inputs(dict(deposit=-1)))

    def test_front_form_has_visible_area_move_and_no_status_filter(self):
        from streamlit.testing.v1 import AppTest
        app = input_app(default_timeout=20).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="area").value, 0)
        self.assertIn("85㎡ 이상", app.selectbox(key="area").options)
        self.assertNotIn("100㎡ 이상", app.selectbox(key="area").options)
        self.assertEqual(app.text_input(key="move_ym").placeholder, "yyyy.mm")
        self.assertTrue(app.text_input(key="move_ym"))
        self.assertFalse([c for c in app.segmented_control if c.key == "state_choice"])
        captions = " ".join(c.value for c in app.caption)
        self.assertNotIn("자동 저장", captions)
        self.assertNotIn("선택한 달까지", captions)
        self.assertNotIn("면적 제한 없음", captions)
        app.selectbox(key="home_province").set_value("경기").run()
        self.assertIn("의정부시", app.selectbox(key="home_district").options)
        self.assertNotIn("강남구", app.selectbox(key="home_district").options)

    def test_single_move_year_month_input_restores(self):
        from browser_inputs import clean_inputs
        self.assertEqual(clean_inputs(dict(move_ym="2027.03")), dict(move_ym="2027.03"))
