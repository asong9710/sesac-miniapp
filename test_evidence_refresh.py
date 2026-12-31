"""입력 중 창 유지와 최신 행 선택, 앱 재실행 후 카드·집계 반영을 검사합니다."""
import os
os.environ["SALPYEOJIP_WARM_UP"] = "0"
from unittest import TestCase
from unittest.mock import Mock, patch
from pathlib import Path

from streamlit.testing.v1 import AppTest

from test_notice_cards import card_data


def refresh_data(kind):
    from eligibility import compare
    from test_general_purchase import profile
    n, _, _, filters = card_data("general" if kind == "general" else "single")
    p = profile(registered_district=None, general_prior_resident=None, household_assets=None,
                household_car=None, owns_car=None, recent_children="없음", household_known=True)
    p.update(marriage="미혼", national="대한민국 국적", priority="해당 없음", alternative="해당 없음")
    if kind == "dorm":
        n.update(title="기숙사형 청년주택", pages=[
            "무주택자인 미혼 청년 대학교 및 대학원 재학생 19세 이상 39세 이하 3순위에 한하여 "
            "입주순위 수급자 한부모가족 차상위계층 1순위 수급자 등 자격확인 "
            "2순위 본인과 부모의 월평균소득 이하 (2인)5,000,000원 "
            "3순위 본인 월평균소득 이하 (1인)3,000,000원"])
        n["rows"][0]["gender_use"] = "남성전용"
    return n, p, filters


def refresh_app(kind="general", captured=False):
    return AppTest.from_string(f'''
from datetime import date
from pathlib import Path
import streamlit as st
from test_evidence_refresh import refresh_data
root = Path.cwd()
source = (root / "app.py").read_text().split("# 바꿀 자리: 화면 글")[0]
scope = {{"__file__":str(root / "app.py"), "__name__":"판정갱신검사"}}
exec(compile(source, "app.py", "exec"), scope)
s = st.session_state
scope["state"] = s
scope["today"] = lambda: date(2026, 12, 18)
if "listings" not in s:
    notice, profile, filters = refresh_data({kind!r})
    s.update(listings=[notice], base_profile=profile, filters=filters,
             issues=[], opened=set(), saved={{}}, profile_note="판정 갱신 검사")
    scope["run_reviews"]()
    s.fixture_key = scope["serial"](notice["notice_id"])
    s.captured_review = s.reviews[notice["notice_id"]]
    s.captured_row = scope["matches"](notice, filters, scope["today"](), None,
                                      review=s.captured_review)[0]
notice = s.listings[0]
if {captured!r}:
    # 열린 대화상자의 인수는 최초 호출 때 행을 보관합니다. 그 상황에서도 최신 행을 골라야 합니다.
    s.evidence_key = s.fixture_key
    scope["evidence"](notice, s.captured_review, s.captured_row, s.fixture_key)
else:
    scope["results"]()
    if "show_open_evidence" in scope:
        scope["show_open_evidence"]()
''', default_timeout=15).run()


def dialog_text(app):
    return " ".join(h.proto.body for h in app.get("html") if any(k in h.proto.body for k in ("ev-", "q-", "s-qa")))


def choose_amount(app, name, choice):
    field = next(g for g in app.segmented_control if g.label == name)
    field.set_value(choice).run()


