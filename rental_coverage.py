"""지원하는 공공임대 유형의 원문 조건이 빠짐없이 구조화됐는지 확인한다."""
from collections import defaultdict
import re


RENTAL_COVERAGE_CONTRACT_VERSION = 'rental-coverage-2'
RENTAL_POLICY_VERSION = f'rental-16+{RENTAL_COVERAGE_CONTRACT_VERSION}'

GENERAL_INPUT_KEYS = [
    'family_home', 'registered_district', 'application_district', 'general_prior_resident',
    'birth', 'minor_exception', 'general_priority', 'housing_urgent_proof',
    'low_income_senior_proof', 'general_disability', 'general_members', 'household_monthly',
    'household_assets', 'household_car', 'recent_children',
]
FAMILY_INPUT_KEYS = [
    'family_home', 'birth', 'minor_exception', 'marriage', 'marriage_7years', 'wedding',
    'children', 'newborn', 'single_parent', 'child_under6', 'general_priority', 'family_members',
    'both_earn', 'household_monthly', 'household_assets', 'recent_children',
]

GENERAL_ROUTES = {'1순위 장애인', '2순위 일반', '2순위 장애인'}
GENERAL_PRIORITY_CASES = {'benefit', 'housing_urgent', 'low_income_senior'}
ASSET_CHOICES = {'없음', '1명', '2명 이상'}


def _title(bundle):
    return str(bundle.facts.get('title') or bundle.facts.get('name') or '')


def _program(bundle, rules=None):
    if rules and any(_source_kind(r)=="direct_purchase_priority" for r in rules.rules):
        return "일반 매입임대 동호지정"
    title = _title(bundle).replace(' ', '')
    if '신혼' in title and '전세임대Ⅱ' in title:
        return '전세임대Ⅱ'
    if '일반매입임대주택' in title:
        return '일반 매입임대'
    return '지원 범위 밖'


def _scope(rule):
    return rule.scope_constraints or {}


def _source_kind(rule):
    return (_scope(rule).get('source_eligibility') or {}).get('kind')


def _valid_rule(rule, rules):
    if rule.state != 'verified' or rule.missing_dependencies or rule.exceptions:
        return False
    if not rule.evidence_ids:
        return False
    return all((evidence := rules.evidence.get(identity)) and evidence.pdf_page > 0 and evidence.quote.strip()
               for identity in rule.evidence_ids)


def _income_coverage(rules, program):
    expected_sizes = set(range(1, 8)) if program.startswith('일반 매입임대') else set(range(2, 9))
    paths = defaultdict(set)
    for rule in rules.rules:
        if rule.field != 'monthly_income' or not _valid_rule(rule, rules):
            continue
        scope = _scope(rule)
        size = scope.get('household_size')
        if not isinstance(size, int):
            continue
        if program.startswith('일반 매입임대'):
            if scope.get('scope_review_required'):
                continue
            if rule.route in GENERAL_ROUTES:
                paths[rule.route].add(size)
        else:
            band = scope.get('income_band') or scope.get('target_link', {}).get('label')
            if band == '기본' or band == '일반 소득 기준':
                paths['기본'].add(size)
            elif band in ('본인·배우자 모두 소득 있음', '맞벌이 소득 기준'):
                paths['맞벌이'].add(size)
    expected_paths = ({'1순위 장애인','2순위 일반'} if program=='일반 매입임대 동호지정' else
                      GENERAL_ROUTES if program=='일반 매입임대' else {'기본','맞벌이'})
    return all(paths[path] >= expected_sizes for path in expected_paths)


def _asset_coverage(rules, field, *, required_routes=()):
    choices = set()
    for rule in rules.rules:
        if rule.field != field or not _valid_rule(rule, rules):
            continue
        scope = _scope(rule).get('asset_birth_scope') or {}
        if not scope:
            continue
        choice = scope.get('choice')
        if choice not in ASSET_CHOICES:
            continue
        if not scope.get('cutoff_date') or not scope.get('reference_event'):
            continue
        if scope.get('same_household_required') is not True:
            continue
        if required_routes and not set(required_routes).issubset(set(_scope(rule).get('route_applicability') or [])):
            continue
        choices.add(choice)
    return choices >= ASSET_CHOICES


