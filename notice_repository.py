"""공고 원문·분석·승인 이력을 보존하는 SQLite/PostgreSQL 저장소."""
from __future__ import annotations
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from threading import RLock
import base64
import json
import os
import sqlite3
import time
from uuid import uuid4

from notice_contracts import NoticeKey, NoticeBundle, Attachment, Rule, RuleSet, Evidence, RuleSourceSnapshot

SCHEMA = '''
CREATE TABLE IF NOT EXISTS housing_versions (provider TEXT, source_id TEXT, version TEXT, payload TEXT NOT NULL, PRIMARY KEY(provider,source_id,version));
CREATE TABLE IF NOT EXISTS housing_current (provider TEXT, source_id TEXT, version TEXT NOT NULL, evidence_version TEXT, published TEXT, status TEXT NOT NULL, PRIMARY KEY(provider,source_id));
CREATE TABLE IF NOT EXISTS housing_records (kind TEXT, id TEXT, payload TEXT NOT NULL, PRIMARY KEY(kind,id));
CREATE TABLE IF NOT EXISTS housing_revisions (identity TEXT PRIMARY KEY, count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS housing_jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL, state TEXT NOT NULL, lease_until DOUBLE PRECISION NOT NULL, error TEXT);
CREATE TABLE IF NOT EXISTS housing_job_owners (job_id TEXT PRIMARY KEY, owner_token TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS housing_rule_sources (provider TEXT NOT NULL, source_id TEXT NOT NULL, version TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(provider,source_id,version));
CREATE TABLE IF NOT EXISTS housing_rule_snapshots (provider TEXT NOT NULL, source_id TEXT NOT NULL, version TEXT NOT NULL, snapshot_id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(provider,source_id,version,snapshot_id));
CREATE TABLE IF NOT EXISTS housing_rule_active (provider TEXT NOT NULL, source_id TEXT NOT NULL, version TEXT NOT NULL, snapshot_id TEXT NOT NULL, approval_id TEXT NOT NULL, approval_kind TEXT NOT NULL, PRIMARY KEY(provider,source_id));
'''


def plain(value):
    if is_dataclass(value):
        return plain(asdict(value))
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (Path, datetime)):
        return str(value)
    return value


def dumps(value):
    return json.dumps(plain(value), ensure_ascii=False, sort_keys=True, allow_nan=False)


def fingerprint(value):
    return sha256(dumps(value).encode()).hexdigest()


def key_args(key):
    return (key.provider, key.source_id) if isinstance(key, NoticeKey) else (key['provider'], key['source_id'])


class _Remembered:
    """한 번 읽은 기록을 앱 프로세스가 기억합니다. 정한 글자 수를 넘으면 오래 안 쓴 것부터 버립니다."""

    def __init__(self, limit):
        self.limit, self.size, self.items, self.lock = limit, 0, OrderedDict(), RLock()

    def get(self, place):
        with self.lock:
            if place in self.items:
                self.items.move_to_end(place)
            return self.items.get(place)

    def put(self, place, text):
        with self.lock:
            self.size += len(text) - len(self.items.pop(place, ''))
            self.items[place] = text
            while self.size > self.limit:
                self.size -= len(self.items.popitem(last=False)[1])


# 기록은 덮어쓸 수 없어(save_record) 같은 이름이면 내용도 같습니다. 화면을 누를 때마다 다시 받던 것만 담습니다.
REMEMBERED_KINDS = ('analysis', 'review', 'outcome', 'special_analysis_outcome')
_remembered = _Remembered(30_000_000)


