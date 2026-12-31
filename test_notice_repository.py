from dataclasses import asdict
from notice_contracts import NoticeKey, NoticeBundle
import importlib.util


def repository(tmp_path):
    assert importlib.util.find_spec('notice_repository'), '영속 저장 모듈 필요'
    from notice_repository import NoticeRepository
    return NoticeRepository(tmp_path / 'notices.sqlite')


def test_versions_survive_restart_and_hide_stale_publication(tmp_path):
    repo = repository(tmp_path)
    key = NoticeKey('청약홈', '1')
    bundle = NoticeBundle(key, 'v1', [], facts={'zero': 0, 'unknown': None})
    repo.save_bundle(bundle)
    draft = {'analysis_id': 'a1', 'key': asdict(key), 'bundle_version': 'v1',
             'evidence_version': 'e1', 'policy_version': '1', 'verdict': '판단 근거 부족'}
    repo.save_analysis(draft)
    review = dict(draft, approved=True, issues=[])
    repo.save_review(review)
    assert repo.publish_if_current(review)
    repo.close()
    repo = repository(tmp_path)
    assert repo.get_published(key)['analysis_id'] == 'a1'
    assert repo.get_current_bundle(key).facts == {'zero': 0, 'unknown': None}
    repo.save_bundle(NoticeBundle(key, 'v2', []))
    assert repo.get_published(key) is None
    assert not repo.publish_if_current(review)
    assert len(repo.history(key)) == 2


def test_review_is_immutable_and_retry_budget_persists(tmp_path):
    repo = repository(tmp_path)
    key = NoticeKey('청약홈', '1')
    repo.save_bundle(NoticeBundle(key, 'v1', []))
    assert [repo.reserve_revision(key, 'v1', 'e1') for _ in range(3)] == [True, True, False]
    repo.close()
    assert not repository(tmp_path).reserve_revision(key, 'v1', 'e1')


def test_provider_namespaces_do_not_collide(tmp_path):
    repo = repository(tmp_path)
    for provider in ('LH', '청약홈'):
        repo.save_bundle(NoticeBundle(NoticeKey(provider, '1'), provider, []))
    assert repo.get_current_bundle(NoticeKey('LH', '1')).version == 'LH'


def test_late_failure_cannot_hide_new_version(tmp_path):
    repo=repository(tmp_path);key=NoticeKey('청약홈','a')
    repo.save_bundle(NoticeBundle(key,'v1',[]))
    repo.save_bundle(NoticeBundle(key,'v2',[]))
    repo.mark_status(key,'needs_source',version='v1')
    assert repo._current(key)['status']=='discovered'


def test_attempt_budget_is_reserved_before_model_call_and_survives_crash(tmp_path):
    repo=repository(tmp_path);key=NoticeKey('청약홈','a')
    assert hasattr(repo,'reserve_attempt')
    assert repo.reserve_attempt(key,'v','e')
    repo.close()
    repo=repository(tmp_path)
    assert [repo.reserve_attempt(key,'v','e') for _ in range(3)]==[True,True,False]


def _approved_rental(repo, key, snapshot_id, analysis_id, evidence_version):
    from notice_contracts import RuleSourceSnapshot
    bundle = repo.get_current_bundle(key)
    draft = {'analysis_id': analysis_id, 'key': asdict(key), 'bundle_version': bundle.version,
             'evidence_version': evidence_version, 'policy_version': 'rental-1', 'citations': ['e'],
             'rental_rules': {'notice_key': asdict(key), 'version': bundle.version, 'rules': [], 'evidence': {}}}
    repo.save_analysis(draft)
    decision = {**draft, 'approved': True, 'issues': []}
    repo.save_review(decision)
    snapshot = RuleSourceSnapshot(key, bundle.version, 'normalized', 'ready', evidence_version,
                                  'rental-1', snapshot_id=snapshot_id, approval_id=analysis_id,
                                  approval_kind='agent_review', rules=draft['rental_rules'])
    return decision, snapshot


def test_same_bundle_can_publish_new_review(tmp_path):
    from notice_contracts import NoticeBundle, NoticeKey
    repo = repository(tmp_path)
    key = NoticeKey('LH', 'same')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched'))
    first, first_source = _approved_rental(repo, key, 's1', 'a1', 'e1')
    assert repo.publish_rental_rules(first, first_source)
    assert repo.get_rule_source(key).approval_id == 'a1'
    second, second_source = _approved_rental(repo, key, 's2', 'a2', 'e2')
    assert repo.publish_rental_rules(second, second_source)
    assert repo.get_rule_source(key).approval_id == 'a2'
    assert len(repo.rule_source_history(key)) == 2
    repo.close()


