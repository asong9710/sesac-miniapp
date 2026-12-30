"""임대 승인 규칙의 저장·재사용·정정 버전 격리를 확인한다."""
import json

import pytest

from notice_contracts import NoticeBundle, NoticeKey, Rule, RuleSet, Evidence, ValidationReport
from notice_repository import NoticeRepository
from rental_dispatch import review_rental_rules
import rental_pipeline


def test_rental_review_keeps_income_and_assets():
    key = NoticeKey('공공임대', 'review')
    rules = [Rule('income', '임대', '일반', '전체', 'monthly_income', '<=', 100, '원/월', ['e'], state='verified'),
             Rule('assets', '임대', '일반', '전체', 'assets', '<=', 200, '원', ['e'], state='verified')]
    facts = {'core_status': 'verified', 'verified_rules': rules,
             'evidence': {'e': Evidence('sha', 1, '소득 100원 자산 200원')}}
    draft = {'analysis_id': 'id', 'key': {'provider': key.provider, 'source_id': key.source_id},
             'bundle_version': 'v1', 'evidence_version': 'e1', 'policy_version': 'p1',
             'citations': ['e'], 'summary': '임대 원문 규칙', 'facts': facts}
    def reviewer(messages, **settings):
        payload = json.loads(messages[1]['content'])
        assert {rule['field'] for rule in payload['verified_rules']} == {'monthly_income', 'assets'}
        assert payload['evidence']['e']['quote'] == '소득 100원 자산 200원'
        return {'choices': [{'message': {'content': '{"approved":true,"issues":[]}'}}]}
    assert review_rental_rules(draft, facts, chat_func=reviewer)['approved']
    def broken(*_a, **_k):
        return {'choices': [{'message': {'content': '{"approved":"true","issues":[]}'}}]}
    assert not review_rental_rules(draft, facts, chat_func=broken)['approved']


def test_review_deduplicates_only_identical_evidence_and_keeps_identity():
    evidence = Evidence('sha', 1, '소득 100원 자산 200원')
    rules = [Rule('income', '임대', '공통', '전체', 'monthly_income', '<=', 100, '원', ['a'], state='verified'),
             Rule('assets', '임대', '공통', '전체', 'assets', '<=', 200, '원', ['b'], state='verified')]
    facts = {'core_status': 'verified', 'verified_rules': rules, 'evidence': {'a': evidence, 'b': evidence}}
    draft = {'analysis_id': 'review-identity', 'key': {'provider': '공공임대', 'source_id': 'dedup'},
             'bundle_version': 'v1', 'evidence_version': 'e1', 'policy_version': 'p1',
             'citations': ['a', 'b'], 'facts': facts}
    def review(messages, **settings):
        payload = json.loads(messages[1]['content'])
        assert len(payload['evidence']) == 1
        assert [rule['value'] for rule in payload['verified_rules']] == [100, 200]
        assert all(rule['evidence_ids'] == ['a'] for rule in payload['verified_rules'])
        return {'choices': [{'message': {'content': '{"approved":true,"issues":[]}'}}]}
    result = review_rental_rules(draft, facts, chat_func=review)
    assert result['approved'] and result['analysis_id'] == 'review-identity'
    assert rules[1].evidence_ids == ['b']


def test_rental_extraction_does_not_require_subscription_payment_table(monkeypatch):
    import notice_conditions
    key = NoticeKey('공공임대', 'rental-extraction-isolation')
    bundle = NoticeBundle(key, 'v1', [], facts={'title': '다자녀 전세임대'})
    text = '신청일 현재 무주택세대구성원으로서 총자산 34,500만원 이하'
    document = {'sha256': 'rental-extraction-sha', 'pages': [{'pdf_page': 1, 'text': text}],
                'chunks': [{'sources': [{'pdf_page': 1}], 'text': text}]}
    monkeypatch.setattr(notice_conditions, '_payment_schedule_rules',
                        lambda *_a: pytest.fail('임대 공고에 분양 납부표를 요구했습니다.'))
    def extract(messages, **settings):
        assert '이 공고는 공공임대입니다' in messages[0]['content']
        rules = [{'field': 'assets', 'value': 34500, 'unit': '만원', 'subject': '해당 세대',
                  'operator': '<=', 'quote': '총자산 34,500만원 이하', 'pdf_page': 1},
                 {'field': 'homeless', 'value': None, 'unit': '여부', 'subject': '본인',
                  'operator': 'required', 'quote': '무주택세대구성원', 'pdf_page': 1}]
        return {'choices': [{'message': {'content': json.dumps({'rules': rules}, ensure_ascii=False)}}]}
    monkeypatch.setattr(notice_conditions, 'chat', extract)
    rules = notice_conditions.extract_rules(bundle, [document])
    assert not rules.issues
    report = notice_conditions.validate_rules(rules, [document], required_fields=['assets', 'homeless'])
    assert report.passed


