from dataclasses import asdict

import pytest
from streamlit.testing.v1 import AppTest

from notice_contracts import NoticeBundle, RuleSourceSnapshot
from notice_repository import NoticeRepository
from rental_coverage import RENTAL_POLICY_VERSION
from rental_saved_view import load_saved_rental
from rental_input_contract import normalize_rental_answer
from test_rental_result_view import _general_rules


@pytest.fixture
def approved_repo():
    repo=NoticeRepository(':memory:')
    rules=_general_rules()
    key=rules.notice_key
    notice={'provider':key.provider,'notice_id':key.source_id,'title':'일반매입임대주택 보관 공고'}
    repo.save_bundle(NoticeBundle(key,'v1',[],status='fetched',facts=notice))
    def publish(policy):
        identity='approved-'+policy
        draft={'analysis_id':identity,'key':asdict(key),'bundle_version':'v1','evidence_version':'ev-'+policy,
               'policy_version':policy,'publishable':True}
        repo.save_analysis(draft)
        review={**draft,'approved':True,'issues':[]}
        repo.save_review(review)
        source=RuleSourceSnapshot(key,'v1','normalized','ready','ev-'+policy,policy,rules=rules,
                                  approval_id=identity,approval_kind='agent_review')
        assert repo.publish_rental_rules(review,source)
    yield repo,notice,publish
    repo.close()


@pytest.mark.parametrize('policy,state',[(RENTAL_POLICY_VERSION,'ready'),('rental-12','pending')])
def test_saved_detail_respects_current_policy(approved_repo,policy,state):
    repo,notice,publish=approved_repo
    publish(policy)
    actual,context=load_saved_rental(repo,notice['provider'],notice['notice_id'])
    assert actual==notice and context.state==state
    repo.mark_status(context.key,'cancelled',version='v1')
    assert load_saved_rental(repo,notice['provider'],notice['notice_id'])[1].state=='cancelled'


def test_saved_detail_blocks_identity_mismatch(approved_repo):
    repo,notice,_=approved_repo
    repo.save_record('rental_notice',f"{notice['provider']}:{notice['notice_id']}",
                     {**notice,'notice_id':'다른 공고'})
    assert load_saved_rental(repo,notice['provider'],notice['notice_id'])==(None,None)


def test_old_policy_renders_warning_without_comparison_inputs(approved_repo,monkeypatch):
    import notice_repository
    repo,notice,publish=approved_repo
    publish('rental-12')
    monkeypatch.setattr(notice_repository,'open_repository',lambda:repo)
    monkeypatch.setattr(repo,'close',lambda:None)
    app=AppTest.from_string('from rental_saved_view import render_saved_rental\n'
                           f"render_saved_rental({notice['provider']!r},{notice['notice_id']!r})").run()
    assert not app.exception
    assert not app.text_input
    assert '승인 검토' in app.warning[0].value


def test_negative_money_is_unknown_not_eligible():
    assert normalize_rental_answer('household_monthly','-1',{}) is None
    assert normalize_rental_answer('household_assets','0',{})==0


def test_main_menu_leaves_saved_rental_route(monkeypatch):
    from pathlib import Path
    import streamlit as st
    import rental_saved_view
    monkeypatch.setenv('SALPYEOJIP_WARM_UP','0')
    monkeypatch.setenv('PYTHON_DOTENV_DISABLED','1')
    monkeypatch.setattr(rental_saved_view,'render_saved_rental',lambda *_args:st.write('저장 공고 상세'))
    app=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30)
    app.query_params['rental_provider']='공공임대'
    app.query_params['rental_notice']='test'
    app.run()
    assert app.segmented_control(key='view').value=='공공임대'
    app.segmented_control(key='view').set_value('홈').run()
    assert not app.exception
    assert 'rental_notice' not in app.query_params
    assert 'rental_provider' not in app.query_params


def test_saved_detail_follows_explicit_correction_alias(approved_repo):
    from notice_contracts import NoticeKey
    repo,notice,publish=approved_repo
    publish(RENTAL_POLICY_VERSION)
    original=NoticeKey(notice['provider'],notice['notice_id'])
    repo.register_notice_alias(NoticeKey(original.provider,'corrected'),original,
                              evidence={'source_url':'https://apply.lh.or.kr/official','original_notice_id':original.source_id})
    loaded,context=load_saved_rental(repo,original.provider,'corrected')
    assert loaded==notice and context.state=='ready'
    assert context.key==original
