"""PDF 원문을 전체 페이지·표·각주·출처 위치를 보존해 읽습니다."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from hashlib import sha256
from html.parser import HTMLParser
import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests

from notice_index import extract_document
from web_retry import send

SOURCE_TIMEOUT = 20
MAX_NOTICE_BYTES = 30 * 1024 * 1024
DOCUMENT_PROCESSOR_VERSION = '16'
APPLYHOME_LIST_URL = "https://www.applyhome.co.kr/ai/aia/selectAPTLttotPblancListView.do"
APPLYHOME_DETAIL_URL = "https://www.applyhome.co.kr/ai/aia/selectAPTLttotPblancDetail.do"
EXCLUDED_ATTACHMENT = re.compile(r"Q\s*&?\s*A|FAQ|질의|문답|팸플릿|팜플렛|리플렛|홍보|별첨|양식|서식|위임장|신청서|체크리스트", re.I)


class _AttachmentLinks(HTMLParser):
    """공고 페이지의 PDF 링크와 화면 표시명을 함께 읽습니다."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            self.current = {"href": dict(attrs).get("href", ""), "text": []}

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"].append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self.current is not None:
            self.current["text"] = " ".join(self.current["text"]).strip()
            self.links.append(self.current)
            self.current = None


def _is_pdf_url(url: str) -> bool:
    parsed = urlparse(url)
    path = parsed.path.lower()
    return path.endswith(".pdf") or (
        parsed.hostname == "static.applyhome.co.kr" and path == "/ai/aia/getatchmnfl.do"
    )


def cached_document_matches(source: dict | None, document: dict | None) -> bool:
    """새로 확인한 PDF 내용이 캐시된 파싱 문서와 같은지 비교합니다."""
    if not source or source.get("status") != "found" or not isinstance(document, dict):
        return False
    data = source.get("data")
    return isinstance(data, bytes) and document.get("sha256") == sha256(data).hexdigest()


class SourceUnavailable(requests.RequestException):
    """공식 사이트에 잠시 닿지 못했습니다. 공고문이 없다는 뜻이 아닙니다."""


def _raise_if_unavailable(exc):
    """시간 초과·연결 끊김·서버 오류면 올리고, 없는 주소(4xx) 같은 확정된 답은 그대로 둡니다.

    둘을 섞으면 사이트가 잠깐 멈춘 것만으로 이미 공개된 분석이 내려갑니다."""
    status = getattr(getattr(exc, 'response', None), 'status_code', None)
    if (isinstance(exc, (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError))
            or (isinstance(status, int) and status >= 500)):
        raise SourceUnavailable('공식 사이트가 응답하지 않습니다.') from exc


def _applyhome_attachment_candidates(notice: dict) -> list[tuple[str, str]]:
    """청약홈 상세 팝업의 첨부 링크를 공고 식별자로 조회합니다."""
    house_id = str(notice.get("house_manage_no") or "").strip()
    notice_id = str(notice.get("pblanc_no") or "").strip()
    if not house_id or not notice_id:
        return []
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        session = requests.Session()
        # 청약홈 상세 팝업은 목록 페이지 세션을 만든 뒤 POST로 열어야 첨부 링크가 포함됩니다.
        send(session.get, APPLYHOME_LIST_URL, timeout=SOURCE_TIMEOUT, headers=headers).raise_for_status()
        residual = any(r.get("kind") == "residual" for r in notice.get("routes", []))
        detail_url = "https://www.applyhome.co.kr/ai/aia/selectAPTRemndrLttotPblancDetailView.do" if residual else APPLYHOME_DETAIL_URL
        response = send(
            session.post,
            detail_url,
            data={"houseManageNo": house_id, "pblancNo": notice_id, "gvPgmId": "AIA01M02" if residual else "AIA01M01"},
            timeout=SOURCE_TIMEOUT,
            headers={**headers, "Referer": APPLYHOME_LIST_URL},
        )
        response.raise_for_status()
        parser = _AttachmentLinks()
        parser.feed(response.text)
        found = []
        for link in parser.links:
            label, href = link["text"], link["href"].strip()
            target = urljoin(getattr(response, "url", APPLYHOME_DETAIL_URL), href)
            if _is_pdf_url(target) and re.search(r"모집\s*공고|공고문|입주자\s*모집", label):
                found.append((label, target))
        return list(dict.fromkeys(found))
    except requests.RequestException as exc:
        _raise_if_unavailable(exc)
        return []


