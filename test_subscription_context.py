import importlib.util
from datetime import date


def test_market_excludes_cancelled_wrong_area_and_old_buildings():
    assert importlib.util.find_spec('subscription_market')
    from subscription_market import compare_transactions
    facts = {'comparison': {'area':84, 'build_year':2026, 'districts':['시험동']}}
    rows = [{'area':84, 'build_year':2025, 'district':'시험동', 'date':'2026-10-01', 'price_won':500000000, 'cancelled':False} for _ in range(3)]
    rows += [dict(rows[0], cancelled=True, price_won=1), dict(rows[0], area=120)]
    result = compare_transactions(rows, facts, date(2026,12,29))
    assert len(result['transactions']) == 3
    assert result['median_price_won'] == 500000000


def test_cash_scenarios_do_not_present_assumed_loan_as_approved():
    import subscription_cash
    assert hasattr(subscription_cash, 'build_cash_scenarios')
    plans = [{'status':'verified', 'unit_scope':'84', 'payments':[{'date':'2027-01-01','amount_won':500000000}], 'costs':[]}]
    result = subscription_cash.build_cash_scenarios({'unit_plans': plans})
    assert result[0]['max_cash_need_won'] == 500000000
    assert '대출 없음' in result[0]['assumption']


def test_market_comparison_is_built_from_confirmed_address_and_unit():
    import subscription_market
    assert hasattr(subscription_market,'comparison_targets')
    facts={'housing_types':[{'type':'084.93A','area':84.93}], 'move_in':'202801'}
    address={'lawd_code':'11140','district':'황학동'}
    targets=subscription_market.comparison_targets(facts,address)
    assert targets[0]['lawd_code']=='11140'
    assert targets[0]['area']==84.93
    assert targets[0]['build_year']==2028
    assert targets[0]['year_basis']=='입주예정연도'


def test_market_uses_common_portal_key_when_dedicated_key_absent(monkeypatch):
    import subscription_market as market
    monkeypatch.delenv('MOLIT_API_KEY',raising=False)
    monkeypatch.setenv('MYHOME_API_KEY','사용자_테스트_키')
    monkeypatch.setattr(market,'resolve_market_address',lambda _: {'district':'시험동','lawd_code':'11110'})
    used=[]
    def fetch(code, month, key):
        used.append(key)
        raise ValueError('승인 확인 필요')
    monkeypatch.setattr(market,'fetch_month',fetch)
    result=market.fetch_market_context({'address':'서울','move_in':'202801','housing_types':[{'type':'84','area':84}]},date(2026,12,29))
    assert set(used)=={'사용자_테스트_키'}  # 여러 달을 함께 물어 횟수는 정해져 있지 않습니다.
    assert result['status']=='needs_source' and '승인' in result['reason']


def test_official_legal_dong_lookup_requires_unambiguous_address():
    from subscription_market import _resolve_from_official_codes
    match=_resolve_from_official_codes('서울특별시 서대문구 홍은동 322-1 일원')
    assert match['lawd_code']=='11410' and match['district']=='홍은동'
    assert match['source_url']=='https://www.data.go.kr/data/15063424/fileData.do'
    assert _resolve_from_official_codes('서울특별시 홍은동') is None


def test_comparison_lists_real_buildings_and_never_calls_difference_profit():
    from subscription_market import compare_transactions
    rows=[{'name':'비교단지','area':84.1,'build_year':2026,'district':'시험동','date':d,
           'price_won':price,'cancelled':False,'floor':'5'} for d,price in [
           ('2026-02-01',500000000),('2026-04-01',520000000),('2026-06-01',540000000)]]
    rows.append(dict(rows[0],name='취소단지',cancelled=True))
    result=compare_transactions(rows,{'comparison':{'area':84,'build_year':2027,'districts':['시험동'],'price_won':600000000}},date(2026,12,29))
    assert result['median_price_won']==520000000 and result['difference_won']==80000000
    assert [x['name'] for x in result['nearby_apartments']]==['비교단지']
    assert result['nearby_apartments'][0]['date']=='2026-06-01'
    assert '확정 수익이 아닙니다' in result['limitations']


