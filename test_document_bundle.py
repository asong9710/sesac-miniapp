from hashlib import sha256
import document_sources as sources


def test_bundle_includes_price_attachment_and_detects_its_change(tmp_path, monkeypatch):
    assert hasattr(sources, 'resolve_notice_bundle'), '첨부 묶음 수집 필요'
    from notice_repository import NoticeRepository
    repo = NoticeRepository(tmp_path / 'repo.db')
    items = [('모집공고문', 'https://example.org/notice.pdf', b'%PDF-main'),
             ('가격표', 'https://example.org/price.pdf', b'%PDF-price')]
    monkeypatch.setattr(sources, 'official_attachments', lambda notice: items)
    monkeypatch.setattr(sources, '_notice_pdf_match_score', lambda *args: 100)
    notice = {'provider': '청약홈', 'notice_id': 'a', 'name': '시험 단지'}
    first = sources.resolve_notice_bundle(notice, repo)
    assert {a.role for a in first.attachments} == {'notice', 'price'}
    items[1] = (items[1][0], items[1][1], b'%PDF-price-new')
    second = sources.resolve_notice_bundle(notice, repo)
    assert first.version != second.version
    assert repo.read_bytes(first.attachments[0].sha256) is not None


def test_application_form_is_never_main_notice(tmp_path, monkeypatch):
    assert hasattr(sources, 'resolve_notice_bundle')
    from notice_repository import NoticeRepository
    monkeypatch.setattr(sources, 'official_attachments', lambda n: [('신청서', 'https://example.org/a.pdf', b'%PDF-form')])
    result = sources.resolve_notice_bundle({'provider':'LH', 'notice_id':'a'}, NoticeRepository(tmp_path / 'x.db'))
    assert result.status == 'needs_source'


def test_same_notice_hwp_and_pdf_uses_pdf_as_source(tmp_path, monkeypatch):
    from notice_repository import NoticeRepository
    monkeypatch.setattr(sources, 'official_attachments', lambda n: [
        ('모집공고문.hwp', 'https://example.org/모집공고문.hwp', b'PK-hwp'),
        ('모집공고문.pdf', 'https://example.org/모집공고문.pdf', b'%PDF-main'),
    ])
    monkeypatch.setattr(sources, '_notice_pdf_match_score', lambda *args: 100)
    repo=NoticeRepository(tmp_path/'pdf-priority.db')
    bundle=sources.resolve_notice_bundle({'provider':'LH','notice_id':'pdf-priority','title':'시험 단지'},repo)
    assert len(bundle.attachments)==1
    assert bundle.attachments[0].media_type=='application/pdf'
    assert bundle.metadata['main_sha256']==bundle.attachments[0].sha256


def test_residual_uses_residual_post_popup(monkeypatch):
    seen=[]
    class Response:
        text='<a href="https://static.applyhome.co.kr/ai/aia/getAtchmnfl.do?x=1">모집공고문 보기</a>'
        url='https://www.applyhome.co.kr/'
        def raise_for_status(self): pass
    class Session:
        def get(self,*a,**k): return Response()
        def post(self,url,**kwargs): seen.append(url); return Response()
    monkeypatch.setattr(sources.requests,'Session',Session)
    sources._applyhome_attachment_candidates({'house_manage_no':'1','pblanc_no':'1','routes':[{'kind':'residual'}]})
    assert 'selectAPTRemndrLttotPblancDetailView.do' in seen[0]


def test_transient_download_failure_does_not_replace_source_version(tmp_path,monkeypatch):
    from notice_repository import NoticeRepository
    from notice_contracts import NoticeKey
    repo=NoticeRepository(tmp_path/'x.db')
    monkeypatch.setattr(sources,'_notice_pdf_match_score',lambda *a:100)
    files=[('모집공고문','https://example.org/a.pdf',b'%PDF-one')]
    monkeypatch.setattr(sources,'official_attachments',lambda n:files)
    notice={'provider':'LH','notice_id':'a','name':'단지'}
    initial=sources.resolve_notice_bundle(notice,repo)
    files.clear()
    sources.resolve_notice_bundle(notice,repo)
    assert repo.get_current_bundle(NoticeKey('LH','a')).version==initial.version
    files.append(('모집공고문','https://example.org/a.pdf',b'%PDF-one'))
    assert sources.resolve_notice_bundle(notice,repo).status=='fetched'


def test_recent_same_notice_reuses_downloaded_bundle(tmp_path, monkeypatch):
    from notice_repository import NoticeRepository
    repo = NoticeRepository(tmp_path / 'cache.db')
    calls = []
    monkeypatch.setattr(sources, 'official_attachments', lambda notice: calls.append(notice['notice_id']) or
                        [('모집공고문', 'https://example.org/a.pdf', b'%PDF-one')])
    monkeypatch.setattr(sources, '_notice_pdf_match_score', lambda *args: 100)
    notice = {'provider': '청약홈', 'notice_id': 'cache-1', 'name': '같은 공고'}

    first = sources.resolve_notice_bundle(notice, repo, cache_ttl_seconds=900)
    second = sources.resolve_notice_bundle(notice, repo, cache_ttl_seconds=900)

    assert first.version == second.version
    assert calls == ['cache-1']
    repo.close()


def test_slow_failed_collection_does_not_hide_newly_approved_version(tmp_path,monkeypatch):
    from notice_repository import NoticeRepository
    from notice_contracts import NoticeBundle,NoticeKey
    repo=NoticeRepository(tmp_path/'race.db');key=NoticeKey('LH','a')
    repo.save_bundle(NoticeBundle(key,'v1',[],status='fetched'))
    def slow_failure(_notice):
        repo.save_bundle(NoticeBundle(key,'v2',[],status='published'))
        return []
    monkeypatch.setattr(sources,'official_attachments',slow_failure)
    sources.resolve_notice_bundle({'provider':'LH','notice_id':'a'},repo)
    assert repo._current(key)['version']=='v2'
    assert repo._current(key)['status']=='published'