def test_published_cache_and_corrected_notice_isolation(tmp_path, monkeypatch):
    repo = NoticeRepository(tmp_path / 'service.sqlite')
    key = NoticeKey('공공임대', 'service')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched'))
    monkeypatch.setattr(rental_pipeline, 'resolve_notice_bundle', lambda *_a, **_k: repo.get_current_bundle(key))
    monkeypatch.setattr(rental_pipeline, 'prepare_documents', lambda *_a: [])
    rules = RuleSet(key, 'v1', [Rule('age', '임대', '공통', '전체', 'age', '<=', 39, '세', ['e'], state='verified')],
                    {'e': Evidence('sha', 1, '만 39세 이하')})
    monkeypatch.setattr(rental_pipeline, 'get_or_extract_rules', lambda *_a, **_k: rules)
    monkeypatch.setattr(rental_pipeline, 'validate_rules', lambda *_a, **_k: ValidationReport(True))
    monkeypatch.setattr(rental_pipeline, 'required_rental_fields', lambda *_a: [])
    monkeypatch.setattr(rental_pipeline, 'build_rental_rules', lambda _b, r: r)
    monkeypatch.setattr(rental_pipeline, 'build_rental_coverage',
                        lambda *_a: {'publishable': True, 'required_conditions': [],
                                     'verified_conditions': [], 'source_unresolved': [],
                                     'input_keys': [], 'program': '테스트',
                                     'contract_version': 'rental-coverage-1'})
    monkeypatch.setattr(rental_pipeline, 'review_rental_rules', lambda *_a: {'approved': True, 'issues': []})
    notice = {'notice_id': key.source_id, 'provider': key.provider}
    assert rental_pipeline.process_rental_notice(notice, repo)['status'] == 'published'
    assert repo.get_rule_source(key).state == 'ready'
    monkeypatch.setattr(rental_pipeline, 'prepare_documents', lambda *_a: pytest.fail('승인 캐시가 문서를 다시 준비했습니다.'))
    assert rental_pipeline.process_rental_notice(notice, repo)['cache_hit']
    # 같은 원문에서도 새 근거 버전의 초안이 생기면 과거 규칙 포인터를 숨긴다.
    previous = repo.get_published(key)
    repo.save_analysis({**previous, 'analysis_id': 'new-policy-draft', 'evidence_version': 'new-evidence'})
    assert repo.get_published(key) is None
    assert repo.get_rule_source(key).state != 'ready'
    repo.save_bundle(NoticeBundle(key, 'v2', [], status='fetched'))
    assert repo.get_published(key) is None
    assert repo.get_rule_source(key).state != 'ready'
    monkeypatch.setattr(rental_pipeline, 'prepare_documents', lambda *_a: [])
    monkeypatch.setattr(rental_pipeline, 'review_rental_rules', lambda *_a: {'approved': False, 'issues': ['정정 기준 확인 필요']})
    assert rental_pipeline.process_rental_notice(notice, repo)['status'] == 'held'
    assert repo.get_rule_source(key).state != 'ready'
    assert repo.get_published(key) is None
    repo.close()


def test_ambiguous_asset_amounts_never_choose_last_threshold():
    from rental_conditions import build_rental_rules, evaluate_rental
    from notice_contracts import Profile
    key = NoticeKey('공공임대', 'ambiguous-assets')
    bundle = NoticeBundle(key, 'v1', [], facts={'title': '다자녀 전세임대'})
    rules = RuleSet(key, 'v1', [Rule(str(amount), '임대', '공통', '전체', 'assets', '<=', amount,
                                   '원', ['e'], state='verified', subject='본인') for amount in (100, 200)])
    normalized = build_rental_rules(bundle, rules)
    for rule in normalized.rules:
        rule.missing_dependencies = []  # 이 검사는 필수 필드 유무가 아닌 금액 범위 충돌만 확인한다.
        assert '기본·완화 금액의 적용 대상 연결 확인 필요' in rule.exceptions
    result = evaluate_rental(Profile({'assets': 150}), normalized)
    assert result and all(item.state == 'unknown' for item in result)
