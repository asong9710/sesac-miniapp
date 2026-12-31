"""공고에서 검증한 임대 기준을 범위별로 정규화하고 개인정보를 코드로만 비교한다."""
from copy import deepcopy
from collections import defaultdict
from notice_contracts import Profile, RuleSet, EligibilityResult

REQUIRED = {
    '청년': {'age', 'homeless', 'monthly_income', 'assets'},
    '신혼': {'homeless', 'monthly_income', 'assets'},
    '행복': {'homeless', 'monthly_income', 'assets', 'car_value'},
    '국민': {'homeless', 'monthly_income', 'assets', 'car_value'},
    '영구': {'homeless', 'eligibility'},
    '매입': {'homeless', 'monthly_income', 'assets'},
    '전세': {'homeless', 'monthly_income', 'assets'},
}


def required_rental_fields(title, rules=None):
    if rules and any((r.scope_constraints.get('source_eligibility') or {}).get('kind')=='direct_purchase_priority' for r in rules.rules):
        return {'homeless','age','monthly_income','priority_eligible','residence_eligible'}
    return next((fields for term, fields in REQUIRED.items() if term in title), {'unsupported_program'})


def build_rental_rules(bundle, rules: RuleSet) -> RuleSet:
    result = deepcopy(rules)
    required = required_rental_fields(bundle.facts.get('title') or bundle.facts.get('name') or '', result)
    present = {r.field for r in result.rules if r.state == 'verified'}
    missing = sorted(required - present)
    for rule in result.rules:
        rule.missing_dependencies.extend(missing)
        if '%' in rule.unit and rule.field == 'monthly_income':
            rule.missing_dependencies.append('해당 연도·가구수별 월소득 기준표')
        if rule.field in ('monthly_income', 'assets', 'car_value') and not rule.subject:
            rule.missing_dependencies.append('합산 대상')
        if rule.subject in ('본인으로', '신청자로'):
            rule.subject = '본인' if rule.subject == '본인으로' else '신청자'
        if rule.field in {'age', 'residence'} and rule.operator == 'required' and rule.value is None:
            rule.exceptions.append('자격 수치·범위를 확정하지 못해 해당 조건 확인 필요')
    # 출생자녀 가산 등 적용 범위가 없는 여러 금액 중 마지막 금액을 선택하면 안 된다.
    ambiguous = defaultdict(list)
    for rule in result.rules:
        if rule.field in {'assets', 'car_value'} and not rule.scope_constraints:
            ambiguous[(rule.field, rule.route, rule.target_group, rule.subject, rule.unit_scope)].append(rule)
    for group in ambiguous.values():
        if len({(rule.value, rule.unit) for rule in group}) > 1:
            for rule in group:
                rule.exceptions.append('기본·완화 금액의 적용 대상 연결 확인 필요')
    return result


def _and(states):
    return 'not_satisfied' if 'not_satisfied' in states else ('unknown' if not states or 'unknown' in states else 'satisfied')


def _or(states):
    return 'satisfied' if 'satisfied' in states else ('unknown' if not states or 'unknown' in states else 'not_satisfied')


def _income_scope_state(profile, constraints):
    """결정적 소득표 규칙의 가구원 수·맞벌이 범위를 프로필에 대조한다."""
    missing = []
    expected_size = constraints.get('household_size')
    if expected_size is not None:
        subject = str(constraints.get('subject') or '')
        if subject == '본인':
            observed_size = 1
        elif '부모' in subject:
            observed_size = profile.get('members')
        else:
            observed_size = (profile.get('family_members') or profile.get('general_members'))
            if observed_size is None and profile.get('household_known', True):
                observed_size = profile.get('household')
        if observed_size is None:
            missing.append('소득 검증 인원')
        elif int(observed_size) != int(expected_size):
            return 'not_applicable', []
    band = constraints.get('income_band')
    if band:
        both_earn = profile.get('both_earn')
        if both_earn in ('예', True):
            observed_band = '본인·배우자 모두 소득 있음'
        elif both_earn in ('아니요', False):
            observed_band = '기본'
        else:
            observed_band = None
        if observed_band is None:
            missing.append('맞벌이 여부')
        elif observed_band != band:
            return 'not_applicable', []
    target_link = constraints.get('target_link') or {}
    for key, expected in (target_link.get('profile_requirements') or {}).items():
        observed = profile.get(key)
        if observed in (None, '', '모름'):
            missing.append(target_link.get('label') or '신청 대상 확인')
        elif observed != expected:
            return 'not_applicable', []
    if constraints.get('scope_review_required'):
        missing.append(str(constraints.get('scope_review_reason') or '소득 기준 적용 대상·순위'))
    return ('unknown' if missing else 'matched'), missing


