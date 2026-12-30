"""실제 자산표의 대상·기준일·금액 연결과 판정 경계를 확인한다."""
import json
from copy import deepcopy
from pathlib import Path

import pytest

from document_sources import parse_pdf
from document_condition_candidates import add_income_candidate_rules
from notice_conditions import validate_rules
from notice_contracts import NoticeBundle, NoticeKey, RuleSet, Profile
from rental_asset_scopes import asset_scope_candidates, add_asset_scope_rules
from rental_conditions import evaluate_rental


@pytest.fixture(scope='module')
def sample():
    root = Path(__file__).parent
    gold = json.loads((root / 'data/goldens/rental_asset_scope_reference.json').read_text())
    doc = parse_pdf((root / 'data/notice_sources' / (gold['pdf_sha256'] + '.pdf')).read_bytes(), 'asset-qa')
    key = NoticeKey('공공임대', 'asset-qa')
    bundle = NoticeBundle(key, 'v1', [], facts={'title': gold['title']})
    return gold, doc, bundle


def test_amounts_scopes_and_dates_equal_pdf_gold(sample):
    gold, doc, bundle = sample
    candidates = asset_scope_candidates(doc)
    assert len(candidates) == 6
    for expected in gold['choices']:
        for field in ('assets', 'car_value'):
            item = next(item for item in candidates if item['field'] == field
                        and item['asset_birth_scope']['choice'] == expected['choice'])
            assert item['value'] == expected[field]
            assert item['asset_birth_scope']['cutoff_date'] == gold['cutoff_date']
            assert item['asset_birth_scope']['bonus_pp'] == expected['bonus_pp']
    rules = add_asset_scope_rules(bundle, [doc], RuleSet(bundle.key, bundle.version, []))
    assert validate_rules(rules, [doc], required_fields=['assets', 'car_value']).passed


@pytest.mark.parametrize('choice', ['없음', '1명', '2명 이상'])
@pytest.mark.parametrize('field', ['assets', 'car_value'])
def test_exact_threshold_passes_one_won_above_fails(sample, choice, field):
    gold, doc, bundle = sample
    expected = next(row for row in gold['choices'] if row['choice'] == choice)[field]
    rules = add_asset_scope_rules(bundle, [doc], RuleSet(bundle.key, bundle.version, []))
    rules.rules = [rule for rule in rules.rules if rule.field == field]
    assert validate_rules(rules, [doc]).passed
    for amount, status in [(expected, 'satisfied'), (expected + 1, 'not_satisfied')]:
        out = evaluate_rental(Profile({'recent_children': choice, '세대.' + field: amount}), rules)
        assert len(out) == 1 and out[0].state == status


def test_asset_scope_is_combined_with_each_income_route(sample):
    _, doc, bundle = sample
    rules = add_income_candidate_rules(bundle, [doc], RuleSet(bundle.key, bundle.version, []))
    rules = add_asset_scope_rules(bundle, [doc], rules)
    assert validate_rules(rules, [doc]).passed
    # 3억6천만원은 기본 한도보다 크고 1자녀 완화 한도보다 작다.
    base = {'household': 3, 'household_known': True, 'newborn': '예', 'family_benefit': '해당 없음',
            '세대.monthly_income': 4000000, '세대.assets': 360000000, '세대.car_value': 0}
    for choice, status in [('없음', 'not_satisfied'), ('1명', 'satisfied'), ('2명 이상', 'satisfied'), ('모름', 'unknown')]:
        out = evaluate_rental(Profile({**base, 'recent_children': choice}), rules)
        assert len(out) == 2 and all(item.state == status for item in out)
    # 신생아 여부를 자산 가산 인원으로 추정해서는 안 된다.
    assert all(item.state == 'unknown' for item in evaluate_rental(Profile(base), rules))


def test_changed_cutoff_and_wrong_amount_cannot_verify(sample):
    _, doc, bundle = sample
    for fault in ('date', 'amount'):
        rules = add_asset_scope_rules(bundle, [doc], RuleSet(bundle.key, bundle.version, []))
        if fault == 'date':
            rules.rules[0].scope_constraints['asset_birth_scope']['cutoff_date'] = '2024-03-28'
        else:
            rules.rules[0].value += 1
        assert not validate_rules(rules, [doc]).passed


def test_incomplete_header_keeps_existing_review_required(sample):
    _, doc, _ = sample
    changed = deepcopy(doc)
    for chunk in changed['chunks']:
        for table in chunk.get('tables') or []:
            table['text'] = str(table.get('text') or '').replace('1인 (+10%p)', '확인되지 않은 열')
            table['rows'] = [[str(cell or '').replace('1인 (+10%p)', '확인되지 않은 열') for cell in row]
                             for row in table.get('rows') or []]
    assert not asset_scope_candidates(changed)
