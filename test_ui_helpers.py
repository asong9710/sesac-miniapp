"""JS를 실행하지 않는 AppTest에서는 브라우저 초기 복원 완료 상태로 화면을 검사합니다."""
from streamlit.testing.v1 import AppTest


def input_app(**kwargs):
    app = AppTest.from_file("app.py", **kwargs)
    app.session_state.inputs_hydrated = True
    return app
