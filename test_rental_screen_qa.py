"""실제 과거 승인 자료의 무결성과 다섯 화면 QA 프로필을 대조한다."""
import hashlib
import shutil
import sqlite3
import json
from pathlib import Path

import pytest

from rental_result_view import build_rental_result_view
from scripts.rental_screen_qa_data import load_source, qa_case, CASES
from search import PASS, REVIEW

FOLDER = Path('/private/tmp/rental-full-notices-qa')


@pytest.fixture(scope='module')
def sources():
    if not FOLDER.exists():
        pytest.skip('실제 과거 승인 QA DB가 이 환경에 없습니다.')
    return {key: load_source(FOLDER, key) for key in {item[0] for item in CASES.values()}}


def test_five_profiles_use_verified_real_rules(sources):
    for name in CASES:
        key, profile = qa_case(name)
        snapshot, _, _, audit = sources[key]
        result = build_rental_result_view(profile, snapshot.rules)
        assert audit['source_verified'] and audit['coverage']['publishable']
        assert result['status'] == (REVIEW if name == '미입력' else PASS), (name, result)
        if name != '미입력':
            assert result['rank'] == 2
        assert all(c['source']['quote'] and c['source']['page'] for c in result['checks'])
        if name == '맞벌이':
            assert next(c['limit_value'] for c in result['checks'] if c['field']=='monthly_income') == 16336858
        if name == '자산 완화':
            assert next(c['limit_value'] for c in result['checks'] if c['field']=='assets') == 270000000
            failed = build_rental_result_view({**profile, 'recent_children':'없음'}, snapshot.rules)
            assert failed['status'] == '조건 미충족'
            assert any(c['field']=='assets' and c['limit_value']==245000000
                       and c['outcome']=='not_satisfied' for c in failed['checks'])


def test_read_only_loading_and_old_policy_is_pending(sources):
    from notice_repository import NoticeRepository
    from rental_dispatch import resolve_rental_context
    for key in sources:
        path = FOLDER / (key + '.sqlite')
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        load_source(FOLDER, key)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before
        repo = NoticeRepository(':memory:')
        try:
            with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as original:
                original.backup(repo.db)
            assert resolve_rental_context({'provider':'공공임대','notice_id':key}, repo).state == 'pending'
        finally:
            repo.close()


def test_mismatched_approval_rejected(sources, tmp_path):
    key = next(iter(sources))
    destination = tmp_path / (key + '.sqlite')
    shutil.copyfile(FOLDER / destination.name, destination)
    with sqlite3.connect(destination) as db:
        db.execute("UPDATE housing_current SET published='잘못된 승인'")
    with pytest.raises(ValueError, match='승인 포인터 불일치'):
        load_source(tmp_path, key)


@pytest.mark.parametrize('field', ['bundle_version', 'key', 'rule_version'])
def test_payload_identity_tampering_rejected(sources, tmp_path, field):
    key = next(iter(sources))
    destination = tmp_path / (key + '.sqlite')
    shutil.copyfile(FOLDER / destination.name, destination)
    with sqlite3.connect(destination) as db:
        row = db.execute('SELECT rowid,payload FROM housing_rule_snapshots '
                         'WHERE snapshot_id=(SELECT snapshot_id FROM housing_rule_active LIMIT 1)').fetchone()
        value = json.loads(row[1])
        if field == 'rule_version':
            value['rules']['version'] = '다른 버전'
        else:
            value[field] = '다른 버전' if field == 'bundle_version' else {'provider':'다른 기관','source_id':key}
        db.execute('UPDATE housing_rule_snapshots SET payload=? WHERE rowid=?',
                   (json.dumps(value), row[0]))
    with pytest.raises(ValueError, match='불일치'):
        load_source(tmp_path, key)


def test_model_guard_survives_installer_return(tmp_path, monkeypatch):
    import solar
    import eligibility
    from scripts.rental_screen_qa_data import install_model_guard
    monkeypatch.setattr(solar, 'chat', solar.chat)
    monkeypatch.setattr(eligibility, 'chat', eligibility.chat)
    log = tmp_path / 'calls.log'
    installed = install_model_guard(log)
    assert solar.chat is eligibility.chat is installed
    for call in (solar.chat, eligibility.chat):
        with pytest.raises(AssertionError, match='모델 호출'):
            call([])
    assert len(log.read_text().splitlines()) == 2


def test_qa_repository_is_isolated_even_when_external_db_is_configured(monkeypatch):
    import notice_repository
    from scripts.rental_screen_qa_data import install_repository_guard
    monkeypatch.setattr(notice_repository, 'open_repository', notice_repository.open_repository)
    monkeypatch.setenv('SUPABASE_DB_URL', '외부 연결을 사용하면 안 됨')
    install_repository_guard()
    first, second = notice_repository.open_repository(), notice_repository.open_repository()
    try:
        assert not first.pg and not second.pg
        assert first.db.execute('PRAGMA database_list').fetchone()[2] == ''
        first.save_record('qa', 'only-first', {'isolated':True})
        assert second.get_record('qa', 'only-first') is None
    finally:
        first.close()
        second.close()
