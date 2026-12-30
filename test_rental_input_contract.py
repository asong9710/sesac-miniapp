from notice_contracts import Evidence, NoticeKey, Rule, RuleSet
from rental_input_contract import clear_dependent_answers, normalize_rental_answer, required_rental_inputs


def _rules_general():
    rules = [
        Rule('home', '임대', '공통', '전체', 'homeless', 'required', None, '여부', ['home'], state='verified',
             scope_constraints={'source_eligibility': {'kind': 'household_home'}}),
        Rule('district', '임대', '공통', '전체', 'registered_district', 'in', ['성북구', '은평구'], '자치구',
             ['district'], state='verified', scope_constraints={'source_eligibility': {'kind': 'district'}}),
        Rule('prior', '임대', '공통', '전체', 'not_prior_resident', 'required', None, '여부', ['prior'], state='verified',
             scope_constraints={'source_eligibility': {'kind': 'prior_resident'}}),
        Rule('age', '임대', '공통', '전체', 'age', '>=', 19, '세', ['age'], state='verified',
             scope_constraints={'source_eligibility': {'kind': 'notice_age', 'as_of': '2026-11-24',
                                                        'minor_exceptions': True}}),
        *[Rule(f'priority-{case}', '임대', route, '전체', 'priority_eligible', 'required', None, '여부',
               [f'priority-{case}'], state='verified',
               scope_constraints={'source_eligibility': {'kind': 'general_priority', 'case': case, 'route': route}})
          for route, case in [('1순위 복지', 'benefit'), ('1순위 주거지원', 'housing_urgent'),
                              ('1순위 저소득 고령자', 'low_income_senior')]],
        Rule('income', '임대', '2순위 일반', '전체', 'monthly_income', '<=', 4_000_000, '원/월', ['income'], state='verified',
             scope_constraints={'household_size': 3, 'threshold_percent': 50}),
        Rule('asset', '임대', '공통', '전체', 'assets', '<=', 245_000_000, '원', ['asset'], state='verified',
             scope_constraints={'asset_birth_scope': {'choice': '없음', 'cutoff_date': '2023-03-28',
                                                      'reference_event': '공고일'}}),
        Rule('car', '임대', '공통', '전체', 'car_value', '<=', 45_000_000, '원', ['car'], state='verified',
             scope_constraints={'asset_birth_scope': {'choice': '없음', 'cutoff_date': '2023-03-28',
                                                      'reference_event': '공고일'}}),
    ]
    evidence = {identity: Evidence('sha', 4, identity + ' 인용') for rule in rules for identity in rule.evidence_ids}
    return RuleSet(NoticeKey('공공임대', 'notice'), 'v1', rules, evidence)


def _rules_family():
    rules = [
        Rule('home', '임대', '공통', '전체', 'homeless', 'required', None, '여부', ['home'], state='verified',
             scope_constraints={'source_eligibility': {'kind': 'household_home'}}),
        Rule('family', '임대', '공통', '전체', 'family_eligible', 'required', None, '여부', ['family'], state='verified',
             scope_constraints={'source_eligibility': {'kind': 'family_membership', 'program': '신혼Ⅱ'}}),
        Rule('age', '임대', '공통', '전체', 'age', '>=', 19, '세', ['age'], state='verified',
             scope_constraints={'source_eligibility': {'kind': 'notice_age', 'as_of': '신청일', 'minor_exceptions': True}}),
        Rule('income-base', '임대', '공통', '전체', 'monthly_income', '<=', 12_000_000, '원/월', ['base'], state='verified',
             scope_constraints={'household_size': 3, 'income_band': '기본'}),
        Rule('income-dual', '임대', '공통', '전체', 'monthly_income', '<=', 16_000_000, '원/월', ['dual'], state='verified',
             scope_constraints={'household_size': 3, 'income_band': '본인·배우자 모두 소득 있음'}),
        Rule('asset', '임대', '공통', '전체', 'assets', '<=', 362_000_000, '원', ['asset'], state='verified',
             scope_constraints={'asset_birth_scope': {'choice': '없음', 'cutoff_date': '2023-03-28', 'reference_event': '신청일'}}),
    ]
    evidence = {identity: Evidence('sha', 2, identity + ' 인용') for rule in rules for identity in rule.evidence_ids}
    return RuleSet(NoticeKey('공공임대', 'family'), 'v1', rules, evidence)


def test_questions_follow_selected_path():
    rules = _rules_general()
    family = _rules_family()
    general = _rules_general()
    family.rules.extend(general.rules)
    family.evidence.update(general.evidence)
    family_profile = {'marriage': '기혼', 'marriage_7years': '아니요', 'children': '1명',
                      'general_priority': '주거지원 시급가구'}

    questions = required_rental_inputs(family, family_profile)

    keys = {item['key'] for item in questions}
    assert 'child_under6' in keys
    assert 'housing_urgent_proof' in keys
    assert 'low_income_senior_proof' not in keys
    assert 'car_value' not in keys
    assert all(item['source']['quote'] and item['source']['page'] for item in questions)


