"""원문 ID 선택과 수치 산식의 근거 검증을 확인한다."""
from copy import deepcopy
import pytest
from rental_contract_sources import source_catalog, bind_source_contract, numeric_supported
from rental_contract_math import validate_calculations, calculate


def documents():
    return [{'sha256':'sha','pages':[{'pdf_page':1,'text':'가구원수는 2인 이상이며 청약통장 12회 이상 납입하여야 합니다.\n총자산 34,500만원 이하.\n출산자녀 1인 10%p 가산, 2인 이상 20%p 가산합니다.'},
        {'pdf_page':2,'text':'7인 이상은 6인 기준 9,906,263원에 추가 1인당 579,278원을 합산하여 산정합니다.'}]}]


def test_source_catalog_binds_exact_original_text_and_ids():
    d=documents();catalog=source_catalog(d)
    source=next(v for v in catalog.values() if '12회' in v['quote'])
    assert source['quote'] in d[0]['pages'][0]['text']
    contract={'evidence':{},'questions':[{'id':'q','evidence_ids':[source['id']]}],
              'conditions':[{'id':'c','evidence_ids':[source['id']]}],
              'pages':[{'document_sha256':'sha','pdf_page':1,'condition_ids':['c']}]}
    linked=bind_source_contract(contract,d)
    assert linked['evidence'][source['id']]['quote']==source['quote']
    contract['conditions'][0]['evidence_ids']=['made_up']
    with pytest.raises(ValueError):bind_source_contract(contract,d)


@pytest.mark.parametrize('value,unit,quote',[(2,'명','2인 이상'),(12,'회','12회 이상 납입'),(34500,'만원','34,500만원 이하')])
def test_source_units_are_checked_without_inventing_values(value,unit,quote):
    assert numeric_supported(value,unit,quote)
    assert not numeric_supported(value+1,unit,quote)
    assert not numeric_supported(value,'원',quote)


def test_exact_currency_normalization_keeps_the_printed_unit_in_citation():
    assert numeric_supported(245000000,'원','총자산 한도 24,500만원 이하')
    assert numeric_supported(245000000,'원','총자산 한도 ( 24,500 )만원 이하')
    assert not numeric_supported(245000001,'원','총자산 한도 24,500만원 이하')
    assert not numeric_supported(245000000,'원','면적당 24,500만원/㎡ 이하')


def calculations():
    return [
      {'id':'n','op':'input','question':'members','unit':'명','args':[],'evidence_ids':['e']},
      {'id':'six','op':'constant','value':6,'unit':'명','args':[],'evidence_ids':['e']},
      {'id':'base','op':'constant','value':9906263,'unit':'원','args':[],'evidence_ids':['e']},
      {'id':'each','op':'constant','value':579278,'unit':'원','args':[],'evidence_ids':['e']},
      {'id':'extra','op':'excess','args':['n','six'],'unit':'명','evidence_ids':['e']},
      {'id':'increase','op':'multiply','args':['each','extra'],'unit':'원','evidence_ids':['e']},
      {'id':'limit','op':'add','args':['base','increase'],'unit':'원','evidence_ids':['e']},
    ]


def test_additional_household_member_formula_has_sourced_coefficients():
    ev={'e':{'quote':documents()[0]['pages'][1]['text']}}
    qs=[{'id':'members','kind':'number','unit':'명'}];nodes=calculations()
    assert not validate_calculations(nodes,qs,ev)
    assert calculate('limit',nodes,{'members':7})==10485541
    assert calculate('limit',nodes,{'members':8})==11064819
    assert calculate('limit',nodes,{}) is None
    nodes[3]['value']=579279
    assert validate_calculations(nodes,qs,ev)


def test_verified_source_table_fact_can_support_a_unitless_published_cell():
    nodes=[{'id':'threshold','op':'constant','value':245000000,'unit':'원','args':[],'evidence_ids':['table']}]
    evidence={'table':{'quote':'총자산가액 자동차가액\n70% 245,000,000 45,420,000'}}
    facts={'f_asset':{'id':'f_asset','value':245000000,'unit':'원','column':'총자산가액','evidence_ids':['table']}}
    assert not validate_calculations(nodes,[],evidence,facts)
    facts['f_asset']['value']=245000001
    assert validate_calculations(nodes,[],evidence,facts)


