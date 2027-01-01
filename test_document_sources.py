from pathlib import Path

from document_sources import (_applyhome_attachment_candidates, cached_document_matches,
                              parse_pdf, resolve_notice_pdf)


def test_parse_pdf_preserves_every_page_and_points_to_original_url():
    path = next(Path("data/notice_sources").glob("*.pdf"), None)
    if path is None:
        import pytest
        pytest.skip("로컬 공고문 예제가 없는 환경입니다.")
    data = path.read_bytes()

    document = parse_pdf(data, notice_id="sample-1", source_url="https://example.org/notice.pdf")

    assert document["page_count"] > 16
    assert len(document["pages"]) == document["page_count"]
    assert all(page.get("layout_text") for page in document["pages"])
    assert all(page["source_url"].startswith("https://example.org/notice.pdf#page=")
               for page in document["pages"])
    assert document["sha256"]


def test_cached_document_is_reused_only_when_current_pdf_content_matches():
    from hashlib import sha256

    data = b"%PDF-current notice"
    document = {"sha256": sha256(data).hexdigest()}

    assert cached_document_matches({"status": "found", "data": data}, document)
    assert not cached_document_matches({"status": "found", "data": b"%PDF-corrected notice"}, document)
    assert not cached_document_matches({"status": "needs_source", "data": None}, document)


def test_resolve_notice_pdf_automatically_finds_single_notice_attachment(monkeypatch):
    class Response:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        content = '<a href="/files/notice.pdf">테스트 공고 모집공고문 PDF</a>'.encode()
        url = "https://builder.example/notice/1"

        def raise_for_status(self):
            pass

    pdf = b"%PDF-1.4 fake-pdf"
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        response = Response()
        if url.endswith("notice.pdf"):
            response.headers = {"content-type": "application/pdf"}
            response.content = pdf
            response.url = url
        return response

    monkeypatch.setattr("document_sources.requests.get", get)
    monkeypatch.setattr("document_sources._applyhome_attachment_candidates", lambda notice: [])

    result = resolve_notice_pdf({"homepage": "https://builder.example/notice/1", "name": "테스트 공고"})

    assert result["status"] == "found"
    assert result["url"] == "https://builder.example/files/notice.pdf"
    assert result["data"] == pdf
    assert len(calls) == 2


def test_resolve_notice_pdf_holds_when_page_has_no_unambiguous_notice_pdf(monkeypatch):
    class Response:
        status_code = 200
        headers = {"content-type": "text/html"}
        content = '<a href="/files/a.pdf">모집공고문</a><a href="/files/b.pdf">입주자 모집공고</a>'.encode()
        url = "https://builder.example/notice/1"

        def raise_for_status(self):
            pass

    monkeypatch.setattr("document_sources.requests.get", lambda *a, **k: Response())
    monkeypatch.setattr("document_sources._applyhome_attachment_candidates", lambda notice: [])

    result = resolve_notice_pdf({"homepage": "https://builder.example/notice/1", "name": "테스트 공고"})

    assert result["status"] == "needs_source"
    assert result["data"] is None


def test_resolve_notice_pdf_downloads_all_candidates_and_selects_best_match(monkeypatch):
    class Response:
        def __init__(self, url, content, content_type):
            self.url = url
            self.content = content
            self.headers = {"content-type": content_type}
            self.encoding = "utf-8"

        def raise_for_status(self):
            pass

    page = Response("https://builder.example/notice/1", (
        '<a href="/files/other.pdf">기타 공고문</a>'
        '<a href="/files/match.pdf">공고문</a>'
    ).encode(), "text/html")
    downloaded = []

    def get(url, **kwargs):
        if url.endswith("/notice/1"):
            return page
        downloaded.append(url)
        return Response(url, b"%PDF-1.4 " + url.encode(), "application/pdf")

    monkeypatch.setattr("document_sources.requests.get", get)
    monkeypatch.setattr("document_sources._applyhome_attachment_candidates", lambda notice: [])
    monkeypatch.setattr("document_sources._notice_pdf_match_score",
                        lambda data, label, notice: 100 if b"match.pdf" in data else 0)

    result = resolve_notice_pdf({"homepage": "https://builder.example/notice/1", "name": "테스트 공고"})

    assert set(downloaded) == {"https://builder.example/files/other.pdf", "https://builder.example/files/match.pdf"}
    assert result["status"] == "found"
    assert result["url"].endswith("match.pdf")


def test_applyhome_detail_page_discovers_non_pdf_suffix_attachment_link(monkeypatch):
    class Response:
        def __init__(self, text=""):
            self.text = text

        def raise_for_status(self):
            pass

    class Session:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append(("get", url, kwargs))
            return Response()

        def post(self, url, data, **kwargs):
            self.calls.append(("post", url, data, kwargs))
            return Response('<a href="https://static.applyhome.co.kr/ai/aia/getAtchmnfl.do?houseManageNo=1&amp;pblancNo=2&amp;atchmnflSeqNo=3&amp;atchmnflSn=5" class="radius_btn">모집공고문 보기</a>')

    session = Session()
    monkeypatch.setattr("document_sources.requests.Session", lambda: session)

    candidates = _applyhome_attachment_candidates({"house_manage_no": "1", "pblanc_no": "2"})

    assert len(candidates) == 1
    assert candidates[0][0] == "모집공고문 보기"
    assert "atchmnflSeqNo=3" in candidates[0][1]
    assert [call[0] for call in session.calls] == ["get", "post"]


def test_notice_bundle_ttl_is_invalidated_when_document_processor_version_changes(monkeypatch):
    from datetime import datetime,timezone
    from notice_contracts import NoticeBundle,NoticeKey
    import document_sources
    from notice_repository import fingerprint
    notice={'provider':'청약홈','notice_id':'version-refresh','name':'공고'}
    old=NoticeBundle(NoticeKey('청약홈','version-refresh'),'old-v',[],status='fetched',
        metadata={'checked_at':datetime.now(timezone.utc).isoformat(),
                  'notice_fingerprint':fingerprint(notice),
                  'document_processor_version':str(int(document_sources.DOCUMENT_PROCESSOR_VERSION)-1)})
    calls=[]
    class Repo:
        def get_current_bundle(self,_key): return old
        def all_attachments(self,_key): return []
        def save_bundle(self,_bundle,**_kwargs): pass
        def mark_status(self,*_args,**_kwargs): pass
        def save_bytes(self,_data): return 'digest'
    monkeypatch.setattr(document_sources,'official_attachments',lambda *_a,**_k:calls.append('refreshed') or [])

    document_sources.resolve_notice_bundle(notice,Repo(),cache_ttl_seconds=900)

    assert calls==['refreshed']
