"""새 유형 자동 계약의 근거 관문과 삼값 판정을 검사한다."""
from copy import deepcopy
import pytest

from notice_contracts import NoticeBundle, NoticeKey
from rental_auto_contracts import validate_contract, contract_rules, contract_inputs, contract_view as _contract_view, contract_question_key, _calculation_covers_choice_condition, _contradictory_numeric_routes


def contract_view(profile,rules):
    # 시험 입력은 읽기 쉬운 ID를 쓰되 실제 화면의 원문별 키를 통해 전달한다.
    return _contract_view({contract_question_key(rules,k.removeprefix('contract_')):v for k,v in profile.items()},rules)


def test_full_choice_lookup_covers_its_duplicate_calculation_condition():
    q={'id':'dual','kind':'choice','options':['예','아니요']}
    c={'question':'dual','op':'=','value':'예'}
    calc=[{'op':'lookup','question':'dual','cases':[{'key':'예','ref':'one'},{'key':'아니요','ref':'zero'}]}]
    assert _calculation_covers_choice_condition(c,{'dual':q},calc)
    calc[0]['cases'].pop()
    assert not _calculation_covers_choice_condition(c,{'dual':q},calc)


def test_route_rejects_impossible_numeric_and_but_allows_or_branches():
    questions={'age': {'id':'age','kind':'number'}}
    conditions={'under_19': {'question':'age','op':'<','value':19},
                'over_39': {'question':'age','op':'>','value':39}}
    impossible={'youth': {'id':'youth','when':{'all':['under_19','over_39']}}}
    valid={'age_range': {'id':'age_range','when':{'any':['under_19','over_39']}}}
    assert _contradictory_numeric_routes(impossible,conditions,questions)
    assert _contradictory_numeric_routes(valid,conditions,questions)==[]


@pytest.fixture
def source():
    bundle=NoticeBundle(NoticeKey('LH','new-kind'),'v1',[],facts={'title':'새 임대 유형'})
    text='신청자는 무주택이어야 하며 만 19세 이상, 세대 총자산은 34,500만원 이하입니다.'
    docs=[{'sha256':'sha','source_url':'https://official.example/notice.pdf',
           'pages':[{'pdf_page':1,'text':text},{'pdf_page':2,'text':'제출 서류 안내'}]}]
    contract={'schema_version':'rental-auto-1','program':'새 임대 유형',
      'evidence':{'e':{'document_sha256':'sha','pdf_page':1,'quote':text}},
      'questions':[{'id':'home','label':'세대 무주택 여부','kind':'choice','options':['예','아니요'],'unit':'여부','evidence_ids':['e']},
                   {'id':'age','label':'공고일 기준 만 나이','kind':'number','unit':'세','options':[],'evidence_ids':['e']},
                   {'id':'assets','label':'세대 총자산 (만원)','kind':'number','unit':'만원','options':[],'evidence_ids':['e']}],
      'conditions':[{'id':'home','question':'home','label':'무주택','op':'=','value':'예','unit':'여부','evidence_ids':['e']},
                    {'id':'age','question':'age','label':'나이','op':'>=','value':19,'unit':'세','evidence_ids':['e']},
                    {'id':'assets','question':'assets','label':'총자산','op':'<=','value':34500,'unit':'만원','evidence_ids':['e']}],
      'routes':[{'id':'general','label':'일반공급','when':{'all':['home','age','assets']}}],
      'pages':[{'document_sha256':'sha','pdf_page':1,'role':'eligibility','reason':'신청 기준','condition_ids':['home','age','assets']},
               {'document_sha256':'sha','pdf_page':2,'role':'other','reason':'제출 서류','condition_ids':[]}],
      'unresolved':[]}
    return bundle,docs,contract


def test_contract_admits_new_type_without_type_registry(source):
    b,d,c=source
    assert validate_contract(c,b,d)==[]
    rules=contract_rules(c,b,d)
    assert {q['key'] for q in contract_inputs(rules)}=={contract_question_key(rules,k) for k in ('home','age','assets')}
    result=contract_view({'contract_home':'예','contract_age':'19','contract_assets':'34,500'},rules)
    assert result['status']=='신청 가능성 있음'
    assert len(result['checks'])==3
    assert result['checks'][2]['source']['page']==1
    assert result['checks'][2]['source']['url']==d[0]['source_url']


@pytest.mark.parametrize('change',[
    lambda c:c['evidence']['e'].update(quote='원문에 없는 34,500만원'),
    lambda c:c['evidence']['e'].update(document_sha256='other'),
    lambda c:c['evidence']['e'].update(pdf_page=99),
    lambda c:c['conditions'][2].update(value=34501),
    lambda c:c['conditions'][2].update(unit='원'),
    lambda c:c['conditions'][2].update(op='eval'),
    lambda c:c['conditions'][2].update(question='missing'),
    lambda c:c['routes'][0].update(when={'all':[]}),
    lambda c:c['routes'][0].update(when={'any':['home','age']}),
    lambda c:c['pages'].pop(),
    lambda c:c['pages'][0].update(condition_ids=[]),
    lambda c:c['unresolved'].append('자녀 완화 산식 미구현'),
    lambda c:c['questions'].append(deepcopy(c['questions'][0])),
    lambda c:c['questions'][1].update(kind='python'),
    lambda c:c['conditions'][1].update(value=True),
    lambda c:c['routes'][0].update(when={'all':['home','age','assets'],'ignored':True}),
])
def test_invalid_contract_fails_closed(source,change):
    b,d,c=source;change(c)
    assert validate_contract(c,b,d)


