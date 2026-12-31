"""미지원 유형 자동 계약의 승인 저장·재조회·정정·검토 반복을 검사한다."""
from copy import deepcopy
import pytest
from test_rental_auto_contracts import source
from notice_repository import NoticeRepository
import rental_pipeline as pipeline
import rental_auto_builder as builder
from rental_auto_contracts import POLICY_VERSION,contract_question_key


@pytest.fixture
def service(tmp_path,monkeypatch,source):
    bundle,docs,contract=source
    bundle.status='fetched'
    repo=NoticeRepository(tmp_path/'auto.sqlite');repo.save_bundle(bundle)
    monkeypatch.setattr(pipeline,'resolve_notice_bundle',lambda *a,**kw:repo.get_current_bundle(bundle.key))
    monkeypatch.setattr(pipeline,'prepare_documents',lambda *a:docs)
    monkeypatch.setattr(builder,'generate_contract',lambda *a,**kw:deepcopy(contract))
    monkeypatch.setattr(builder,'review_contract',lambda *a,**kw:{'approved':True,'issues':[]})
    yield bundle,docs,contract,repo
    repo.close()


def test_new_type_is_registered_and_reused_without_model(service,monkeypatch):
    b,docs,c,repo=service
    notice={'provider':b.key.provider,'notice_id':b.key.source_id,'title':b.facts['title']}
    assert pipeline.process_rental_notice(notice,repo)['status']=='published'
    from rental_dispatch import resolve_rental_context
    from rental_result_view import build_rental_result_view
    from rental_input_contract import required_rental_inputs
    ctx=resolve_rental_context(notice,repo)
    assert ctx.state=='ready' and ctx.evaluator_version==POLICY_VERSION
    assert len(required_rental_inputs(ctx.rules,{}))==3
    assert build_rental_result_view({contract_question_key(ctx.rules,k):v for k,v in {'home':'예','age':19,'assets':34500}.items()},ctx.rules)['status']=='신청 가능성 있음'
    monkeypatch.setattr(builder,'generate_contract',lambda *a,**kw:pytest.fail('승인 재생성'))
    assert pipeline.process_rental_notice(notice,repo)['cache_hit']
    repo.mark_status(b.key,'cancelled',version=b.version)
    assert resolve_rental_context(notice,repo).state=='cancelled'


def test_policy_upgrade_reuses_only_an_approved_candidate_that_revalidates(service,monkeypatch):
    b,docs,c,repo=service
    notice={'provider':b.key.provider,'notice_id':b.key.source_id,'title':b.facts['title']}
    import rental_auto_contracts
    old_policy='rental-auto-1+source-review-22'
    monkeypatch.setattr(rental_auto_contracts,'POLICY_VERSION',old_policy)
    monkeypatch.setattr(builder,'POLICY_VERSION',old_policy)
    from rental_contract_sources import source_catalog,bind_source_contract
    source_id=next(iter(source_catalog(docs)))
    candidate=deepcopy(c)
    for item in candidate['questions']+candidate['conditions']:
        item['evidence_ids']=[source_id]
    candidate=bind_source_contract(candidate,docs)
    monkeypatch.setattr(builder,'generate_contract',lambda *a,**kw:deepcopy(candidate))
    assert pipeline.process_rental_notice(notice,repo)['status']=='published'
    old_history=repo.analysis_history(b.key)
    old_draft=repo.get_record('analysis',old_history[-1]['analysis_id'])
    assert old_draft['policy_version']==old_policy
    assert old_draft['auto_contract_candidate']['source_catalog_version']==candidate['source_catalog_version']
    from rental_auto_contracts import validate_contract
    assert old_history[-1]['review']['approved'] is True
    assert validate_contract(old_draft['auto_contract_candidate'],b,docs)==[]
    from rental_minor_contract import refresh_minor_block
    upgraded_candidate=refresh_minor_block(old_draft['auto_contract_candidate'],docs)
    assert validate_contract(upgraded_candidate,b,docs)==[]
    upgraded='rental-auto-1+source-review-25'
    monkeypatch.setattr(rental_auto_contracts,'POLICY_VERSION',upgraded)
    monkeypatch.setattr(builder,'POLICY_VERSION',upgraded)
    monkeypatch.setattr(builder,'generate_contract',lambda *a,**kw:pytest.fail('검증된 승인 후보 재생성'))
    reviews=[]
    monkeypatch.setattr(builder,'review_contract',lambda *a,**kw:reviews.append(True) or {'approved':True,'issues':[]})
    result=pipeline.process_rental_notice(notice,repo)
    assert result['status']=='published'
    assert reviews==[True]
    assert repo.get_published(b.key)['policy_version']==upgraded


