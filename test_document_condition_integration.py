"""실제 진위역 공고로 청약 서비스의 연속 표 보충 경로를 확인한다."""
import json
from pathlib import Path

import pytest

from notice_conditions import _payment_schedule_rules, _payment_schedule_rows, validate_rules
from notice_contracts import Attachment, NoticeBundle, NoticeKey, RuleSet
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
    assert len(report.verified_rule_ids) == 237
    assert report.issues == []
