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


def test_analysis_history_reads_only_this_notice_and_not_the_body(tmp_path, monkeypatch):
    repo, keys = repository(tmp_path), [NoticeKey('LH', '1'), NoticeKey('LH', '11'), NoticeKey('SH', '1')]
    for key in keys:
        repo.save_bundle(NoticeBundle(key, 'v', []))
        for name in ('a', 'b'):
            draft = {'analysis_id': f'{key.provider}{key.source_id}{name}', 'key': asdict(key), 'bundle_version': 'v',
                     'evidence_version': name, 'policy_version': '1', 'body': '본문\x00' * 1000}
            repo.save_record('analysis', draft['analysis_id'], draft)
    repo.save_record('review', 'LH1b', {'approved': True})
    seen, execute = [], repo.execute

    def watched(sql, args=()):
        if "kind='analysis'" not in sql:
            return execute(sql, args)
        rows = execute(sql, args).fetchall()
        seen.extend(len(str(value)) for row in rows for value in tuple(row))

        class Rows:
            def fetchall(self): return rows
        return Rows()
    monkeypatch.setattr(repo, 'execute', watched)
    history = repo.analysis_history(keys[0])
    assert [(h['analysis_id'], h['bundle_version'], h['evidence_version'], h['review']) for h in history] == [
        ('LH1a', 'v', 'a', None), ('LH1b', 'v', 'b', {'approved': True})]
    assert sum(seen) < 1000


def postgres_double(monkeypatch, stored):
    """Postgres 처럼 보이는 가짜 연결. 실제로 보낸 조회만 셉니다."""
    import notice_repository
    from types import SimpleNamespace
    asked = []

    def run(sql, args=()):
        asked.append(args)
        text = stored.get(tuple(args))
        return SimpleNamespace(fetchone=lambda: {'payload': text} if text else None)
    monkeypatch.setattr(notice_repository, '_remembered', notice_repository._Remembered(1000))
    repo = object.__new__(notice_repository.NoticeRepository)
    repo.pg, repo._dsn, repo._in_transaction, repo.execute = True, 'db', False, run
    return repo, asked


def test_published_analysis_is_received_once(monkeypatch):
    repo, asked = postgres_double(monkeypatch, {('analysis', 'a'): '{"rating": 3}', ('source', 's'): '{"base64": ""}'})
    first = repo.get_record('analysis', 'a')
    first['rating'] = 5                                   # 부른 쪽이 고쳐도
    assert repo.get_record('analysis', 'a') == {'rating': 3} and len(asked) == 1
    repo.get_record('source', 's'), repo.get_record('source', 's')
    assert len(asked) == 3                                # 큰 원본 파일은 기억하지 않음


def test_missing_or_unconfirmed_record_is_asked_again(monkeypatch):
    stored = {}
    repo, asked = postgres_double(monkeypatch, stored)
    assert repo.get_record('review', 'a') is None
    stored[('review', 'a')] = '{"approved": true}'
    repo._in_transaction = True
    repo.get_record('review', 'a')
    repo._in_transaction = False
    assert repo.get_record('review', 'a') == {'approved': True} and len(asked) == 3


def test_remembered_records_stay_within_the_limit():
    from notice_repository import _Remembered
    memory = _Remembered(10)
    memory.put('a', 'x' * 4), memory.put('b', 'x' * 4)
    memory.get('a')
    memory.put('c', 'x' * 4)
    assert memory.get('b') is None and memory.get('a') and memory.get('c') and memory.size == 8
    memory.put('d', 'x' * 11)
    assert memory.size == 0 and not memory.items
