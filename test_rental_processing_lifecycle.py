"""공공임대 작업의 독점 실행·만료·재시도와 영속 승인 관문을 확인한다."""
import pytest

from notice_contracts import NoticeBundle, NoticeKey, Rule, RuleSet, Evidence, ValidationReport
from notice_repository import NoticeRepository
import rental_pipeline as pipeline


@pytest.fixture
def service(tmp_path,monkeypatch):
    path=tmp_path/'lifecycle.sqlite'
    first,second=NoticeRepository(path),NoticeRepository(path)
    key=NoticeKey('LH','lifecycle')
    first.save_bundle(NoticeBundle(key,'v1',[],status='fetched',facts={'title':'소유권 시험'}))
    rules=RuleSet(key,'v1',[Rule('age','임대','공통','전체','age','>=',19,'세',['e'],state='verified')],
                  {'e':Evidence('source',1,'19세 이상')})
    # 소유권을 검사하므로 외부 PDF/모델 경계만 정해진 검증 결과로 대체한다.
    monkeypatch.setattr(pipeline,'resolve_notice_bundle',lambda notice,repo,**kw:repo.get_current_bundle(key))
    monkeypatch.setattr(pipeline,'prepare_documents',lambda *_:[])
    monkeypatch.setattr(pipeline,'get_or_extract_rules',lambda *_a,**_k:rules)
    monkeypatch.setattr(pipeline,'required_rental_fields',lambda *_:[])
    monkeypatch.setattr(pipeline,'validate_rules',lambda *_a,**_k:ValidationReport(True))
    monkeypatch.setattr(pipeline,'build_rental_rules',lambda b,r:r)
    monkeypatch.setattr(pipeline,'build_rental_coverage',lambda *_:{'publishable':True,'source_unresolved':[]})
    monkeypatch.setattr(pipeline,'review_rental_rules',lambda *_:{'approved':True,'issues':[]})
    notice={'provider':'LH','notice_id':'lifecycle','title':'소유권 시험'}
    yield notice,first,second,key
    first.close();second.close()


def test_same_rental_version_has_one_model_owner(service,monkeypatch):
    notice,first,second,key=service
    duplicate=[];calls=[]
    def extract(*_a,**_k):
        calls.append('extract')
        return RuleSet(key,'v1',[])
    monkeypatch.setattr(pipeline,'get_or_extract_rules',extract)
    def review(*_):
        if not duplicate:
            duplicate.append({'status':'호출 전'})
            duplicate[0]=pipeline.process_rental_notice(notice,second)
        return {'approved':True,'issues':[]}
    monkeypatch.setattr(pipeline,'review_rental_rules',review)
    result=pipeline.process_rental_notice(notice,first)
    assert result['status']=='published'
    assert duplicate[0]['status']=='in_progress'
    assert calls==['extract']
    assert len(first.analysis_history(key))==1
    assert len(first.jobs())==1 and first.jobs()[0]['state']=='done'
    repeated=pipeline.process_rental_notice(notice,second)
    assert repeated['cache_hit'] and calls==['extract']


def test_expired_rental_owner_cannot_publish(service,monkeypatch):
    notice,first,second,key=service
    def review(*_):
        with second.transaction():second.execute("UPDATE housing_jobs SET lease_until=0 WHERE state='running'")
        return {'approved':True,'issues':[]}
    monkeypatch.setattr(pipeline,'review_rental_rules',review)
    result=pipeline.process_rental_notice(notice,first)
    assert result['status']=='superseded'
    assert first.get_published(key) is None
    assert first.get_rule_source(key).state!='ready'


def test_model_failure_can_retry_without_resetting_saved_rejections(service,monkeypatch):
    notice,first,_,key=service
    calls=[]
    def review(*_):
        calls.append(True)
        if len(calls)==1:raise TimeoutError('비공개 요청 주소는 저장하지 않음')
        return {'approved':False,'issues':['원문 예외 확인 필요']}
    monkeypatch.setattr(pipeline,'review_rental_rules',review)
    failed=pipeline.process_rental_notice(notice,first)
    assert failed['status']=='failed' and failed['error_type']=='TimeoutError'
    assert '비공개 요청' not in str(first.jobs())
    held=pipeline.process_rental_notice(notice,first)
    assert held['status']=='held'
    assert len([h for h in first.analysis_history(key) if h['review']])==3
    again=pipeline.process_rental_notice(notice,first)
    assert again['status']=='held' and len(calls)==4


def test_new_version_survives_late_previous_worker_status(service,monkeypatch):
    notice,first,second,key=service
    def validate(*_a,**_k):
        second.save_bundle(NoticeBundle(key,'v2',[],status='fetched'))
        return ValidationReport(False,issues=['이전 문서 누락'])
    monkeypatch.setattr(pipeline,'validate_rules',validate)
    assert pipeline.process_rental_notice(notice,first)['status']=='superseded'
    current=first.current_list()[0]
    assert current['version']=='v2' and current['status']=='fetched'