def test_normalized_notice_does_not_require_legacy_parser():
    questions = required_rental_inputs(_rules_general(), {'general_priority': '해당 없음'})

    assert 'registered_district' in {item['key'] for item in questions}


def test_base_profile_change_clears_only_dependent_answers():
    answers = {'recent_children': '1명', 'child_under6': '아니요', 'housing_urgent_proof': True,
               'registered_district': '성북구', 'general_disability': '아니요'}

    updated = clear_dependent_answers(answers, {'children', 'marriage', 'priority'})

    assert updated == {'registered_district': '성북구', 'general_disability': '아니요'}
    assert clear_dependent_answers({'recent_children': '1명'}, {'children'}) == {}


def test_proof_answers_remain_unknown_until_explicit_choice():
    question = next(item for item in required_rental_inputs(
        _rules_general(), {'general_priority': '주거지원 시급가구'})
                    if item['key'] == 'housing_urgent_proof')

    assert question['kind'] == 'choice'
    assert question['options'] == ['예', '아니요', '모름']
    assert question['reason'].startswith('본인이')


def test_input_normalization_keeps_unknown_distinct_from_no_and_zero():
    assert normalize_rental_answer('housing_urgent_proof', '예', {}) is True
    assert normalize_rental_answer('housing_urgent_proof', '아니요', {}) is False
    assert normalize_rental_answer('housing_urgent_proof', '모름', {}) is None
    assert normalize_rental_answer('household_assets', '', {}) is None
    assert normalize_rental_answer('household_assets', '0', {}) == 0


def test_married_over_seven_years_does_not_ask_single_parent():
    rules = _rules_family()
    profile = {'marriage': '기혼', 'marriage_7years': '아니요', 'newborn': '아니요'}

    keys = {item['key'] for item in required_rental_inputs(rules, profile)}

    assert 'single_parent' not in keys
    assert 'child_under6' in keys


def test_existing_personal_income_does_not_replace_household_sum_question():
    rules = _rules_general()
    next(rule for rule in rules.rules if rule.field == 'monthly_income').subject = '세대'
    profile = {'monthly': (100, 200), 'general_members': 3}

    questions = required_rental_inputs(rules, profile)

    assert 'household_monthly' in {item['key'] for item in questions}


def test_unknown_and_four_plus_household_sizes_request_exact_count():
    rules = _rules_general()
    for profile in ({'household': 1, 'household_known': False},
                    {'household': 4, 'household_known': True}):
        questions = required_rental_inputs(rules, profile)
        assert 'general_members' in {item['key'] for item in questions}


def test_answered_applicable_inputs_remain_editable():
    profile = {'general_priority': '해당 없음', 'recent_children': '없음',
               'household_assets': 12000, 'household_car': 3000, 'general_members': 3,
               'household_monthly': 250}

    keys = {item['key'] for item in required_rental_inputs(_rules_general(), profile)}

    assert {'general_priority', 'general_members', 'household_monthly', 'recent_children',
            'household_assets', 'household_car'} <= keys


def test_changing_registered_district_invalidates_application_district():
    answers = {'registered_district': '성북구', 'application_district': '성북구',
               'household_assets': 12000}

    updated = clear_dependent_answers(answers, {'registered_district'})

    assert updated == {'registered_district': '성북구', 'household_assets': 12000}


def test_application_date_age_scope_still_asks_minor_exception():
    rules = _rules_family()
    age = next(rule for rule in rules.rules if rule.field == 'age')
    age.scope_constraints['source_eligibility']['as_of'] = '신청일'

    questions = required_rental_inputs(rules, {'birth': '2009-01-01'})

    assert 'minor_exception' in {item['key'] for item in questions}


def test_answered_marriage_fields_remain_editable_for_family_path():
    rules = _rules_family()
    questions = required_rental_inputs(rules, {'marriage': '기혼', 'marriage_7years': '예',
                                               'children': '1명', 'newborn': '아니요'})

    assert {'marriage', 'marriage_7years', 'children'} <= {item['key'] for item in questions}


def test_marriage_choice_uses_engine_contract_for_planned_wedding():
    questions = required_rental_inputs(_rules_family(), {'marriage': '미혼', 'wedding': '아니요',
                                                        'newborn': '아니요'})
    marriage = next(item for item in questions if item['key'] == 'marriage')

    assert marriage['options'] == ['미혼', '기혼', '모름']
    assert 'wedding' in {item['key'] for item in questions}


def test_selected_income_household_size_remains_editable():
    questions = required_rental_inputs(_rules_general(), {'general_members': 3,
                                                          'household_monthly': 400,
                                                          'household_assets': 20000})

    assert 'general_members' in {item['key'] for item in questions}
