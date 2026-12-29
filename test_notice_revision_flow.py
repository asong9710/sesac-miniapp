from notice_contracts import NoticeBundle, NoticeKey
from notice_repository import NoticeRepository


def test_late_old_bundle_cannot_restore_previous_version(tmp_path):
    repo=NoticeRepository(tmp_path/'x.db');key=NoticeKey('청약홈','a')
    repo.save_bundle(NoticeBundle(key,'v1',[]))
    repo.save_bundle(NoticeBundle(key,'v2',[]))
    assert not repo.save_bundle(NoticeBundle(key,'v1',[]))
    assert repo.get_current_bundle(key).version=='v2'


def test_jobs_are_exclusive_and_failure_can_retry(tmp_path):
    repo=NoticeRepository(tmp_path/'x.db')
    assert repo.claim_job('a',{})
    assert not repo.claim_job('a',{})
    repo.finish_job('a','연결 실패')
    assert repo.claim_job('a',{})
    repo.finish_job('a')
    assert not repo.claim_job('a',{})
