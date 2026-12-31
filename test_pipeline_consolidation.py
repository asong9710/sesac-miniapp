from notice_contracts import NoticeBundle, NoticeKey, RuleSourceSnapshot
from notice_repository import NoticeRepository


def test_aliases_resolve_only_explicit_identity(tmp_path):
    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    alias = NoticeKey('마이홈', 'lh-123')
    canonical = NoticeKey('LH', 'pan-123')

    assert repo.register_notice_alias(alias, canonical, evidence={'detail_url': 'https://apply.lh.or.kr/detail?panId=123'})
    assert repo.canonical_notice_key(alias) == canonical
    assert repo.canonical_notice_key(NoticeKey('마이홈', '다른공고')) == NoticeKey('마이홈', '다른공고')
    repo.close()



def test_conflicting_alias_is_rejected(tmp_path):
    import pytest
    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    alias = NoticeKey('마이홈', 'lh-123')
    repo.register_notice_alias(alias, NoticeKey('LH', 'pan-123'), evidence={'source': '공식 상세'})

    with pytest.raises(ValueError, match='다른 원본'):
        repo.register_notice_alias(alias, NoticeKey('LH', 'pan-999'), evidence={'source': '다른 상세'})
    repo.close()


def test_source_requires_current_bundle_version(tmp_path):
    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    key = NoticeKey('LH', '123')
    repo.save_bundle(NoticeBundle(key, 'v1', []))
    repo.save_rule_source(RuleSourceSnapshot(
        key=key, bundle_version='v1', engine='legacy', state='ready',
        evidence_version='e1', evaluator_version='legacy-1',
        legacy_source={'pdf_sha256': 'a' * 64, 'status': 'approved'},
    ))

    assert repo.get_rule_source(key, expected_version='v1').state == 'missing'
    assert repo.get_rule_source(key, expected_version='v2').state == 'missing'
    assert repo.get_rule_source(NoticeKey('LH', 'missing')).state == 'missing'
    repo.close()


def test_rental_pipeline_activates_only_agent_approved_rules(tmp_path, monkeypatch):
    from notice_contracts import Rule, RuleSet, Evidence, ValidationReport
    from notice_search_graph import SearchSteps, build_search_graph
    from datetime import date
    from eligibility import screen_source, type_result
    import rental_pipeline

    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    key = NoticeKey('LH', 'pipeline')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched'))
    rules = RuleSet(key, 'v1', [Rule('age', '청년', '일반', '전체', 'age', '<=', 39,
                                    '세', ['e1'], state='verified')],
                    {'e1': Evidence('a' * 64, 3, '만 39세 이하')})
    monkeypatch.setattr(rental_pipeline, 'resolve_notice_bundle', lambda notice, repo, **kwargs: repo.get_current_bundle(key))
    monkeypatch.setattr(rental_pipeline, 'prepare_documents', lambda bundle, repo: [])
    monkeypatch.setattr(rental_pipeline, 'get_or_extract_rules', lambda bundle, documents, repo, feedback=None: rules)
    monkeypatch.setattr(rental_pipeline, 'required_rental_fields', lambda *_: [])
    monkeypatch.setattr(rental_pipeline, 'validate_rules', lambda *args, **kwargs: ValidationReport(True))
    monkeypatch.setattr(rental_pipeline, 'build_rental_rules', lambda bundle, rules: rules)
    # 이 시험은 승인 공개 연결을 검증한다. 유형별 원문 커버리지는 별도 실제 PDF 시험의 책임이다.
    monkeypatch.setattr(rental_pipeline, 'build_rental_coverage',
                        lambda *_:{'program':'승인 연결 시험','publishable':True,'source_unresolved':[]})
    monkeypatch.setattr(rental_pipeline, 'review_rental_rules', lambda draft, facts, bundle: {'approved': True, 'issues': []})

    result = rental_pipeline.process_rental_notice({'provider': 'LH', 'notice_id': 'pipeline'}, repo)

    source = repo.get_rule_source(key, expected_version='v1')
    assert result['status'] == 'published'
    assert source.state == 'ready'
    assert source.approval_kind == 'agent_review'
    assert source.approval_id == repo.get_published(key)['analysis_id']

    notice = {'provider': 'LH', 'notice_id': 'pipeline', 'title': '청년매입임대', 'pages': []}
    graph = build_search_graph(SearchSteps(
        load_stored=lambda regions, today: ([notice], 'now'), fetch_live=lambda regions: ([], []),
        load_detail=lambda n: n, keep=lambda n, f, d: True, read_move=lambda n, s: None,
        select=lambda n, f, d: True, prepare=lambda n, s: None, screen=screen_source,
        type_result=type_result, finish=lambda n, p, result, rs: result,
        resolve=lambda n: __import__('rental_dispatch').resolve_rental_context(n, repo)))
    outcome = graph.invoke({'regions': ['서울'], 'filters': {}, 'today': date.today(), 'profile': {'age': 29}})
    result = outcome['reviews']['pipeline']
    assert result['status'] == '신청 가능성 있음'
    assert '3쪽' in result['checks'][0]['근거']
    repo.close()


def test_shared_document_preparation_parses_same_attachment_once(tmp_path, monkeypatch):
    import document_sources
    from notice_contracts import Attachment, NoticeBundle, NoticeKey

    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    data = b'%PDF-shared'
    digest = repo.save_bytes(data)
    key = NoticeKey('청약홈', 'shared')
    bundle = NoticeBundle(key, 'v1', [Attachment(digest, digest, 'notice', 'https://example.org/a.pdf')],
                          status='fetched', metadata={'main_sha256': digest})
    calls = []
    monkeypatch.setattr(document_sources, 'parse_attachment',
                        lambda data, notice_id, media_type, source_url: calls.append(notice_id) or {'pages': []})

    first = document_sources.prepare_documents(bundle, repo)
    second = document_sources.prepare_documents(bundle, repo)

    assert first == second
    assert calls == ['shared']
    repo.close()


