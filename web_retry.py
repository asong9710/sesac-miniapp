"""외부 조회가 잠깐 끊기면 그 요청만 다시 보냅니다.

GitHub 예약 실행에서 실거래 조회가 셋에 하나꼴로 끊겼고, 한 번만 끊겨도 공고의 조회 결과를
모두 버렸습니다. 조회(읽기) 요청에만 씁니다."""
import logging
import time
from urllib.parse import urlparse

import requests

log = logging.getLogger("salpyeojip.web")
REST_SECONDS = 300
_down = {}
_gaps = {}
_next = {}


def space_requests(host, seconds):
    """이 프로그램이 끝날 때까지 host 에 보내는 요청 사이를 seconds 초 이상 띄웁니다.

    예약 동기화가 LH 첨부를 쉬지 않고 받다가 GitHub 에서 접속이 끊겼습니다. 화면에서 부르는
    조회는 느려지지 않도록 동기화를 시작할 때만 켭니다."""
    _gaps[host] = seconds


def _wait_turn(host):
    gap = _gaps.get(host)
    if gap:
        wait = _next.get(host, 0) - time.monotonic()
        if wait > 0:
            time.sleep(wait)


def _set_next_turn(host):
    gap = _gaps.get(host)
    if gap:
        _next[host] = time.monotonic() + gap


def send(call, url, tries=3, **options):
    """call(url, **options)를 부르고, 연결이 끊기거나 서버 오류(5xx)면 잠시 뒤 다시 부릅니다.

    없는 주소나 틀린 키(4xx) 같은 확정된 답은 다시 묻지 않습니다. 응답이 늦어 난 시간 초과는
    기다린 시간이 길므로 한 번만 더 묻습니다. 끝내 안 되면 마지막 결과를 그대로 돌려주거나 올립니다.
    다 실패한 사이트는 5분 동안 한 번씩만 물어, 멈춘 사이트를 기다리느라 전체가 늦지 않게 합니다."""
    host = urlparse(url).hostname
    if time.monotonic() < _down.get(host, 0):
        tries = 1
    for attempt in range(1, tries + 1):
        error, reason = None, None
        _wait_turn(host)
        try:
            response = call(url, **options)
            status = getattr(response, "status_code", None)
            if not (isinstance(status, int) and status >= 500):
                _down.pop(host, None)
                return response
            reason = f"HTTP {status}"
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
            error, reason = exc, type(exc).__name__
        finally:
            _set_next_turn(host)
        slow = isinstance(error, requests.Timeout) and not isinstance(error, requests.ConnectionError)
        if attempt == tries or slow and attempt >= 2:
            # 오류 글에는 인증키가 든 주소가 섞일 수 있어 사이트 이름과 오류 종류만 남깁니다.
            log.warning("외부 조회 실패: %s %s (%d번 시도)", host, reason, attempt)
            _down[host] = time.monotonic() + REST_SECONDS
            if error:
                raise error
            return response
        time.sleep(min(.5 * 2 ** (attempt - 1), 4))