def test_independent_review_feedback_reaches_generator(service,monkeypatch):
    b,d,c,repo=service;seen=[];reviews=[]
    def generate(*a,feedback=None,**kw):
        seen.append(feedback or []);return deepcopy(c)
    def review(*a,**kw):
        reviews.append(True)
        return {'approved':False,'issues':['혼인 예외 연결 필요']} if len(reviews)==1 else {'approved':True,'issues':[]}
    monkeypatch.setattr(builder,'generate_contract',generate);monkeypatch.setattr(builder,'review_contract',review)
    out=pipeline.process_rental_notice({'provider':'LH','notice_id':b.key.source_id},repo)
    assert out['status']=='published'
    assert seen==[[],['혼인 예외 연결 필요']]
    assert len([h for h in repo.analysis_history(b.key) if h.get('review')])==2


def test_review_limit_is_persistent_and_specific(service,monkeypatch):
    b,d,c,repo=service
    monkeypatch.setattr(builder,'review_contract',lambda *a,**kw:{'approved':False,'issues':['자산 완화 적용 대상 누락']})
    notice={'provider':'LH','notice_id':b.key.source_id}
    out=pipeline.process_rental_notice(notice,repo)
    assert out['status']=='held' and '자산 완화 적용 대상 누락' in out['issues']
    assert len([h for h in repo.analysis_history(b.key) if h.get('review')])==3
    monkeypatch.setattr(builder,'generate_contract',lambda *a,**kw:pytest.fail('보류 무한 재시도'))
    assert pipeline.process_rental_notice(notice,repo)['cache_hit']
    assert repo.get_published(b.key) is None


def test_invalid_source_cannot_be_approved_by_model(service,monkeypatch):
    b,d,c,repo=service;c['conditions'][2]['value']=99999
    monkeypatch.setattr(builder,'generate_contract',lambda *a,**kw:deepcopy(c))
    monkeypatch.setattr(builder,'review_contract',lambda *a,**kw:pytest.fail('잘못된 원문 검토에 전달'))
    out=pipeline.process_rental_notice({'provider':'LH','notice_id':b.key.source_id},repo)
    assert out['status']=='held' and repo.get_published(b.key) is None
    assert any('수치' in i for i in out['issues'])


