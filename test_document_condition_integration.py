"""실제 진위역 공고로 청약 서비스의 연속 표 보충 경로를 확인한다."""
import json
from pathlib import Path

import pytest

from notice_conditions import _payment_schedule_rules, _payment_schedule_rows, validate_rules
from notice_contracts import Attachment, NoticeBundle, NoticeKey, RuleSet, ValidationReport
from notice_repository import NoticeRepository

ROOT = Path(__file__).resolve().parent
GOLD_PATH = ROOT / 'data/goldens/jinwi_payment_expansion.json'


def _source():
    if not GOLD_PATH.exists():
        pytest.skip('로컬 평가 정답이 없어 실제 공고 통합 검증을 건너뜁니다.')
    gold = json.loads(GOLD_PATH.read_text())
    pdf_path = ROOT / 'data/notice_sources' / f"{gold['source_sha256']}.pdf"
    if not pdf_path.exists():
        pytest.skip('로컬 평가 PDF가 없어 실제 공고 통합 검증을 건너뜁니다.')
    return gold, pdf_path.read_bytes()


def test_continuation_table_enters_subscription_service_and_validator(tmp_path, monkeypatch):
    gold, source_pdf = _source()
    key = NoticeKey('청약홈', gold['notice_id'])
    repo = NoticeRepository(tmp_path / 'condition-integration.sqlite')
    digest = repo.save_bytes(source_pdf)
    attachment = Attachment(digest, digest, 'notice', '', 'application/pdf', '진위역 모집공고')
    bundle = NoticeBundle(key, gold['source_sha256'], [attachment], status='fetched',
                          metadata={'main_sha256': digest})
    repo.save_bundle(bundle)

    def extract_from_existing_service(bundle, documents, _repo):
        rules, evidence, _rows, issues = _payment_schedule_rules(bundle, documents[0])
        return RuleSet(bundle.key, bundle.version, rules, evidence, issues)

    import subscription_pipeline
    monkeypatch.setattr(subscription_pipeline, 'get_or_extract_rules', extract_from_existing_service)
    documents, rules = subscription_pipeline.verified_documents(bundle, repo)
    document = documents[0]
    rows, found_table = _payment_schedule_rows(document)
    assert found_table is True
    assert sum(row['page'] == 8 for row in rows) == 22

    report = validate_rules(rules, documents, required_fields=['payment_amount'])

    assert len([rule for rule in rules.rules if rule.field == 'price']) == 26
    assert report.passed is True
    # 단지 주요정보 상자에서 분양가상한제(미적용)도 읽어 규칙이 하나 늘었습니다.
    assert len(report.verified_rule_ids) == 238
    assert report.issues == []


def test_actual_subscription_pipeline_persists_approved_analysis(tmp_path, monkeypatch):
    import subscription_pipeline

    gold, source_pdf = _source()
    key = NoticeKey('청약홈', gold['notice_id'])
    repo = NoticeRepository(tmp_path / 'published-integration.sqlite')
    digest = repo.save_bytes(source_pdf)
    attachment = Attachment(digest, digest, 'notice', '', 'application/pdf', '진위역 모집공고')
    bundle = NoticeBundle(key, gold['source_sha256'], [attachment], status='fetched',
                          facts={'notice_id': gold['notice_id'], 'provider': '청약홈',
                                 'name': '진위역 서희스타힐스 더 파크뷰'},
                          metadata={'main_sha256': digest})
    repo.save_bundle(bundle)

    def rules_from_service(bundle, documents, _repo):
        rules, evidence, _rows, issues = _payment_schedule_rules(bundle, documents[0])
        return RuleSet(bundle.key, bundle.version, rules, evidence, issues)

    monkeypatch.setattr(subscription_pipeline, 'get_or_extract_rules', rules_from_service)
    monkeypatch.setattr(subscription_pipeline, 'fetch_house_types', lambda _notice: [])
    monkeypatch.setattr(subscription_pipeline, 'review_source_corrections', lambda *_a, **_k: [])
    monkeypatch.setattr(subscription_pipeline, 'validate_rules', lambda *_a, **_k: ValidationReport(True))
    monkeypatch.setattr(subscription_pipeline, 'build_subscription_facts',
                        lambda *_a, **_k: {'core_status': 'verified', 'evidence': {}, 'evidence_ids': []})
    monkeypatch.setattr(subscription_pipeline, 'build_cash_scenarios', lambda _facts: [])
    monkeypatch.setattr(subscription_pipeline, 'fetch_market_context', lambda *_a: {'status': 'needs_source'})
    monkeypatch.setattr(subscription_pipeline, 'build_location_context', lambda *_a: {'status': 'needs_source'})
    monkeypatch.setattr(subscription_pipeline, 'expert_report', lambda *_a: {'status': 'needs_source'})
    monkeypatch.setattr(subscription_pipeline, 'draft_analysis',
                        lambda *_a, **_k: {'summary': '통합 테스트 분석', 'publishable': True})

    def approve(draft, _bundle, **_kwargs):
        return {**{name: draft[name] for name in ('analysis_id', 'key', 'bundle_version',
                                                    'evidence_version', 'policy_version')},
                'approved': True, 'issues': []}

    monkeypatch.setattr(subscription_pipeline, 'review_draft', approve)
    result = subscription_pipeline.prepare_analysis(key, repo)

    assert result['status'] == 'published'
    published = repo.get_published(key)
    assert published and published['summary'] == '통합 테스트 분석'
    review = repo.get_record('review', published['analysis_id'])
    assert review and review['approved'] is True
