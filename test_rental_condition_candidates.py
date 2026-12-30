"""실제 공공임대 소득표 후보가 임대 검토 초안에 전달되는지 확인한다."""
import json
from pathlib import Path

import pytest

from document_sources import parse_pdf
from notice_contracts import NoticeBundle, NoticeKey, RuleSet, ValidationReport, Profile
from document_condition_candidates import income_candidate_review_context

ROOT = Path(__file__).resolve().parent
GOLD_PATH = ROOT / 'data/goldens/notice_condition_reference.json'


def _lease_fixture():
    if not GOLD_PATH.exists():
        pytest.skip('로컬 공공임대 평가 정답이 없습니다.')
    gold = json.loads(GOLD_PATH.read_text())
    source = gold['documents']['lease1']
    path = ROOT / source['path']
    if not path.exists():
        pytest.skip('로컬 공공임대 평가 PDF가 없습니다.')
    document = parse_pdf(path.read_bytes(), 'lease1')
    return gold, source, document


def test_rental_pipeline_sends_income_table_candidates_to_reviewer(monkeypatch):
    import rental_pipeline

    gold, source, document = _lease_fixture()
    key = NoticeKey('공공임대', 'lease1')
    bundle = NoticeBundle(key, source['document_sha256'], [], status='fetched',
                          facts={'title': source['title']})
    captured = {}

    class Repo:
        def get_published(self, _key):
            return None

        def reserve_attempt(self, *_args):
            return True

        def save_analysis(self, draft):
            captured['draft'] = draft

        def save_review(self, decision):
            captured['decision'] = decision

        def publish_rental_rules(self, decision, snapshot):
            captured['snapshot'] = snapshot
            return True

    monkeypatch.setattr(rental_pipeline, 'resolve_notice_bundle', lambda *_a, **_k: bundle)
    monkeypatch.setattr(rental_pipeline, 'prepare_documents', lambda *_a: [document])
    rules = RuleSet(key, bundle.version, [])
    monkeypatch.setattr(rental_pipeline, 'get_or_extract_rules', lambda *_a, **_k: rules)
    monkeypatch.setattr(rental_pipeline, 'validate_rules', lambda *_a, **_k: ValidationReport(True))
    monkeypatch.setattr(rental_pipeline, 'build_rental_rules', lambda _bundle, value: value)

    def approve(draft, _facts, _bundle):
        crosscheck = draft['facts']['income_candidate_crosscheck']
        assert crosscheck['candidate_count'] == 14
        assert crosscheck['existing_rule_matches'] == 14
        assert crosscheck['unmatched_count'] == 0
        assert all(item['quote'] and item['pdf_page'] for item in crosscheck['candidates'])
        captured['crosscheck'] = crosscheck
        return {**{name: draft[name] for name in ('analysis_id', 'key', 'bundle_version',
                                                    'evidence_version', 'policy_version')},
                'approved': True, 'issues': []}

    monkeypatch.setattr(rental_pipeline, 'review_rental_rules', approve)
    outcome = rental_pipeline.process_rental_notice(
        {'provider': '공공임대', 'notice_id': 'lease1', 'title': source['title']}, Repo())

    assert outcome['status'] == 'published'
    assert captured['crosscheck']['candidate_count'] == 14


def test_income_crosscheck_records_existing_rule_coverage():
    _gold, _source, document = _lease_fixture()
    context = income_candidate_review_context([document], RuleSet(NoticeKey('공공임대', 'lease1'), 'v', []))

    assert context['mode'] == 'review_only'
    assert context['candidate_count'] == 14
    assert context['existing_rule_matches'] == 0
    assert context['unmatched_count'] == 14


def test_verified_income_candidates_apply_only_to_the_matching_household_and_band():
    from document_condition_candidates import add_income_candidate_rules
    from notice_conditions import validate_rules
    from rental_conditions import evaluate_rental, profile_values

    gold, source, document = _lease_fixture()
    key = NoticeKey('공공임대', 'lease1')
    bundle = NoticeBundle(key, source['document_sha256'], [], facts={'title': source['title']})
    rules = add_income_candidate_rules(bundle, [document], RuleSet(key, bundle.version, []))
    report = validate_rules(rules, [document], required_fields=['monthly_income'])
    assert report.passed is True
    assert len(report.verified_rule_ids) == 14

    ordinary = Profile(profile_values({'household': 2, 'household_known': True,
                                       'family_members': 2, 'both_earn': '아니요',
                                       'household_monthly': 400}))
    ordinary_result = evaluate_rental(ordinary, rules)
    assert len(ordinary_result) == 1
    assert ordinary_result[0].state == 'satisfied'
    assert '2인 가구 · 기본 소득 기준' in ordinary_result[0].route

    dual = Profile(profile_values({'household': 2, 'household_known': True,
                                   'family_members': 2, 'both_earn': '예',
                                   'household_monthly': 500}))
    dual_result = evaluate_rental(dual, rules)
    assert len(dual_result) == 1
    assert dual_result[0].state == 'satisfied'
    assert '맞벌이 소득 기준' in dual_result[0].route

    unknown_band = Profile(profile_values({'household': 2, 'household_known': True,
                                           'family_members': 2, 'household_monthly': 400}))
    unknown_result = evaluate_rental(unknown_band, rules)
    assert len(unknown_result) == 2
    assert all(item.state == 'unknown' and '맞벌이 여부' in item.missing_inputs
               for item in unknown_result)