def test_percentage_bonus_and_lookup_apply_only_selected_branch():
    nodes=[{'id':'assets','op':'constant','value':34500,'unit':'만원','evidence_ids':['e'],'args':[]},
           {'id':'ten','op':'constant','value':10,'unit':'%','evidence_ids':['e'],'args':[]},
           {'id':'bonus','op':'increase_percent','unit':'만원','args':['assets','ten'],'evidence_ids':['e']},
           {'id':'choice','op':'lookup','question':'children','unit':'만원','args':[],
            'cases':[{'key':'없음','ref':'assets'},{'key':'1인','ref':'bonus'}],'evidence_ids':['e']}]
    qs=[{'id':'children','kind':'choice','options':['없음','1인'],'unit':'구분'}]
    ev={'e':{'quote':'총자산 34,500만원 이하. 자녀 없음 또는 1인 보유 시 금액 10% 가산'}}
    assert not validate_calculations(nodes,qs,ev)
    assert calculate('choice',nodes,{'children':'없음'})==34500
    assert calculate('choice',nodes,{'children':'1인'})==37950
    assert calculate('choice',nodes,{}) is None
    nodes[2]['args']=['assets','assets']
    assert validate_calculations(nodes,qs,ev)


def test_cycles_and_unsourced_arithmetic_fail_closed():
    nodes=calculations();nodes[2].update(op='add',args=['base','base'])
    assert validate_calculations(nodes,[{'id':'members','kind':'number','unit':'명'}],{'e':{'quote':'기준'}})
    assert calculate('base',nodes,{'members':8}) is None


def test_rebinding_never_promotes_coverage_quotes_to_direct_numeric_evidence():
    d=documents();catalog=source_catalog(d);first=next(iter(catalog))
    c={'questions':[{'id':'q','evidence_ids':[first]}],
       'conditions':[{'id':'c','evidence_ids':[first]}],
       'pages':[{'document_sha256':'sha','pdf_page':2,'condition_ids':['c'],'role':'eligibility'}]}
    once=bind_source_contract(c,d);twice=bind_source_contract(once,d)
    assert once['conditions'][0]['value_evidence_ids']==twice['conditions'][0]['value_evidence_ids']==[first]
    assert len(twice['conditions'][0]['evidence_ids'])>1


def test_source_wire_compiles_only_declared_conditions_and_preserves_missing_guard():
    from rental_auto_schema import normalize_source_wire
    from rental_auto_contracts import validate_contract
    from test_rental_auto_contracts import source
    b,d,c=source.__wrapped__();catalog=source_catalog(d);identity=next(iter(catalog))
    wire={k:deepcopy(c[k]) for k in ('schema_version','program','questions','conditions','pages','unresolved')}
    for item in wire['questions']+wire['conditions']:item['evidence_ids']=[identity]
    for item in wire['conditions']:item.pop('label');item.pop('unit')
    for page in wire['pages']:page.pop('document_sha256');page['document_index']=0
    wire['routes']=[{'id':'general','label':'일반','conditions':['home','age','assets']}];wire['calculations']=[]
    compiled=normalize_source_wire(wire,d)
    assert not validate_contract(compiled,b,d)
    wire['routes'][0]['conditions']=['home','age']
    assert any('경로에 연결되지 않은 조건' in i for i in validate_contract(normalize_source_wire(wire,d),b,d))
    wire['routes'][0]['conditions']=['made_up']
    with pytest.raises(ValueError):normalize_source_wire(wire,d)


def test_absence_of_children_never_proves_zero_money_selector():
    nodes=[{'id':'amount','op':'constant','value':100,'unit':'원','args':[],'evidence_ids':['e']},
           {'id':'choose','op':'lookup','question':'income','unit':'원','args':[],
            'cases':[{'key':'0','ref':'amount'}],'evidence_ids':['e']}]
    qs=[{'id':'income','kind':'number','unit':'원','label':'자녀 지원금'}]
    assert validate_calculations(nodes,qs,{'e':{'quote':'자녀가 없거나 지원금 100원'}})


def test_numeric_lookup_chooses_most_specific_lower_bound():
    nodes=[{'id':'a','op':'constant','value':100}, {'id':'b','op':'constant','value':200},
           {'id':'select','op':'lookup','question':'children','cases':[{'key':'2+','ref':'b'},{'key':'1+','ref':'a'}]}]
    assert calculate('select',nodes,{'children':3})==200


def test_explicit_units_override_headers_and_cannot_match_prefixes():
    assert not numeric_supported(34500,'원','(단위: 원)\n총자산 34,500만원 이하')
    assert not numeric_supported(19,'세','공급규모 19세대')
    assert not numeric_supported(10000,'원','분양단가 10,000원/㎡')
    assert numeric_supported(4693016,'원','(단위: 원)\n70% 4,693,016 5,717,900')
    assert not numeric_supported(34500,'원','(단위: 원)\n구분 금액\n(단위: 만원)\n총자산 34,500')