def _condition_checks(program, rules, documents=()):
    checks = {}
    source_rules = defaultdict(list)
    for rule in rules.rules:
        kind = _source_kind(rule)
        if kind:
            source_rules[kind].append(rule)

    def source(key, kind, predicate=lambda _rule: True):
        checks[key] = any(_valid_rule(rule, rules) and predicate(rule) for rule in source_rules[kind])

    source('household_home', 'household_home')
    source('age', 'notice_age', lambda rule: bool(
        (_scope(rule).get('source_eligibility') or {}).get('as_of')
        and (_scope(rule).get('source_eligibility') or {}).get('minor_exceptions') is True))

    if program == '일반 매입임대 동호지정':
        source('residence_unrestricted','residence_unrestricted')
        source('priority_routes','direct_purchase_priority')
        checks['income_scope']=_income_coverage(rules,program)
        checks['no_imported_asset_limits']=not any(r.field in ('assets','car_value') for r in rules.rules)
        required=['household_home','age','residence_unrestricted','priority_routes','income_scope','no_imported_asset_limits']
        inputs=['family_home','birth','minor_exception','general_priority','general_disability','general_members','household_monthly']
    elif program == '일반 매입임대':
        source('district', 'district')
        source('prior_resident', 'prior_resident')
        cases = {(_scope(rule).get('source_eligibility') or {}).get('case')
                 for rule in source_rules['general_priority'] if _valid_rule(rule, rules)}
        checks['priority_routes'] = GENERAL_PRIORITY_CASES <= cases
        checks['income_scope'] = _income_coverage(rules, program)
        checks['assets'] = _asset_coverage(rules, 'assets', required_routes=GENERAL_ROUTES)
        checks['vehicle'] = _asset_coverage(rules, 'car_value', required_routes=GENERAL_ROUTES)
        required = ['household_home', 'district', 'prior_resident', 'age', 'priority_routes',
                    'income_scope', 'assets', 'vehicle']
        inputs = GENERAL_INPUT_KEYS
    else:
        source('family_membership', 'family_membership', lambda rule: (
            (_scope(rule).get('source_eligibility') or {}).get('program') == '신혼Ⅱ'))
        checks['income_scope'] = _income_coverage(rules, program)
        checks['assets'] = _asset_coverage(rules, 'assets')
        required = ['household_home', 'family_membership', 'age', 'income_scope', 'assets']
        inputs = list(FAMILY_INPUT_KEYS)
        if any((_scope(r).get('source_eligibility') or {}).get('requires_vehicle') for r in rules.rules):
            checks['vehicle']=_asset_coverage(rules,'car_value')
            required.append('vehicle')
            inputs.append('household_car')
    if any('배우자가국내' in re.sub(r'\s+','',p.get('text','')) for d in documents for p in d.get('pages',[])):
        source('spouse_registration','spouse_registration')
        required.append('spouse_registration')
        inputs=list(inputs)+['spouse_registration']

    return required, inputs, checks


def build_rental_coverage(bundle, documents, rules):
    """문서 버전의 원문 조건 커버리지를 계산한다. 개인 입력 유무는 공개 가능성에 반영하지 않는다."""
    program = _program(bundle, rules)
    if program == '지원 범위 밖':
        return {
            'program': program, 'required_conditions': [], 'verified_conditions': [],
            'source_unresolved': [{'key': 'program', 'reason': '자동화 지원 유형의 완전한 조건 계약이 없습니다.'}],
            'input_keys': [], 'publishable': False,
            'contract_version': RENTAL_COVERAGE_CONTRACT_VERSION,
        }

    required, inputs, checks = _condition_checks(program, rules, documents)
    verified = [key for key in required if checks.get(key)]
    unresolved = [{'key': key, 'reason': f'원문에서 {key} 조건 전체를 검증된 규칙으로 연결하지 못했습니다.'}
                  for key in required if not checks.get(key)]
    return {
        'program': program,
        'required_conditions': required,
        'verified_conditions': verified,
        'source_unresolved': unresolved,
        'input_keys': inputs,
        'publishable': not unresolved,
        'contract_version': RENTAL_COVERAGE_CONTRACT_VERSION,
    }


def rental_policy_version(bundle):
    """기존 지원 계약의 승인 버전을 유지하며 새 유형만 별도 계약으로 검토한다."""
    if _program(bundle)=='지원 범위 밖':
        from rental_auto_contracts import POLICY_VERSION
        return POLICY_VERSION
    return RENTAL_POLICY_VERSION
