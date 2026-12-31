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


def test_lh_page_downloads_attachments_only(monkeypatch):
    page = 'https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do?panId=1'
    html = ('<a href="/lhapply/apply/wt/wrtanc/selectWrtancList.do?mi=1026">임대주택 공고</a>'
            '<a href="#none">공고 내용</a><a href="https://www.adobe.com/kr/pdf-reader.html">PDF 뷰어</a>'
            '<a href="javascript:fileDownLoad(\'11\');">모집공고문.pdf</a>'
            '<a href="/lhapply/lhFile.do?fileid=12">주택목록.xlsx</a>')
    asked = []

    class Response:
        text, url = html, page
        def raise_for_status(self): pass
        def iter_content(self, size): yield b'%PDF-file'
        def close(self): pass
    monkeypatch.setattr(sources, 'send', lambda call, url, **options: asked.append(url) or Response())
    found = sources.official_attachments({'notice_url': page})
    files = ['https://apply.lh.or.kr/lhapply/lhFile.do?fileid=11', 'https://apply.lh.or.kr/lhapply/lhFile.do?fileid=12']
    assert asked == [page, *files]
    assert [url for _, url, _ in found] == files


def test_other_sites_still_follow_plain_links(monkeypatch):
    page = 'https://www.i-sh.co.kr/view'

    class Response:
        text, url = '<a href="/file/notice.pdf">모집공고문</a>', page
        def raise_for_status(self): pass
        def iter_content(self, size): yield b'%PDF-file'
        def close(self): pass
    monkeypatch.setattr(sources, 'send', lambda call, url, **options: Response())
    assert [url for _, url, _ in sources.official_attachments({'notice_url': page})] == ['https://www.i-sh.co.kr/file/notice.pdf']


def test_oversized_attachment_is_skipped_before_download(monkeypatch):
    page = 'https://apply.lh.or.kr/lhapply/view'
    read = []

    class Response:
        text, url = '<a href="javascript:fileDownLoad(\'11\');">카탈로그.pdf</a><a href="javascript:fileDownLoad(\'12\');">모집공고문.pdf</a>', page
        def __init__(self, url): self.asked, self.headers = url, {'Content-Length': str(sources.MAX_NOTICE_BYTES + url.endswith('11'))}
        def raise_for_status(self): pass
        def iter_content(self, size): read.append(self.asked[-2:]); yield b'%PDF-file'
        def close(self): pass
    monkeypatch.setattr(sources, 'send', lambda call, url, **options: Response(url))
    assert [url[-2:] for _, url, _ in sources.official_attachments({'notice_url': page})] == ['12']
    assert read == ['12']


def test_saved_lh_files_are_downloaded_only_when_something_changed(tmp_path, monkeypatch):
    from notice_repository import NoticeRepository
    page = 'https://apply.lh.or.kr/lhapply/view'
    names = {'11': '모집공고문.pdf', '12': '주택목록.xlsx'}
    files = {'11': b'%PDF-main', '12': b'PK-list'}
    read, scored = [], []

    class Response:
        url = page
        def __init__(self, url):
            self.key = url[-2:]
            self.text = ''.join(f'<a href="javascript:fileDownLoad(\'{k}\');">{v}</a>' for k, v in names.items())
            self.headers = {'Content-Length': str(len(files.get(self.key, b'')))}
        def raise_for_status(self): pass
        def iter_content(self, size): read.append(self.key); yield files[self.key]
        def close(self): pass
    monkeypatch.setattr(sources, 'send', lambda call, url, **options: Response(url))
    monkeypatch.setattr(sources, '_notice_pdf_match_score', lambda data, *a: scored.append(data) or 100)
    repo = NoticeRepository(tmp_path / 'x.db')

    def resolve(title='시험 공고'):
        read.clear(), scored.clear()
        return sources.resolve_notice_bundle({'provider': 'LH', 'notice_id': 'a', 'title': title, 'notice_url': page}, repo)
    first = resolve()
    assert read == ['11', '12'] and first.status == 'fetched'

    again = resolve()
    assert read == [] and scored == []
    assert (again.version, again.status, again.attachments) == (first.version, 'fetched', first.attachments)
    assert again.metadata['main_sha256'] == first.metadata['main_sha256'] == sha256(b'%PDF-main').hexdigest()

    resolve('이름이 바뀐 공고')                    # 공고 이름이 바뀌면 저장된 파일로 다시 맞춰 봄
    assert read == [] and scored == [b'%PDF-main']

    files['12'] = b'PK-list-2'                      # 크기가 바뀜
    changed = resolve()
    assert read == ['12'] and changed.version != first.version and scored == [b'%PDF-main']
    assert changed.status == 'fetched'

    names['11'] = '모집공고문(수정).pdf'            # 크기는 같고 이름만 바뀜
    files['11'] = b'%PDF-MAIN'
    renamed = resolve()
    assert read == ['11'] and renamed.metadata['main_sha256'] == sha256(b'%PDF-MAIN').hexdigest()


def test_saved_files_are_found_in_older_versions(tmp_path):
    from notice_contracts import Attachment, NoticeBundle, NoticeKey
    from notice_repository import NoticeRepository
    repo, key = NoticeRepository(tmp_path / 'x.db'), NoticeKey('LH', 'a')
    at = 'https://apply.lh.or.kr/lhapply/lhFile.do?fileid='

    def item(data, number, title):
        digest = repo.save_bytes(data)
        return Attachment(digest, digest, 'guide', at + number, 'application/pdf', title)
    main, leaflet = item(b'%PDF-main', '1', '공고문'), item(b'%PDF-leaflet', '2', '팸플릿')
    repo.save_bundle(NoticeBundle(key, 'v1', [main, leaflet]))
    repo.save_bundle(NoticeBundle(key, 'v2', [main]))
    saved = sources.saved_lh_files(key, repo)
    assert saved[(at + '2', '팸플릿', 12)].sha256 == leaflet.sha256 and len(saved) == 2
    # 번호·이름·크기가 같은데 내용이 다른 기록이 둘이면 어느 쪽인지 알 수 없어 다시 받습니다.
    repo.save_bundle(NoticeBundle(key, 'v3', [item(b'%PDF-LEAFLET', '2', '팸플릿')]))
    assert sources.saved_lh_files(key, repo)[(at + '2', '팸플릿', 12)] is None
