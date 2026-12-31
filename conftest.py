"""기본 `uv run pytest`는 현재 앱 핵심 경로만 빠르게 확인한다."""

import pytest
from streamlit.testing.v1.app_test import AppTest

# AppTest 는 앱이 뜰 때까지 기본 3초만 기다린다. 여러 개를 한꺼번에 돌리면
# 기계가 바빠 그 안에 못 떠서, 논리와 상관없는 실패가 번갈아 난다.
# 기다리는 시간만 늘린다. 제 시간에 뜨면 그대로 지나가므로 느려지지 않는다.
APP_TEST_TIMEOUT = 60

for _name in ('from_file', 'from_string', 'from_function'):
    def _patient(original):
        def start(cls, *args, default_timeout=APP_TEST_TIMEOUT, **kwargs):
            return original(*args, default_timeout=default_timeout, **kwargs)
        return classmethod(start)
    setattr(AppTest, _name, _patient(getattr(AppTest, _name)))


SMOKE_FILES = {
    'test_home_page.py',
    'test_housing_journey.py',
    'test_notice_publication.py',
    'test_notice_repository.py',
    'test_notice_search_graph.py',
    'test_pipeline_consolidation.py',
    'test_processing_concurrency.py',
    'test_subscription_api.py',
    'test_subscription_pipeline.py',
}


def pytest_collection_modifyitems(items):
    for item in items:
        if item.path.name in SMOKE_FILES:
            item.add_marker(pytest.mark.smoke)


@pytest.fixture(autouse=True)
def quick_retry(monkeypatch):
    """시험에서는 재시도 사이에 쉬지 않고, 앞 시험이 남긴 '멈춘 사이트' 표시도 지웁니다."""
    from types import SimpleNamespace
    import time
    import web_retry
    web_retry._down.clear()
    monkeypatch.setattr(web_retry, "time", SimpleNamespace(sleep=lambda seconds: None, monotonic=time.monotonic))
