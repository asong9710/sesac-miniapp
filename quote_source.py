"""'Solar로 자격 근거 문장 찾기'에 넘길 근거를 고릅니다.

1. 공고 PDF 의 sha256 앞 12자리가 저장소(Supabase, 주소가 없으면 로컬 Chroma)에 있으면 그 공고 안에서 바로 하이브리드 검색(Kiwi+BM25 와 의미 검색)으로 찾습니다.
   리랭커는 쓰지 않습니다. 상위 4청크를 한꺼번에 넘기므로 근거 사실 포함은 리랭킹과 같았고(10/11),
   공고당 0.28초로 리랭킹(2.8초)보다 빠르며 약 2GB 메모리를 아낍니다(Streamlit Cloud 한도 약 2.7GB).
2. 없으면 앱이 읽은 쪽 글을 청크로 나눠 Chroma 에 한 번 저장한 뒤 찾습니다. 다음부터는 1번처럼 바로 찾습니다.
3. PDF 해시가 없거나, 색인·검색에 실패하거나, 찾은 것이 없으면 정규식 발췌(eligibility.excerpt)로 돌아갑니다.

정리
- 앱이 새로 넣는 청크에는 앱의 공고 번호(app_notice_id)와 접수 마감일(end_date, YYYYMMDD 숫자)을 함께 저장합니다.
- 같은 앱 공고의 PDF 가 바뀌어(해시가 달라져) 새로 색인하면, 그 공고의 옛 PDF 청크는 지웁니다.
- 근거를 찾을 때마다 접수 마감일이 14일 넘게 지난 청크를 지웁니다(앱의 '최근 2주 마감 포함'과 같은 기준).
  마감일을 모르는 청크(평가용으로 미리 넣은 공고 10개 등)는 지우지 않습니다.

검색어는 내 입력값을 쓰지 않는 고정 문장입니다(버튼 안내 '내 입력값은 보내지 않습니다'를 지킴).
docs/quote-source-evaluation.md: 공고 10개에서 자격 골든 근거 사실 발췌 9/11 → 검색 10/11, 넘기는 글 평균 4658자 → 2465자.
"""
import re
from datetime import timedelta

QUERY = "신청자격 소득·자산 기준과 입주 순위"
K = 4
PHONE = re.compile(r"\d{2,4}[-)]\s*\d{3,4}-\d{4}")
SEARCHED, INDEXED, EXCERPT = "검색", "새로 색인 후 검색", "앞쪽 발췌"
KEEP_DAYS = 14  # app.CLOSED_DAYS 와 같은 값


def notice_key(notice):
    """Chroma 의 notice_id 는 공고 PDF sha256 의 앞 12자리입니다. 해시가 없으면 None."""
    sha = notice.get("pdf_sha256") or notice.get("stored_pdf_key")
    return sha[:12] if sha else None


def group_by_page(found):
    """검색 결과를 쪽 번호별 글(dict[str 쪽, 글])로 묶습니다. 연락처는 가립니다."""
    source = {}
    for item in found:
        start = item.get("page_start") or 1
        end = item.get("page_end") or start
        page = f"{start}~{end}" if end != start else str(start)
        text = PHONE.sub("[생략]", item["text"])
        source[page] = f"{source[page]}\n{text}" if page in source else text
    return source


def end_day(notice):
    """공고의 접수 마감일(여러 지역이면 가장 늦은 날)을 YYYYMMDD 숫자로. 모르면 0."""
    days = []
    for value in [notice.get("end_date")] + [loc.get("end_date") for loc in notice.get("locations") or []]:
        digits = re.sub(r"[.\-/ ]", "", str(value or ""))
        if len(digits) == 8 and digits.isdigit():
            days.append(int(digits))
    return max(days, default=0)


def remove_old_versions(notice, store):
    """같은 앱 공고 번호인데 PDF 해시가 다른(옛 버전) 청크를 지우고 지운 수를 돌려줍니다."""
    app_id, key = notice.get("notice_id"), notice_key(notice)
    if not app_id or not key:
        return 0
    old = store.get(where={"$and": [{"app_notice_id": str(app_id)}, {"notice_id": {"$ne": key}}]}, include=[])["ids"]
    if old:
        store.delete(ids=old)
    return len(old)


def remove_expired(store, today=None, keep_days=KEEP_DAYS):
    """접수 마감일이 keep_days 일 넘게 지난 청크를 지우고 지운 수를 돌려줍니다. 마감일 0(모름)은 남깁니다."""
    if today is None:
        from search import today as seoul_today
        today = seoul_today()
    cutoff = int((today - timedelta(days=keep_days)).strftime("%Y%m%d"))
    expired = store.get(where={"$and": [{"end_date": {"$gt": 0}}, {"end_date": {"$lt": cutoff}}]}, include=[])["ids"]
    if expired:
        store.delete(ids=expired)
    return len(expired)


def ensure_indexed(notice, pages, store, chunker=None):
    """공고가 Chroma 에 없으면 쪽 글을 청크로 나눠 저장합니다. 이미 있었으면 False, 새로 넣었으면 True.
    새로 넣기 전에 같은 앱 공고의 옛 PDF 버전 청크를 지웁니다."""
    from notice_store import chunks_to_documents, load_documents
    key = notice_key(notice)
    if store.get(where={"notice_id": key}, limit=1, include=[])["ids"]:
        return False
    remove_old_versions(notice, store)
    if chunker is None:
        from notice_chunks import chunk_notice as chunker
    chunks = chunker(pages=pages)
    documents = chunks_to_documents(chunks, dict(notice_id=key, title=notice.get("title"), pdf=notice.get("pdf"),
                                               notice_url=notice.get("notice_url"), pdf_sha256=notice.get("pdf_sha256")))
    for document in documents:
        document.metadata.update(app_notice_id=str(notice.get("notice_id") or ""), end_date=end_day(notice))
    load_documents(documents, store)
    return True


def warm_up():
    """임베딩 모델과 Kiwi 형태소 분석기를 미리 불러오고 한 번 돌려 둡니다(앱 시작 때 백그라운드에서 부름).
    첫 버튼 클릭에서 모델 준비로 기다리던 것을 줄입니다. 실패해도 버튼은 그때 다시 불러옵니다."""
    from notice_keyword import kiwi_tokens
    from notice_store import embeddings
    embeddings().embed_query(QUERY)
    kiwi_tokens(QUERY)


def eligibility_source(notice, pages, store=None, search=None, chunker=None, today=None):
    """(Solar 에 넘길 근거 dict[쪽, 글], 고른 방식)을 돌려줍니다."""
    from eligibility import excerpt
    key = notice_key(notice)
    if not key or not any(pages):
        return excerpt(pages), EXCERPT
    try:
        if store is None:
            from notice_pg import open_app_store
            store = open_app_store()
        if search is None:
            from notice_keyword import hybrid_search as search
        remove_expired(store, today)
        indexed = ensure_indexed(notice, pages, store, chunker)
        source = group_by_page(search(QUERY, k=K, notice_id=key, store=store))
    except Exception:  # 모델·저장소 문제로 실패해도 버튼은 지금처럼 발췌로 동작합니다.
        return excerpt(pages), EXCERPT
    if not source:
        return excerpt(pages), EXCERPT
    return source, INDEXED if indexed else SEARCHED
