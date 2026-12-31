"""JS를 실행하지 않는 AppTest에서는 브라우저 초기 복원 완료 상태로 화면을 검사합니다."""
import os
from streamlit.testing.v1 import AppTest


def input_app(**kwargs):
    os.environ["DATABASE_URL"] = ""
    os.environ["SUPABASE_DB_URL"] = ""
    kwargs.setdefault("default_timeout", 15)
    app = AppTest.from_file("app.py", **kwargs)
    app.session_state.inputs_hydrated = True
    # 첫 화면이 메인이 되었으므로, 기존 시험들은 지금처럼 공공임대에서 시작하게 둡니다.
    app.session_state.view = "공공임대"
    return app
