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


def test_reconfirmed_version_returns_only_if_nothing_changed_meanwhile(tmp_path):
    repo=NoticeRepository(tmp_path/'x.db');key=NoticeKey('LH','a')
    for version in ('v1','v2'):
        repo.save_bundle(NoticeBundle(key,version,[],status='fetched'))
    v1=NoticeBundle(key,'v1',[],status='fetched')
    repo.mark_status(key,'needs_review')
    assert repo.save_bundle(v1,replacing='v2')
    state=repo.current_state(key)
    assert (state['version'],state['status'],state['published'],state['evidence_version'])==('v1','fetched',None,None)
    # 수집하는 사이 다른 작업이 v3 로 바꿨으면 뒤늦은 결과입니다.
    repo.save_bundle(NoticeBundle(key,'v3',[],status='fetched'))
    assert not repo.save_bundle(v1,replacing='v2')
    assert repo.get_current_bundle(key).version=='v3'
    # 취소된 공고는 되살리지 않습니다.
    repo.mark_status(key,'cancelled')
    assert not repo.save_bundle(v1,replacing='v3')
    assert repo.current_state(key)['status']=='cancelled'


def lh_site(monkeypatch):
    """상세 페이지와 첨부 하나가 있는 가짜 LH. down 이면 접속이 끊깁니다."""
    import requests
    import document_sources
    from types import SimpleNamespace
    site=SimpleNamespace(down=False)

    class Response:
        text='<a href="javascript:fileDownLoad(\'2\');">주택목록.xlsx</a>'
        headers={}
        def __init__(self,url): self.url=url
        def raise_for_status(self): pass
        def iter_content(self,size): yield b'PK-list'
        def close(self): pass

    def send(call,url,**options):
        if site.down: raise requests.ConnectTimeout()
        return Response(url)
    monkeypatch.setattr(document_sources,'send',send)
    monkeypatch.setattr(document_sources,'_notice_pdf_match_score',lambda *a:100)
    return site


def collect(repo,data):
    from document_sources import resolve_notice_bundle
    from notice_contracts import FetchedAttachment
    notice={'provider':'LH','notice_id':'a','title':'공고','notice_url':'https://apply.lh.or.kr/lhapply/view'}
    return resolve_notice_bundle(notice,repo,supplied_attachments=[FetchedAttachment(
        title='모집공고문',source_url='https://apply.lh.or.kr/lhapply/lhFile.do?fileid=1',media_type='application/pdf',data=data)])


def test_closed_page_does_not_replace_the_full_record(tmp_path,monkeypatch):
    repo,site,key=NoticeRepository(tmp_path/'x.db'),lh_site(monkeypatch),NoticeKey('LH','a')
    full=collect(repo,b'%PDF-1')
    assert len(full.attachments)==2
    site.down=True
    assert collect(repo,b'%PDF-1').version==full.version          # 공고문이 그대로면 지난 기록
    assert repo.get_current_bundle(key).version==full.version
    repo.mark_status(key,'needs_source')
    assert collect(repo,b'%PDF-1').status=='needs_source'         # 못 푼 상태를 푼 것처럼 바꾸지 않음
    changed=collect(repo,b'%PDF-2')                              # 공고문이 바뀌었으면 새 버전
    assert changed.version!=full.version and repo.get_current_bundle(key).version==changed.version


def test_record_pushed_out_earlier_comes_back(tmp_path,monkeypatch):
    lh_site(monkeypatch)
    repo,key=NoticeRepository(tmp_path/'x.db'),NoticeKey('LH','a')
    full=collect(repo,b'%PDF-1')
    repo.save_bundle(NoticeBundle(key,'pdf-only',full.attachments[:1],status='fetched',facts=full.facts))
    assert repo.get_current_bundle(key).version=='pdf-only'
    assert collect(repo,b'%PDF-1').version==full.version
    assert repo.get_current_bundle(key).version==full.version


def test_changed_leaflet_keeps_the_published_analysis(tmp_path,monkeypatch):
    import document_sources
    repo,key=NoticeRepository(tmp_path/'x.db'),NoticeKey('청약홈','a')
    page='https://www.applyhome.co.kr/'
    notice,leaflet,price=[(title,page+name,b'%PDF-'+name.encode()) for title,name in
                          (('모집공고문','notice'),('평면도','leaflet'),('분양가','price'))]
    files=[]
    monkeypatch.setattr(document_sources,'official_attachments',lambda _n,**_:list(files))
    monkeypatch.setattr(document_sources,'_notice_pdf_match_score',lambda *a:100)

    def collect_files(*found):
        files[:]=found
        return document_sources.resolve_notice_bundle({'provider':'청약홈','notice_id':'a','name':'공고'},repo)
    with_leaflet=collect_files(notice,leaflet)
    plain=collect_files(notice)
    assert plain.version!=with_leaflet.version                     # 공개 전에는 전처럼 바꿈
    repo.execute("UPDATE housing_current SET status='published',published='approved'")
    assert collect_files(notice,leaflet).version==plain.version
    state=repo.current_state(key)
    assert (state['version'],state['status'],state['published'])==(plain.version,'published','approved')
    # 분석이 읽는 파일이 늘었거나 공고문이 바뀌었으면 공개를 풀고 다시 분석합니다.
    assert collect_files(notice,price).version!=plain.version
    assert repo.current_state(key)['published'] is None
    priced=repo.current_state(key)['version']
    repo.execute("UPDATE housing_current SET status='published',published='approved'")
    assert collect_files((*notice[:2],b'%PDF-corrected'),price).version!=priced
    assert repo.current_state(key)['published'] is None
