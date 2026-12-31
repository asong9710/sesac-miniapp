"""같은 공고문이 한글 파일과 PDF로 함께 올라온 경우의 원문 선택."""
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import pypdf
import pytest

import document_sources as sources
from notice_repository import NoticeRepository

LINES = ['시험단지 행복주택 예비입주자 모집공고', '접수기간 2027.1.5부터 2027.1.7까지', '모집호수', '120', '호', '보증금 87,600,000원']
PDF_TEXT = '- 1 -\n' + '\n'.join(LINES) + '\n- 2 -\n121 8'


def hwpx(lines):
    out = BytesIO()
    with ZipFile(out, 'w') as archive:
        archive.writestr('Contents/section0.xml', '<s>' + ''.join(f'<t>{line}</t>' for line in lines) + '</s>')
    return out.getvalue()


def changed(old, new):
    return [line.replace(old, new) for line in LINES]


@pytest.fixture
def pdf_text(monkeypatch):
    texts = {b'%PDF-a': PDF_TEXT, b'%PDF-b': PDF_TEXT + '\n정정'}
    monkeypatch.setattr(pypdf, 'PdfReader', lambda stream, strict=False: SimpleNamespace(
        pages=[SimpleNamespace(extract_text=lambda text=texts[stream.getvalue()]: text)]))


def resolve(tmp_path, monkeypatch, files):
    monkeypatch.setattr(sources, 'official_attachments', lambda notice: files)
    notice = {'provider': 'LH', 'notice_id': 'a', 'title': LINES[0]}
    return sources.resolve_notice_bundle(notice, NoticeRepository(tmp_path / 'x.db'))


def test_same_notice_in_two_formats_uses_the_pdf(tmp_path, monkeypatch, pdf_text):
    # 예약 실행은 PDF를 '모집공고문'이라는 이름으로 넘겨, 두 파일의 점수가 같아집니다.
    result = resolve(tmp_path, monkeypatch, [('모집공고문', 'https://e.org/1', b'%PDF-a'),
                                             ('시험단지공고문.hwpx', 'https://e.org/2', hwpx(LINES))])
    assert result.status == 'fetched'
    assert result.metadata['main_sha256'] == sha256(b'%PDF-a').hexdigest()
    assert len(result.attachments) == 2


@pytest.mark.parametrize('lines', [
    changed('2027.1.7', '2027.1.9'),    # PDF에 없는 숫자
    changed('2027.1.7', '2027.1.8'),    # 바뀐 숫자가 PDF 다른 곳에 있어도 문장이 다름
    changed('120', '121'),              # 짧은 칸의 숫자가 PDF 다른 곳에 있어도 앞뒤가 다름
    changed('보증금', '임대료'),          # 숫자는 같고 글자만 다름
])
def test_changed_notice_still_stops(tmp_path, monkeypatch, pdf_text, lines):
    result = resolve(tmp_path, monkeypatch, [('모집공고문', 'https://e.org/1', b'%PDF-a'),
                                             ('시험단지공고문.hwpx', 'https://e.org/2', hwpx(lines))])
    assert result.status == 'needs_source'


def test_correction_or_second_pdf_still_stops(tmp_path, monkeypatch, pdf_text):
    pdf = ('모집공고문', 'https://e.org/1', b'%PDF-a')
    for index, other in enumerate([('정정공고문.hwpx', 'https://e.org/2', hwpx(LINES)),
                                   ('모집공고문', 'https://e.org/3', b'%PDF-b')]):
        folder = tmp_path / str(index)
        folder.mkdir()
        assert resolve(folder, monkeypatch, [pdf, other]).status == 'needs_source'


def test_unreadable_or_empty_hwpx_is_not_a_twin(pdf_text):
    assert not sources.same_notice_text(b'%PDF-a', b'PK-broken')
    assert not sources.same_notice_text(b'%PDF-a', hwpx([]))


@pytest.mark.parametrize('title,role', [('별첨3.본인행정정보제공요구서.hwpx', 'guide'), ('정정공고문.pdf', 'correction'),
                                        ('입주자모집공고 변경 안내', 'correction'), ('모집공고문', 'notice')])
def test_attachment_role_reads_correction_as_a_word(title, role):
    assert sources.attachment_role(title) == role