LH_LIST_URL = "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancList.do?mi=1027"
LH_DETAIL_URL = "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do"
LH_FILE_URL = "https://apply.lh.or.kr/lhapply/lhFile.do?fileid="


def _sale_title(value) -> str:
    """청약홈과 LH 가 같은 공고를 조금씩 달리 적는 부분만 지워 견줍니다."""
    text = re.sub(r"\[[^\]]*공고[^\]]*\]|\(?본청약\)?|입주자\s*모집\s*공고", "", str(value or ""))
    return _normalized_title(re.sub(r"(?<=[가-힣])지구(?=\s)", "", text))


def _lh_attachment_candidates(notice: dict) -> list[tuple[str, str]]:
    """LH 공공분양은 청약홈에 공고문이 없어 LH 청약플러스에서 이름이 같은 공고를 찾습니다.

    이름이 정확히 같은 공고만 씁니다. 정정공고가 있으면 가장 나중에 올라온 것을 고릅니다."""
    if urlparse(str(notice.get("homepage") or "")).hostname != "apply.lh.or.kr":
        return []
    name = str(notice.get("name") or "")
    words = re.sub(r"(?<=[가-힣])지구$", "", name.split()[0]) if name.split() else ""
    if len(words) < 2:
        return []
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        response = send(requests.post, LH_LIST_URL, data={"panNm": words}, timeout=SOURCE_TIMEOUT, headers=headers)
        response.raise_for_status()
        matches = []
        for tag, body in re.findall(r"<a\b([^>]*\bwrtancInfoBtn\b[^>]*)>(.*?)</a>", response.text, re.S):
            ids = dict(re.findall(r'data-(id[1-4])="(\d+)"', tag))
            body = re.sub(r"<!--.*?-->|<em\b.*?</em>|<[^>]+>", " ", body, flags=re.S)
            if len(ids) == 4 and _sale_title(body) == _sale_title(name):
                matches.append(ids)
        if not matches:
            return []
        latest = max(matches, key=lambda ids: int(ids["id1"]))
        detail = send(requests.get, LH_DETAIL_URL, params={
            "panId": latest["id1"], "ccrCnntSysDsCd": latest["id2"], "uppAisTpCd": latest["id3"],
            "aisTpCd": latest["id4"], "mi": "1027"}, timeout=SOURCE_TIMEOUT, headers=headers)
        detail.raise_for_status()
        found = []
        parser = _AttachmentLinks()
        parser.feed(detail.text)
        for link in parser.links:
            file_id = re.search(r"fileDownLoad\s*\(\s*['\"](\d+)", link["href"])
            label = link["text"]
            if (file_id and label.lower().endswith(".pdf") and re.search(r"공고문|모집\s*공고", label)
                    and not EXCLUDED_ATTACHMENT.search(label)):
                found.append((label, LH_FILE_URL + file_id.group(1)))
        return list(dict.fromkeys(found))
    except requests.RequestException as exc:
        _raise_if_unavailable(exc)
        return []


