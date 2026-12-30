"""조건 입력을 두 줄 문장으로 받는 4안이 제대로 도는지 봅니다."""
from datetime import date

from test_ui_helpers import input_app


def test_sentence_keeps_the_six_widgets():
    """빈칸 안으로 자리를 옮겨도 여섯 칸은 같은 키로 남아 있어야 합니다."""
    app = input_app().run()
    assert not app.exception
    # 지역은 전과 같이 여러 곳을 고를 수 있습니다.
    assert app.pills(key="regions").value == ["서울"]
    for key in ("household_choice", "marriage_choice", "children_choice"):
        assert app.segmented_control(key=key) is not None
    # 생년월일과 소득도 문장 안으로 들어왔습니다.
    assert app.date_input(key="birth") is not None
    assert app.selectbox(key="income_range") is not None


def test_both_regions_can_be_chosen():
    """서울과 경기를 함께 보고 싶으면 둘 다 고르면 됩니다."""
    app = input_app().run()
    app.pills(key="regions").set_value(["서울", "경기"]).run()
    assert not app.exception
    assert app.pills(key="regions").value == ["서울", "경기"]


def test_sentence_text_is_on_screen():
    """두 줄을 이루는 글이 화면에 있어야 합니다."""
    app = input_app().run()
    html = "".join(el.value for el in app.get("html"))
    for part in ("저는", "에 살고 싶은", "가구,", "이고 자녀는", "이고 월 소득은", "입니다."):
        assert part in html


def test_empty_slots_are_counted_in_the_note():
    """비어 있을 때만 몇 칸이 비었는지 알립니다. 다 채운 사람에게는 빈말입니다."""
    app = input_app().run()
    note = "".join(el.value for el in app.get("html") if "sent-lead" in el.value)
    # 처음에는 지역만 차 있으므로 다섯 칸이 비어 있습니다.
    assert "5칸이 비어 있습니다" in note
    assert "생년월일" in note and "월평균 소득" in note
    assert "모두 채우면" not in note


def test_filled_form_drops_the_counting_note():
    """여섯 칸을 다 채우면 세는 말 대신 쓰임새만 알립니다."""
    app = input_app()
    app.session_state.household_choice = "1인"
    app.session_state.marriage_choice = "미혼"
    app.session_state.children_choice = "없음"
    app.session_state.birth = date(1997, 1, 15)
    app.session_state.income_range = "월 250만 원 이하"
    app.run()
    assert not app.exception
    note = "".join(el.value for el in app.get("html") if "sent-lead" in el.value)
    assert "비어 있습니다" not in note
    assert "따로 저장하지 않습니다" in note


def test_title_block_is_gone():
    """4안: 제목과 안내문 덩어리를 지우고 문장이 제목 노릇을 합니다."""
    app = input_app().run()
    head = next(el.value for el in app.get("html") if 'class="phead' in el.value)
    assert "phead-slim" in head
    assert "<h1>" not in head
    assert "신청 조건을 입력하세요" not in head
    # 길잡이는 남겨 둡니다.
    assert "조건 입력" in head and "단지 입지" in head
