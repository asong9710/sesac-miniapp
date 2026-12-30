import json
from notice_contracts import NoticeKey, Rule, RuleSet, Evidence
from subscription_conditions import build_subscription_facts
import subscription_experts as experts


def test_expert_reports_missing_source_without_fabricated_opinion(monkeypatch):
    monkeypatch.setattr(experts,'chat',lambda *a,**k: (_ for _ in ()).throw(AssertionError()))
    report=experts.expert_report('market',{}, {'status':'needs_source','reason':'비교 거래 부족'},'')
    assert report['status']=='needs_source'
    assert report['findings']==[]
    assert report['cautions'][0]['text']=='비교 거래 부족'


def test_expert_requires_real_context_reference(monkeypatch):
    data={'findings':['생활권에 따른 검토가 필요합니다.'],
          'suitable_for':[],'cautions':['통근시간 미확인'], 'decision_factors':[]}
    monkeypatch.setattr(experts,'chat',lambda *a,**k:{'choices':[{'message':{'content':json.dumps(data,ensure_ascii=False)}}]})
    report=experts.expert_report('location',{}, {'status':'verified'},'')
    assert report['status']=='needs_review'
    report=experts.expert_report('location',{}, {'status':'verified'},'e')
    assert report['status']=='verified' and report['findings'][0]['evidence_ids']==['e']


def test_price_cap_sources_distinguish_false_missing_and_conflict():
    notice={'notice_id':'n','name':'n','provider':'청약홈','region':'서울','address':'서울',
            'published':'2026-01-01','routes':[],'regulation':{'overheated':'N','adjustment':'N','price_cap':'N'}}
    rule=Rule('cap','청약홈','전체','전체','price_cap','=','적용','',['e'],state='verified')
    rules=RuleSet(NoticeKey('청약홈','n'),'v',[rule],{'e':Evidence('doc',1,'적용')})
    facts=build_subscription_facts(notice,[],rules)
    caps=facts['regulation']['price_cap_sources']
    assert caps['api']['label']=='비해당'
    assert caps['document']['label']=='해당'
    assert caps['conflict'] is True
    assert '분양가상한제: 비해당' in facts['evidence'][caps['api']['evidence_id']]['quote']
    notice['regulation']['price_cap']=''
    caps=build_subscription_facts(notice,[],rules)['regulation']['price_cap_sources']
    assert caps['api']['label']=='미확인' and caps['document']['label']=='해당' and not caps['conflict']


def test_review_checks_expert_evidence_against_field():
    from notice_publication import code_issues
    draft={'facts':{'core_status':'verified','evidence':{'e':{'field':'market'},'x':{'field':'location'}}},
           'citations':['e'], 'contexts':{'expert_reports':{'location':{'status':'verified',
           'findings':[{'text':'조건부 입지 의견','evidence_ids':['e']}], 'suitable_for':[], 'cautions':[], 'decision_factors':[]}}}}
    assert '전문가 의견의 근거 연결 누락' in code_issues(draft)
    draft['contexts']['expert_reports']['location']['findings'][0]['evidence_ids']=['x']
    assert '전문가 의견의 근거 연결 누락' not in code_issues(draft)


def test_location_retries_unfounded_walkability(monkeypatch):
    outputs=[{'findings':['시설이 도보권입니다.'],'suitable_for':[],'cautions':['경로 미확인'],'decision_factors':[]},
             {'findings':['시설이 직선거리상 가깝습니다.'],'suitable_for':[],'cautions':['도보 경로 미확인'],'decision_factors':[]}]
    calls=[]
    def model(*args,**kwargs):
        calls.append(1)
        return {'choices':[{'message':{'content':json.dumps(outputs.pop(0),ensure_ascii=False)}}]}
    monkeypatch.setattr(experts,'chat',model)
    report=experts.expert_report('location',{}, {'status':'verified','distance_kind':'직선거리'},'e')
    assert report['status']=='verified' and len(calls)==2
    assert report['findings'][0]['text']=='시설이 직선거리상 가깝습니다.'


def test_review_blocks_unfounded_walkable_claim_and_broken_dates():
    from notice_publication import code_issues
    draft={'facts':{'core_status':'verified','evidence':{'e':{'field':'location'}}},'citations':['e'],
           'life':['계약일 2027-01-252027-02-26'], 'contexts':{
           'location':{'distance_kind':'직선거리'},'expert_reports':{'location':{'status':'verified',
           'findings':[{'text':'도보권입니다','evidence_ids':['e']}], 'suitable_for':[], 'cautions':[], 'decision_factors':[]}}}}
    issues=code_issues(draft)
    assert any('도보 접근성' in x for x in issues)
    assert any('날짜 표기' in x for x in issues)