def test_legacy_source_registration_requires_current_pdf_hash(tmp_path):
    import pytest
    from notice_contracts import NoticeBundle, NoticeKey
    from rental_dispatch import register_legacy_source

    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    key = NoticeKey('LH', '123')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched', metadata={'main_sha256': 'a' * 64}))
    notice = {'provider': 'LH', 'notice_id': '123'}

    with pytest.raises(ValueError, match='현재 원문'):
        register_legacy_source(notice, {'status': 'approved', 'pdf_sha256': 'b' * 64}, repo)
    repo.close()


def test_pending_snapshot_does_not_change_legacy_engine(tmp_path):
    from notice_contracts import NoticeBundle, NoticeKey, RuleSourceSnapshot
    from rental_dispatch import resolve_rental_context

    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    key = NoticeKey('LH', '123')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched'))
    repo.save_rule_source(RuleSourceSnapshot(key, 'v1', 'none', 'pending', issues=['검토 대기']))

    context = resolve_rental_context({'provider': 'LH', 'notice_id': '123'}, repo)

    assert context.engine == 'none'
    assert context.state == 'pending'
    repo.close()


def test_approved_normalized_rules_bypass_legacy_source_gate():
    from eligibility import compare, screen_source, type_result
    from notice_contracts import Evidence, NoticeKey, Rule, RuleSet, RuleSourceSnapshot

    key = NoticeKey('LH', '123')
    rules = RuleSet(key, 'v1', [Rule('income', '청년', '일반', '전체', 'monthly_income', '<=', 3_000_000,
                                     '원', ['e'], state='verified')],
                    {'e': Evidence('a' * 64, 4, '월평균소득 3,000,000원 이하')})
    snapshot = RuleSourceSnapshot(key, 'v1', 'normalized', 'ready', 'e1', 'rules-v1', rules)
    notice = {'provider': 'LH', 'notice_id': '123', 'title': '청년매입임대', 'pages': [],
              '_rule_source_context': snapshot}

    screened = screen_source(notice)
    result = type_result(notice, {'monthly': 200, 'home': '무주택'})

    assert screened['rules'].version == 'v1'
    assert result['status'] == '신청 가능성 있음'
    assert compare(notice, {'monthly': 200, 'home': '무주택'}, context=snapshot)['status'] == '신청 가능성 있음'



def test_shared_dispatch_selects_service_by_product(monkeypatch):
    import notice_processing
    seen = []
    monkeypatch.setattr('rental_pipeline.process_rental_notice', lambda notice, repo: seen.append('rental') or {'status': 'published'})
    monkeypatch.setattr('subscription_pipeline.process_notice', lambda notice, repo: seen.append('subscription') or {'status': 'published'})
    repo = object()

    assert notice_processing.process_notice({'notice_id': 'r1'}, repo, product='rental')['status'] == 'published'
    assert notice_processing.process_notice({'notice_id': 's1'}, repo, product='subscription')['status'] == 'published'
    assert seen == ['rental', 'subscription']


def test_processing_status_reads_persistent_current_version(tmp_path):
    from notice_processing import get_processing_status
    from notice_contracts import NoticeBundle, NoticeKey
    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    key = NoticeKey('LH', 'status')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched'))
    repo.mark_status(key, 'needs_review', version='v1')

    status = get_processing_status({'provider': 'LH', 'notice_id': 'status'}, repo)

    assert status['status'] == 'needs_review'
    assert status['version'] == 'v1'
    assert status['approval_id'] is None
    repo.close()


def test_legacy_approval_migration_preserves_attestation_and_is_idempotent(tmp_path):
    import sqlite3
    from scripts.migrate_notice_approvals import migrate_legacy_approvals
    from notice_contracts import NoticeBundle, NoticeKey

    registry = tmp_path / 'registry.sqlite'
    db = sqlite3.connect(registry)
    db.execute('CREATE TABLE notice_versions (pan_id TEXT, file_id TEXT, pdf_sha256 TEXT, status TEXT, title TEXT, rules_json TEXT)')
    import hashlib
    source_bytes = b'legacy source bytes'
    digest = hashlib.sha256(source_bytes).hexdigest()
    db.execute('INSERT INTO notice_versions VALUES (?,?,?,?,?,?)', ('123', '456', digest, 'approved', '청년임대', '[{"rank":1}]'))
    db.commit()
    db.close()
    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    repo.save_bytes(source_bytes)
    repo.save_bundle(NoticeBundle(NoticeKey('LH', '123'), 'v1', [], status='fetched', metadata={'main_sha256': digest}))

    preview = migrate_legacy_approvals(registry, repo)
    applied = migrate_legacy_approvals(registry, repo, apply=True)
    repeated = migrate_legacy_approvals(registry, repo, apply=True)

    assert preview['mappable'] == 1 and preview['held'] == 0
    assert applied['applied'] == 1
    assert repeated['already_migrated'] == 1
    snapshot = repo.rule_source_history(NoticeKey('LH', '123'))[0]
    assert snapshot['engine'] == 'legacy'
    assert snapshot['legacy_source']['rules_json'] == [{'rank': 1}]
    assert repo.get_rule_source(NoticeKey('LH', '123')).state == 'missing'
    repo.close()