def test_actual_app_accepts_generated_questions_and_shows_evidence(service,monkeypatch,tmp_path):
    import json
    from pathlib import Path
    import subprocess
    import sys
    b,d,c,repo=service
    notice={'provider':'LH','notice_id':b.key.source_id}
    assert pipeline.process_rental_notice(notice,repo)['status']=='published'
    repo.save_record('rental_notice',f'LH:{b.key.source_id}',{**notice,'title':b.facts['title']})
    database=repo.execute('PRAGMA database_list').fetchone()['file']
    cases=[{'answers':{'home':'예','age':19,'assets':34500},'expected':'신청 가능성 있음'},
           {'answers':{'assets':34501},'expected':'조건 미충족'},
           {'answers':{'assets':''},'expected':'추가 입력 필요'}]
    inputs=tmp_path/'cases.json';inputs.write_text(json.dumps(cases,ensure_ascii=False))
    output=tmp_path/'ui.json'
    result=subprocess.run([sys.executable,'scripts/qa_rental_auto_ui.py','--database',database,
        '--notice-id',b.key.source_id,'--cases',str(inputs),'--output',str(output)],
        cwd=Path(__file__).parent,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr[-1500:]
    assert json.loads(output.read_text())['model_calls']==0


def test_malformed_question_uses_bounded_feedback_instead_of_failure(service,monkeypatch):
    b,d,c,repo=service;c['questions'][1]['id']=None
    monkeypatch.setattr(builder,'generate_contract',lambda *a,**kw:deepcopy(c))
    monkeypatch.setattr(builder,'review_contract',lambda *a,**kw:pytest.fail('형식 오류를 모델 승인에 전달'))
    notice={'provider':'LH','notice_id':b.key.source_id}
    out=pipeline.process_rental_notice(notice,repo)
    assert out['status']=='held'
    assert len([h for h in repo.analysis_history(b.key) if h.get('review')])==3
    assert pipeline.process_rental_notice(notice,repo)['cache_hit']


def test_truncated_json_never_recovers_an_inner_evidence_object(source):
    b,d,c=source
    raw={'choices':[{'finish_reason':'length','message':{'content':'{"evidence":{"e":{"quote":"원문"}}'}}]}
    out=builder.generate_contract(b,d,chat_func=lambda *a,**kw:raw)
    assert out['unresolved'] and '한도' in out['unresolved'][0]


def test_invalid_reviewer_json_is_feedback_not_an_infinite_retry(source):
    b,d,c=source
    raw={'choices':[{'finish_reason':'length','message':{'content':'{"approved":true,"issues":['}}]}
    result=builder.review_contract(c,b,d,chat_func=lambda *a,**kw:raw)
    assert result['approved'] is False and result['issues']


def wire_contract(contract):
    wire=deepcopy(contract)
    wire['evidence']=[{'id':k,**v} for k,v in wire['evidence'].items()]
    for item in wire['evidence']+wire['pages']:
        item.pop('document_sha256');item['document_index']=0
    for item in wire['conditions']:
        item.pop('label');item.pop('unit')
    for q in wire['questions']:q.setdefault('reason','원문 적용 범위 기준')
    wire['groups']=[{'id':'common','op':'all','children':wire['routes'][0]['when']['all']}]
    wire['routes'][0]['when']='common'
    return wire


def test_structured_wire_is_compiled_into_valid_executable_contract(source):
    from rental_auto_contracts import validate_contract
    from rental_auto_schema import normalize_wire
    b,d,c=source
    assert not validate_contract(normalize_wire(wire_contract(c),d),b,d)


@pytest.mark.parametrize('change',[
    lambda w:w['groups'][0].update(children=['common']),
    lambda w:w['evidence'].append(deepcopy(w['evidence'][0])),
    lambda w:w['conditions'][1].pop('value'),
])
def test_invalid_wire_graph_is_rejected(source,change):
    from rental_auto_schema import normalize_wire
    b,d,c=source;w=wire_contract(c);change(w)
    with pytest.raises((ValueError,KeyError)):normalize_wire(w,d)


def test_shared_group_expansion_has_a_global_work_budget(source):
    from rental_auto_schema import normalize_wire
    b,d,c=source;w=wire_contract(c)
    previous='common'
    # 중복 자식 없이도 공유 DAG의 조합이 폭발할 수 있다.
    for level in range(12):
        left_id,right_id='ga_'+str(level),'gb_'+str(level)
        children=[previous] if level==0 else [previous,'gb_'+str(level-1)]
        w['groups'].extend([{'id':left_id,'op':'any','children':children},
                            {'id':right_id,'op':'all','children':children}])
        previous=left_id
    w['groups'].append({'id':'root','op':'all','children':[previous,'gb_11']})
    w['routes'][0]['when']='root'
    with pytest.raises(ValueError,match='전개 예산'):
        normalize_wire(w,d)


def test_unused_helper_group_is_pruned_without_dropping_any_condition(source):
    from rental_auto_schema import normalize_wire
    from rental_auto_contracts import validate_contract
    b,d,c=source;w=wire_contract(c)
    w['groups'].append({'id':'redundant','op':'all','children':['home']})
    compiled=normalize_wire(w,d)
    assert not validate_contract(compiled,b,d)
    w['groups'][0]['children']=['home','age']
    assert validate_contract(normalize_wire(w,d),b,d)  # 자산 조건 누락은 여전히 차단한다.


def test_held_contract_exposes_specific_remaining_condition(service,monkeypatch):
    from rental_dispatch import resolve_rental_context
    b,d,c,repo=service
    monkeypatch.setattr(builder,'review_contract',lambda *a,**kw:{'approved':False,'issues':['자산 완화 적용 대상 누락']})
    notice={'provider':'LH','notice_id':b.key.source_id}
    assert pipeline.process_rental_notice(notice,repo)['status']=='held'
    assert any('자산 완화 적용 대상 누락' in issue for issue in resolve_rental_context(notice,repo).issues)


@pytest.mark.parametrize('raw',[{'choices':[]},{'choices':[{'message':{'content':None}}]},
    {'choices':[{'finish_reason':'content_filter','message':{'content':'{}'}}]}])
def test_non_text_or_refused_model_output_is_bounded_feedback(source,raw):
    b,d,c=source
    candidate=builder.generate_contract(b,d,chat_func=lambda *a,**kw:raw)
    assert candidate.get('unresolved')
    verdict=builder.review_contract(c,b,d,chat_func=lambda *a,**kw:raw)
    assert verdict['approved'] is False and verdict['issues']


def test_qa_attempts_filter_policy_and_load_full_saved_candidate(service):
    from dataclasses import asdict
    from scripts.qa_rental_auto_contracts import current_analysis_history
    b,d,c,repo=service
    for identity,policy in [('old','older-policy'),('new','current-policy')]:
        draft={'analysis_id':identity,'key':asdict(b.key),'bundle_version':b.version,
               'evidence_version':policy,'policy_version':policy,'auto_contract_candidate':c}
        repo.save_analysis(draft);repo.save_review({**draft,'approved':False,'issues':['조건 확인']})
    history=current_analysis_history(repo,b.key,b.version,'current-policy')
    assert len(history)==1 and history[0]['analysis_id']=='new'
    assert history[0]['auto_contract_candidate']==c
