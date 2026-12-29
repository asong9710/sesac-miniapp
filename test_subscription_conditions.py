from subscription_conditions import build_subscription_facts


def test_subscription_facts_keeps_api_price_units_and_requires_notice_for_rules():
    notice = {"notice_id": "m:p", "provider": "한국부동산원 청약홈", "name": "단지", "published": "2026-12-01", "region": "서울", "address": "서울", "routes": [{"kind": "general"}],
              "regulation": {"overheated": "Y"}}
    models = [{"HOUSE_TY": "84A", "SUPLY_AR": "84.9", "LTTOT_TOP_AMOUNT": "98500",
               "SUPLY_HSHLDCO": "12", "MODEL_NO": "1"}]

    facts = build_subscription_facts(notice, models)

    assert facts["housing_types"][0]["price_won"] == 985_000_000
    assert facts["housing_types"][0]["price_source"] == "청약홈 주택형별 분양최고금액 API"
    assert facts["condition_status"] == "needs_document"
    assert facts["regulation"]["overheated"] == "Y"


def test_area_keeps_decimal_and_api_max_price_is_not_payment_price():
    from subscription_conditions import build_subscription_facts
    notice = dict(notice_id='a', name='단지', provider='청약홈', region='서울', address='', published='', routes=[])
    result = build_subscription_facts(notice, [{'SUPLY_AR':'84.93','LTTOT_TOP_AMOUNT':'50000'}])
    assert result['housing_types'][0]['area'] is None
    assert result['core_status'] == 'needs_source'
    assert result['unit_plans'] == []


def test_applyhome_regulation_flags_are_separately_evidenced_and_not_treated_as_personal_loan_capacity():
    notice={'notice_id':'house:cycle','provider':'한국부동산원 청약홈','name':'단지',
            'published':'2026-12-01','region':'서울','address':'서울','routes':[],
            'regulation':{'overheated':'N','adjustment':'N','price_cap':'Y'}}
    facts=build_subscription_facts(notice,[])
    assert facts['regulation']['status']=='verified'
    assert facts['regulation']['regulated_area'] is False
    assert facts['regulation']['source']=='청약홈 분양정보 API'
    assert facts['regulation']['evidence_id'] in facts['evidence_ids']
    assert facts['evidence'][facts['regulation']['evidence_id']]['source_type']=='official_api'
    assert 'loan_regulation' not in facts['missing_fields']
    assert facts['regulation']['personal_ltv_dsr_status']=='needs_source'


def test_missing_public_area_flags_do_not_block_general_analysis():
    facts=build_subscription_facts({'notice_id':'n','name':'단지','provider':'청약홈','region':'서울',
        'address':'서울','published':'2026-12-01','routes':[], 'regulation':{}},[])
    assert 'loan_regulation' not in facts['missing_fields']
    assert facts['regulation']['status']=='needs_source'
    assert facts['regulation']['regulated_area'] is None
    assert facts['regulation']['personal_ltv_dsr_status']=='needs_source'


def test_official_model_api_price_fills_price_without_llm_guessing():
    from notice_contracts import Evidence, NoticeKey, Rule, RuleSet
    notice={'notice_id':'house:cycle','provider':'한국부동산원 청약홈','name':'단지',
            'published':'2026-12-01','region':'서울','address':'서울',
            'house_manage_no':'house','pblanc_no':'cycle','routes':[],
            'regulation':{'overheated':'N','adjustment':'N'}}
    rules=RuleSet(NoticeKey(notice['provider'],notice['notice_id']),'v',[
        Rule('pay','청약','일반','전체','payment_amount','=',100_000_000,'원',['e'],state='verified',
             reference_date='2027-01-01',unit_scope='84A')],
        {'e':Evidence('doc',1,'84A 계약금 1억원 2027.01.01')})
    facts=build_subscription_facts(notice,[{'MODEL_NO':'1','HOUSE_TY':'84A','SUPLY_AR':'84.0','LTTOT_TOP_AMOUNT':'10000'}],rules)
    plan=facts['unit_plans'][0]
    assert plan['status']=='verified'
    assert plan['price_won']==100_000_000
    assert plan['price_source']=='청약홈 주택형별 분양최고금액 API'
    assert plan['price_evidence_id'] in facts['evidence_ids']


def test_relative_payment_is_retained_as_window_without_fabricating_exact_date():
    from notice_contracts import Evidence, NoticeKey, Rule, RuleSet
    notice={'notice_id':'n','provider':'청약홈','name':'단지','region':'서울','address':'서울',
        'published':'2026-12-01','routes':[], 'contract_period':{'start':'2027-01-14','end':'2027-01-17'}}
    rule=Rule('p','청약','일반','전체','payment_amount','=',100_000_000,'원',['e'],state='verified',
        effective_period='계약일로부터 30일 이내',unit_scope='84A')
    rules=RuleSet(NoticeKey('청약홈','n'),'v',[rule],{'e':Evidence('doc',3,'84A 계약일로부터 30일 이내 1억원')})
    facts=build_subscription_facts(notice,[{'HOUSE_TY':'84A','LTTOT_TOP_AMOUNT':'10000'}],rules)
    row=facts['unit_plans'][0]['payments'][0]
    assert row['date'] is None
    assert row['due_from']=='2027-01-14'
    assert row['due_to']=='2027-02-16'
    assert 'payment_amount' not in facts['missing_fields']
    assert 'payment_date' in facts['missing_fields']


def test_applyhome_payment_table_dates_keep_contract_and_move_in_windows():
    from notice_contracts import Evidence, NoticeKey, Rule, RuleSet
    from subscription_conditions import build_subscription_facts
    notice={'notice_id':'n','provider':'청약홈','name':'단지','region':'서울','address':'서울',
            'published':'2026-12-24','routes':[], 'contract_period':{'start':'2027-01-25','end':'2027-01-27'},
            'move_in':'2029년 5월'}
    scope='36G 104동 3호 1층'
    amounts=[20_000_000,33_900_000,*([53_900_000]*6),161_700_000]
    rules=[Rule('price','청약','전체','전체','price','=',539_000_000,'원',['e'],state='verified',unit_scope=scope)]
    periods=['계약 시','계약일로부터 30일 이내',*(['']*6),'입주 지정일']
    dates=[None,None,'2027-06-25','2027-10-25','2028-02-25','2028-06-26','2028-10-25','2029-02-26',None]
    for index,(amount,period,due) in enumerate(zip(amounts,periods,dates)):
        rules.append(Rule(f'p{index}','청약','전체','전체','payment_amount','=',amount,'원',['e'],
                          state='verified',reference_date=due,effective_period=period,unit_scope=scope))
    evidence={'e':Evidence('doc',8,'납부표 근거')}
    facts=build_subscription_facts(notice,[],RuleSet(NoticeKey('청약','n'),'v',rules,evidence))

    payments=facts['unit_plans'][0]['payments']
    assert payments[0]['due_from']=='2027-01-25' and payments[0]['due_to']=='2027-01-27'
    assert payments[1]['due_from']=='2027-01-25' and payments[1]['due_to']=='2027-02-26'
    assert payments[-1]['due_from']=='2029-05-01' and payments[-1]['due_to']=='2029-05-31'
    assert facts['unit_plans'][0]['amount_status']=='verified'



def test_exclusive_area_never_uses_supply_area_for_comparison():
    from subscription_conditions import exclusive_area
    assert exclusive_area('0036.1234G')==36.1234
    assert exclusive_area('084.9900A')==84.99
    assert exclusive_area('미확인') is None
