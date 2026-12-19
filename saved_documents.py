"""저장된 동일 공고·동일 버전 청크를 비교용 본문과 쪽 범위로 연결합니다."""
import re
from urllib.parse import parse_qs, urlparse


class StoredPages(list):
    """청크를 자르지 않고 시작 쪽에 묶고, 청크가 걸친 끝 쪽을 함께 보존합니다."""
    def __init__(self, pages, ranges):
        super().__init__(pages)
        self.ranges = ranges


def page_label(pages, page):
    end = getattr(pages, "ranges", {}).get(page, page)
    return f"{page}~{end}" if end != page else str(page)


def review_sources(result, pages):
    """기존 판정은 유지하고 저장 청크의 근거에 시작·끝 쪽을 표시합니다."""
    ranges = getattr(pages, "ranges", {})
    if not ranges:
        return result
    def label(match):
        start = int(match[1])
        end = ranges.get(start, start)
        return f"PDF {start}~{end}쪽" if end > start else match[0]
    def walk(value):
        if isinstance(value, str):
            return re.sub(r"PDF (\d+)쪽(?: · 인쇄 \d+쪽(?: (?:왼쪽|오른쪽))?)?", label, value)
        if isinstance(value, dict):
            updated = {key: walk(item) for key, item in value.items()}
            if updated.get("pdf_page") in ranges:
                updated["pdf_page_end"] = ranges[updated["pdf_page"]]
            return updated
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value
    return walk(result)


def load_stored_document(notice):
    """공고 ID·제목·PDF 버전이 하나로 확인된 자료만 사용합니다. DB 오류는 외부 조회에 맡깁니다."""
    from notice_pg import PgStore, database_url
    if not database_url() or not notice.get("notice_id"):
        return None
    try:
        # 일반 조회에는 임베딩 모델을 불러올 필요가 없습니다.
        rows = PgStore(embedding=False).get(where={"app_notice_id": str(notice["notice_id"])})
        ids, texts, metadata = rows["ids"], rows["documents"], rows["metadatas"]
        if not ids or not (len(ids) == len(texts) == len(metadata)):
            return None
        versions, numbers, parts = set(), [], []
        for text, item in zip(texts, metadata):
            pdf = urlparse(item.get("pdf_url") or "")
            key, digest = item.get("notice_id") or "", item.get("pdf_sha256") or ""
            start, end, number = int(item.get("page_start") or 0), int(item.get("page_end") or 0), int(item.get("chunk_id") or 0)
            if (item.get("app_notice_id") != str(notice["notice_id"])
                    or re.sub(r"\s+", "", item.get("title") or "") != re.sub(r"\s+", "", notice.get("title") or "")
                    or pdf.scheme != "https" or pdf.hostname != "apply.lh.or.kr" or pdf.path != "/lhapply/lhFile.do"
                    or pdf.username is not None or pdf.password is not None or pdf.port not in (None, 443)
                    or len(parse_qs(pdf.query).get("fileid", [])) != 1
                    or not re.fullmatch(r"[0-9a-f]{12}", key) or not item.get("version")
                    or (digest and (not re.fullmatch(r"[0-9a-f]{64}", digest) or not digest.startswith(key)))
                    or not 1 <= start <= end <= 400 or number < 1 or not isinstance(text, str) or not text.strip()):
                return None
            versions.add((key, item["version"], item["pdf_url"], digest))
            numbers.append(number)
            parts.append((number, start, end, text.strip()))
        if len(versions) != 1 or sorted(numbers) != list(range(1, len(numbers) + 1)):
            return None
        pages = [""] * max(end for _, _, end, _ in parts)
        ranges = {}
        for _, start, end, text in sorted(parts):
            pages[start - 1] += ("\n" if pages[start - 1] else "") + text
            ranges[start] = max(end, ranges.get(start, start))
        key, _, url, digest = versions.pop()
        stored_pages = StoredPages(pages, ranges)
        # 기존 기준표·PDF 버전 검증은 유지합니다. 검색용 표 직렬화를 기존 규칙이
        # 읽지 못하거나 검증용 해시가 없으면 원문 조회 경로로 넘깁니다.
        title = re.sub(r"\s+", "", notice.get("title") or "")
        candidate = dict(notice, pages=stored_pages, pdf=url, pdf_sha256=digest)
        from family_criteria import extract_family_criteria, program
        if ("고령자매입임대" in title or "일반매입임대주택" in title or "청년매입임대" in title or program(title)) and not digest:
            return None
        if "일반매입임대주택" in title and "청년" not in title:
            from general_purchase import extract_general_purchase
            if extract_general_purchase(candidate) is None:
                return None
        if program(title) and extract_family_criteria(candidate) is None:
            return None
        if "청년매입임대" in title:
            from eligibility import youth_rules
            if youth_rules(title, stored_pages) is None:
                return None
        notice["stored_pdf_key"] = key
        notice["document_source"] = "stored"
        return stored_pages, url, digest or None
    except Exception:
        return None
