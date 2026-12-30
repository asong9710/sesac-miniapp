"""실제 과거 승인 규칙으로 앱 상세를 재현한다. 운영 DB·정책은 변경하지 않는다."""
import os
import runpy
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import gettempdir
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['SALPYEOJIP_WARM_UP'] = '0'
os.environ['PYTHON_DOTENV_DISABLED'] = '1'

import streamlit as st
from scripts.rental_screen_qa_data import (CASES, load_source, qa_case,
                                          install_model_guard, install_repository_guard)
from rental_result_view import build_rental_result_view
from search import STATES


@st.cache_resource(show_spinner=False)
def source(folder, identity):
    return load_source(folder, identity)


name = st.query_params.get('case', '일반 2순위')
if name not in CASES:
    st.error('QA 사례 이름을 확인해 주세요.')
    st.stop()
folder = os.environ.get('RENTAL_QA_SOURCE_DIR', '/private/tmp/rental-full-notices-qa')
identity, profile = qa_case(name)
try:
    snapshot, pages, title, audit = source(folder, identity)
except (ValueError, OSError) as exc:
    if isinstance(exc, ValueError) and '현재 정책 재승인 필요' in str(exc):
        st.error('과거 정책 승인 자료입니다. 현재 정책으로 재승인한 뒤 화면을 검증해 주세요.')
    else:
        st.error('과거 승인 QA 자료를 읽지 못했습니다. RENTAL_QA_SOURCE_DIR에 QA DB 폴더를 지정하세요.')
    st.stop()
state = st.session_state
call_log = Path(gettempdir()) / f'salpyujip-qa-model-{os.getpid()}.log'
call_log.touch(exist_ok=True)
if state.get('_qa_case') != name:
    state.clear()
    notice = dict(notice_id=identity, provider='공공임대', title=title, housing_type='실제 원문 자격 QA',
                  region='서울', notice_url='', pages=[p['text'] for p in pages], detailed=False,
                  household_count=None, locations=[{'end_date':'20990101'}],
                  # 화면 검색을 통과시키는 QA 전용 행. 실제 공급주택·금액·일정 자료가 아니다.
                  rows=[dict(address='서울특별시 성북구 · QA 검색행', local_government='성북구',
                             start_date='20000101', end_date='20990101', exclusive_area=None,
                             housing_name='QA 검색행', supply_type='자격만 검증', gender_use='',
                             household_count=None)], _rule_source_context=snapshot)
    state.update(_qa_case=name, _qa_calls=0, view='공공임대', listings=[notice],
                 base_profile=profile, reviews={identity:build_rental_result_view(profile,snapshot.rules)},
                 filters=dict(regions=['서울'], districts=[], states=STATES, move=None, move_by=None,
                              deposit=None, rent=None, area=None, title=''),
                 general_purchase_review_version=2, editing=False,
                 evidence_key=sha256(repr((identity,)).encode()).hexdigest()[:16])


st.warning(f'과거 승인 재현 QA · {name} · 승인 당시 {audit["policy"]} · 운영 공개 아님. 검색행의 주소·일정은 QA 자리표시자입니다.')
# 전용 QA 서버에서는 dialog fragment 콜백 뒤에도 차단과 계측을 유지한다.
install_model_guard(call_log)
install_repository_guard()
with patch('rental_dispatch.resolve_rental_context', lambda notice, repo: snapshot):
    runpy.run_path(str(ROOT / 'app.py'), run_name='__main__')
@st.fragment(run_every='1s')
def call_count():
    st.caption(f'QA Solar 호출 수: {len(call_log.read_text().splitlines())} · 실제 검증 규칙 {audit["rule_count"]}개')


call_count()