def test_partial_market_report_keeps_verified_scope_and_missing_limits(monkeypatch):
    data={'findings':['확인된 주택형의 거래만 비교 가능합니다.'],
          'suitable_for':['해당 면적의 비교 거래를 확인하려는 사람'],
          'cautions':['일부 주택형의 거래는 부족합니다.'],'decision_factors':['추가 거래 확인']}
    monkeypatch.setattr(experts,'chat',lambda *a,**k:{'choices':[{'message':{'content':json.dumps(data,ensure_ascii=False)}}]})
    report=experts.expert_report('market',{}, {'status':'partial','unit_comparisons':[]},'m')
    assert report['status']=='partial' and report['findings'][0]['evidence_ids']==['m']


def test_report_rejects_personal_eligibility_as_recommendation():
    from notice_publication import code_issues
    draft={'facts':{'core_status':'verified','evidence':{'e':{'field':'market'}}},'citations':['e'],
           'recommended_for':['청약통장을 가진 사람'], 'contexts':{}}
    assert any('개인 청약 자격' in issue for issue in code_issues(draft))


def test_eligibility_requirement_does_not_appear_in_general_recommendation():
    from notice_publication import report_has_personal_eligibility
    assert report_has_personal_eligibility({'summary':'자격 기준값 확인이 필요합니다.'})
    assert report_has_personal_eligibility({'recommended_for':['청약 자격을 충족하는 사람']})
    assert not report_has_personal_eligibility({'recommended_for':['이 지역이 생활권이고 계약금 마련이 가능한 사람']})


def test_review_blocks_internal_codes_and_uninformative_recommendations():
    from notice_publication import code_issues
    draft={'summary':'납부일 payment_date가 확인되지 않았습니다.',
           'recommended_for':['가격을 확인하려는 사람'],
           'facts':{'core_status':'verified','evidence':{'e':{'field':'market'}}},'citations':['e'],'contexts':{}}
    issues=code_issues(draft)
    assert any('내부 필드명' in issue for issue in issues)
    assert any('생활권' in issue for issue in issues)


def test_review_rejects_repeated_audience_and_restriction_as_advantage():
    from notice_publication import report_has_duplicate_audience, report_has_restriction_as_strength
    report={'recommended_for':['서울 서대문구 홍은동이 생활권이고 소형을 찾는 사람',
                               '서울 서대문구 홍은동이 생활권이고 중형을 찾는 사람'],
            'strengths':['재당첨제한 10년과 전매제한 3년']}
    assert not report_has_duplicate_audience(report)
    assert report_has_duplicate_audience({'recommended_for':['같은 대상','같은 대상']})
    assert report_has_restriction_as_strength(report)
    assert not report_has_duplicate_audience({'recommended_for':['홍은동이 생활권이고 관심 주택형의 납부 계획을 마련할 수 있는 사람']})


def test_recommendation_is_concise_and_leaves_prices_to_table():
    from notice_publication import report_has_verbose_recommendations
    assert not report_has_verbose_recommendations({'recommended_for':['홍은동이 생활권이고 관심 주택형의 납부 계획을 마련할 수 있는 사람']})
    assert not report_has_verbose_recommendations({'recommended_for':['홍은동이 생활권이고 84㎡ 주택형의 납부 계획을 마련할 수 있는 사람']})


def test_missing_walkability_is_not_mistaken_for_positive_claim():
    from subscription_experts import unsupported_walkability
    location={'distance_kind':'직선거리'}
    negative={'findings':[{'text':'도보권 여부는 확인할 수 없습니다.'}]}
    positive={'findings':[{'text':'직선거리가 가까워 도보권입니다.'}]}
    assert not unsupported_walkability(negative,location)
    assert unsupported_walkability(positive,location)


def test_neutral_supply_and_price_cap_are_not_called_strengths():
    from notice_publication import is_neutral_strength
    assert is_neutral_strength('일반분양 77세대가 공급됩니다.')
    assert is_neutral_strength('주택형별 분양최고가가 제시됩니다.')
    assert is_neutral_strength('분양가상한제는 비해당입니다.')
    assert not is_neutral_strength('공원이 직선거리 258m에 있습니다.')
