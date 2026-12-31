"""공식 새 원문4건의 수동 정답·경계값·예외·정정 관계를 검증한다."""
import json
from pathlib import Path
from copy import deepcopy

import pytest

from document_sources import parse_pdf
from notice_contracts import NoticeBundle,NoticeKey,RuleSet
from document_condition_candidates import add_income_candidate_rules
from rental_asset_scopes import add_asset_scope_rules
from rental_eligibility_scopes import add_eligibility_rules
from rental_conditions import build_rental_rules,required_rental_fields
from rental_coverage import build_rental_coverage
from rental_result_view import build_rental_result_view
from notice_conditions import validate_rules
from scripts.qa_rental_holdout import check_gold

ROOT=Path(__file__).parent
SPECS=json.loads((ROOT/'data/goldens/rental_holdout_profiles.json').read_text())['documents']


@pytest.fixture(scope='module',params=SPECS,ids=[s['key'] for s in SPECS])
def source(request):
    spec=request.param
    doc=parse_pdf((ROOT/spec['path']).read_bytes(),spec['notice_id'],spec['source_url'])
    assert doc['sha256']==spec['sha256']
    bundle=NoticeBundle(NoticeKey('LH',spec['notice_id']),doc['sha256'],[],facts={'title':spec['title']})
    rules=add_income_candidate_rules(bundle,[doc],RuleSet(bundle.key,bundle.version,[]))
    rules=add_asset_scope_rules(bundle,[doc],rules)
    rules=add_eligibility_rules(bundle,[doc],rules)
    report=validate_rules(rules,[doc],required_fields=required_rental_fields(spec['title'],rules))
    assert report.passed,report.issues
    rules=build_rental_rules(bundle,rules)
    return spec,doc,bundle,rules


def test_new_documents_equal_manually_labeled_facts_and_boundaries(source):
    spec,doc,bundle,rules=source
    assert build_rental_coverage(bundle,[doc],rules)['publishable']
    failed=[c['name'] for c in check_gold(spec,rules) if not c['passed']]
    assert not failed,failed


def test_conflicting_household_answers_stay_unknown(source):
    spec,_,_,rules=source
    for changes in [{'children':'없음','newborn':'예'},
                    {'children':'없음','recent_children':'1명'},
                    {'marriage':'기혼','single_parent':'예'},
                    {'marriage':'기혼','spouse_registration':'배우자 없음'}]:
        result=build_rental_result_view({**spec['base_profile'],**changes},rules)
        assert result['status']=='추가 입력 필요'
        assert result['rank'] is None


def test_missing_spouse_registration_never_passes(source):
    spec,_,_,rules=source
    result=build_rental_result_view({**spec['base_profile'],'spouse_registration':None},rules)
    assert result['status']=='추가 입력 필요'
    assert any(c['field']=='spouse_eligible' and c['outcome']=='unknown' for c in result['checks'])


def test_cannot_remove_vehicle_requirement_or_spouse_source(source):
    spec,doc,bundle,rules=source
    altered=deepcopy(rules)
    if spec['car_value']:
        for r in altered.rules:
            if r.scope_constraints.get('source_eligibility',{}).get('kind')=='family_membership':
                r.scope_constraints['source_eligibility']['requires_vehicle']=False
        assert not validate_rules(altered,[doc]).passed
    altered=deepcopy(rules)
    altered.rules=[r for r in altered.rules if r.field!='spouse_eligible']
    assert not build_rental_coverage(bundle,[doc],altered)['publishable']


def test_real_correction_pair_is_distinct_and_explicitly_linked():
    old=next(s for s in SPECS if s['key']=='ii24-original')
    new=next(s for s in SPECS if s['key']=='ii24-corrected')
    assert new['original_notice_id']==old['notice_id']
    assert old['sha256']!=new['sha256']
    assert (ROOT/old['path']).read_bytes()!=(ROOT/new['path']).read_bytes()
    assert old['income_rows']==new['income_rows'] and old['assets']==new['assets']


def test_complete_source_table_replaces_only_resolved_missing_income_placeholder():
    from notice_contracts import Rule,Evidence
    from document_condition_candidates import income_candidates
    spec=next(s for s in SPECS if s['key']=='ii25')
    doc=parse_pdf((ROOT/spec['path']).read_bytes(),spec['notice_id'],spec['source_url'])
    bundle=NoticeBundle(NoticeKey('LH',spec['notice_id']),doc['sha256'],[])
    quote='월평균소득이 전년도 도시근로자\n가구원수별 가구당 월평균 소득의 130% 이하(본인과 배우자 모두 소득이 있는 경우 200% 이하)'
    placeholder=Rule('placeholder','임대','공통','전체','monthly_income','<=',None,'원',['e'],state='candidate',subject='신청자 및 배우자')
    rules=RuleSet(bundle.key,bundle.version,[placeholder],{'e':Evidence(doc['sha256'],2,quote)})
    full=income_candidates(doc)
    result=add_income_candidate_rules(bundle,[doc],rules,candidates_by_document={doc['sha256']:full})
    assert not any(r.rule_id=='placeholder' for r in result.rules)
    partial=[x for x in full if x['scope']['household_size']!=8]
    result=add_income_candidate_rules(bundle,[doc],rules,candidates_by_document={doc['sha256']:partial})
    assert any(r.rule_id=='placeholder' for r in result.rules)
    rules.rules[0].exceptions=['추가 대상 확인 필요']
    result=add_income_candidate_rules(bundle,[doc],rules,candidates_by_document={doc['sha256']:full})
    assert any(r.rule_id=='placeholder' for r in result.rules)


