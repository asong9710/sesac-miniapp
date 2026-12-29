from notice_repository import NoticeRepository


def test_expired_worker_cannot_finish_or_renew(tmp_path):
    repo = NoticeRepository(tmp_path / 'jobs.sqlite')
    old = repo.acquire_job('job', {'version': 'v1'}, lease_seconds=0)
    new = repo.acquire_job('job', {'version': 'v1'}, lease_seconds=60)

    assert old and new and old['owner_token'] != new['owner_token']
    assert repo.finish_owned_job(old) is False
    assert repo.renew_job(old) is False
    assert repo.finish_owned_job(new) is True
    repo.close()


def test_only_one_connection_owns_live_job(tmp_path):
    first = NoticeRepository(tmp_path / 'jobs.sqlite')
    second = NoticeRepository(tmp_path / 'jobs.sqlite')

    owner = first.acquire_job('job', {'version': 'v1'}, lease_seconds=60)
    duplicate = second.acquire_job('job', {'version': 'v1'}, lease_seconds=60)

    assert owner is not None
    assert duplicate is None
    assert first.finish_owned_job(owner) is True
    first.close()
    second.close()


def test_expired_owner_cannot_publish_rental_rules(tmp_path):
    from notice_contracts import NoticeBundle, NoticeKey
    repo = NoticeRepository(tmp_path / 'jobs.sqlite')
    key = NoticeKey('LH', 'job-publish')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched'))
    draft = {'analysis_id': 'a1', 'key': {'provider': 'LH', 'source_id': 'job-publish'},
             'bundle_version': 'v1', 'evidence_version': 'e1', 'policy_version': 'rental-1',
             'rental_rules': {'notice_key': {'provider': 'LH', 'source_id': 'job-publish'}, 'version': 'v1', 'rules': [], 'evidence': {}}}
    repo.save_analysis(draft)
    decision = {**draft, 'approved': True, 'issues': []}
    repo.save_review(decision)
    from notice_contracts import RuleSourceSnapshot
    snapshot = RuleSourceSnapshot(key, 'v1', 'normalized', 'ready', 'e1', 'rental-1',
                                  approval_id='a1', approval_kind='agent_review')
    expired = repo.acquire_job('job', {}, lease_seconds=0)
    owner = repo.acquire_job('job', {}, lease_seconds=60)

    assert not repo.publish_rental_rules(decision, snapshot, lease=expired)
    assert repo.get_rule_source(key).state == 'missing'
    assert repo.finish_owned_job(owner)
    repo.close()


def test_failed_attempt_release_requires_current_owner(tmp_path):
    from notice_repository import NoticeRepository
    from notice_contracts import NoticeKey
    repo=NoticeRepository(tmp_path/'failed-attempt.db')
    key=NoticeKey('청약홈','failure')
    old=repo.acquire_job('job',{},lease_seconds=-1)
    owner=repo.acquire_job('job',{})
    assert repo.reserve_attempt(key,'v','e')
    assert not repo.release_failed_attempt(key,'v','e',old)
    assert repo.release_failed_attempt(key,'v','e',owner)
    assert not repo.release_failed_attempt(key,'v','e',owner)
    repo.close()