def test_count_inputs_cannot_create_fractional_households():
    assert calculate('limit',calculations(),{'members':7.5}) is None


def test_percentage_points_are_not_relative_percentage_increases():
    assert numeric_supported(10,'%p','10%p 가산')
    assert not numeric_supported(10,'%','10%p 가산')
    nodes=[{'id':'base','op':'constant','value':70,'unit':'%','args':[],'evidence_ids':['e']},
           {'id':'extra','op':'constant','value':10,'unit':'%p','args':[],'evidence_ids':['e']},
           {'id':'rate','op':'add','args':['base','extra'],'unit':'%','evidence_ids':['e']}]
    assert not validate_calculations(nodes,[],{'e':{'quote':'기본 70%에 10%p 가산'}})
    assert calculate('rate',nodes,{})==80


def test_real_source_phone_lines_are_excluded_without_printing_contacts():
    import re,json
    from pathlib import Path
    path=Path('/tmp/rental-support-documents/LH_21710.json')
    if not path.exists():pytest.skip('실제 원문 캐시 없음')
    document=json.loads(path.read_text())
    pattern=re.compile(r'\b1[568]\d{2}-\d{4}\b')
    assert any(pattern.search(p['text']) for p in document['pages'])
    assert all(not pattern.search(item['quote']) for item in source_catalog([document]).values())


def test_exists_count_proof_is_limited_to_child_counts_and_correct_operators():
    from rental_contract_sources import count_condition_supported
    q={'unit':'명','label':'미성년 자녀 수'}
    assert count_condition_supported(q,'>=',1,'미성년 자녀가 있는 가구')
    assert count_condition_supported(q,'=',0,'미성년 자녀가 없는 가구')
    assert not count_condition_supported(q,'=',1,'미성년 자녀가 있는 가구')
    assert not count_condition_supported({'unit':'원','label':'자녀 지원금'},'>=',1,'자녀가 있는 가구')


def test_structural_generation_error_preserves_wire_for_targeted_revision():
    from types import SimpleNamespace
    import json
    from rental_auto_builder import generate_contract
    wire={'schema_version':'rental-auto-1','program':'시험','questions':[], 'conditions':[],
          'routes':[{'id':'route','label':'일반','conditions':['c_missing']}],
          'pages':[],'calculations':[],'unresolved':[]}
    raw={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(wire)}}]}
    result=generate_contract(SimpleNamespace(facts={'title':'시험'}),[],chat_func=lambda *a,**k:raw)
    assert result['wire_candidate']==wire
    assert 'c_missing' in result['unresolved'][0]


def test_transient_solar_timeout_retries_once_then_returns():
    from rental_auto_builder import _chat_with_transient_retry
    calls=[]
    def flaky(*args,**kwargs):
        calls.append(1)
        if len(calls)==1:
            raise type('ReadTimeout',(Exception,),{})('temporary')
        return {'ok':True}
    assert _chat_with_transient_retry(flaky)=={'ok':True}
    assert len(calls)==2


def test_non_transient_solar_error_is_not_retried():
    from rental_auto_builder import _chat_with_transient_retry
    calls=[]
    def broken(*args,**kwargs):
        calls.append(1)
        raise ValueError('invalid')
    with pytest.raises(ValueError):
        _chat_with_transient_retry(broken)
    assert len(calls)==1


def test_only_source_verified_income_extension_uncertainty_is_resolved():
    from rental_auto_schema import resolve_verified_income_extension_unresolved
    issue='6인 이상 소득표 확장은 원문의 5인가구 소득에 1인당 평균금액을 더하는 방식이나 확인이 필요합니다.'
    calc=[{'op':'income_table','table_id':'t0p2h3'}]
    tables={'t0p2h3':{'extension':{'basis':'rate_scaled','step':579278}}}
    assert resolve_verified_income_extension_unresolved([issue],calc,tables)==[]
    assert resolve_verified_income_extension_unresolved(['다른 자격 조건을 확인해야 합니다.'],calc,tables)
    assert resolve_verified_income_extension_unresolved([issue],[],tables)==[issue]
    tables['t0p2h3']['extension']['basis']='unresolved'
    assert resolve_verified_income_extension_unresolved([issue],calc,tables)==[issue]


