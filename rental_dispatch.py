"""기존 임대 판정과 버전별 승인 규칙 사이의 명시적 선택 경계."""
from notice_contracts import NoticeKey, RuleSourceSnapshot
from notice_repository import fingerprint


def _notice_key(notice, repo):
    key = NoticeKey(str(notice.get('provider') or notice.get('organization') or '공공임대'),
                    str(notice.get('notice_id') or ''))
    return repo.canonical_notice_key(key)


def resolve_rental_context(notice: dict, repo) -> RuleSourceSnapshot:
    """현재 저장 버전의 명시적 판정 출처를 읽는다. 이 함수는 상태를 만들거나 수정하지 않는다."""
    key = _notice_key(notice, repo)
    if not key.source_id:
        return RuleSourceSnapshot(key, '', 'none', 'missing', issues=['공고 식별자가 없습니다.'])
    bundle = repo.get_current_bundle(key)
    if bundle is None:
        return RuleSourceSnapshot(key, '', 'none', 'missing', issues=['공고 원문 묶음이 없습니다.'])
    return repo.get_rule_source(key, expected_version=bundle.version)


def register_legacy_source(notice: dict, verification: dict, repo) -> RuleSourceSnapshot:
    """기존 LH 표 검증을 동일한 현재 PDF 묶음의 legacy 엔진 증빙으로 등록한다."""
    if verification.get('status') != 'approved':
        raise ValueError('승인된 기존 검증만 등록할 수 있습니다.')
    key = _notice_key(notice, repo)
    bundle = repo.get_current_bundle(key)
    if bundle is None:
        raise ValueError('현재 원문 묶음이 없습니다.')
    source = verification.get('source') or verification
    digest = source.get('pdf_sha256') or source.get('sha256')
    allowed = {bundle.metadata.get('main_sha256'), *(a.sha256 for a in bundle.attachments)} - {None, ''}
    if not digest or digest not in allowed:
        raise ValueError('기존 승인의 PDF가 현재 원문과 일치하지 않습니다.')
    legacy_source = {'status': 'approved', 'pdf_sha256': digest,
                     'registry_source': source.get('notice_id') or source.get('pan_id') or key.source_id,
                     'verification_scope': source.get('verification_scope') or '기존 LH 자격표 검증'}
    snapshot = RuleSourceSnapshot(key, bundle.version, 'legacy', 'ready',
                                  fingerprint(legacy_source), 'legacy-registry-v1',
                                  legacy_source=legacy_source)
    repo.save_rule_source(snapshot)
    return snapshot


def review_rental_rules(draft: dict, facts: dict, bundle=None) -> dict:
    """공공임대 규칙 초안도 공통 버전·근거 검사를 거쳐 독립 검토한다."""
    from notice_publication import review_draft
    from notice_contracts import NoticeBundle, NoticeKey

    key = NoticeKey(**draft['key'])
    bundle = bundle or NoticeBundle(key, draft['bundle_version'], [], status='fetched', facts=facts)
    return review_draft(draft, bundle)