class NoticeRepository:
    def __init__(self, path=None, *, dsn=None):
        self.lock = RLock()
        self.pg = bool(dsn)
        self._dsn = dsn
        self._in_transaction = False
        if self.pg:
            self.db = self._connect_postgres()
        else:
            path = Path(path or Path(__file__).parent / 'data/housing_pipeline.sqlite')
            path.parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
            self.db.row_factory = sqlite3.Row
        with self.transaction():
            for sql in SCHEMA.split(';'):
                if sql.strip():
                    self.execute(sql)

    def _connect_postgres(self):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(self._dsn, autocommit=True, row_factory=dict_row, connect_timeout=10,
                               keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3)

    def _check_connection(self):
        """작업 경계에서 연결을 확인한다. 진행 중인 트랜잭션은 재실행하지 않는다."""
        if not self.pg:
            return
        import psycopg
        try:
            self.db.execute('SELECT 1')
        except (psycopg.OperationalError, psycopg.InterfaceError):
            self.db.close()
            self.db = self._connect_postgres()

    def execute(self, sql, args=()):
        if self.pg and not self._in_transaction:
            self._check_connection()
        return self.db.execute(sql.replace('?', '%s') if self.pg else sql, args)

    @contextmanager
    def transaction(self):
        with self.lock:
            if self.pg:
                self._check_connection()
                self._in_transaction = True
                try:
                    with self.db.transaction():
                        yield
                finally:
                    self._in_transaction = False
            else:
                self.db.execute('BEGIN IMMEDIATE')
                try:
                    yield
                    self.db.commit()
                except BaseException:
                    self.db.rollback()
                    raise

    def _current(self, key, lock=False):
        sql = 'SELECT * FROM housing_current WHERE provider=? AND source_id=?'
        if lock and self.pg:
            sql += ' FOR UPDATE'
        return self.execute(sql, key_args(key)).fetchone()

    def save_bundle(self, bundle, *, replacing=None):
        """원문 묶음을 저장하고 현재 버전으로 둡니다.

        이미 저장된 예전 버전은 뒤늦게 끝난 작업일 수 있어 현재로 되돌리지 않습니다. 다만 수집을 시작할 때
        본 현재 버전(replacing)이 그대로라면 방금 공식 페이지에서 다시 확인한 것이므로 현재로 둡니다."""
        args = key_args(bundle.key)
        with self.transaction():
            current = self._current(bundle.key, True)
            exists = self.execute('SELECT version FROM housing_versions WHERE provider=? AND source_id=? AND version=?', (*args, bundle.version)).fetchone()
            if exists:
                matches = bool(current and current['version'] == bundle.version)
                if matches and current['status'] == 'needs_source' and bundle.status == 'fetched':
                    self.execute("UPDATE housing_current SET status='fetched' WHERE provider=? AND source_id=?", args)
                if (not matches and replacing and current and current['version'] == replacing
                        and current['status'] != 'cancelled'):
                    self.execute('UPDATE housing_current SET version=?,evidence_version=NULL,published=NULL,status=? '
                                 'WHERE provider=? AND source_id=?', (bundle.version, bundle.status, *args))
                    self.execute('DELETE FROM housing_rule_active WHERE provider=? AND source_id=?', args)
                    return True
                return matches
            self.execute('INSERT INTO housing_versions VALUES (?,?,?,?)', (*args, bundle.version, dumps(bundle)))
            self.execute('INSERT INTO housing_current VALUES (?,?,?,NULL,NULL,?) ON CONFLICT(provider,source_id) DO UPDATE SET version=excluded.version,evidence_version=NULL,published=NULL,status=excluded.status', (*args, bundle.version, bundle.status))
        return True

    def get_current_bundle(self, key):
        row = self._current(key)
        if not row:
            return None
        data = self.execute('SELECT payload FROM housing_versions WHERE provider=? AND source_id=? AND version=?', (*key_args(key), row['version'])).fetchone()
        value = json.loads(data['payload'])
        value['key'] = NoticeKey(**value['key'])
        value['attachments'] = [Attachment(**a) for a in value['attachments']]
        return NoticeBundle(**value)

    def current_state(self,key):
        row=self._current(key)
        return dict(row) if row else None

    def register_notice_alias(self, alias: NoticeKey, canonical: NoticeKey, *, evidence: dict):
        """명시된 근거가 있는 별칭만 기록하고 이미 다른 대상으로 연결된 키는 거부한다."""
        if alias == canonical or not evidence:
            raise ValueError('별칭과 근거를 확인해야 합니다.')
        identity = fingerprint([alias.provider, alias.source_id])
        value = {'alias': asdict(alias), 'canonical': asdict(canonical), 'evidence': plain(evidence)}
        previous = self.get_record('notice_alias', identity)
        if previous is not None and previous != value:
            raise ValueError('공고 별칭이 다른 원본에 이미 연결되어 있습니다.')
        self.save_record('notice_alias', identity, value)
        return True

    def canonical_notice_key(self, key: NoticeKey):
        """제목 유사성은 쓰지 않고 명시적으로 등록한 공고 키 별칭만 따라간다."""
        seen = set()
        current = key
        while True:
            identity = fingerprint([current.provider, current.source_id])
            if identity in seen:
                raise ValueError('공고 별칭 순환이 있습니다.')
            seen.add(identity)
            value = self.get_record('notice_alias', identity)
            if value is None:
                return current
            current = NoticeKey(**value['canonical'])

    def save_rule_source(self, snapshot: RuleSourceSnapshot):
        """승인 여부와 무관하게 판정 출처 이력을 불변 스냅샷으로 저장한다."""
        if not snapshot.snapshot_id:
            snapshot.snapshot_id = fingerprint([key_args(snapshot.key), snapshot.bundle_version,
                                                snapshot.evidence_version, snapshot.evaluator_version,
                                                snapshot.engine, snapshot.approval_id, snapshot.approval_kind])
        payload = dumps(snapshot)
        with self.transaction():
            existing = self.execute(
                'SELECT payload FROM housing_rule_snapshots WHERE provider=? AND source_id=? AND version=? AND snapshot_id=?',
                (*key_args(snapshot.key), snapshot.bundle_version, snapshot.snapshot_id)).fetchone()
            if existing and existing['payload'] != payload:
                raise ValueError('같은 승인 스냅샷은 덮어쓸 수 없습니다.')
            self.execute('INSERT INTO housing_rule_snapshots VALUES (?,?,?,?,?) ON CONFLICT(provider,source_id,version,snapshot_id) DO NOTHING',
                         (*key_args(snapshot.key), snapshot.bundle_version, snapshot.snapshot_id, payload))

    def rule_source_history(self, key):
        rows = self.execute('SELECT payload FROM housing_rule_snapshots WHERE provider=? AND source_id=? ORDER BY version,snapshot_id', key_args(key)).fetchall()
        return [json.loads(row['payload']) for row in rows]

    def _lease_is_current(self, lease):
        if not lease:
            return True
        # 작업 행부터 잠근다. 획득/갱신/종료/공개 모두 같은 잠금 순서를 쓴다.
        sql='SELECT state,lease_until FROM housing_jobs WHERE id=?'
        job=self.execute(sql+(' FOR UPDATE' if self.pg else ''),(lease['job_id'],)).fetchone()
        owner = self.execute('SELECT owner_token FROM housing_job_owners WHERE job_id=?', (lease['job_id'],)).fetchone()
        return bool(owner and job and owner['owner_token'] == lease['owner_token']
                    and job['state'] == 'running' and job['lease_until'] >= time.time())

    def publish_rental_rules(self, decision, snapshot: RuleSourceSnapshot, *, lease=None):
        """분석 공개와 해당 버전의 승인 규칙 포인터를 한 트랜잭션에서 활성화한다."""
        decision = plain(decision)
        if decision.get('approved') is not True or decision.get('issues'):
            return False
        if (snapshot.state != 'ready' or snapshot.engine != 'normalized'
                or snapshot.approval_kind != 'agent_review'
                or snapshot.evaluator_version != decision.get('policy_version')):
            return False
        if snapshot.approval_id != decision.get('analysis_id'):
            return False
        if (snapshot.key != NoticeKey(**decision['key']) or snapshot.bundle_version != decision.get('bundle_version')
                or snapshot.evidence_version != decision.get('evidence_version')):
            return False
        with self.transaction():
            if not self._lease_is_current(lease):
                return False
            current = self._current(snapshot.key, True)
            draft = self.get_record('analysis', decision['analysis_id'])
            stored = self.get_record('review', decision['analysis_id'])
            if (not current or not draft or stored != decision or current['version'] != snapshot.bundle_version
                    or current['evidence_version'] != snapshot.evidence_version
                    or current['status'] in ('cancelled', 'needs_source')):
                return False
            if any(draft.get(k) != decision.get(k) for k in ('bundle_version', 'evidence_version', 'policy_version')):
                return False
            if not snapshot.snapshot_id:
                snapshot.snapshot_id = fingerprint([key_args(snapshot.key), snapshot.bundle_version,
                                                    snapshot.evidence_version, snapshot.evaluator_version,
                                                    snapshot.engine, snapshot.approval_id, snapshot.approval_kind])
            payload = dumps(snapshot)
            existing = self.execute(
                'SELECT payload FROM housing_rule_snapshots WHERE provider=? AND source_id=? AND version=? AND snapshot_id=?',
                (*key_args(snapshot.key), snapshot.bundle_version, snapshot.snapshot_id)).fetchone()
            if existing and existing['payload'] != payload:
                return False
            self.execute('INSERT INTO housing_rule_snapshots VALUES (?,?,?,?,?) ON CONFLICT(provider,source_id,version,snapshot_id) DO NOTHING',
                         (*key_args(snapshot.key), snapshot.bundle_version, snapshot.snapshot_id, payload))
            self.execute('INSERT INTO housing_rule_active VALUES (?,?,?,?,?,?) ON CONFLICT(provider,source_id) DO UPDATE SET version=excluded.version,snapshot_id=excluded.snapshot_id,approval_id=excluded.approval_id,approval_kind=excluded.approval_kind',
                         (*key_args(snapshot.key), snapshot.bundle_version, snapshot.snapshot_id,
                          snapshot.approval_id, snapshot.approval_kind))
            self.execute('UPDATE housing_current SET published=?,status=? WHERE provider=? AND source_id=?',
                         (decision['analysis_id'], 'published', *key_args(snapshot.key)))
        return True

    def get_rule_source(self, key: NoticeKey, expected_version=None):
        key = self.canonical_notice_key(key)
        current = self._current(key)
        if not current:
            return RuleSourceSnapshot(key, expected_version or '', 'none', 'missing', issues=['공고 기준 출처가 없습니다.'])
        if current['status'] == 'cancelled':
            return RuleSourceSnapshot(key, current['version'], 'none', 'cancelled', issues=['공고가 취소되어 기준을 비활성화했습니다.'])
        if current['status'] in ('needs_review', 'held', 'needs_source'):
            state = 'pending' if current['status'] == 'needs_review' else 'error'
            return RuleSourceSnapshot(key, current['version'], 'none', state,
                                      issues=['현재 공고 버전은 자동 판정이 보류되었습니다.'])
        active = self.execute('SELECT * FROM housing_rule_active WHERE provider=? AND source_id=?', key_args(key)).fetchone()
        if (not active or active['version'] != current['version'] or current['status'] != 'published'
                or current['published'] != active['approval_id']):
            state = 'superseded' if active and active['version'] != current['version'] else 'missing'
            if state == 'missing':
                pending = self.execute(
                    'SELECT payload FROM housing_rule_snapshots WHERE provider=? AND source_id=? AND version=?',
                    (*key_args(key), current['version'])).fetchall()
                if any(json.loads(item['payload']).get('state') == 'pending' for item in pending):
                    state = 'pending'
            return RuleSourceSnapshot(key, current['version'], 'none', state, issues=['현재 버전에 활성 승인 기준이 없습니다.'])
        row = self.execute(
            'SELECT payload FROM housing_rule_snapshots WHERE provider=? AND source_id=? AND version=? AND snapshot_id=?',
            (*key_args(key), active['version'], active['snapshot_id'])).fetchone()
        if not row:
            return RuleSourceSnapshot(key, current['version'], 'none', 'missing', issues=['현재 공고 버전의 승인 기준이 없습니다.'])
        value = json.loads(row['payload'])
        if value.get('rules'):
            rules = value['rules']
            value['rules'] = RuleSet(NoticeKey(**rules['notice_key']), rules['version'],
                                     [Rule(**item) for item in rules['rules']],
                                     {k: Evidence(**v) for k, v in rules.get('evidence', {}).items()})
        else:
            value['rules'] = None
        value['key'] = NoticeKey(**value['key'])
        snapshot = RuleSourceSnapshot(**value)
        if expected_version and expected_version != current['version']:
            return RuleSourceSnapshot(snapshot.key, snapshot.bundle_version, snapshot.engine, 'superseded',
                                      snapshot.evidence_version, snapshot.evaluator_version, snapshot.rules,
                                      snapshot.legacy_source, ['요청한 공고 버전이 현재 버전과 다릅니다.'])
        return snapshot

    def history(self, key):
        return [json.loads(r['payload']) for r in self.execute('SELECT payload FROM housing_versions WHERE provider=? AND source_id=?', key_args(key)).fetchall()]

    def save_record(self, kind, record_id, value):
        encoded = dumps(value)
        with self.transaction():
            previous = self.execute('SELECT payload FROM housing_records WHERE kind=? AND id=?', (kind, record_id)).fetchone()
            if previous and previous['payload'] != encoded:
                raise ValueError('저장된 원문·분석·검토 이력은 덮어쓸 수 없습니다.')
            self.execute('INSERT INTO housing_records VALUES (?,?,?) ON CONFLICT(kind,id) DO NOTHING', (kind, record_id, encoded))

    def get_record(self, kind, record_id):
        # 확정되기 전에 읽은 값은 취소될 수 있어 트랜잭션 안에서는 기억하지 않습니다.
        place = (self._dsn, kind, record_id) if self.pg and kind in REMEMBERED_KINDS and not self._in_transaction else None
        text = _remembered.get(place) if place else None
        if text is None:
            row = self.execute('SELECT payload FROM housing_records WHERE kind=? AND id=?', (kind, record_id)).fetchone()
            if not row:
                return None
            text = row['payload']
            if place:
                _remembered.put(place, text)
        return json.loads(text)  # 부른 쪽이 고쳐도 기억한 값은 그대로입니다.

    def save_bytes(self, data):
        digest = sha256(data).hexdigest()
        value = {'base64': base64.b64encode(data).decode('ascii')}
        # 이름이 내용의 해시라, 이미 있으면 파일을 내려받아 비교하지 않고 길이만 확인합니다.
        saved = self.execute("SELECT length(payload) AS size FROM housing_records WHERE kind='source' AND id=?", (digest,)).fetchone()
        if saved and saved['size'] == len(dumps(value)):
            return digest
        self.save_record('source', digest, value)
        return digest

    def all_attachments(self, key):
        """이 공고의 모든 버전에 저장된 첨부. 현재 버전이 첨부 일부만 담고 있어도 나머지를 찾습니다."""
        rows = self.execute('SELECT payload FROM housing_versions WHERE provider=? AND source_id=?', key_args(key)).fetchall()
        return list({(a['source_url'], a['title'], a['sha256']): Attachment(**a)
                     for row in rows for a in json.loads(row['payload'])['attachments']}.values())

    def saved_size(self, digest):
        """저장된 파일의 바이트 수. 파일을 내려받지 않고 글자 수와 끝의 = 개수로 셉니다. 없으면 None."""
        row = self.execute("SELECT length(payload) AS size, substr(payload, length(payload) - 3, 4) AS tail "
                           "FROM housing_records WHERE kind='source' AND id=?", (digest,)).fetchone()
        if not row:
            return None
        return (row['size'] - len(dumps({'base64': ''}))) // 4 * 3 - row['tail'].count('=')

    def read_bytes(self, digest):
        row = self.get_record('source', digest)
        return base64.b64decode(row['base64']) if row else None

    def save_analysis(self, draft, *, lease=None):
        draft = plain(draft)
        with self.transaction():
            if not self._lease_is_current(lease):
                return False
            current = self._current(draft['key'], True)
            if lease and (not current or current['version']!=draft['bundle_version']
                          or current['evidence_version']!=draft['evidence_version']
                          or current['status'] in ('cancelled','needs_source')):
                return False
            encoded=dumps(draft)
            existing=self.get_record('analysis',draft['analysis_id'])
            if existing is not None and dumps(existing)!=encoded:
                raise ValueError('저장된 분석 이력은 덮어쓸 수 없습니다.')
            self.execute("INSERT INTO housing_records VALUES ('analysis',?,?) ON CONFLICT(kind,id) DO NOTHING",
                         (draft['analysis_id'],encoded))
            if current and current['version'] == draft['bundle_version']:
                if current['evidence_version'] != draft['evidence_version']:
                    self.execute('UPDATE housing_current SET evidence_version=?,published=NULL WHERE provider=? AND source_id=?', (draft['evidence_version'], *key_args(draft['key'])))
        return True

    def save_review(self, decision):
        decision = plain(decision)
        self.save_record('review', decision['analysis_id'], decision)

    def publish_if_current(self, decision, *, lease=None):
        decision = plain(decision)
        with self.transaction():
            if not self._lease_is_current(lease):
                return False
            current = self._current(decision['key'], True)
            draft = self.get_record('analysis', decision['analysis_id'])
            stored = self.get_record('review', decision['analysis_id'])
            if not current or not draft or stored != decision or decision.get('approved') is not True or decision.get('issues'):
                return False
            if current['status'] in ('cancelled', 'needs_source'):
                return False
            if any(draft.get(k) != decision.get(k) for k in ('bundle_version', 'evidence_version', 'policy_version')):
                return False
            if current['version'] != decision['bundle_version'] or current['evidence_version'] != decision['evidence_version']:
                return False
            self.execute('UPDATE housing_current SET published=?,status=? WHERE provider=? AND source_id=?', (decision['analysis_id'], 'published', *key_args(decision['key'])))
        return True

    def get_published(self, key):
        current = self._current(key)
        if not current or not current['published'] or current['status'] != 'published':
            return None
        return self.get_record('analysis', current['published'])

    def mark_status(self, key, status, version=None, *, lease=None, evidence_version=None, expected_current=None):
        with self.transaction():
            if not self._lease_is_current(lease):
                return False
            current=self._current(key,True)
            if (not current or version is not None and current['version']!=version
                    or lease and current['status']=='cancelled'
                    or lease and status!='in_progress' and evidence_version is not None
                    and current['evidence_version']!=evidence_version):
                return False
            if lease and status=='in_progress' and (
                    not expected_current or any(current[k]!=expected_current.get(k)
                    for k in ('version','status','evidence_version','published'))):
                return False
            sql = 'UPDATE housing_current SET status=?,published=NULL WHERE provider=? AND source_id=?'
            args = (status, *key_args(key))
            if version is not None:
                sql += ' AND version=?'
                args += (version,)
            self.execute(sql, args)
            if status=='in_progress' and evidence_version is not None:
                self.execute('UPDATE housing_current SET evidence_version=? WHERE provider=? AND source_id=?',
                             (evidence_version,*key_args(key)))
            if status in ('cancelled', 'needs_source', 'needs_review', 'held', 'superseded','in_progress','failed'):
                self.execute('DELETE FROM housing_rule_active WHERE provider=? AND source_id=?', key_args(key))
        return True

    def reserve_revision(self, key, version, evidence_version):
        identity = fingerprint([key_args(key), version, evidence_version])
        with self.transaction():
            self.execute('INSERT INTO housing_revisions VALUES (?,0) ON CONFLICT(identity) DO NOTHING', (identity,))
            result = self.execute('UPDATE housing_revisions SET count=count+1 WHERE identity=? AND count<2', (identity,))
            return result.rowcount == 1

    def reserve_attempt(self, key, version, evidence_version):
        identity = fingerprint(['attempt', key_args(key), version, evidence_version])
        with self.transaction():
            self.execute('INSERT INTO housing_revisions VALUES (?,0) ON CONFLICT(identity) DO NOTHING', (identity,))
            return self.execute('UPDATE housing_revisions SET count=count+1 WHERE identity=? AND count<3', (identity,)).rowcount == 1

    def release_failed_attempt(self, key, version, evidence_version, lease):
        """검토 결과를 저장하기 전에 실패한 현재 작업의 예약만 돌려놓는다."""
        identity = fingerprint(['attempt', key_args(key), version, evidence_version])
        with self.transaction():
            if not self._lease_is_current(lease):
                return False
            return self.execute('UPDATE housing_revisions SET count=count-1 WHERE identity=? AND count>0',
                                (identity,)).rowcount == 1

    def current_list(self):
        return [dict(r) for r in self.execute('SELECT * FROM housing_current ORDER BY provider,source_id').fetchall()]

    def claim_job(self, job_id, payload, lease_seconds=900):
        now = time.time()
        with self.transaction():
            self.execute('INSERT INTO housing_jobs VALUES (?,?,?,0,NULL) ON CONFLICT(id) DO NOTHING', (job_id, dumps(payload), 'pending'))
            result = self.execute("UPDATE housing_jobs SET state='running',lease_until=?,error=NULL WHERE id=? AND state!='done' AND lease_until<?", (now + lease_seconds, job_id, now))
            return result.rowcount == 1

    def finish_job(self, job_id, error=None):
        with self.transaction():
            self.execute('UPDATE housing_jobs SET state=?,lease_until=0,error=? WHERE id=?', ('failed' if error else 'done', error, job_id))

    def acquire_job(self, job_id, payload, lease_seconds=900, *, reopen=False):
        """고유 토큰을 가진 임대를 획득한다. 만료된 이전 소유자의 토큰은 교체된다."""
        now = time.time()
        token = uuid4().hex
        with self.transaction():
            self.execute('INSERT INTO housing_jobs VALUES (?,?,?,0,NULL) ON CONFLICT(id) DO NOTHING',
                         (job_id, dumps(payload), 'pending'))
            result=self.execute("UPDATE housing_jobs SET state='running',lease_until=?,error=NULL WHERE id=? AND (state!='done' OR ?) AND lease_until<?",
                                (now+lease_seconds,job_id,reopen,now))
            if result.rowcount!=1:return None
            self.execute('INSERT INTO housing_job_owners VALUES (?,?) ON CONFLICT(job_id) DO UPDATE SET owner_token=excluded.owner_token',
                         (job_id, token))
        return {'job_id': job_id, 'owner_token': token, 'lease_until': now + lease_seconds}

    def renew_job(self, lease, lease_seconds=900):
        with self.transaction():
            if not self._lease_is_current(lease):
                return False
            return self.execute("UPDATE housing_jobs SET lease_until=? WHERE id=? AND state='running' AND lease_until>=?",
                                (time.time() + lease_seconds, lease['job_id'], time.time())).rowcount == 1

    def finish_owned_job(self, lease, error=None, *, result=None):
        with self.transaction():
            if not self._lease_is_current(lease):
                return False
            updated = self.execute("UPDATE housing_jobs SET state=?,lease_until=0,error=? WHERE id=? AND state='running' AND lease_until>=?",
                                  ('failed' if error else 'done', error, lease['job_id'], time.time()))
            if updated.rowcount==1 and result is not None:
                self.execute("INSERT INTO housing_records VALUES ('job_result',?,?) ON CONFLICT(kind,id) DO NOTHING",
                             (lease['job_id'],dumps(result)))
            return updated.rowcount == 1

    def jobs(self):
        return [dict(r) for r in self.execute('SELECT * FROM housing_jobs ORDER BY id').fetchall()]

    def analysis_history(self, key):
        # 분석 하나가 수백 KB 라 통째로 읽으면 전송량이 큽니다. 필요한 네 칸만 DB 에서 꺼냅니다.
        # Postgres 의 -> 는 글을 풀지 않아, 원문에 섞인 \\u0000 이 있어도 읽힙니다.
        fields = ('analysis_id', 'bundle_version', 'evidence_version', 'key')
        columns = ', '.join(f"(payload::json->'{name}')::text AS {name}" if self.pg
                            else f"json_extract(json_array(json_extract(payload, '$.{name}')), '$') AS {name}" for name in fields)
        find = 'strpos' if self.pg else 'instr'
        mark = f'"source_id": {dumps(key_args(key)[1])}'  # 저장할 때 쓴 dumps 와 같은 모양입니다.
        rows = self.execute(f"SELECT {columns} FROM housing_records WHERE kind='analysis' AND {find}(payload, ?) > 0", (mark,)).fetchall()
        records = [{name: json.loads(row[name]) for name in fields} if self.pg else
                   {name: json.loads(row[name])[0] for name in fields} for row in rows]
        return [dict(analysis_id=r['analysis_id'], bundle_version=r['bundle_version'], evidence_version=r['evidence_version'],
                     review=self.get_record('review',r['analysis_id'])) for r in records if key_args(r['key']) == key_args(key)]

    def close(self):
        self.db.close()


def open_repository():
    return NoticeRepository(path=os.getenv('HOUSING_PIPELINE_DB_PATH') or None,
                            dsn=os.getenv('SUPABASE_DB_URL') or None)
