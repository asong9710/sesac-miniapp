"""조건 입력 폼(F3-2): 필수 여섯 칸과 접어 둔 선택 칸이 제대로 도는지 봅니다."""
from datetime import date

from test_ui_helpers import input_app


def test_form_keeps_the_six_widgets():
    """자리를 옮겨도 여섯 칸은 같은 키로 남아 있어야 합니다."""
    app = input_app().run()
    assert not app.exception
    # 지역은 전과 같이 여러 곳을 고를 수 있습니다.
    assert app.pills(key="regions").value == ["서울"]
    for key in ("household_choice", "marriage_choice", "children_choice"):
        assert app.segmented_control(key=key) is not None
    assert app.date_input(key="birth") is not None
    assert app.selectbox(key="income_range") is not None


def test_both_regions_can_be_chosen():
    """서울과 경기를 함께 보고 싶으면 둘 다 고르면 됩니다."""
    app = input_app().run()
    app.pills(key="regions").set_value(["서울", "경기"]).run()
    assert not app.exception
    assert app.pills(key="regions").value == ["서울", "경기"]


def note_of(app):
    return "".join(el.value for el in app.get("html") if "sent-lead" in el.value)


def test_empty_fields_are_counted_in_the_note():
    """무엇이 몇 개 남았는지 단추 옆에 적습니다."""
    app = input_app().run()
    # 처음에는 지역만 차 있습니다.
    assert "6개 중 1개 입력" in note_of(app)
    assert "생년월일, 월평균 소득</b>까지 넣으면" in note_of(app)
    app.session_state.household_choice, app.session_state.marriage_choice = "1인", "미혼"
    app.session_state.children_choice, app.session_state.birth = "없음", date(1997, 1, 15)
    app.run()
    assert "6개 중 5개 입력 · <b>월평균 소득</b>만 넣으면 찾을 수 있어요" in note_of(app)
    app.selectbox(key="income_range").set_value("월 250만 원 이하").run()
    assert not app.exception
    assert "6개 모두 입력했습니다" in note_of(app)


def test_optional_groups_open_one_by_one_and_all_together():
    """세 묶음은 따로 열리고, 접혀 있어도 넣어 둔 값은 남습니다."""
    app = input_app().run()
    assert app.session_state.more_open == set()
    app.button(key="more_house").click().run()
    assert app.session_state.more_open == {"원하는 집"}
    app.number_input(key="deposit").set_value(5000).run()
    app.button(key="more_house").click().run()
    assert app.session_state.more_open == set() and app.number_input(key="deposit").value == 5000
    app.button(key="more_all").click().run()
    assert len(app.session_state.more_open) == 3
    app.button(key="more_all").click().run()
    assert app.session_state.more_open == set() and not app.exception


def test_group_with_a_saved_value_starts_open():
    """값이 든 묶음이 접혀 있으면 결과를 거르고 있는 줄 모르므로 펴 둡니다."""
    app = input_app()
    app.session_state.home_choice = "무주택"
    app.run()
    assert app.session_state.more_open == {"내 자격"}


def test_title_block_is_gone():
    """공통 머리(H3): 경로 줄·단계 칩 덩어리 대신 한 줄 제목 하나만 둡니다."""
    app = input_app().run()
    heads = [el.value for el in app.get("html") if 'class="u-h3"' in el.value]
    assert heads and "내 조건으로 공고 찾기" in heads[0]
    assert not [el for el in app.get("html") if 'class="phead' in el.value]
    assert "<h1>" not in heads[0]
