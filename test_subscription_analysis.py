import subscription_analysis


def test_analysis_does_not_call_llm_without_verified_notice_conditions(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("LLM must not draft from missing notice rules")

    monkeypatch.setattr(subscription_analysis, "chat", forbidden)

    result = subscription_analysis.draft_analysis({"condition_status": "needs_document"}, {}, None)

    assert result["status"] == "needs_source"
    assert result["verdict"] == "판단 근거 부족"


def test_reviewer_rejects_citation_that_is_not_in_notice_evidence(monkeypatch):
    monkeypatch.setattr(subscription_analysis, "chat", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": '{"approved": true, "issues": []}'}}]})

    result = subscription_analysis.review_analysis(
        {"status": "draft", "citations": ["fake-id"]}, {"evidence_ids": []})

    assert result["approved"] is False
    assert "출처" in result["issues"][0]


def test_verified_core_with_missing_market_can_publish_insufficient_conclusion(monkeypatch):
    import json
    from notice_contracts import Rule, Evidence
    monkeypatch.setattr(subscription_analysis,'chat',lambda *a,**k:{'choices':[{'message':{'content':json.dumps({'verdict':'적극 검토','summary':'가격은 확인됐지만 시세는 미확인','life':'입지 확인 필요','investment':'시세 미확인','branches':['비교 거래 확보 후 재검토'],'citations':['e']})}}]})
    facts = {'condition_status':'verified','core_status':'verified','verified_rules':[Rule('r','청약','일반','전체','price','=',100,'원',['e'],state='verified')], 'evidence':{'e':Evidence('v',1,'가격 100원')}}
    result = subscription_analysis.draft_analysis(facts, {'status':'calculated','scenarios':[]},{'status':'needs_source'},{'status':'verified'})
    assert result['publishable']
    assert result['verdict'] == '판단 근거 부족'
    assert result['rating'] is None


def test_cash_plan_with_verified_payment_amounts_and_date_windows_is_publishable(monkeypatch):
    import json
    from notice_contracts import Rule, Evidence
    monkeypatch.setattr(subscription_analysis,'chat',lambda *_a,**_k:{'choices':[{'message':{'content':json.dumps({
        'verdict':'고민해볼 만함','summary':'납부일은 공고상 구간으로 확인','life':'','investment':'',
        'branches':['입주일 확정 후 현금 일정을 다시 계산'],'citations':['e']})}}]})
    facts={'condition_status':'verified','core_status':'verified',
           'verified_rules':[Rule('r','청약','전체','전체','payment_amount','=',100,'원',['e'],state='verified')],
           'evidence':{'e':Evidence('v',8,'납부금액 100원')}}

    result=subscription_analysis.draft_analysis(
        facts,{'status':'range','scenarios':[{'known_total_won':100}]},
        {'status':'verified'},{'status':'verified'})

    assert result['publishable'] is True
    assert result['verdict']=='고민해볼 만함'


def test_reviewer_string_true_is_not_approval(monkeypatch):
    monkeypatch.setattr(subscription_analysis,'chat',lambda *a,**k:{'choices':[{'message':{'content':'{"approved":"true","issues":[]}'}}]})
    result = subscription_analysis.review_analysis({'publishable':True,'citations':['e']},{'evidence_ids':['e']})
    assert result['approved'] is False


def test_analysis_can_cite_official_api_evidence_alongside_notice_rules(monkeypatch):
    import json
    from notice_contracts import Rule, Evidence
    monkeypatch.setattr(subscription_analysis,'chat',lambda *a,**k:{'choices':[{'message':{'content':json.dumps({'verdict':'판단 근거 부족','summary':'규제지역 표시는 확인','life':'','investment':'개인 대출 한도 미확인','branches':[],'citations':['pdf-e','api-e']})}}]})
    facts={'condition_status':'verified','core_status':'verified',
           'verified_rules':[Rule('r','청약','일반','전체','price','=',100,'원',['pdf-e'],state='verified')],
           'evidence':{'pdf-e':Evidence('v',1,'가격 100원'),
                       'api-e':{'source_type':'official_api','quote':'조정대상지역: 비해당'}},
           'evidence_ids':['pdf-e','api-e']}
    result=subscription_analysis.draft_analysis(facts,{'status':'calculated'}, {'status':'verified'}, {'status':'verified'})
    assert result['citations']==['pdf-e','api-e']


def test_missing_comparison_data_tells_author_to_use_insufficient_conclusion(monkeypatch):
    import json
    from notice_contracts import Rule
    captured=[]
    def model(messages, **kwargs):
        captured.append(json.loads(messages[1]['content']))
        return {'choices':[{'message':{'content':json.dumps({'verdict':'판단 근거 부족','citations':['e']})}}]}
    monkeypatch.setattr(subscription_analysis,'chat',model)
    facts={'condition_status':'verified','core_status':'verified',
           'verified_rules':[Rule('r','청약','전체','전체','price','=',100,'원',['e'],state='verified')]}
    result=subscription_analysis.draft_analysis(facts,{'status':'calculated'}, {'status':'needs_source'}, {'status':'verified'})
    assert captured[0]['output_constraints']['required_verdict']=='판단 근거 부족'
    assert result['verdict']=='판단 근거 부족'


def test_partial_market_allows_conditional_report_without_personal_eligibility(monkeypatch):
    import json
    from notice_contracts import Rule
    result_data={'verdict':'신중 검토','summary':'해당 생활권과 자금 조건에 따라 검토',
                 'recommended_for':['이 지역이 생활권인 사람'],'caution_for':['비교 거래가 부족한 주택형을 원하는 사람'],
                 'strengths':['확인된 생활시설'],'risks':['일부 주택형 거래 부족'],
                 'life':['생활권에 따라 다름'],'investment':['일부 자료만 확인'],'branches':['추가 거래 확인'],'citations':['e']}
    monkeypatch.setattr(subscription_analysis,'chat',lambda *a,**k:{'choices':[{'message':{'content':json.dumps(result_data,ensure_ascii=False)}}]})
    facts={'condition_status':'verified','core_status':'verified','verified_rules':[Rule('r','청약','전체','전체','price','=',100,'원',['e'],state='verified')],
           'expert_reports':{'market':{'status':'partial'},'location':{'status':'verified'}}}
    result=subscription_analysis.draft_analysis(facts,{'status':'calculated'},{'status':'partial'},{'status':'verified'})
    assert result['publishable'] and result['verdict']=='신중 검토'
    assert result['recommended_for']==['이 지역이 생활권인 사람']


def test_general_report_prompt_omits_eligibility_rules_and_warnings():
    from notice_contracts import Rule, Evidence
    facts={'verified_rules':[Rule('a','청약','전체','전체','eligibility','=','무주택','',['a'],state='verified'),
                             Rule('p','청약','전체','전체','price','=',100,'원',['p'],state='verified')],
           'evidence':{'a':Evidence('doc',1,'무주택'), 'p':Evidence('doc',2,'100원')},
           'evidence_ids':['a','p'], 'verification_warnings':['eligibility: 확인 필요','price: 확인 필요']}
    filtered,_,_,_=subscription_analysis._compact_context(facts,{}, {}, {})
    assert [r['field'] for r in filtered['verified_rules']]==['price']
    assert list(filtered['evidence'])==['p']
    assert filtered['verification_warnings']==['price: 확인 필요']


def test_general_report_excludes_applicant_eligibility_without_inventing_replacement(monkeypatch):
    import json
    from notice_contracts import Rule
    payload={'verdict':'판단 근거 부족','summary':'지역과 가격을 살펴볼 필요가 있습니다. 자격 기준은 확인해야 합니다.',
             'recommended_for':['이 지역이 생활권인 사람','청약통장이 있는 사람'],
             'caution_for':['가격 변동이 걱정되는 사람'],'strengths':['생활시설 확인'],'risks':['비교 거래 부족'],
             'life':['개인 자격 확인 필요','시설 자료 확인'],'investment':['비교 거래 부족'],
             'branches':['무주택 여부 확인','실거래 추가 확인'],'citations':['e']}
    monkeypatch.setattr(subscription_analysis,'chat',lambda *a,**k:{'choices':[{'message':{'content':json.dumps(payload,ensure_ascii=False)}}]})
    facts={'condition_status':'verified','core_status':'verified','verified_rules':[Rule('r','청약','전체','전체','price','=',100,'원',['e'],state='verified')],
           'expert_reports':{'market':{'status':'needs_source'},'location':{'status':'verified'}}}
    result=subscription_analysis.draft_analysis(facts,{'status':'calculated'},{'status':'needs_source'},{'status':'verified'})
    assert result['summary']=='지역과 가격을 살펴볼 필요가 있습니다.'
    assert result['recommended_for']==['이 지역이 생활권인 사람']
    assert result['life']==['시설 자료 확인'] and result['branches']==['실거래 추가 확인']


def test_merge_only_duplicate_life_radius_and_payment_conditions():
    merge=subscription_analysis._merge_equivalent_audiences
    text=['서울 서대문구 홍은동이 생활권이고 소형 주택형의 납부 계획을 마련할 수 있는 사람',
          '서울 서대문구 홍은동이 생활권이고 중형 주택형의 납부 계획을 마련할 수 있는 사람']
    assert merge(text,'서울특별시 서대문구 홍은동 322-1 일원')==['홍은동이 생활권이고 관심 주택형의 납부 계획을 마련할 수 있는 사람']
    special=['홍은동이 생활권이고 장기 실거주를 위해 납부 계획을 마련할 사람']
    assert merge(special,'서울특별시 서대문구 홍은동 322-1 일원')==special


def test_restrictions_are_moved_out_of_advantages(monkeypatch):
    import json
    from notice_contracts import Rule
    response={'verdict':'판단 근거 부족','summary':'생활권과 비용을 검토합니다.',
              'recommended_for':['이 지역이 생활권이고 관심 주택형의 납부 계획을 마련할 수 있는 사람'],
              'caution_for':['비교 자료가 부족한 주택형에 신중한 사람'],
              'strengths':['가까운 시설','전매제한 3년'],'risks':['비교 자료 부족'],
              'life':['생활시설 확인'],'investment':['시세 비교 자료 부족'],'branches':['추가 거래 확인'],'citations':['e']}
    monkeypatch.setattr(subscription_analysis,'chat',lambda *a,**k:{'choices':[{'message':{'content':json.dumps(response,ensure_ascii=False)}}]})
    facts={'condition_status':'verified','core_status':'verified','verified_rules':[Rule('r','청약','전체','전체','price','=',100,'원',['e'],state='verified')]}
    result=subscription_analysis.draft_analysis(facts,{'status':'calculated'},{'status':'needs_source'},{'status':'verified'})
    assert result['strengths']==['가까운 시설'] and '전매제한 3년' in result['risks']


def test_audience_rewrite_preserves_a_concise_general_condition(monkeypatch):
    import json
    calls=[]
    def fake_chat(messages,**kwargs):
        calls.append(messages)
        return {'choices':[{'message':{'content':json.dumps({'recommended_for':['장안동이 생활권이고 관심 주택형의 납부 계획을 마련할 수 있는 사람']},ensure_ascii=False)}}]}
    monkeypatch.setattr(subscription_analysis,'chat',fake_chat)
    result=subscription_analysis._rewrite_audience(['장안동이 생활권이고 84㎡의 비용을 마련할 수 있는 사람'],'서울 동대문구 장안동')
    assert result==['장안동이 생활권이고 관심 주택형의 납부 계획을 마련할 수 있는 사람']
    assert len(calls)==1


def test_redraft_receives_previous_draft_and_review_feedback(monkeypatch):
    import json
    from notice_contracts import Rule
    messages=[]
    def fake_chat(request, **kwargs):
        messages.append(request)
        return {'choices':[{'message':{'content':json.dumps({'verdict':'판단 근거 부족','summary':'검토 결과 반영', 'citations':['e']})}}]}
    monkeypatch.setattr(subscription_analysis,'chat',fake_chat)
    facts={'condition_status':'verified','core_status':'verified',
           'verified_rules':[Rule('r','청약','전체','전체','price','=',100,'원',['e'],state='verified')]}
    subscription_analysis.draft_analysis(facts,{}, {}, {},feedback=['추천 대상 간결화'],previous_draft={'summary':'기존 초안','citations':['e']})
    payload=json.loads(messages[0][1]['content'])
    assert payload['review_feedback']==['추천 대상 간결화']
    assert payload['previous_draft']['summary']=='기존 초안'
    assert '원문 근거' in messages[0][0]['content']


def test_size_based_audiences_are_merged_without_losing_distinct_lifestyle_conditions():
    merge=subscription_analysis._merge_equivalent_audiences
    address='서울특별시 서초구 반포동 810번지 일대'
    items=['구반포역 등 확인된 생활권이 생활권이고 59㎡대 소형 중심 공급을 찾는 사람',
           '이 지역이 생활권이고 84㎡대 중심 공급을 찾으며 해당 주택형의 확인된 납부금을 마련할 수 있는 사람',
           '이 지역이 생활권이고 99㎡ 이상 대형을 찾으며 해당 주택형의 확인된 납부금을 마련할 수 있는 사람']
    assert merge(items,address)==['반포동이 생활권이고 관심 주택형의 납부 계획을 마련할 수 있는 사람']
    distinct=[items[0],items[1]+'이며 장기 실거주를 원하는 사람']
    assert merge(distinct,address)==distinct
    unrelated=[items[0], '다른 지역이 생활권이고 납부금을 마련할 수 있는 사람']
    assert merge(unrelated,address)==unrelated


def test_redundant_area_removed_only_if_original_size_category_remains():
    original=['구반포역·버스정류장·편의점·약국·초등학교 등 근거리 생활편의시설을 중시하고 59㎡형 중심의 소형 주거를 찾는 사람',
              '이 지역이 생활권이고 84㎡형 중심의 중형 주거를 찾는 사람',
              '이 지역이 생활권이고 99㎡ 초과 대형 면적을 원하며 적은 공급 물량을 감수할 수 있는 사람']
    result=subscription_analysis._strip_redundant_area(original)
    assert all(len(x)<=65 and '㎡' not in x for x in result)
    assert '생활편의시설' in result[0] and '소형' in result[0]
    assert '중형' in result[1] and '대형' in result[2] and '적은 공급 물량' in result[2]
    assert subscription_analysis._strip_redundant_area(['84㎡ 주택형을 원하는 사람'])==['84㎡ 주택형을 원하는 사람']


def test_audience_rewrite_accepts_more_than_three_distinct_targets(monkeypatch):
    import json
    choices=['공원이 중요한 생활권 이용자','직장 이동 시간을 우선하는 사람',
             '소형 주택을 찾는 사람','넓은 주거 공간이 필요한 사람']
    monkeypatch.setattr(subscription_analysis,'chat',lambda *a,**k:{'choices':[{'message':{'content':json.dumps({'recommended_for':choices},ensure_ascii=False)}}]})
    assert subscription_analysis._rewrite_audience(['기존 추천'],'서울 반포동') == choices


def test_repeated_financing_examples_merge_but_distinct_audiences_remain():
    items=['구반포역 생활 인프라를 중시하는 이 지역 생활권인 사람',
           '한강공원과 생활편의 시설을 중시하는 사람',
           '59㎡대 소형을 찾고 59A의 확인된 납부 계획을 마련할 수 있는 사람',
           '84㎡대에서 84A의 확인된 납부 계획을 마련할 수 있는 사람',
           '99㎡ 대형에서 99A의 확인된 납부 계획을 마련할 수 있는 사람']
    result=subscription_analysis._collapse_repeated_financing_audiences(items,'서울 서초구 반포동 810번지')
    assert result==items[:2]+['반포동이 생활권이고 관심 주택형의 납부 계획을 마련할 수 있는 사람']
    assert subscription_analysis._collapse_repeated_financing_audiences(items[:2], '서울 서초구 반포동')==items[:2]


def test_review_captures_token_usage_without_changing_default_model(monkeypatch):
    import json
    calls=[]
    def chat(messages,**kwargs):
        calls.append(kwargs)
        return {'model':'사용 모델','usage':{'prompt_tokens':1200,'completion_tokens':300,'total_tokens':1500},
                'choices':[{'message':{'content':json.dumps({'approved':True,'issues':[]})}}]}
    monkeypatch.setattr(subscription_analysis,'chat',chat)
    result=subscription_analysis.review_analysis({'publishable':True,'citations':['e']},{'evidence_ids':['e']})
    assert result['approved'] and result['usage'][0]['prompt_tokens']==1200
    assert result['usage'][0]['completion_tokens']==300 and 'model' not in calls[0]
