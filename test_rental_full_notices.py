"""실제 두 공고 전체 규칙의 원문 검증과 복합 조건 정답을 대조한다."""
import json
from pathlib import Path

import pytest

from document_sources import parse_pdf
from notice_contracts import NoticeBundle, NoticeKey, RuleSet, Profile
from notice_conditions import validate_rules
from rental_conditions import build_rental_rules, profile_values, evaluate_rental
from rental_eligibility_scopes import add_eligibility_rules
from rental_asset_scopes import add_asset_scope_rules
from document_condition_candidates import add_income_candidate_rules

ROOT = Path(__file__).parent
SPECS = json.loads((ROOT / 'data/goldens/rental_asset_scope_expansion.json').read_text())['documents']


@pytest.fixture(scope='module', params=SPECS, ids=['일반매입', '신혼전세II'])
def full_source(request):
    spec = request.param
    pdf = ROOT / 'data/notice_sources' / (spec['pdf_sha256'] + '.pdf')
    doc = parse_pdf(pdf.read_bytes(), spec['pdf_sha256'])
    bundle = NoticeBundle(NoticeKey('공공임대', spec['pdf_sha256'][:12]), doc['sha256'], [], facts={'title': spec['title']})
    rules = add_income_candidate_rules(bundle, [doc], RuleSet(bundle.key, bundle.version, []))
    rules = add_asset_scope_rules(bundle, [doc], rules)
    rules = add_eligibility_rules(bundle, [doc], rules)
    report = validate_rules(rules, [doc], required_fields=['monthly_income', 'assets', 'homeless'])
    assert report.passed, report.issues
    rules = build_rental_rules(bundle, rules)
    assert not any(rule.missing_dependencies for rule in rules.rules)
    return spec, doc, rules


def test_all_profile_combinations_equal_gold(full_source):
    spec, _, rules = full_source
    gold = json.loads((ROOT / 'data/goldens/rental_full_profiles.json').read_text())[spec['pdf_sha256'][:12]]
    for case in gold['cases']:
        outputs = evaluate_rental(Profile(profile_values({**gold['base'], **case['changes']})), rules)
        matched = [item for item in outputs if item.route.split(' · ')[0] == case['route']]
        assert len(matched) == 1, (case['name'], [(item.route, item.state) for item in outputs])
        assert matched[0].state == case['expected'], (case['name'], matched[0])


def test_eligibility_source_params_and_route_cannot_be_forged(full_source):
    from copy import deepcopy
    _, doc, rules = full_source
    altered = deepcopy(rules)
    rule = next(rule for rule in altered.rules if rule.scope_constraints.get('source_eligibility'))
    rule.scope_constraints['source_eligibility']['kind'] = 'unproven_kind'
    assert not validate_rules(altered, [doc]).passed
    altered = deepcopy(rules)
    rule = next(rule for rule in altered.rules if rule.scope_constraints.get('source_eligibility'))
    rule.route = '근거 없는 순위'
    assert not validate_rules(altered, [doc]).passed
