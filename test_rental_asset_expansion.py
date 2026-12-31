"""추가 실제 공고 형식의 자산 범위·페이지·각주와 판정 경계를 확인한다."""
import json
from pathlib import Path

import pytest

from document_sources import parse_pdf
from notice_contracts import NoticeBundle, NoticeKey, RuleSet, Profile
from notice_conditions import validate_rules
from rental_asset_scopes import add_asset_scope_rules, asset_scope_candidates
from rental_conditions import evaluate_rental

ROOT = Path(__file__).parent
SPECS = json.loads((ROOT / 'data/goldens/rental_asset_scope_expansion.json').read_text())['documents']


@pytest.fixture(scope='module', params=SPECS, ids=['일반매입_중첩연속표', '신혼전세II_자산단독'])
def sample(request):
    spec = request.param
    pdf = ROOT / 'data/notice_sources' / (spec['pdf_sha256'] + '.pdf')
    doc = parse_pdf(pdf.read_bytes(), 'expansion')
    assert doc['sha256'] == spec['pdf_sha256']
    bundle = NoticeBundle(NoticeKey('공공임대', spec['pdf_sha256'][:8]), doc['sha256'], [])
    return spec, doc, bundle


def test_new_formats_match_manually_labeled_pdf(sample):
    spec, doc, bundle = sample
    candidates = asset_scope_candidates(doc)
    expected_count = sum(len(set(row) - {'choice'}) for row in spec['choices'])
    assert len(candidates) == expected_count
    for expected in spec['choices']:
        for field in set(expected) - {'choice'}:
            item = next(item for item in candidates if item['field'] == field
                        and item['asset_birth_scope']['choice'] == expected['choice'])
            assert item['value'] == expected[field]
            assert item['pdf_page'] == spec['pdf_page']
            scope = item['asset_birth_scope']
            for name in ('cutoff_date', 'reference_event', 'base_percent'):
                assert scope[name] == spec[name]
    rules = add_asset_scope_rules(bundle, [doc], RuleSet(bundle.key, bundle.version, []))
    assert validate_rules(rules, [doc]).passed


def test_new_formats_keep_exact_amounts_and_unknown_inputs(sample):
    spec, doc, bundle = sample
    rules = add_asset_scope_rules(bundle, [doc], RuleSet(bundle.key, bundle.version, []))
    assert validate_rules(rules, [doc]).passed
    for row in spec['choices']:
        for field in set(row) - {'choice'}:
            subset = RuleSet(bundle.key, bundle.version, [r for r in rules.rules if r.field == field], rules.evidence)
            for delta, status in [(0, 'satisfied'), (1, 'not_satisfied')]:
                result = evaluate_rental(Profile({'recent_children': row['choice'], '세대.' + field: row[field] + delta}), subset)
                assert len(result) == 1 and result[0].state == status
    unknown = evaluate_rental(Profile({'세대.assets': 280000000, '세대.car_value': 0}), rules)
    assert unknown and all(item.state == 'unknown' for item in unknown)
    if spec['base_percent'] == 105:
        assert not any(rule.field == 'car_value' for rule in rules.rules)


@pytest.mark.parametrize('fault', ['reference_event', 'base_percent', 'scope_page'])
def test_source_metadata_cannot_be_changed(sample, fault):
    _, doc, bundle = sample
    rules = add_asset_scope_rules(bundle, [doc], RuleSet(bundle.key, bundle.version, []))
    scope = rules.rules[0].scope_constraints['asset_birth_scope']
    if fault == 'scope_page':
        from dataclasses import replace
        identity = rules.rules[0].evidence_ids[0]
        rules.evidence[identity] = replace(rules.evidence[identity], scope_page=99)
    else:
        scope[fault] = '계약일' if fault == 'reference_event' else 999
    assert not validate_rules(rules, [doc]).passed