class EvidenceRefreshTests(TestCase):
    def test_input_callbacks_save_answers_without_requesting_full_app_rerun(self):
        # 전체 앱 재실행을 요청하면 브라우저의 모달이 사라졌다 다시 생깁니다.
        # 입력 콜백은 답과 최신 판정만 저장하고 기본 대화상자 재실행에 맡깁니다.
        class Answers(dict):
            __getattr__ = dict.__getitem__
            __setattr__ = dict.__setitem__

        root = Path(__file__).resolve().parent
        scope = {"__file__": str(root / "app.py"), "__name__": "입력콜백검사"}
        exec(compile((root / "app.py").read_text().split("# 바꿀 자리: 화면 글")[0], "app.py", "exec"), scope)
        answers = Answers(extra_district_button="강서구", evidence_key="열린공고")
        rerun, compare = Mock(), Mock()
        with patch.dict(scope, state=answers, run_reviews=compare), patch.object(scope["st"], "rerun", rerun):
            scope["set_extra"]("registered_district", "extra_district_button")
            self.assertEqual(answers.extras["registered_district"], "강서구")
            scope["set_amount"]("household_assets", [245000000], "ok")
            self.assertEqual(answers.extras["household_assets"], (0, 24500))
            self.assertEqual(compare.call_count, 2)
            self.assertEqual(answers.evidence_key, "열린공고")
            rerun.assert_not_called()
            scope["close_evidence"]()
            self.assertNotIn("evidence_key", answers)
            self.assertEqual(answers.extras["registered_district"], "강서구")

    def test_open_dialog_reselects_registered_district_instead_of_captured_row(self):
        app = refresh_app(captured=True)
        self.assertFalse(app.exception)
        app.button_group(key="extra_district_button").set_value("강서구").run()
        self.assertFalse(app.exception)
        text = dialog_text(app)
        self.assertNotIn("공급 강동구", text)
        self.assertNotIn("신청 자치구 주민등록 미충족", text)
        self.assertIn("3가지만 확인하면 돼요", text)
        self.assertNotIn("금액은 정확히 몰라도", text)
        self.assertNotIn("고른 답은 다른 공고 비교", text)
        self.assertNotIn("확인 필요로 남겨 둘게요.", " ".join(c.value for c in app.caption))

    def test_open_dialog_rebuilds_gender_flags_instead_of_reusing_needs_gender(self):
        app = refresh_app("dorm", captured=True)
        self.assertIn("입주자 성별을 알려 주세요", dialog_text(app))
        app.button_group(key="extra_gender").set_value("남성").run()
        self.assertFalse(app.exception)
        text = dialog_text(app)
        self.assertIn("지금 조건으로 신청할 수 있어요", text)
        self.assertNotIn("입주자 성별을 알려 주세요", text)

    def test_filter_does_not_close_dialog_when_amount_changes_status(self):
        app = refresh_app()
        app.segmented_control(key="status_filter").set_value("확인 필요").run()
        app.button(key="why"+app.session_state.fixture_key).click().run()
        app.button_group(key="extra_district_button").set_value("강서구").run()
        app.button_group(key="extra_general_prior_resident").set_value("아니요").run()
        choose_amount(app, "세대 합산 총자산", "ok")
        choose_amount(app, "세대 자동차가액", "none")
        self.assertFalse(app.exception)
        self.assertTrue(app.get("dialog"))
        self.assertIn("지금 조건으로 신청할 수 있어요", dialog_text(app))
        self.assertIn("지원 가능 1", app.segmented_control(key="status_filter").options)
        self.assertTrue(any("이 분류에 해당하는 공고가 없어요" in m.value for m in app.info))
        # AppTest.run()은 전체 앱을 실행하므로 닫기 후와 같은 최신 집계도 확인합니다.
        # 실제 브라우저의 창 유지·닫기 전 배경 유지는 별도로 확인합니다.
        edit = next(b for b in app.button if str(b.key).startswith("amount_edit_") and str(b.key).endswith("household_assets"))
        edit.click().run()
        choose_amount(app, "세대 합산 총자산", "over")
        self.assertTrue(app.get("dialog"))
        self.assertIn("지금 조건으로는 신청할 수 없어요", dialog_text(app))
        self.assertIn("지원 불가 1", app.segmented_control(key="status_filter").options)
        unknown = next(b for b in app.button if str(b.key).startswith("amount_idk_") and str(b.key).endswith("household_assets"))
        unknown.click().run()
        self.assertTrue(app.get("dialog"))
        self.assertIn("확인하면 돼요", dialog_text(app))
        self.assertIn("확인 필요 1", app.segmented_control(key="status_filter").options)

    def test_mismatching_gender_keeps_dialog_open_for_correction(self):
        app = refresh_app("dorm")
        app.button(key="why"+app.session_state.fixture_key).click().run()
        app.button_group(key="extra_gender").set_value("여성").run()
        self.assertFalse(app.exception)
        self.assertTrue(app.get("dialog"))
        self.assertTrue(any("현재 입력 조건에 맞는 모집 주택이 없어요" in m.value for m in app.info))
        app.button(key="extra_edit_gender").click().run()
        app.button_group(key="extra_gender").set_value("남성").run()
        self.assertFalse(app.exception)
        self.assertIn("지금 조건으로 신청할 수 있어요", dialog_text(app))
        self.assertIn("지원 가능 1", app.segmented_control(key="status_filter").options)