def test_terminal_source_failure_is_reused_without_model(service,monkeypatch):
    notice,first,_,key=service
    monkeypatch.setattr(pipeline,'validate_rules',lambda *_a,**_k:ValidationReport(False,issues=['원문 근거 누락']))
    assert pipeline.process_rental_notice(notice,first)['status']=='needs_review'
    monkeypatch.setattr(pipeline,'prepare_documents',lambda *_:pytest.fail('같은 보류 버전 재파싱'))
    repeated=pipeline.process_rental_notice(notice,first)
    assert repeated['status']=='needs_review' and repeated['cache_hit']


def test_fresh_download_detects_correction_during_metadata_cache(tmp_path,monkeypatch):
    import document_sources
    from notice_contracts import FetchedAttachment
    repo=NoticeRepository(tmp_path/'source.sqlite')
    notice={'provider':'LH','notice_id':'correction','title':'모집 공고문'}
    monkeypatch.setattr(document_sources,'_notice_pdf_match_score',lambda *_:100)
    monkeypatch.setattr(document_sources,'official_attachments',lambda _n,*,supplied_attachments:
                        [(f.title,f.source_url,f.data) for f in supplied_attachments])
    def resolve(data):
        return document_sources.resolve_notice_bundle(notice,repo,cache_ttl_seconds=900,
            supplied_attachments=[FetchedAttachment('모집공고문.pdf','https://official.example/notice.pdf','application/pdf',data)])
    first=resolve(b'%PDF-old-source')
    second=resolve(b'%PDF-corrected-source')
    assert first.version!=second.version
    assert repo.get_current_bundle(first.key).version==second.version
    repo.close()


def test_unreadable_new_program_does_not_call_models(service,monkeypatch):
    notice,repo,_,key=service
    from rental_coverage import build_rental_coverage
    import rental_auto_builder
    monkeypatch.setattr(pipeline,'build_rental_coverage',build_rental_coverage)
    monkeypatch.setattr(pipeline,'prepare_documents',lambda *_:[])
    monkeypatch.setattr(rental_auto_builder,'generate_contract',lambda *a,**kw:pytest.fail('빈 원문 모델 호출'))
    result=pipeline.process_rental_notice(notice,repo)
    assert result['status']=='needs_source'
    assert repo.current_list()[0]['status']=='needs_source'


def test_same_source_recovers_approval_without_new_model(service,monkeypatch):
    notice,repo,_,key=service
    assert pipeline.process_rental_notice(notice,repo)['status']=='published'
    approval=repo.get_published(key)['analysis_id']
    repo.mark_status(key,'needs_source',version='v1')
    repo.save_bundle(repo.get_current_bundle(key))  # 동일 원문을 공식 수집기가 다시 확인한 상태
    monkeypatch.setattr(pipeline,'get_or_extract_rules',lambda *_a,**_k:pytest.fail('같은 승인 원문 재추출'))
    result=pipeline.process_rental_notice(notice,repo)
    assert result['status']=='published' and result['cache_hit']
    assert repo.get_published(key)['analysis_id']==approval


@pytest.mark.parametrize('replacement',['needs_source','new_policy'])
def test_late_start_cannot_erase_newer_source_or_policy(service,monkeypatch,replacement):
    notice,first,second,key=service
    acquire=first.acquire_job
    def pause(*args,**kwargs):
        lease=acquire(*args,**kwargs)
        if replacement=='needs_source':second.mark_status(key,'needs_source',version='v1')
        else:
            from notice_contracts import RuleSourceSnapshot
            draft={'analysis_id':'new-policy-approval','key':{'provider':'LH','source_id':'lifecycle'},
                   'bundle_version':'v1','evidence_version':'new-evidence','policy_version':'new-policy'}
            second.save_analysis(draft)
            decision={**draft,'approved':True,'issues':[]};second.save_review(decision)
            source=RuleSourceSnapshot(key,'v1','normalized','ready','new-evidence','new-policy',
                                      approval_id=draft['analysis_id'],approval_kind='agent_review')
            assert second.publish_rental_rules(decision,source)
        return lease
    monkeypatch.setattr(first,'acquire_job',pause)
    result=pipeline.process_rental_notice(notice,first)
    assert result['status']=='superseded'
    current=first.current_list()[0]
    if replacement=='needs_source':assert current['status']=='needs_source'
    else:
        assert current['status']=='published' and current['evidence_version']=='new-evidence'
        assert first.get_published(key)['analysis_id']=='new-policy-approval'


def test_processing_attempts_do_not_count_previous_policy_reviews(service):
    from notice_processing import get_processing_status
    notice,repo,_,key=service
    for name,evidence in [('previous','old-policy-evidence'),('current','current-policy-evidence')]:
        draft={'analysis_id':name,'key':{'provider':key.provider,'source_id':key.source_id},
               'bundle_version':'v1','evidence_version':evidence,'policy_version':name}
        repo.save_analysis(draft);repo.save_review({**draft,'approved':False,'issues':['원문 확인']})
    assert get_processing_status(notice,repo)['attempts']==1