def test_full_correction_pdf_can_be_a_main_document():
    from notice_contracts import FetchedAttachment
    from notice_repository import NoticeRepository
    from document_sources import resolve_notice_bundle
    spec=next(s for s in SPECS if s['key']=='ii24-corrected')
    repo=NoticeRepository(':memory:')
    try:
        data=(ROOT/spec['path']).read_bytes()
        bundle=resolve_notice_bundle({'provider':'LH','notice_id':spec['notice_id'],'title':spec['title']},repo,
            supplied_attachments=[FetchedAttachment(spec['title']+' 공고문.pdf',spec['source_url'],'application/pdf',data)])
        assert bundle.status=='fetched'
        assert bundle.metadata['main_sha256']==spec['sha256']
    finally:
        repo.close()


@pytest.mark.parametrize('restriction', [
    '총자산가액\n300,000,000원 이하', '총자산가액 3억원 이하',
    '자동차가액\n30,000,000원 이하', '자동차 3천만원 이하',
])
def test_new_asset_restriction_cannot_use_no_asset_contract(restriction):
    from rental_program_variants import direct_purchase_document
    from notice_contracts import Rule, Evidence
    spec=next(s for s in SPECS if s['key']=='gg26')
    doc=parse_pdf((ROOT/spec['path']).read_bytes(),spec['notice_id'],spec['source_url'])
    doc['pages'][0]['text']+='\n'+restriction
    assert not direct_purchase_document(doc)
    bundle=NoticeBundle(NoticeKey('LH',spec['notice_id']),doc['sha256'],[],facts={'title':spec['title']})
    field='assets' if '자산' in restriction else 'car_value'
    rules=RuleSet(bundle.key,bundle.version,[Rule('limit','LH','공통','전체',field,'<=',300000000,'원',['limit'])],
                  {'limit':Evidence(doc['sha256'],1,restriction)})
    rules=add_eligibility_rules(bundle,[doc],rules)
    assert any(r.rule_id=='limit' for r in rules.rules)
    assert not build_rental_coverage(bundle,[doc],rules)['publishable']


def test_direct_contract_never_deletes_extracted_numeric_restriction(source):
    spec,doc,bundle,_=source
    if spec['key']!='gg26':return
    from notice_contracts import Rule,Evidence
    rules=RuleSet(bundle.key,bundle.version,[Rule('limit','LH','공통','전체','assets','<=',300000000,'원',['limit'])],
                  {'limit':Evidence(doc['sha256'],4,'추가 제한 여부 확인')})
    updated=add_eligibility_rules(bundle,[doc],rules)
    assert any(r.rule_id=='limit' for r in updated.rules)
    assert not build_rental_coverage(bundle,[doc],updated)['publishable']


def test_wrapped_spouse_restriction_is_required_and_enforced(source):
    spec,doc,bundle,_=source
    doc=deepcopy(doc)
    for page in doc['pages']:
        page['text']=page['text'].replace('배우자가 국내','배우자가\n국내')
    rules=add_income_candidate_rules(bundle,[doc],RuleSet(bundle.key,bundle.version,[]))
    rules=add_asset_scope_rules(bundle,[doc],rules)
    rules=add_eligibility_rules(bundle,[doc],rules)
    assert any(r.field=='spouse_eligible' for r in rules.rules)
    report=validate_rules(rules,[doc],required_fields=required_rental_fields(spec['title'],rules))
    assert report.passed,report.issues
    rules=build_rental_rules(bundle,rules)
    assert build_rental_coverage(bundle,[doc],rules)['publishable']
    view=build_rental_result_view({**spec['base_profile'],'spouse_registration':None},rules)
    assert view['status']=='추가 입력 필요'
    view=build_rental_result_view({**spec['base_profile'],'spouse_registration':'미등록 외국인·해외 거주 재외국민'},rules)
    assert view['status']=='조건 미충족'
    rules.rules=[r for r in rules.rules if r.field!='spouse_eligible']
    assert not build_rental_coverage(bundle,[doc],rules)['publishable']
