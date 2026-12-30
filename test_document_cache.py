from notice_contracts import Attachment, NoticeBundle, NoticeKey
from notice_repository import NoticeRepository


def test_same_content_has_current_notice_source_binding(tmp_path, monkeypatch):
    import document_sources

    repo = NoticeRepository(tmp_path / 'notices.sqlite')
    digest = repo.save_bytes(b'%PDF-same-source')
    parsed = []
    monkeypatch.setattr(document_sources, 'parse_attachment',
                        lambda data, notice_id, media_type, source_url: parsed.append(notice_id) or
                        {'sha256': digest, 'notice_id': notice_id, 'source_url': source_url, 'pages': [], 'chunks': []})
    first = NoticeBundle(NoticeKey('LH', 'a'), 'v1', [Attachment(digest, digest, 'notice', 'https://x/a.pdf')],
                         status='fetched', metadata={'main_sha256': digest})
    second = NoticeBundle(NoticeKey('LH', 'b'), 'v2', [Attachment(digest, digest, 'notice', 'https://y/b.pdf')],
                          status='fetched', metadata={'main_sha256': digest})

    a = document_sources.prepare_documents(first, repo)[0]
    b = document_sources.prepare_documents(second, repo)[0]

    assert parsed == ['a']
    assert a['notice_id'] == 'a' and a['source_url'] == 'https://x/a.pdf'
    assert b['notice_id'] == 'b' and b['source_url'] == 'https://y/b.pdf'
    repo.close()


def test_extracted_rules_persist_and_feedback_isolated(tmp_path, monkeypatch):
    import notice_conditions
    from notice_contracts import Rule, RuleSet

    repo = NoticeRepository(tmp_path / 'rules.sqlite')
    key = NoticeKey('LH', 'rules')
    bundle = NoticeBundle(key, 'v1', [], status='fetched')
    documents = [{'sha256': 'a' * 64, 'source_url': 'https://source/a.pdf'}]
    calls = []
    monkeypatch.setattr(notice_conditions, 'extract_rules', lambda b, d, feedback=None: calls.append(feedback) or
                        RuleSet(key, 'v1', [Rule('r', '청년', '일반', '전체', 'age', '<=', len(calls), '세')]))

    first = notice_conditions.get_or_extract_rules(bundle, documents, repo)
    repo.close()
    repo = NoticeRepository(tmp_path / 'rules.sqlite')
    cached = notice_conditions.get_or_extract_rules(bundle, documents, repo)
    revised = notice_conditions.get_or_extract_rules(bundle, documents, repo, feedback=['수정 요청'])

    assert len(calls) == 2
    assert cached.rules[0].value == 1
    assert revised.rules[0].value == 2
    repo.close()