@pytest.mark.parametrize('assets,expected', [('34500','신청 가능성 있음'),('34501','조건 미충족'),
    ('','추가 입력 필요'),('-1','추가 입력 필요'),('nan','추가 입력 필요'),(True,'추가 입력 필요')])
def test_numeric_boundary_and_unknown(source,assets,expected):
    b,d,c=source
    result=contract_view({'contract_home':'예','contract_age':19,'contract_assets':assets},contract_rules(c,b,d))
    assert result['status']==expected


def test_three_valued_or_does_not_invent_failed_path(source):
    b,d,c=source
    c['routes']=[{'id':'either','label':'대상 경로','when':{'all':['home',{'any':['age','assets']}]}}]
    rules=contract_rules(c,b,d)
    assert contract_view({'contract_home':'예','contract_age':18},rules)['status']=='추가 입력 필요'
    assert contract_view({'contract_home':'예','contract_age':19},rules)['status']=='신청 가능성 있음'
    assert contract_view({'contract_home':'아니요','contract_age':19},rules)['status']=='조건 미충족'


def test_stale_source_contract_cannot_execute(source):
    b,d,c=source;rules=contract_rules(c,b,d);rules.version='corrected'
    assert contract_view({'contract_home':'예','contract_age':19,'contract_assets':0},rules)['status']=='추가 입력 필요'


def test_contract_answer_edits_keep_other_answers_and_base_edits_clear_them():
    from rental_input_contract import clear_dependent_answers
    answers={'contract_home':'예','contract_age':19,'other':'유지'}
    assert clear_dependent_answers(answers,{'contract_age'})==answers
    assert clear_dependent_answers(answers,{'home'})=={'other':'유지'}


def test_monetary_criteria_cannot_be_replaced_with_attestation(source):
    b,d,c=source
    c['questions'][2].update(kind='choice',label='소득·자산 기준을 모두 충족하나요?',options=['예','아니요'],unit='여부')
    c['conditions'][2].update(op='=',value='예',unit='여부')
    assert validate_contract(c,b,d)


def test_answers_are_isolated_by_notice_and_source_version(source):
    from dataclasses import replace
    b,d,c=source
    first=contract_rules(c,b,d)
    second=contract_rules(c,replace(b,key=NoticeKey('LH','other-notice')),d)
    before={q['label']:q['key'] for q in contract_inputs(first)}
    after={q['label']:q['key'] for q in contract_inputs(second)}
    assert all(before[k]!=after[k] for k in before)
    corrected=contract_rules(c,replace(b,version='v2'),d)
    assert {q['key'] for q in contract_inputs(first)}.isdisjoint(q['key'] for q in contract_inputs(corrected))


def test_null_numeric_options_is_rejected_before_publication(source):
    b,d,c=source;c['questions'][1]['options']=None
    assert validate_contract(c,b,d)


@pytest.mark.parametrize('status',['needs_ocr','needs_review','unsupported_format'])
def test_unverified_ocr_is_not_a_verified_source(source,status):
    b,d,c=source;d[0]['ocr_status']=status
    assert validate_contract(c,b,d)


def test_satisfied_alternative_only_explains_the_applicable_branch(source):
    b,d,c=source
    c['routes']=[{'id':'either','label':'대상 경로','when':{'all':['home',{'any':['age','assets']}]}}]
    rules=contract_rules(c,b,d)
    result=contract_view({'contract_home':'예','contract_age':19,'contract_assets':34501},rules)
    assert result['status']=='신청 가능성 있음'
    assert all(row['outcome']=='satisfied' for row in result['checks'])


def test_negated_condition_explains_exclusion_without_false_failure(source):
    b,d,c=source;c['routes'][0]['when']={'all':['home','age',{'not':'assets'}]}
    result=contract_view({'contract_home':'예','contract_age':19,'contract_assets':34501},contract_rules(c,b,d))
    assert result['status']=='신청 가능성 있음'
    assert result['checks'][-1]['outcome']=='satisfied'
    assert '반대' in result['checks'][-1]['공고 기준']


def test_irregular_source_number_grouping_is_not_silently_repaired(source):
    b,d,c=source
    d[0]['pages'][0]['text']=d[0]['pages'][0]['text'].replace('34,500','34,5000')
    c['evidence']['e']['quote']=d[0]['pages'][0]['text']
    c['conditions'][2]['value']=345000
    assert validate_contract(c,b,d)


def test_ambiguous_all_own_home_question_cannot_be_approved(source):
    b,d,c=source
    c['questions'][0]['label']='세대 전원이 주택을 소유하고 있나요?'
    assert any('전원 소유' in issue for issue in validate_contract(c,b,d))


def test_reading_scope_acknowledgement_is_not_a_personal_eligibility_fact(source):
    b,d,c=source
    c['questions'][0]['label']='공고상 세대구성원 범위를 확인했나요?'
    assert any('확인 동의' in issue for issue in validate_contract(c,b,d))
