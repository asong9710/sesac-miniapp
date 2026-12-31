from notice_contracts import Evidence, NoticeBundle, NoticeKey, Rule, RuleSet
from rental_coverage import build_rental_coverage


def _rule(field, route='공통', scope=None, value=1, unit='원'):
    evidence_id = f'e-{field}-{route}-{scope}-{value}'
    return Rule(evidence_id, '공공임대', route, '전체', field, '<=', value, unit,
                [evidence_id], state='verified', subject='해당 세대',
                scope_constraints=({'source_eligibility': scope} if scope and 'kind' in scope else (scope or {})))


def _general_rules():
    rules = [
        _rule('homeless', scope={'kind': 'household_home'}),
        _rule('registered_district', scope={'kind': 'district'}),
        _rule('not_prior_resident', scope={'kind': 'prior_resident'}),
        _rule('age', scope={'kind': 'notice_age', 'as_of': '2026-11-24', 'minor_exceptions': True}),
        *[_rule('priority_eligible', route, {'kind': 'general_priority', 'case': case, 'route': route})
          for route, case in [('1순위 복지', 'benefit'), ('1순위 주거지원', 'housing_urgent'),
                              ('1순위 저소득 고령자', 'low_income_senior')]],
        *[_rule('monthly_income', route, {'household_size': size}, value=4_000_000, unit='원/월')
          for route in ('1순위 장애인', '2순위 일반', '2순위 장애인') for size in range(1, 8)],
        *[_rule(field, scope={'asset_birth_scope': {'choice': choice, 'cutoff_date': '2023-03-28',
                                                    'reference_event': '공고일', 'same_household_required': True},
                              'route_applicability': ['1순위 장애인', '2순위 일반', '2순위 장애인']})
          for field in ('assets', 'car_value') for choice in ('없음', '1명', '2명 이상')],
    ]
    return RuleSet(NoticeKey('공공임대', 'general'), 'v1', rules,
                   {rule.evidence_ids[0]: Evidence('sha', 1, f'원문 {rule.field} {rule.route}') for rule in rules})


def _bundle(title):
    return NoticeBundle(NoticeKey('공공임대', 'general'), 'v1', [], facts={'title': title})


def test_missing_required_eligibility_blocks_publication():
    rules = _general_rules()
    rules.rules = [r for r in rules.rules if not (
        r.field == 'registered_district' or r.route == '1순위 저소득 고령자')]

    coverage = build_rental_coverage(
        _bundle('서울지역본부 일반 매입임대주택 예비입주자 모집 공고'), [], rules)

    assert coverage['publishable'] is False
    unresolved = {item['key'] for item in coverage['source_unresolved']}
    assert {'district', 'priority_routes'} <= unresolved


def test_missing_user_answers_does_not_invalidate_notice_rules():
    rules = _general_rules()

    coverage = build_rental_coverage(
        _bundle('서울지역본부 일반 매입임대주택 예비입주자 모집 공고'), [], rules)

    assert coverage['publishable'] is True
    assert 'minor_exception' in coverage['input_keys']
    assert 'registered_district' in coverage['input_keys']
    assert not coverage['source_unresolved']


def test_unverified_source_exception_is_not_covered():
    rules = _general_rules()
    age = next(rule for rule in rules.rules if rule.field == 'age')
    age.exceptions.append('외국인 배우자 예외 범위 확인 필요')

    coverage = build_rental_coverage(
        _bundle('서울지역본부 일반 매입임대주택 예비입주자 모집 공고'), [], rules)

    assert coverage['publishable'] is False
    assert any(item['key'] == 'age' for item in coverage['source_unresolved'])


def test_family_program_does_not_require_car_limit():
    rules = RuleSet(NoticeKey('공공임대', 'family'), 'v1', [
        _rule('homeless', scope={'kind': 'household_home'}),
        _rule('family_eligible', scope={'kind': 'family_membership', 'program': '신혼Ⅱ'}),
        _rule('age', scope={'kind': 'notice_age', 'as_of': '신청일', 'minor_exceptions': True}),
        *[_rule('monthly_income', '공통', {'household_size': size, 'income_band': band}, 10_000_000, '원/월')
          for band in ('기본', '본인·배우자 모두 소득 있음') for size in range(2, 9)],
        *[_rule('assets', scope={'asset_birth_scope': {'choice': choice, 'cutoff_date': '2023-03-28',
                                                       'reference_event': '신청일', 'same_household_required': True}})
          for choice in ('없음', '1명', '2명 이상')],
    ])
    rules.evidence = {rule.evidence_ids[0]: Evidence('sha', 1, f'원문 {rule.field}') for rule in rules.rules}
    bundle = NoticeBundle(NoticeKey('공공임대', 'family'), 'v1', [], facts={'title': '신혼·신생아 전세임대Ⅱ'})

    coverage = build_rental_coverage(bundle, [], rules)

    assert coverage['publishable'] is True
    assert 'car_value' not in coverage['required_conditions']


def test_old_policy_ready_never_becomes_current_pass(tmp_path, monkeypatch):
    from notice_repository import NoticeRepository
    from rental_dispatch import resolve_rental_context

    repo = NoticeRepository(tmp_path / 'old-policy.sqlite')
    key = NoticeKey('공공임대', 'old-policy')
    bundle = NoticeBundle(key, 'v1', [], status='fetched', facts={'title': '일반 매입임대주택'})
    repo.save_bundle(bundle)
    old_rules = _general_rules()
    old_rules.notice_key = key
    source = __import__('notice_contracts').RuleSourceSnapshot(
        key, 'v1', 'normalized', 'ready', 'old-evidence', 'rental-12', rules=old_rules,
        approval_id='old-approval', approval_kind='agent_review')
    monkeypatch.setattr(repo, 'get_rule_source', lambda *_a, **_k: source)

    context = resolve_rental_context({'provider': key.provider, 'notice_id': key.source_id}, repo)

    assert context.state == 'pending'
    assert '구형' in ' '.join(context.issues) or '재검토' in ' '.join(context.issues)
    repo.close()