def test_market_accepts_eup_myeon_rows_that_carry_village_name():
    # 읍·면 지역 실거래는 동 이름이 "진위면 갈곶리"처럼 리까지 붙어 옵니다.
    from subscription_market import compare_transactions
    row={'district':'진위면 갈곶리','area':59.8,'build_year':2024,'date':'2026-10-01','price_won':400000000,'name':'가'}
    other={**row,'district':'진위동'}
    target={'comparison':{'area':59.8,'build_year':2027,'districts':['진위면']}}
    assert compare_transactions([row]*3,target,date(2026,12,30))['scope']=='법정동'
    # 다른 동 거래는 같은 동으로 세지 않고, 넓힌 비교로만 쓰입니다.
    assert compare_transactions([other]*3,target,date(2026,12,30))['scope']=='시군구'


def test_location_falls_back_to_complex_name_only_when_it_points_to_one_address(monkeypatch):
    # 공고 지번이 지도에 없으면 단지 이름으로 찾되, 같은 구의 한 주소로 모일 때만 씁니다.
    import surroundings
    from subscription_location import _named_candidates
    one=[{'address':'서울 영등포구 영등포로11길 19 (영등포자이디그니티아파트)','point':(37.5,126.8)},
         {'address':'서울 영등포구 영등포로11길 19 (영등포자이디그니티아파트 정문)','point':(37.5,126.8)}]
    monkeypatch.setattr(surroundings,'kakao_candidates',lambda _: one)
    found=_named_candidates('영등포자이 디그니티(조합원 취소분)','서울특별시 영등포구 양평동1가 265-1 일원')
    assert found==[one[0]]
    split=one+[{'address':'서울 영등포구 다른로 3 (영등포자이디그니티아파트)','point':(37.6,126.9)}]
    monkeypatch.setattr(surroundings,'kakao_candidates',lambda _: split)
    assert _named_candidates('영등포자이 디그니티','서울특별시 영등포구 양평동1가 265-1') == []
    assert _named_candidates('영등포자이 디그니티','서울특별시 마포구 양평동1가 265-1') == []


def test_market_widens_from_dong_to_adjacent_dong_to_county_within_12_months():
    # 같은 법정동 → 인접 법정동 → 같은 시·군·구 순으로, 모두 최근 12개월에서 3건이 모이는 첫 범위를 씁니다.
    from subscription_market import compare_transactions
    base={'area':59.8,'build_year':2024,'price_won':400000000,'name':'가','date':'2026-10-01'}
    target={'comparison':{'area':59.8,'build_year':2027,'districts':['장안동'],'lawd_code':'11230',
                          'neighbors':[{'lawd_code':'11230','district':'답십리동'},{'lawd_code':'11050','district':'용답동'}]}}
    day=date(2026,12,30)
    home=[{**base,'district':'장안동','lawd_code':'11230'}]
    near=[{**base,'district':'용답동','lawd_code':'11050'}]
    county=[{**base,'district':'이문동','lawd_code':'11230'}]
    old_home=[{**base,'district':'장안동','lawd_code':'11230','date':'2025-06-01'}]
    r=compare_transactions(home*3+near*3,target,day)
    assert (r['scope'],r['scope_label'])==('법정동','같은 법정동')
    r=compare_transactions(old_home*3+near*3,target,day)
    assert r['scope']=='인접동' and r['scope_label']=='인접 법정동(답십리동·용답동)'
    assert r['limitations'].startswith('인접 법정동(답십리동·용답동)의 신고 거래')
    # 다른 시·군·구의 같은 이름 동은 인접 동으로 세지 않습니다.
    twin=[{**base,'district':'용답동','lawd_code':'41220'}]
    r=compare_transactions(home+twin*3+county*2,target,day)
    assert (r['scope'],r['status'])==('시군구','verified') and r['scope_label']=='같은 시·군·구'
    r=compare_transactions(old_home*3+county*2,target,day)
    assert (r['status'],r['period_months'])==('needs_source',12)