def test_independent_reviewer_receives_verified_income_table_details():
    from rental_auto_builder import review_contract
    from test_rental_auto_contracts import source as source_fixture
    import json
    bundle,documents,contract=source_fixture.__wrapped__()
    seen={}
    def chat(messages,**kwargs):
        seen['system']=messages[0]['content']
        seen['payload']=json.loads(messages[1]['content'])
        return {'choices':[{'finish_reason':'stop','message':{'content':'{"approved":true,"issues":[]}'}}]}
    assert review_contract(contract,bundle,documents,chat_func=chat)['approved'] is True
    assert 'source_income_tables' in seen['payload']
    assert 'rate_scaled' in seen['system']


def test_wire_preflight_reports_all_unknown_links_without_guessing():
    from rental_auto_schema import normalize_source_wire
    import pytest
    wire={'questions':[], 'conditions':[],
          'routes':[{'id':'route','label':'일반','conditions':['c_a','c_b']}],
          'pages':[],'calculations':[]}
    with pytest.raises(ValueError,match='c_a.*c_b'):
        normalize_source_wire(wire,[])


def test_zero_bonus_is_dimensionless_identity_not_a_fabricated_money_limit():
    from rental_contract_math import validate_calculations,calculate
    evidence={'s':{'quote':'1인가구는 20%p, 2인가구는 10%p 가산합니다.'}}
    node={'id':'zero','op':'zero_bonus','unit':'%p','value':None,'args':[],'evidence_ids':['s']}
    assert validate_calculations([node],[],evidence)==[]
    assert calculate('zero',[node],{})==0
    assert validate_calculations([{**node,'unit':'원'}],[],evidence)
    assert validate_calculations([node],[],{'s':{'quote':'별도 가산에 대한 내용이 없습니다.'}})


def test_generation_reference_removes_server_enrichment_and_preserves_source_wire():
    from rental_auto_schema import generation_reference
    from test_rental_auto_contracts import source
    b,d,c=source.__wrapped__();original=deepcopy(c)
    c['calculations']=[{'id':'f_server','op':'fact','value':100,'unit':'원'}]
    wire=generation_reference(c,d)
    assert wire['routes'][0]['conditions']==['home','age','assets']
    assert wire['calculations']==[]
    assert 'evidence' not in wire
    assert wire['pages'][0]['document_index']==0
    assert generation_reference({'wire_candidate':wire},d)==wire
    assert original['routes']==c['routes']


def test_exact_unique_question_label_reference_is_linked_without_guessing():
    from rental_auto_schema import normalize_source_wire
    from rental_auto_contracts import validate_contract
    from test_rental_auto_contracts import source
    b,d,c=source.__wrapped__();identity=next(iter(source_catalog(d)))
    wire={k:deepcopy(c[k]) for k in ('schema_version','program','questions','conditions','pages','unresolved')}
    labels={q['id']:q['label'] for q in wire['questions']}
    for item in wire['questions']+wire['conditions']:item['evidence_ids']=[identity]
    for item in wire['conditions']:
        item['question']=labels[item['question']];item.pop('label');item.pop('unit')
    for page in wire['pages']:
        page.pop('document_sha256');page['document_index']=0
        page['condition_ids']=[labels[cid] for cid in page['condition_ids']]
    wire['routes']=[{'id':'general','label':'일반','conditions':list(labels.values())}];wire['calculations']=[]
    compiled=normalize_source_wire(wire,d)
    assert not validate_contract(compiled,b,d)
    wire['questions'][1]['label']=wire['questions'][0]['label']
    with pytest.raises(ValueError):normalize_source_wire(wire,d)


def test_runtime_income_note_cannot_reference_an_unused_or_invented_table():
    from rental_auto_schema import normalize_source_wire
    wire={'schema_version':'rental-auto-1','program':'시험','questions':[],'conditions':[],
          'routes':[],'calculations':[],'pages':[],'unresolved':[],
          'runtime_notes':[{'kind':'income_table_missing_cell','table_id':'invented'}]}
    with pytest.raises(ValueError):normalize_source_wire(wire,[])


def test_base_household_and_birth_bonuses_add_without_losing_a_term():
    nodes=[{'id':'base','op':'constant','value':100,'unit':'%','evidence_ids':['e']},
           {'id':'house','op':'constant','value':20,'unit':'%p','evidence_ids':['e']},
           {'id':'birth','op':'constant','value':10,'unit':'%p','evidence_ids':['e']},
           {'id':'total','op':'add','args':['base','house','birth'],'unit':'%','evidence_ids':['e']}]
    evidence={'e':{'quote':'기준 100%에 1인 가구 20%p 및 출산자녀 1인 10%p 가산합니다.'}}
    assert not validate_calculations(nodes,[],evidence)
    assert calculate('total',nodes,{})==130
    nodes[2]['unit']='원'
    assert validate_calculations(nodes,[],evidence)