def _normalized_rule_value(rule):
    """사용자 프로필 금액(원)과 같은 단위로 공고 기준 금액을 맞춘다."""
    if rule.field not in ('monthly_income', 'assets', 'car_value'):
        return rule.value
    multipliers = {'원': 1, '원/월': 1, '만원': 10_000, '만원/월': 10_000,
                   '천원': 1_000, '억원': 100_000_000}
    multiplier = multipliers.get((rule.unit or '').strip())
    if multiplier is None or not isinstance(rule.value, (int, float)):
        return None
    return rule.value * multiplier


def evaluate_rental(profile: Profile, rules: RuleSet) -> list[EligibilityResult]:
    import json
    from rental_auto_contracts import get_contract, contract_view
    if get_contract(rules):
        view=contract_view(profile.values,rules)
        from search import PASS, FAIL
        return [EligibilityResult('satisfied' if view['status']==PASS else 'not_satisfied' if view['status']==FAIL else 'unknown',
                    [view['summary']],evidence_ids=list(rules.evidence),checks=view['checks'])]
    if (profile.values.get('children')=='없음' and (profile.values.get('newborn')=='예' or profile.values.get('recent_children') in ('1명','2명 이상'))
            or profile.values.get('marriage')=='기혼' and (
                profile.values.get('single_parent')=='예' or profile.values.get('spouse_registration')=='배우자 없음')):
        return [EligibilityResult('unknown',['가족·자녀 입력이 서로 모순됩니다.'],['가족·자녀 입력 확인'])]
    from rental_asset_scopes import select_asset_scope_rules
    rules = select_asset_scope_rules(profile.values, rules)
    common_routes = {"공통", "전체", "모든 공급"}
    common_groups = {"전체", "신청자", "본인", ""}
    def scope_identity(rule):
        if rule.scope_constraints and set(rule.scope_constraints).issubset({'source_eligibility', 'route_applicability'}):
            return ''
        if rule.unit_scope:
            return 'unit:' + rule.unit_scope
        if rule.scope_constraints:
            return 'conditions:' + json.dumps(rule.scope_constraints, sort_keys=True, ensure_ascii=False)
        return ''

    def scope_label(identity):
        if identity.startswith('unit:'):
            return identity.removeprefix('unit:')
        if identity.startswith('conditions:'):
            scope = json.loads(identity.removeprefix('conditions:'))
            if scope.get('rank'):
                return f"{scope['rank']}순위 · {scope.get('household_size')}인 · {scope.get('subject', '')}"
            if scope.get('scope_review_required'):
                return (f"{scope.get('household_size')}인 가구 · "
                        f"{scope.get('threshold_percent', scope.get('base_percent'))}% 기준 · 대상 연결 검토 필요")
            if scope.get('target_link'):
                return (f"{scope.get('household_size')}인 가구 · "
                        f"{scope.get('threshold_percent', scope.get('base_percent'))}% 기준 · "
                        f"{scope['target_link'].get('label', '대상 기준')}")
            band = '맞벌이' if scope.get('income_band') == '본인·배우자 모두 소득 있음' else '기본'
            return f"{scope.get('household_size')}인 가구 · {band} 소득 기준"
        return ''

    candidates = set()
    scoped_units = {scope_identity(r) for r in rules.rules if scope_identity(r)}
    unscoped_routes = {r.route for r in rules.rules if r.route not in common_routes and not scope_identity(r)}
    scopes = scoped_units | ({''} if unscoped_routes or not scoped_units else set())
    for scope in scopes:
        concrete_routes = {r.route for r in rules.rules if r.route not in common_routes
                           and scope_identity(r) == scope}
        candidate_routes = concrete_routes or {'공통'}
        for route in candidate_routes:
            target_groups = {
                r.target_group for r in rules.rules
                if r.target_group not in common_groups and (not scope_identity(r) or scope_identity(r) == scope)
                and (r.route == route or r.route in common_routes)
            }
            candidates.update((route, group, scope) for group in target_groups or {'전체'})
    if not candidates:
        candidates = {(r.route, "전체", r.unit_scope) for r in rules.rules if r.route not in common_routes}
    if not candidates:
        first = rules.rules[0] if rules.rules else None
        candidates = {(first.route if first and first.route not in common_routes else "공통", "전체",
                       scope_identity(first) if first else '')}
    groups = {}
    order = {r.route:i for i,r in enumerate(rules.rules)}
    for route, group, scope in sorted(candidates, key=lambda c: order.get(c[0], 0)):
        groups[(route, group, scope)] = [r for r in rules.rules
            if r.route in (route, *common_routes) and r.target_group in (group, *common_groups)
            and (not r.scope_constraints.get('route_applicability') or route in r.scope_constraints['route_applicability'])
            and (not scope_identity(r) or scope_identity(r) == scope)]
    results = []
    for (route, group, scope), items in groups.items():
        scoped_rule = next((r for r in items if r.scope_constraints and 'source_eligibility' not in r.scope_constraints), None)
        if scoped_rule:
            scope_state, scope_missing = _income_scope_state(profile.values, scoped_rule.scope_constraints)
            if scope_state == 'not_applicable':
                continue
            if scope_state == 'unknown':
                evidence = list(dict.fromkeys(e for r in items for e in r.evidence_ids))
                details = [{'rule_id': r.rule_id, 'field': r.field, 'input_value': None,
                            'limit_value': _normalized_rule_value(r) if r.field in ('monthly_income', 'assets', 'car_value') else r.value,
                            'unit': r.unit, 'outcome': 'unknown',
                            'reason': '가구원 수·맞벌이 기준을 확인해야 합니다.',
                            'evidence_ids': list(r.evidence_ids), 'reference_date': r.reference_date,
                            'scope_constraints': r.scope_constraints} for r in items]
                results.append(EligibilityResult(
                    'unknown', ['가구원 수·맞벌이 기준을 확인해야 합니다.'], scope_missing,
                    evidence, ' · '.join(filter(None, (route, group, scope_label(scope)))), details))
                continue
        lookup = {r.field: r for r in items}
        missing, reasons, evidence, check_details = [], [], [], []
        def check(rule, seen=frozenset()):
            if rule.rule_id in seen or rule.state != 'verified' or rule.missing_dependencies or rule.exceptions:
                missing.extend(rule.missing_dependencies or rule.exceptions or [rule.field + ' 적용 예외 확인'])
                check_details.append({'rule_id': rule.rule_id, 'field': rule.field, 'input_value': None,
                                      'limit_value': _normalized_rule_value(rule) if rule.field in ('monthly_income', 'assets', 'car_value') else rule.value,
                                      'unit': rule.unit, 'outcome': 'unknown',
                                      'reason': ', '.join(rule.missing_dependencies or rule.exceptions or [rule.field + ' 적용 예외 확인']),
                                      'evidence_ids': list(rule.evidence_ids), 'reference_date': rule.reference_date,
                                      'scope_constraints': rule.scope_constraints})
                return 'unknown'
            if rule.target_group not in ('전체', '신청자', '본인', '') and profile.values.get('target_group') != rule.target_group:
                missing.append('target_group')
                check_details.append({'rule_id': rule.rule_id, 'field': rule.field, 'input_value': None,
                                      'limit_value': rule.value, 'unit': rule.unit, 'outcome': 'unknown',
                                      'reason': '공급 대상 구분을 확인해야 합니다.', 'evidence_ids': list(rule.evidence_ids),
                                      'reference_date': rule.reference_date, 'scope_constraints': rule.scope_constraints})
                return 'unknown'
            subject = rule.subject.strip()
            field = rule.field
            if subject and subject not in ('본인', '신청자'):
                normalized = '본인+부모' if '본인' in subject and '부모' in subject else '부모' if '부모' in subject else '세대' if '세대' in subject else subject
                field = normalized + '.' + field
            value = profile.values.get(field)
            if rule.scope_constraints.get('source_eligibility'):
                from rental_eligibility_scopes import source_profile_value
                value = source_profile_value(profile.values, rule)
            if value is None or value == '모름':
                missing.append(field)
                base = 'unknown'
                expected = (_normalized_rule_value(rule) if rule.field in ('monthly_income', 'assets', 'car_value')
                            else rule.value)
            else:
                try:
                    expected = rule.value
                    if rule.field in ('monthly_income', 'assets', 'car_value'):
                        expected = _normalized_rule_value(rule)
                    if rule.field in ('monthly_income', 'assets', 'car_value') and expected is None:
                        missing.append(field + ' 공고 금액 단위 확인')
                        check_details.append({'rule_id': rule.rule_id, 'field': rule.field, 'input_value': value,
                                              'limit_value': None, 'unit': rule.unit, 'outcome': 'unknown',
                                              'reason': '공고 기준 금액 단위를 확인하지 못했습니다.',
                                              'evidence_ids': list(rule.evidence_ids),
                                              'reference_date': rule.reference_date,
                                              'scope_constraints': rule.scope_constraints})
                        return 'unknown'
                    if isinstance(value, tuple) and rule.operator in ('<=','>='):
                        low, high = value
                        if rule.operator == '<=':
                            base = 'satisfied' if high is not None and high <= expected else 'not_satisfied' if low is not None and low > expected else 'unknown'
                        else:
                            base = 'satisfied' if low is not None and low >= expected else 'not_satisfied' if high is not None and high < expected else 'unknown'
                    elif rule.operator == 'required':
                        passed = value is True if expected is None else value == expected
                    elif rule.operator == '<=':
                        passed = value <= expected
                    elif rule.operator == '>=':
                        passed = value >= expected
                    elif rule.operator == '=':
                        passed = value == expected
                    elif rule.operator == 'in' and isinstance(expected, list):
                        passed = value in expected
                    else:
                        return 'unknown'
                    if not (isinstance(value, tuple) and rule.operator in ('<=','>=')):
                        base = 'satisfied' if passed else 'not_satisfied'
                except (TypeError, ValueError):
                    missing.append(field + ' 단위 확인')
                    base = 'unknown'
            visited = seen | {rule.rule_id}
            if rule.all_of:
                base = _and([base] + [check(lookup[name], visited) if name in lookup else 'unknown' for name in rule.all_of])
            if rule.any_of:
                base = _or([base] + [check(lookup[name], visited) if name in lookup else 'unknown' for name in rule.any_of])
            check_details.append({'rule_id': rule.rule_id, 'field': rule.field, 'input_value': value,
                                  'limit_value': expected, 'unit': rule.unit, 'outcome': base,
                                  'reason': {'satisfied': '입력값이 이 원문 조건을 충족합니다.',
                                             'not_satisfied': '입력값이 이 원문 조건을 충족하지 않습니다.',
                                             'unknown': '입력 또는 조건 적용 범위를 확인해야 합니다.'}[base],
                                  'evidence_ids': list(rule.evidence_ids),
                                  'reference_date': rule.reference_date,
                                  'scope_constraints': rule.scope_constraints})
            return base
        referenced = {name for r in items for name in r.all_of + r.any_of}
        roots = [r for r in items if r.field not in referenced] or items
        states = []
        for rule in roots:
            state = check(rule)
            states.append(state)
            reasons.append(f'{rule.field}: ' + {'satisfied':'충족','not_satisfied':'미충족','unknown':'미확인'}[state])
        evidence = list(dict.fromkeys(e for r in items for e in r.evidence_ids))
        display_route = route
        if any(r.scope_constraints.get('source_eligibility', {}).get('kind') == 'family_membership' for r in items):
            from rental_eligibility_scopes import family_status
            _, family_rank = family_status(profile.values)
            if family_rank:
                display_route = f'{family_rank}순위'
        results.append(EligibilityResult(_and(states), reasons, sorted(set(missing)), evidence,
                                         ' · '.join(filter(None, (display_route, group, scope_label(scope)))),
                                         check_details))
    return results or [EligibilityResult('unknown', ['검증된 규칙이 없습니다.'])]