def _normalized_title(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", str(value or "")).lower()


def _notice_pdf_match_score(data: bytes, label: str, notice: dict) -> int:
    """공고명 및 API 식별정보와 파일명·PDF 본문을 대조해 원문 후보를 매깁니다."""
    from io import BytesIO
    from pypdf import PdfReader

    expected = _normalized_title(notice.get("name"))
    label_text = _normalized_title(label)
    score = 0
    if expected and expected in label_text:
        score += 80
    elif expected and label_text and label_text in expected and len(label_text) >= 5:
        score += 45
    try:
        reader = PdfReader(BytesIO(data), strict=False)
        body = _normalized_title(" ".join(page.extract_text() or "" for page in reader.pages[:5]))
    except Exception:
        return score
    if expected and expected in body:
        score += 100
    elif expected:
        terms = [term for term in re.findall(r"[가-힣]{2,}|[0-9]{3,}", str(notice.get("name") or ""))]
        matching = sum(_normalized_title(term) in body for term in terms)
        score += min(60, matching * 15)
    for key in ("house_manage_no", "pblanc_no"):
        value = _normalized_title(notice.get(key))
        if value and value in body:
            score += 50
    return score


def resolve_notice_pdf(notice: dict) -> dict:
    """청약 API의 사업주체 공고 페이지에서 모집공고 PDF를 자동으로 찾습니다.

    후보가 하나로 좁혀지지 않거나 PDF를 확인하지 못하면 분석을 보류합니다.
    사용자가 파일을 직접 올리는 대체 흐름은 제공하지 않습니다.
    """
    page_url = str(notice.get("homepage") or "").strip()
    candidates = _applyhome_attachment_candidates(notice)
    try:
        parsed = urlparse(page_url)
        if page_url and parsed.scheme in {"http", "https"} and parsed.netloc:
            response = send(requests.get, page_url, timeout=SOURCE_TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
            response.raise_for_status()
            if len(response.content) <= MAX_NOTICE_BYTES:
                parser = _AttachmentLinks()
                parser.feed(response.content.decode(getattr(response, "encoding", None) or "utf-8", errors="replace"))
                for link in parser.links:
                    href, label = link["href"].strip(), link["text"]
                    target = urljoin(response.url, href)
                    if not _is_pdf_url(target) or EXCLUDED_ATTACHMENT.search(label):
                        continue
                    if re.search(r"모집\s*공고|공고문|입주자\s*모집", label) or "공고" in _normalized_title(target):
                        candidates.append((label or target.rsplit("/", 1)[-1], target))
        candidates = list(dict.fromkeys(candidates))
        unique = list(dict.fromkeys((label, url) for label, url in candidates))
        if not unique:
            return {"status": "needs_source", "data": None, "url": "", "message": "청약홈 상세 공고와 연결된 공식 페이지에서 모집공고 PDF 후보를 찾지 못했습니다."}
        scored = []
        for label, pdf_url in unique[:12]:
            try:
                pdf_response = send(requests.get, pdf_url, timeout=SOURCE_TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
                pdf_response.raise_for_status()
                data = pdf_response.content
                if len(data) > MAX_NOTICE_BYTES or not data.lstrip().startswith(b"%PDF-"):
                    continue
                score = _notice_pdf_match_score(data, label, notice)
                scored.append((score, label, pdf_response.url, data))
            except requests.RequestException:
                continue
        if not scored:
            return {"status": "needs_source", "data": None, "url": "", "message": "공식 공고 PDF 후보를 내려받지 못했습니다."}
        scored.sort(key=lambda item: item[0], reverse=True)
        if scored[0][0] < 30 or (len(scored) > 1 and scored[0][0] == scored[1][0]):
            return {"status": "needs_source", "data": None, "url": "", "message": "다운로드한 PDF 후보에서 해당 공고 원문을 하나로 판별하지 못했습니다."}
        _, _, selected_url, selected_data = scored[0]
        return {"status": "found", "data": selected_data, "url": selected_url, "message": "공고명과 원문 내용을 대조해 공식 모집공고 PDF를 찾았습니다."}
    except (requests.RequestException, UnicodeError, ValueError):
        return {"status": "needs_source", "data": None, "url": "", "message": "공식 공고 페이지에서 원문 PDF를 가져오지 못했습니다."}


def parse_pdf(data: bytes, notice_id: str, source_url: str = "", columns: int = 1) -> dict:
    """공고 PDF 전체를 색인하고, 원문 텍스트가 없는 쪽을 OCR 필요로 표시합니다."""
    digest = sha256(data).hexdigest()
    source = {
        "key": notice_id,
        "notice_id": notice_id,
        "file_id": digest[:16],
        "sha256": digest,
        "page_count": None,
        "columns": columns,
        "source_url": source_url,
    }
    # 기존 추출기의 정확한 페이지 수 검사를 위해 PDF 원문에서 페이지 수를 구합니다.
    from io import BytesIO
    from pypdf import PdfReader
    reader = PdfReader(BytesIO(data), strict=False)
    if reader.is_encrypted or not reader.pages:
        raise ValueError("암호화됐거나 비어 있는 PDF입니다.")
    source["page_count"] = len(reader.pages)
    document = extract_document(data, source)
    # 표의 열 정렬을 보존해 공급금액·납부일정처럼 숫자 열이 많은 표를 읽습니다.
    for parsed_page, pdf_page in zip(document.get('pages', []), reader.pages):
        parsed_page['layout_text'] = pdf_page.extract_text(extraction_mode='layout') or parsed_page.get('text', '')
    # 텍스트 기반 표는 셀과 병합 셀 정보를 보존하는 pdfplumber 표 결과를 함께 저장합니다.
    import pdfplumber
    from subscription_document_tables import extract_three_installment_rows
    with pdfplumber.open(BytesIO(data)) as table_pdf:
        carry=None
        for page_number,(parsed_page, pdf_page) in enumerate(zip(document.get('pages', []), table_pdf.pages),start=1):
            page_text = parsed_page.get('layout_text', '')
            # 1쪽 "단지 주요정보" 상자입니다. 글자 위치로 읽으면 가운데 맞춤 때문에 값이
            # 옆 칸으로 밀립니다. 테두리로 자르면 칸 번호가 그대로 맞습니다.
            if re.search(r'단지\s*주요정보|전매\s*제한|재당첨\s*제한', page_text):
                parsed_page['summary_tables'] = [
                    table.extract() for table in pdf_page.find_tables(
                        {'vertical_strategy': 'lines', 'horizontal_strategy': 'lines'})]
            if re.search(r'공급\s*금액.*납부\s*일정|계약금.*중도금.*잔금', page_text, re.S):
                settings = {'vertical_strategy': 'text', 'horizontal_strategy': 'lines',
                            'min_words_vertical': 2}
                found = pdf_page.find_tables(settings)
                parsed_page['layout_tables'] = [table.extract() for table in found]
                # 표마다 그 위의 ■ 제목을 함께 적어, 분양대금 표와 발코니·옵션 표를 가릅니다.
                parsed_page['layout_row_titles'] = [table_row_headings(pdf_page, table) for table in found]

            # 선으로도 뽑습니다. 열을 글자로 잡으면 129,069,809 가 "1 129" + ",069,809" 로
            # 쪼개지는데, 테두리를 따라 자르면 칸이 온전합니다. 공급금액 표는 여러 쪽에
            # 걸치고 이어지는 쪽에는 설명 글이 없으므로, 표 머리글만 보고도 엽니다.
            if (re.search(r'공급\s*금액.*납부\s*일정|계약금.*중도금.*잔금', page_text, re.S)
                    or (re.search(r'약식\s*표기', page_text)
                        and re.search(r'분양\s*가격|공급\s*금액|분양\s*대금', page_text))):
                ruled = pdf_page.find_tables({'vertical_strategy': 'lines',
                                              'horizontal_strategy': 'lines'})
                parsed_page['supply_tables'] = [table.extract() for table in ruled]
                parsed_page['supply_row_titles'] = [table_row_headings(pdf_page, table) for table in ruled]
            if (re.search(r'공급\s*금액\s*표',page_text) and
                    re.search(r'계약금',page_text) and re.search(r'잔금',page_text)):
                # 점선 표는 짧은 선 조각까지 연결해야 병합된 주택형 셀을 보존한다.
                parsed_page['cash_only_tables'] = pdf_page.extract_tables({
                    'vertical_strategy':'lines','horizontal_strategy':'lines',
                    'edge_min_length':0.2,'edge_min_length_prefilter':0.1,'join_tolerance':3})
            if re.search(r'계약금.*중도금.*잔금',page_text,re.S) and re.search(r'1회\s*\(\s*20\s*%\s*\)',page_text):
                parsed_page['three_installment_rows'],carry=extract_three_installment_rows(pdf_page,page_number,carry)
            else:
                carry=None
    document["attachment_role"] = "notice"
    document["ocr_status"] = ("needs_ocr" if any(not page["text"].strip()
                                                   for page in document["pages"])
                              else "text_available")
    return document


def attachment_role(title: str) -> str:
    for pattern, role in ((r'신청서|위임장|서식|양식', 'form'), (r'(?<!행)정정|변경', 'correction'),
                          (r'가격|옵션|분양가', 'price'), (r'공급.*목록|주택.*목록|공급.*내역', 'supply'),
                          (r'공고|입주자.*모집', 'notice')):
        if re.search(pattern, title):
            return role
    return 'guide'


def same_notice_text(pdf: bytes, hwpx: bytes) -> bool:
    """한글 파일과 PDF가 같은 공고문인지 내용으로 확인합니다.

    비슷한 정도로는 날짜 하나만 바뀐 정정본을 가르지 못합니다. 그래서 한글 파일의 글 조각과
    숫자가 PDF에 빠짐없이 있을 때만 같다고 봅니다. PDF에만 있는 쪽 번호 등은 허용합니다.
    짧은 숫자 칸은 다른 곳의 같은 숫자와 겹치기 쉬워 앞이나 뒤 조각과 이어서 찾습니다.
    """
    from io import BytesIO
    from pypdf import PdfReader

    def plain(text):
        return re.sub(r'[^\w]', '', unicodedata.normalize('NFKC', text))

    try:
        pdf_text = ' '.join(page.extract_text() or '' for page in PdfReader(BytesIO(pdf), strict=False).pages)
        pages = parse_attachment(hwpx, '', 'application/hwpx', '')['pages']
    except Exception:
        return False  # 읽지 못하면 같다고 단정하지 않습니다.
    hwpx_text = '\n'.join(page['text'] for page in pages)
    if Counter(re.findall(r'\d+', hwpx_text)) - Counter(re.findall(r'\d+', pdf_text)):
        return False
    body = plain(pdf_text)
    pieces = [piece for piece in map(plain, hwpx_text.split('\n')) if piece]
    for index, piece in enumerate(pieces):
        if piece not in body:
            return False
        if len(piece) < 8 and re.search(r'\d', piece) and len(pieces) > 1:
            joined = [''.join(pieces[index - 1:index + 1])] if index else []
            joined += [''.join(pieces[index:index + 2])] if index + 1 < len(pieces) else []
            if not any(text in body for text in joined):
                return False
    return bool(pieces)


def _drop_hwpx_twins(main, contents):
    """최고점이 같은 본문이 PDF 하나와 그 한글 파일뿐이면 PDF만 남깁니다."""
    top = [item for item in main if item[0] == main[0][0]] if main else []
    pdfs = [digest for _, digest in top if contents[digest][:2] == ('notice', 'application/pdf')]
    others = [digest for _, digest in top if digest not in pdfs]
    if (len(pdfs) != 1 or not others
            or any(contents[digest][:2] != ('notice', 'application/hwpx') for digest in others)
            or not all(same_notice_text(contents[pdfs[0]][2], contents[digest][2]) for digest in others)):
        return main
    return [item for item in main if item[1] not in others]


@dataclass(frozen=True)
class SavedFile:
    """저장소에 이미 있어 내려받지 않은 첨부입니다."""
    sha256: str
    media_type: str


def saved_lh_files(key, repo) -> dict:
    """지난번에 저장한 LH 첨부를 (주소, 이름, 크기)로 찾을 수 있게 모읍니다."""
    saved, seen = {}, {}
    for item in repo.all_attachments(key):
        if urlparse(item.source_url).hostname == 'apply.lh.or.kr':
            if item.sha256 not in seen:
                seen[item.sha256] = repo.saved_size(item.sha256)
            if not seen[item.sha256]:
                continue
            place = (item.source_url, item.title, seen[item.sha256])
            if place in saved and saved[place].sha256 != item.sha256:
                saved[place] = None  # 내용이 다른데 셋이 모두 같으면 구분할 수 없어 다시 받습니다.
            else:
                saved[place] = SavedFile(item.sha256, item.media_type)
    return saved


def official_attachments(notice: dict, supplied_attachments=None, saved=None, lost=None) -> list[tuple[str, str, bytes | SavedFile]]:
    """공식 상세에 연결된 파일을 모은다. LH 함수 링크와 SH/GH 직접 링크를 지원한다.

    saved 에 주소·이름·크기가 모두 같은 파일이 있으면 내려받지 않고 SavedFile 로 돌려준다.
    상세 페이지를 열지 못해 받은 공고문만 돌려줄 때는 그 주소를 lost 에 적는다."""
    candidates = _applyhome_attachment_candidates(notice) if notice.get('house_manage_no') else []
    page_url = notice.get('notice_url') or notice.get('homepage') or ''
    if notice.get('house_manage_no') and not candidates:
        candidates = _lh_attachment_candidates(notice)
        if candidates:
            page_url = ''  # 공고를 찾았으면 LH 첫 화면의 다른 링크는 훑지 않습니다.
    if page_url:
        try:
            response = send(requests.get, page_url, timeout=SOURCE_TIMEOUT, headers={'User-Agent': 'Mozilla/5.0'})
            response.raise_for_status()
            parser = _AttachmentLinks()
            parser.feed(response.text)
            for link in parser.links:
                href, title = link['href'], link['text']
                if not re.search(r'pdf|xlsx|hwpx|hwp|공고|가격|옵션|목록', title + href, re.I):
                    continue
                lh = re.search(r"fileDownLoad\s*\(\s*['\"]([A-Za-z0-9_-]+)", href)
                on_lh = urlparse(page_url).hostname == 'apply.lh.or.kr'
                if lh and on_lh:
                    url = 'https://apply.lh.or.kr/lhapply/lhFile.do?fileid=' + lh.group(1)
                elif on_lh and 'lhFile.do' not in href:
                    continue  # 메뉴와 안내 페이지입니다. 첨부가 아니어서 받아도 모두 버렸습니다.
                else:
                    url = urljoin(response.url, href)
                if urlparse(url).scheme in ('https', 'http'):
                    candidates.append((title, url))
        except requests.RequestException as exc:
            if not candidates and not supplied_attachments:
                _raise_if_unavailable(exc)
            if lost is not None:
                lost.append(page_url)
    supplied = list(supplied_attachments or [])
    supplied_urls = {item.source_url for item in supplied}
    found = [(item.title, item.source_url, item.data) for item in supplied]
    for title, url in dict.fromkeys(candidates):
        if attachment_role(title) == 'form' or url in supplied_urls:
            continue
        try:
            response = send(requests.get, url, timeout=SOURCE_TIMEOUT, headers={'User-Agent': 'Mozilla/5.0'}, stream=True)
            response.raise_for_status()
            length = str(getattr(response, 'headers', {}).get('Content-Length') or '')
            if length.isdigit() and int(length) > MAX_NOTICE_BYTES:
                response.close()
                continue  # 받아도 버릴 크기라 내려받지 않습니다.
            same = (saved or {}).get((url, title, int(length))) if length.isdigit() else None
            if same:
                response.close()
                found.append((title, url, same))
                continue
            parts, size = [], 0
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > MAX_NOTICE_BYTES:
                    break
                parts.append(chunk)
            response.close()
            data = b''.join(parts)
            if size <= MAX_NOTICE_BYTES and (data.lstrip().startswith(b'%PDF-') or data.startswith(b'PK')):
                found.append((title, url, data))
        except requests.RequestException as exc:
            _raise_if_unavailable(exc)  # 첨부 하나만 빠져도 다른 공고 버전으로 저장됩니다.
            continue
    return found


UNREAD_ROLES = ('form', 'guide')  # 신청 서식과 안내 자료는 분석에서 읽지 않습니다.


def _same_reading(before, after):
    """분석이 읽는 파일과 본문이 같은지 봅니다. 평면도 같은 안내 자료만 달라졌으면 같습니다."""
    def read(bundle):
        return {(a.sha256, a.role, a.source_url) for a in bundle.attachments if a.role not in UNREAD_ROLES}
    main = after.metadata.get('main_sha256')
    return bool(main) and main == before.metadata.get('main_sha256') and read(before) == read(after)


def resolve_notice_bundle(notice: dict, repo=None, *, cache_ttl_seconds=0, supplied_attachments=None):
    from notice_contracts import NoticeKey, NoticeBundle, Attachment
    from notice_repository import fingerprint, open_repository
    owned = repo is None
    repo = repo or open_repository()
    try:
        key = NoticeKey(str(notice.get('provider') or notice.get('organization') or '공공임대'), str(notice['notice_id']))
        observed = repo.get_current_bundle(key)
        notice_fingerprint = fingerprint(notice)
        if (not supplied_attachments and observed and observed.status == 'fetched' and cache_ttl_seconds > 0
                and observed.metadata.get('document_processor_version') == DOCUMENT_PROCESSOR_VERSION):
            cached_at = observed.metadata.get('checked_at')
            if (observed.metadata.get('notice_fingerprint') == notice_fingerprint and cached_at):
                try:
                    age = (datetime.now(timezone.utc) - datetime.fromisoformat(cached_at)).total_seconds()
                    if 0 <= age < cache_ttl_seconds:
                        return observed
                except (TypeError, ValueError):
                    pass
        options = {}
        if supplied_attachments:
            options['supplied_attachments'] = supplied_attachments
        saved = saved_lh_files(key, repo) if observed else {}
        if saved:
            options['saved'] = saved
        lost = []
        if supplied_attachments and observed:
            options['lost'] = lost
        files = official_attachments(notice, **options)
        if lost and {sha256(item.data).hexdigest() for item in supplied_attachments} <= {a.sha256 for a in observed.attachments}:
            # 공고문은 그대로이고 첨부 목록만 못 열었습니다. 공고문만 담긴 묶음으로 바꾸지 않고 지난 기록을 씁니다.
            state = repo.current_state(key) or {}
            return replace(observed, status='needs_source') if state.get('status') == 'needs_source' else observed
        key = NoticeKey(str(notice.get('provider') or notice.get('organization') or '공공임대'), str(notice['notice_id']))
        attachments = []
        main = []
        contents = {}
        for title, url, data in files:
            role = attachment_role(title)
            if isinstance(data, SavedFile):
                attachments.append(Attachment(data.sha256, data.sha256, role, url, data.media_type, title))
                continue
            digest = repo.save_bytes(data)
            media = 'application/pdf' if data.lstrip().startswith(b'%PDF-') else ('application/hwpx' if 'hwpx' in (title + url).lower() else 'application/xlsx')
            attachments.append(Attachment(digest, digest, role, url, media, title))
        version = fingerprint(sorted((a.sha256, a.role, a.source_url) for a in attachments))
        title_now = notice.get('name') or notice.get('title')
        # 파일이 하나도 안 바뀌었고 받지 않은 파일이 있으면, 같은 파일로 이미 정한 본문을 그대로 씁니다.
        settled = (observed.metadata.get('main_sha256') if saved and observed.version == version
                   and observed.status == 'fetched' and any(isinstance(data, SavedFile) for _, _, data in files)
                   and (observed.facts.get('name') or observed.facts.get('title')) == title_now else None)
        for item, (title, url, data) in zip(attachments, files):
            role, digest, media = item.role, item.sha256, item.media_type
            if role in ('notice', 'correction') and not settled:
                if isinstance(data, SavedFile):
                    data = repo.read_bytes(digest)
                if media == 'application/pdf':
                    score = _notice_pdf_match_score(data, title, {**notice, 'name': notice.get('name') or notice.get('title')})
                else:
                    parsed = parse_attachment(data, key.source_id, media, url)
                    expected = _normalized_title(notice.get('name') or notice.get('title'))
                    body = _normalized_title(' '.join(p['text'] for p in parsed['pages']))
                    score = 100 if expected and expected in body else 0
                main.append((score, digest))
                contents[digest] = (role, media, data)
        main = [(100, settled)] if settled else _drop_hwpx_twins(sorted(set(main), reverse=True), contents)
        status = 'fetched' if main and main[0][0] >= 30 and (len(main) == 1 or main[0][0] > main[1][0]) else 'needs_source'
        # 내용이 다른 여러 본문이 동점이면 회차/정정 관계를 확인하기 전까지 결론을 만들지 않는다.
        bundle = NoticeBundle(key, version, attachments, status=status, facts=notice,
                              metadata={'main_sha256': main[0][1] if status == 'fetched' else None,
                                        'source_status': '공식 원문 확보' if status == 'fetched' else '본문 식별 또는 공식 첨부 확인 필요',
                                        'document_processor_version': DOCUMENT_PROCESSOR_VERSION,
                                        'checked_at': datetime.now(timezone.utc).isoformat(),
                                        'notice_fingerprint': notice_fingerprint})
        if (status == 'fetched' and observed and observed.status == 'fetched' and observed.version != version
                and _same_reading(observed, bundle) and (repo.current_state(key) or {}).get('status') == 'published'):
            # 현재 기록을 바꾸면 공개한 분석이 풀립니다. 그때 카카오가 끊겨 입지 자료 없는 분석이
            # 멀쩡한 분석을 대신한 일이 있어(1월 1일 예약 실행), 분석할 내용이 같으면 그대로 둡니다.
            return observed
        if status == 'fetched':
            repo.save_bundle(bundle, **({'replacing': observed.version} if observed else {}))
        else:
            if observed:
                repo.mark_status(key, status, version=observed.version)
        return bundle
    finally:
        if owned:
            repo.close()


def parse_attachment(data: bytes, notice_id: str, media_type: str, source_url: str) -> dict:
    if media_type == 'application/pdf':
        document = parse_pdf(data, notice_id, source_url)
        from document_ocr import needs_ocr, ocr_pages
        targets = [p['pdf_page'] for p in document['pages'] if needs_ocr(p['text'])]
        for result in ocr_pages(data, targets) if targets else []:
            page = next(p for p in document['pages'] if p['pdf_page'] == result['pdf_page'])
            page['ocr'] = result
            if result['text']:
                page['text'] = result['text']
                document['chunks'].append({'kind': 'ocr', 'text': result['text'], 'sources': [{'pdf_page': result['pdf_page']}]})
        if targets:
            document['ocr_status'] = 'needs_review'
        return document
    from io import BytesIO
    from zipfile import ZipFile
    import xml.etree.ElementTree as ET
    pages = []
    if media_type == 'application/hwpx':
        with ZipFile(BytesIO(data)) as archive:
            if sum(f.file_size for f in archive.infolist()) > MAX_NOTICE_BYTES * 4:
                raise ValueError('HWPX 압축 해제 크기 초과')
            for name in sorted(n for n in archive.namelist() if re.fullmatch(r'Contents/section\d+\.xml', n)):
                root = ET.fromstring(archive.read(name))
                texts = [node.text for node in root.iter() if node.tag.rsplit('}', 1)[-1] == 't' and node.text]
                tables = []
                for table in root.iter():
                    if table.tag.rsplit('}', 1)[-1] == 'tbl':
                        tables.append([[ ''.join(cell.itertext()) for cell in row if cell.tag.rsplit('}', 1)[-1] == 'tc'] for row in table.iter() if row.tag.rsplit('}', 1)[-1] == 'tr'])
                pages.append({'pdf_page': len(pages) + 1, 'text': '\n'.join(texts), 'tables': tables, 'location_kind': 'section'})
    elif media_type == 'application/xlsx':
        from openpyxl import load_workbook
        book = load_workbook(BytesIO(data), read_only=True, data_only=True)
        for sheet in book:
            rows = [[str(c) if c is not None else '' for c in row] for row in sheet.iter_rows(values_only=True)]
            pages.append({'pdf_page': len(pages) + 1, 'text': '\n'.join(' | '.join(r) for r in rows), 'tables': [rows], 'location_kind': 'sheet', 'sheet_name': sheet.title})
        book.close()
    else:
        return {'sha256': sha256(data).hexdigest(), 'pages': [], 'chunks': [], 'ocr_status': 'unsupported_format', 'page_count': 0}
    return {'sha256': sha256(data).hexdigest(), 'source_url': source_url, 'pages': pages, 'page_count': len(pages),
            'ocr_status': 'text_available', 'chunks': [{'text': p['text'], 'sources': [{'pdf_page': p['pdf_page']}]} for p in pages]}


def table_row_headings(pdf_page, table):
    """표의 줄마다 그 위에 가장 가까운 ■ 제목을 돌려줍니다.

    열을 글자로 잡으면 쪽 하나가 표 하나로 잡혀, 분양대금 표와 발코니 확장 대금
    표가 한 표에 섞입니다. 표째로는 가를 수 없으므로 줄 단위로 제목을 답니다."""
    try:
        heads = sorted((line['bottom'], line['text'].strip())
                       for line in pdf_page.extract_text_lines() if '■' in line.get('text', ''))
    except Exception:
        return []
    titles = []
    for row in table.rows:
        above = [text for bottom, text in heads if bottom <= row.bbox[1] + 2]
        titles.append(above[-1] if above else '')
    return titles


def prepare_documents(bundle, repo):
    """묶음 안의 본문·조건 자료를 해시/파서 버전으로 캐시해 파싱한다."""
    from notice_repository import fingerprint
    documents = []
    main_sha256 = bundle.metadata.get('main_sha256')
    for attachment in bundle.attachments:
        if attachment.role in UNREAD_ROLES:
            continue
        if attachment.role == 'notice' and main_sha256 and attachment.sha256 != main_sha256:
            continue
        identity = fingerprint([attachment.sha256, attachment.media_type, DOCUMENT_PROCESSOR_VERSION])
        document = repo.get_record('document', identity)
        if document is None:
            data = repo.read_bytes(attachment.sha256)
            if data is None:
                raise ValueError('저장된 원문을 찾을 수 없습니다.')
            document = parse_attachment(data, bundle.key.source_id, attachment.media_type, attachment.source_url)
            # 파싱 캐시는 같은 바이트의 문서 구조만 공유한다. 공고 키·URL은 아래에서 다시 묶는다.
            cached = dict(document)
            cached.pop('notice_id', None)
            cached.pop('key', None)
            cached.pop('source_url', None)
            repo.save_record('document', identity, cached)
            document = cached
        else:
            document = dict(document)
        document['notice_id'] = bundle.key.source_id
        document['key'] = bundle.key.source_id
        document['source_url'] = attachment.source_url
        documents.append(document)
    return documents
