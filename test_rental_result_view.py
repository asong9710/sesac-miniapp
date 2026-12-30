from notice_contracts import Evidence, NoticeKey, Profile, Rule, RuleSet
from rental_result_view import build_rental_result_view


def _rule(rule_id, route, field, value, unit, quote, *, scope=None, operator='<='):
    return Rule(rule_id, '공공임대', route, '전체', field, operator, value, unit, [rule_id],
                state='verified', subject='해당 세대', scope_constraints=scope or {})


def _general_rules(asset_values=(245_000_000, 270_000_000)):
    rules = [
        _rule('home', '공통', 'homeless', None, '여부', '무주택세대구성원',
              scope={'source_eligibility': {'kind': 'household_home'}}, operator='required'),
        _rule('income3', '2순위 일반', 'monthly_income', 4_084_215, '원/월', '3인 가구 월평균소득 4,084,215원 이하',
              scope={'household_size': 3, 'base_percent': 50, 'scope_review_required': False}),
        *[_rule(f'asset{i}', '공통', 'assets', value, '원', f'자산 기준 {value:,}원',
                scope={'asset_birth_scope': {'choice': choice, 'cutoff_date': '2023-03-28',
                                             'reference_event': '공고일',
                                             'same_household_required': True,
                                             'profile_key': 'recent_children', 'maximum_children': 2,
                                             'includes_fetus_and_adoption': True,
                                             'includes_older_minor_if_qualifying_child': True},
                       'route_applicability': ['2순위 일반']})
          for i, (choice, value) in enumerate(zip(('없음', '1명'), asset_values))],
        _rule('age', '공통', 'age', 19, '세', '모집공고일 현재 만 19세 이상',
              scope={'source_eligibility': {'kind': 'notice_age', 'as_of': '2026-11-24',
                                            'minor_exceptions': True}}, operator='>='),
    ]
    evidence = {rule.rule_id: Evidence('doc-sha', 4, rule.rule_id + ' 원문 인용',
                                       f'https://official.example/notice.pdf#page=4') for rule in rules}
    return RuleSet(NoticeKey('공공임대', 'result'), 'v1', rules, evidence)


def test_selected_limit_and_source_are_visible():
    result = build_rental_result_view({
        'birth': '1990-01-01', 'family_home': '모두 무주택', 'general_members': 3,
        'household_monthly': 400, 'household_assets': 20_000, 'recent_children': '1명',
        'application_date': '2026-11-24',
    }, _general_rules())

    income = next(check for check in result['checks'] if check['field'] == 'monthly_income')
    assets = next(check for check in result['checks'] if check['field'] == 'assets')
    assert income['limit_value'] == 4_084_215
    assert income['unit'] == '원/월'
    assert income['source']['quote'] and income['source']['page'] == 4
    assert assets['limit_value'] == 270_000_000
    assert assets['source']['quote'] and assets['source']['page'] == 4


def test_best_satisfied_rank_and_unknown_do_not_conflict():
    rules = _general_rules()
    rules.rules.extend([
        _rule('rank1-income', '1순위 장애인', 'monthly_income', 2_000_000, '원/월', '1순위 소득 기준',
              scope={'household_size': 3, 'scope_review_required': False}),
    ])
    rules.evidence.update({r.rule_id: Evidence('doc-sha', 5, r.rule_id) for r in rules.rules if r.rule_id not in rules.evidence})
    profile = {'birth': '1990-01-01', 'family_home': '모두 무주택', 'general_members': 3,
               'household_monthly': 400, 'household_assets': 20_000, 'recent_children': '1명',
               'general_disability': '예', 'application_date': '2026-11-24'}

    result = build_rental_result_view(profile, rules)

    assert result['rank'] == 2


def test_profile_change_uses_new_limit_and_shows_both_reference_dates():
    profile = {'birth': '1990-01-01', 'family_home': '모두 무주택', 'general_members': 3,
               'household_monthly': 400, 'household_assets': 25_000, 'recent_children': '없음',
               'application_date': '2026-11-24'}
    rules = _general_rules()

    base = build_rental_result_view(profile, rules)
    profile['recent_children'] = '1명'
    relaxed = build_rental_result_view(profile, rules)

    assert next(check for check in base['checks'] if check['field'] == 'assets')['limit_value'] == 245_000_000
    asset = next(check for check in relaxed['checks'] if check['field'] == 'assets')
    age = next(check for check in relaxed['checks'] if check['field'] == 'age')
    assert asset['limit_value'] == 270_000_000
    assert asset['source']['scope']['cutoff_date'] == '2023-03-28'
    assert age['source']['reference_date'] == '2026-11-24'


def test_all_unknown_routes_leave_rank_empty_and_need_input():
    result = build_rental_result_view({'birth': None, 'family_home': None, 'general_members': None,
                                       'household_monthly': None, 'household_assets': None},
                                      _general_rules())

    assert result['rank'] is None
    assert result['status'] == '추가 입력 필요'
    assert any(check['outcome'] == 'unknown' for check in result['checks'])


def test_missing_common_fields_have_korean_names():
    result = build_rental_result_view({'general_members':3,'household_monthly':400,
                                       'household_assets':20000,'recent_children':'없음'}, _general_rules())
    assert 'age' not in result['summary']
    assert 'homeless' not in result['summary']
    assert '나이' in result['summary'] and '세대 무주택' in result['summary']


def test_family_income_shows_three_person_dual_income_limit():
    rule = _rule('dual3', '공통', 'monthly_income', 16_336_858, '원/월', '맞벌이 3인 소득 16,336,858원 이하',
                 scope={'household_size': 3, 'income_band': '본인·배우자 모두 소득 있음'})
    rules = RuleSet(NoticeKey('공공임대', 'family'), 'v1', [rule],
                    {'dual3': Evidence('family-sha', 7, '맞벌이 3인 소득 16,336,858원 이하')})

    result = build_rental_result_view({'family_members': 3, 'both_earn': '예', 'household_monthly': 1_000}, rules)

    assert result['checks'][0]['limit_value'] == 16_336_858


def test_failed_route_shows_relevant_financial_failure_instead_of_unselected_priority():
    from notice_contracts import EligibilityResult
    from rental_result_view import _chosen_results
    priority = EligibilityResult('not_satisfied', route='1순위 복지', checks=[
        {'field':'priority_eligible','outcome':'not_satisfied','input_value':False}])
    general = EligibilityResult('not_satisfied', route='2순위 일반', checks=[
        {'field':'monthly_income','outcome':'satisfied','input_value':4000000},
        {'field':'assets','outcome':'not_satisfied','input_value':260000000}])
    selected, rank, status = _chosen_results([priority, general])
    assert selected == [general]
    assert rank is None