def test_ready_source_cannot_activate_without_review_publication(tmp_path):
    from notice_contracts import NoticeBundle, NoticeKey, RuleSourceSnapshot
    repo = repository(tmp_path)
    key = NoticeKey('LH', 'pending')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched'))
    repo.save_rule_source(RuleSourceSnapshot(key, 'v1', 'normalized', 'ready', 'e1', 'eval',
                                            snapshot_id='s1', approval_id='a1', approval_kind='agent_review'))

    assert repo.get_rule_source(key).state == 'missing'
    repo.close()


def test_cancelled_bundle_hides_active_rule_source(tmp_path):
    from notice_contracts import NoticeBundle, NoticeKey
    repo = repository(tmp_path)
    key = NoticeKey('LH', 'cancel')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched'))
    decision, snapshot = _approved_rental(repo, key, 's1', 'a1', 'e1')
    assert repo.publish_rental_rules(decision, snapshot)

    repo.mark_status(key, 'cancelled', version='v1')

    assert repo.get_rule_source(key).state == 'cancelled'
    repo.close()


def test_evidence_replacement_hides_old_rules(tmp_path):
    from notice_contracts import NoticeBundle, NoticeKey
    repo = repository(tmp_path)
    key = NoticeKey('LH', 'revised')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched'))
    decision, snapshot = _approved_rental(repo, key, 's1', 'a1', 'e1')
    assert repo.publish_rental_rules(decision, snapshot)
    repo.save_bundle(NoticeBundle(key, 'v2', [], status='fetched'))
    assert repo.get_rule_source(key).state == 'superseded'
    repo.close()


def test_postgres_reconnects_before_new_transaction_after_idle_disconnect(monkeypatch):
    import psycopg
    from contextlib import contextmanager
    from notice_repository import NoticeRepository
    events=[]
    class Connection:
        def __init__(self, broken=False): self.broken=broken
        def execute(self, sql, args=()):
            events.append(sql)
            if self.broken: raise psycopg.OperationalError('closed')
            return 'ok'
        def close(self): events.append('close')
        @contextmanager
        def transaction(self):
            events.append('begin')
            yield
            events.append('commit')
    repo=NoticeRepository.__new__(NoticeRepository)
    from threading import RLock
    repo.lock=RLock()
    repo.pg=True
    repo._in_transaction=False
    repo.db=Connection(broken=True)
    monkeypatch.setattr(repo,'_connect_postgres',lambda: Connection())
    with repo.transaction():
        assert repo.execute('UPDATE example SET value=?',(1,)) == 'ok'
    assert events == ['SELECT 1','close','begin','UPDATE example SET value=%s','commit']


def test_saved_file_is_not_sent_or_read_again(tmp_path, monkeypatch):
    from notice_repository import NoticeRepository
    repo = NoticeRepository(tmp_path / 'x.db')
    data = b'%PDF-' + bytes(range(256)) * 40
    digest = repo.save_bytes(data)
    sizes, execute = [], repo.execute

    def watched(sql, args=()):
        sizes.append((sql, sum(len(str(a)) for a in args)))
        return execute(sql, args)
    monkeypatch.setattr(repo, 'execute', watched)
    assert repo.save_bytes(data) == digest
    assert len(sizes) == 1 and 'length(payload)' in sizes[0][0] and sizes[0][1] == len(digest)
    assert repo.read_bytes(digest) == data


def test_damaged_saved_file_is_still_reported(tmp_path):
    import pytest
    from notice_repository import NoticeRepository
    repo = NoticeRepository(tmp_path / 'x.db')
    digest = repo.save_bytes(b'%PDF-original')
    repo.db.execute("UPDATE housing_records SET payload='{}' WHERE id=?", (digest,))
    repo.db.commit()
    with pytest.raises(ValueError):
        repo.save_bytes(b'%PDF-original')


def test_saved_size_is_exact_without_reading_the_file(tmp_path):
    from notice_repository import NoticeRepository
    repo = NoticeRepository(tmp_path / 'x.db')
    for size in (1, 2, 3, 4, 999, 1000, 1001):
        assert repo.saved_size(repo.save_bytes(b'x' * size)) == size
    assert repo.saved_size('없음') is None