def profile_values(profile):
    values = dict(profile)
    def won(value):
        if isinstance(value, (tuple, list)):
            return tuple(v * 10000 if v is not None else None for v in value)
        return value * 10000 if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    mapping = {'monthly':'monthly_income','household_monthly':'세대.monthly_income',
               'family_monthly':'본인+부모.monthly_income','parent_monthly':'부모.monthly_income',
               'assets':'assets','household_assets':'세대.assets','car':'car_value','household_car':'세대.car_value'}
    for source, target in mapping.items():
        if profile.get(source) is not None:
            values[target] = won(profile[source])
    if profile.get('home') in ('무주택','주택 보유'):
        values['homeless'] = profile['home'] == '무주택'
    return values


def legacy_result(profile, rules):
    from rental_result_view import build_rental_result_view
    result = build_rental_result_view(profile, rules)
    return {**result, 'excluded': []}


from notice_repository import open_repository as repository_factory


def stored_rental_result(notice, profile, context=None):
    """적용 가능한 명시적 normalized 출처만 평가하고 나머지는 기존 엔진에 넘긴다."""
    from rental_dispatch import resolve_rental_context
    if context is None:
        repo = repository_factory()
        try:
            context = resolve_rental_context(notice, repo)
        finally:
            repo.close()
    if context.state != 'ready' or context.engine != 'normalized' or context.rules is None:
        return None
    return legacy_result(profile, context.rules)
