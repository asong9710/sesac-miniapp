"""기존 예약·화면·운영 진입점에서 공고별 도메인 파이프라인을 선택한다."""


def process_notice(notice, repo, *, product, supplied_attachments=None):
    if product == 'rental':
        from rental_pipeline import process_rental_notice
        return (process_rental_notice(notice, repo, supplied_attachments=supplied_attachments)
                if supplied_attachments else process_rental_notice(notice, repo))
    if product == 'subscription':
        from subscription_pipeline import process_notice as process_subscription_notice
        return process_subscription_notice(notice, repo)
    raise ValueError('지원하지 않는 공고 종류입니다.')


def get_processing_status(notice, repo):
    """화면과 운영자가 같은 저장소 상태·승인 ID를 읽는다."""
    from notice_contracts import NoticeKey
    key = NoticeKey(str(notice.get('provider') or notice.get('organization') or ''),
                    str(notice.get('notice_id') or ''))
    if not key.provider or not key.source_id:
        return {'status': 'missing', 'reason': '공고 식별자가 없습니다.'}
    current = next((row for row in repo.current_list()
                    if row['provider'] == key.provider and row['source_id'] == key.source_id), None)
    if not current:
        return {'status': 'discovered', 'version': None, 'approval_id': None, 'reason': ''}
    published = repo.get_published(key)
    history = repo.analysis_history(key)
    latest = history[-1] if history else None
    return {'status': current['status'], 'version': current['version'],
            'evidence_version': current.get('evidence_version'),
            'approval_id': published.get('analysis_id') if published else None,
            'reason': ((latest or {}).get('review') or {}).get('issues', []),
            'attempts': len(history)}
