"""실제 공고의 미성년 예외에서 일반 성년자와 예외별 사실을 분리한다."""
import json
from pathlib import Path
import pytest
from rental_minor_contract import minor_block, attach_minor_block
from rental_auto_contracts import validate_contract,contract_rules,contract_view,contract_question_key


@pytest.fixture
def actual():
    path=Path('/tmp/rental-support-documents/LH_21715.json')
    if not path.exists():pytest.skip('실제 원문 캐시 없음')
    return [json.loads(path.read_text())]


def test_actual_minor_block_requires_all_facts_and_exempts_adults(actual):
    block=minor_block(actual)
    assert block and block['when']
    from notice_contracts import NoticeKey,NoticeBundle
    b=NoticeBundle(NoticeKey('LH','minor'),'v1',[])
    c={'schema_version':'rental-auto-1','program':'미성년 요건 시험',
       'questions':[],'conditions':[],'calculations':[],
       'routes':[{'id':'general','label':'일반공급','when':None}],
       'pages':[{'document_sha256':d['sha256'],'pdf_page':p['pdf_page'],'role':'other','reason':'미성년 구간 외 원문',
                 'condition_ids':[]} for d in actual for p in d['pages']], 'unresolved':[]}
    c=attach_minor_block(c,block,actual)
    assert not validate_contract(c,b,actual)
    rules=contract_rules(c,b,actual)
    def state(**answers):
        return contract_view({contract_question_key(rules,k):v for k,v in answers.items()},rules)['status']
    assert state(minor_age=19)=='신청 가능성 있음'
    assert state(minor_age=18,minor_path='해당 없음')=='조건 미충족'
    base={'minor_age':18,'minor_head':'예','minor_path':'자녀 양육','minor_child_register':'예','minor_guardian':'예'}
    assert state(**base)=='신청 가능성 있음'
    assert state(**{**base,'minor_child_register':'아니요'})=='조건 미충족'
    assert state(**{**base,'minor_head':'아니요'})=='조건 미충족'
    assert state(minor_age=18,minor_path='자녀 양육')=='추가 입력 필요'
    foreign={'minor_age':18,'minor_head':'예','minor_path':'외국인 부모 한부모',
             'minor_korean':'예','minor_single':'예','minor_foreign_parent':'예','minor_proxy':'아니요','minor_guardian':'예'}
    assert state(**foreign)=='조건 미충족'
    foreign['minor_proxy']='예'
    assert state(**foreign)=='신청 가능성 있음'
    assert state(minor_age=18,minor_head='예',minor_path='형제자매 부양',
                 minor_ascendants='기타 사유·증빙 확인 필요',minor_sibling_register='예')=='추가 입력 필요'


def test_missing_standard_source_does_not_add_a_minor_exception():
    assert minor_block([{'sha256':'x','pages':[{'pdf_page':1,'text':'성년자에게 공급한다.'}]}]) is None


def test_guardian_contract_obligation_does_not_change_application_eligibility(actual):
    block=minor_block(actual)
    assert not any(q['id']=='minor_guardian' for q in block['questions'])
    assert block['obligations'] and '법정대리인' in block['obligations'][0]['text']
    assert all(row['passed'] for row in block['truth_cases'])


def test_exception_does_not_import_registration_or_proxy_requirements_from_other_notice():
    docs=[{'sha256':'other','pages':[{'pdf_page':1,'text':
        '미성년자(19세 미만)는 공급 신청할 수 없습니다. 단, 아래의 경우 미성년자도 공급 신청 가능합니다. '
        '자녀가 있는 미성년 세대주. 직계존속의 사망, 실종선고, 행방불명으로 형제자매를 부양하는 미성년 세대주. '
        '부 또는 모가 외국인인 한부모가족으로서 미성년 자녀(내국인) 세대주. 법정대리인 동의 또는 대리 필요.'}]}]
    block=minor_block(docs)
    assert block
    ids={q['id'] for q in block['questions']}
    assert 'minor_child_register' not in ids and 'minor_sibling_register' not in ids and 'minor_proxy' not in ids


def test_minor_source_whitespace_does_not_remove_required_registration(actual):
    from copy import deepcopy
    changed=deepcopy(actual)
    for page in changed[0]['pages']:page['text']=page['text'].replace('자녀가 있는','자녀가\n있는').replace('외국인 부모가','외국인\n부모가')
    original=minor_block(actual);modified=minor_block(changed)
    assert {q['id'] for q in original['questions']}=={q['id'] for q in modified['questions']}
    assert modified['source_requirements']['child_registration']
    assert any(c['name']=='자녀미등재' and c['expected']=='not_satisfied' for c in modified['truth_cases'])


def test_nonstandard_minor_permission_never_uses_standard_prohibition_template():
    docs=[{'sha256':'x','pages':[{'pdf_page':1,'text':'미성년자(19세 미만)도 세대주 여부와 관계없이 공급 신청할 수 있습니다. 자녀 또는 형제자매가 있는 가구와 외국인 부모와 함께 사는 자녀도 신청할 수 있습니다.'}]}]
    assert minor_block(docs) is None


def test_open_ended_ascendant_exception_retains_review_state(actual):
    block=minor_block(actual)
    q=next(q for q in block['questions'] if q['id']=='minor_ascendants')
    assert '기타 사유·증빙 확인 필요' in q['options']
    assert q['review_options']==['기타 사유·증빙 확인 필요']
    from rental_minor_contract import minor_truth_cases
    assert all(case['passed'] for case in minor_truth_cases(block))
    assert any(case['name']=='기타직계존속사유' and case['actual']=='unknown' for case in minor_truth_cases(block))


def minor_only_contract(documents):
    from notice_contracts import NoticeKey,NoticeBundle
    b=NoticeBundle(NoticeKey('LH','minor'),'v1',[])
    c={'schema_version':'rental-auto-1','program':'미성년 요건 시험','questions':[],'conditions':[],'calculations':[],
       'routes':[{'id':'general','label':'일반공급','when':None}],
       'pages':[{'document_sha256':d['sha256'],'pdf_page':p['pdf_page'],'role':'other','reason':'원문 전체 분류','condition_ids':[]}
                for d in documents for p in d['pages']],'unresolved':[]}
    return b,attach_minor_block(c,minor_block(documents),documents)


def test_saved_truth_checks_do_not_allow_a_route_to_bypass_minor_guard(actual):
    b,c=minor_only_contract(actual)
    c['routes'][0]['when']={'any':[c['routes'][0]['when'],'minor_under']}
    assert validate_contract(c,b,actual)


def test_actual_global_head_variant_binds_registration_proxy_and_application_consent():
    p=Path('/tmp/rental-support-documents/LH_21709.json')
    if not p.exists():pytest.skip('실제 원문 캐시 없음')
    documents=[json.loads(p.read_text())];block=minor_block(documents)
    assert block and block['source_requirements']['guardian_application']
    b,c=minor_only_contract(documents);assert not validate_contract(c,b,documents)
    rules=contract_rules(c,b,documents)
    def state(answers):return contract_view({contract_question_key(rules,k):v for k,v in answers.items()},rules)['status']
    base={'minor_age':18,'minor_head':'예','minor_path':'자녀 양육','minor_child_register':'예','minor_guardian':'예'}
    assert state(base)=='신청 가능성 있음'
    assert state({**base,'minor_guardian':'아니요'})=='조건 미충족'
    assert state({**base,'minor_child_register':'아니요'})=='조건 미충족'
    assert state({'minor_age':19})=='신청 가능성 있음'
    assert all(case['passed'] for case in block['truth_cases'])
