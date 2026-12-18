"""검색 중 발견한 LH 공고 PDF 버전과 승인 상태를 SQLite에 기록합니다."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from difflib import unified_diff
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
from threading import Lock
from time import monotonic, sleep
from urllib.parse import parse_qs, urlparse

from pypdf import PdfReader

from housing import (LH_PAGE_MAX_BYTES, LH_XLSX_MAX_BYTES, _download_lh, _fetch_lh_resource,
                     _is_lh_official_url, _normalize_pages, _notice_pages, _LHAttachmentParser,
                     _normalized_header)
from notice_index import DEFAULT_INDEX, SOURCES, atomic_write, extract_document, load_index
from notice_rules import DEFAULT_RULES, extract_document_rules


DEFAULT_DB = Path(__file__).resolve().parent / "data" / "notice_registry.sqlite"
DEFAULT_CANDIDATES = DEFAULT_DB.parent / "notice_candidates"
DETAIL = "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do"
PDF = "https://apply.lh.or.kr/lhapply/lhFile.do"
_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="notice-index")
_INFLIGHT = set()
_INFLIGHT_LOCK = Lock()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stale(updated_at, minutes):
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(updated_at) > timedelta(minutes=minutes)
    except (TypeError, ValueError):
        return True


def connect(path=DEFAULT_DB):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("""CREATE TABLE IF NOT EXISTS notice_versions (
        pan_id TEXT NOT NULL,
        file_id TEXT NOT NULL,
        pdf_sha256 TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('approved', 'pending', 'superseded')),
        replacement_id TEXT,
        source_key TEXT,
        title TEXT,
        rules_json TEXT,
        seen_at TEXT NOT NULL,
        PRIMARY KEY (pan_id, file_id, pdf_sha256)
    )""")
    connection.execute("CREATE INDEX IF NOT EXISTS notice_versions_status ON notice_versions(status)")
    connection.execute("""CREATE TABLE IF NOT EXISTS candidate_jobs (
        pan_id TEXT NOT NULL,
        file_id TEXT NOT NULL,
        pdf_sha256 TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('queued', 'preparing', 'ready', 'error')),
        columns INTEGER NOT NULL DEFAULT 1,
        error TEXT,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (pan_id, file_id, pdf_sha256)
    )""")
    if "columns" not in {row[1] for row in connection.execute("PRAGMA table_info(candidate_jobs)")}:
        connection.execute("ALTER TABLE candidate_jobs ADD COLUMN columns INTEGER NOT NULL DEFAULT 1")
    return connection


def seed_approved(connection):
    """기존에 원문 대조를 마친 5개 표본을 초기 승인 데이터로 복사합니다."""
    try:
        all_rules = json.loads(DEFAULT_RULES.read_text(encoding="utf-8"))["rules"]
    except (OSError, ValueError, KeyError):
        return
    stamp = now()
    for source in SOURCES:
        rules = [rule for rule in all_rules if rule["notice_id"] == source["notice_id"]
                 and rule["pdf_sha256"] == source["sha256"]]
        if len(rules) != 8:
            continue
        connection.execute("""INSERT OR IGNORE INTO notice_versions
            (pan_id, file_id, pdf_sha256, status, replacement_id, source_key, title, rules_json, seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (source["notice_id"], source["file_id"], source["sha256"],
             "superseded" if source.get("superseded_by") else "approved",
             source.get("superseded_by"), source["key"], source["title"],
             json.dumps(rules, ensure_ascii=False), stamp))


def identity(notice):
    """LH 공식 상세와 첨부 PDF URL에서 버전 키를 읽습니다."""
    detail = notice.get("notice_url") or ""
    pdf = notice.get("pdf") or ""
    digest = notice.get("pdf_sha256") or ""
    if not _is_lh_official_url(detail) or not _is_lh_official_url(pdf):
        return None
    pan = parse_qs(urlparse(detail).query).get("panId", [])
    file = parse_qs(urlparse(pdf).query).get("fileid", [])
    if (len(pan) != 1 or not pan[0].isdigit() or len(file) != 1 or not file[0].isdigit()
            or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        return None
    return pan[0], file[0], digest


def revision_info(notice):
    """LH 상세 페이지가 명시한 현재 공고 ID를 읽고 실패하면 알 수 없음으로 둡니다."""
    url = notice.get("notice_url") or ""
    if not _is_lh_official_url(url):
        return dict(status="unknown", current_pan_id=None)
    requested = parse_qs(urlparse(url).query).get("panId", [])
    if len(requested) != 1 or not requested[0].isdigit():
        return dict(status="unknown", current_pan_id=None)
    detail_url = (f"{DETAIL}?aisTpCd=26&ccrCnntSysDsCd=03&panId={requested[0]}"
                  "&uppAisTpCd=13")
    try:
        resource = _fetch_lh_resource(detail_url, LH_PAGE_MAX_BYTES)
        if resource is None:
            return dict(status="unknown", current_pan_id=None)
        body = resource[0].decode(resource[2] or "utf-8", errors="replace")
        match = re.search(
            r"var\s+panId\s*=\s*'(\d+)'\s*;\s*var\s+currPanId\s*=\s*'(\d*)'\s*;"
            r"\s*var\s+panKdCd\s*=\s*'(\d*)'\s*;\s*var\s+currPanKdCd\s*=\s*'(\d*)'",
            body)
        if not match or requested != [match[1]]:
            return dict(status="unknown", current_pan_id=None)
        current = match[2] or match[1]
        return dict(status="superseded" if current != match[1] else "current",
                    current_pan_id=current)
    except Exception:
        return dict(status="unknown", current_pan_id=None)


def current_pdf_file_id(pan_id):
    """캐시를 거치지 않고 현재 LH 상세의 모집공고 첨부파일 ID를 읽습니다."""
    detail_url = f"{DETAIL}?aisTpCd=26&ccrCnntSysDsCd=03&panId={pan_id}&uppAisTpCd=13"
    page = _download_lh(detail_url, LH_PAGE_MAX_BYTES)
    if page is None:
        return None
    parser = _LHAttachmentParser()
    parser.feed(page[0].decode(page[2] or "utf-8", errors="replace"))
    candidates = [item["file_id"] for item in parser.attachments
                  if item["extension"] == "pdf" and "공고" in item["name"]
                  and "공급주택목록" not in _normalized_header(item["name"])]
    return candidates[0] if len(candidates) == 1 else None


def as_result(row):
    result = dict(status=row["status"], pan_id=row["pan_id"], file_id=row["file_id"],
                  pdf_sha256=row["pdf_sha256"], replacement_id=row["replacement_id"])
    if row["status"] == "approved" and row["rules_json"]:
        result["source"] = dict(notice_id=row["pan_id"], file_id=row["file_id"],
                                sha256=row["pdf_sha256"], rules=json.loads(row["rules_json"]))
    return result


def observe(notice, db_path=DEFAULT_DB, revision=None):
    """한 번의 검색에서 본 버전을 기록하고 승인·대기·정정 상태를 돌려줍니다."""
    key = identity(notice)
    if key is None:
        return dict(status="unavailable")
    revision = revision if revision is not None else revision_info(notice)
    pan_id, file_id, digest = key
    stamp = now()
    with connect(db_path) as db:
        seed_approved(db)
        if revision["status"] == "superseded":
            replacement = revision["current_pan_id"]
            db.execute("""INSERT INTO notice_versions
                (pan_id, file_id, pdf_sha256, status, replacement_id, title, seen_at)
                VALUES (?, ?, ?, 'superseded', ?, ?, ?)
                ON CONFLICT(pan_id, file_id, pdf_sha256) DO UPDATE SET
                    status='superseded', replacement_id=excluded.replacement_id, seen_at=excluded.seen_at""",
                (pan_id, file_id, digest, replacement, notice.get("title"), stamp))
        elif revision["status"] == "current":
            prior = db.execute("""SELECT 1 FROM notice_versions WHERE pan_id=? AND status='approved'
                AND (file_id<>? OR pdf_sha256<>?) LIMIT 1""", key).fetchone()
            if prior:
                db.execute("""UPDATE notice_versions SET status='superseded', replacement_id=?
                    WHERE pan_id=? AND status='approved'""", (pan_id, pan_id))
            db.execute("""INSERT INTO notice_versions
                (pan_id, file_id, pdf_sha256, status, title, seen_at)
                VALUES (?, ?, ?, 'pending', ?, ?)
                ON CONFLICT(pan_id, file_id, pdf_sha256) DO UPDATE SET seen_at=excluded.seen_at""",
                (pan_id, file_id, digest, notice.get("title"), stamp))
        else:
            db.execute("""INSERT OR IGNORE INTO notice_versions
                (pan_id, file_id, pdf_sha256, status, title, seen_at)
                VALUES (?, ?, ?, 'pending', ?, ?)""",
                (pan_id, file_id, digest, notice.get("title"), stamp))
        row = db.execute("""SELECT * FROM notice_versions
            WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", key).fetchone()
        result = as_result(row)
    if revision["status"] == "unknown":
        return dict(result, status="pending", reason="정정 관계 확인 필요")
    return result


def pending(db_path=DEFAULT_DB):
    with connect(db_path) as db:
        seed_approved(db)
        rows = db.execute("""SELECT v.pan_id, v.file_id, v.pdf_sha256, v.title, v.seen_at,
                COALESCE(j.status, 'queued') AS candidate_status, COALESCE(j.columns, 1) AS columns,
                j.error
            FROM notice_versions v LEFT JOIN candidate_jobs j
              ON (v.pan_id, v.file_id, v.pdf_sha256) = (j.pan_id, j.file_id, j.pdf_sha256)
            WHERE v.status='pending' ORDER BY v.seen_at DESC""").fetchall()
        return [dict(row) for row in rows]


def version_state(notice, db_path=DEFAULT_DB):
    key = identity(notice)
    if key is None:
        return dict(status="unavailable")
    with connect(db_path) as db:
        row = db.execute("""SELECT v.status, j.status AS candidate_status, j.error
            FROM notice_versions v LEFT JOIN candidate_jobs j
              ON (v.pan_id, v.file_id, v.pdf_sha256) = (j.pan_id, j.file_id, j.pdf_sha256)
            WHERE v.pan_id=? AND v.file_id=? AND v.pdf_sha256=?""", key).fetchone()
    return dict(row) if row else dict(status="unavailable")


def recent_candidates(db_path=DEFAULT_DB):
    with connect(db_path) as db:
        rows = db.execute("""SELECT v.pan_id, v.file_id, v.pdf_sha256, v.title,
                v.status AS version_status, j.status AS candidate_status, j.columns,
                j.error, j.updated_at
            FROM candidate_jobs j JOIN notice_versions v
              ON (v.pan_id, v.file_id, v.pdf_sha256) = (j.pan_id, j.file_id, j.pdf_sha256)
            ORDER BY j.updated_at DESC""").fetchall()
    return [dict(row) for row in rows]


def _prepare_job(key, db_path, candidates_dir):
    try:
        with connect(db_path) as db:
            claimed = db.execute("""UPDATE candidate_jobs SET status='preparing', updated_at=?
                WHERE pan_id=? AND file_id=? AND pdf_sha256=? AND status='queued'""",
                (now(), *key)).rowcount
            job = db.execute("""SELECT columns FROM candidate_jobs
                WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", key).fetchone()
        if not claimed:
            return
        index_path, _ = prepare_candidate(*key, columns=job["columns"], db_path=db_path,
                                          candidates_dir=candidates_dir)
        approve_from_index(*key, automatic=True, db_path=db_path, index_path=index_path)
        with connect(db_path) as db:
            db.execute("""UPDATE candidate_jobs SET status='ready', error=NULL, updated_at=?
                WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", (now(), *key))
    except Exception as error:
        with connect(db_path) as db:
            db.execute("""UPDATE candidate_jobs SET status='error', error=?, updated_at=?
                WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", (str(error)[:500], now(), *key))
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT.discard((str(db_path), *key))


def schedule_candidate(notice, db_path=DEFAULT_DB, candidates_dir=DEFAULT_CANDIDATES):
    """검색 결과의 검증 대기 버전만 백그라운드 색인 작업에 올립니다."""
    key = identity(notice)
    if key is None:
        return "unavailable"
    with connect(db_path) as db:
        version = db.execute("""SELECT status FROM notice_versions
            WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", key).fetchone()
        if version is None or version["status"] != "pending":
            return "not_pending"
        db.execute("""INSERT OR IGNORE INTO candidate_jobs
            (pan_id, file_id, pdf_sha256, status, updated_at)
            VALUES (?, ?, ?, 'queued', ?)""", (*key, now()))
        job = db.execute("""SELECT status, updated_at FROM candidate_jobs
            WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", key).fetchone()
        status = job["status"]
        if (status == "preparing" and stale(job["updated_at"], 10)) or (
                status == "error" and stale(job["updated_at"], 5)):
            db.execute("""UPDATE candidate_jobs SET status='queued', error=NULL, updated_at=?
                WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", (now(), *key))
            status = "queued"
    if status == "queued":
        marker = (str(db_path), *key)
        with _INFLIGHT_LOCK:
            if marker not in _INFLIGHT:
                _INFLIGHT.add(marker)
                _WORKERS.submit(_prepare_job, key, db_path, candidates_dir)
    return status


def verify_candidate_now(notice, *, db_path=DEFAULT_DB, candidates_dir=DEFAULT_CANDIDATES,
                         wait_seconds=45):
    """검색 버튼을 누른 요청에서 후보 PDF를 검증하고 승인된 기준을 반환합니다."""
    key = identity(notice)
    if key is None:
        return dict(status="unavailable")
    with connect(db_path) as db:
        version = db.execute("""SELECT * FROM notice_versions
            WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", key).fetchone()
        if version is None:
            return dict(status="unavailable")
        if version["status"] != "pending":
            return as_result(version)
        db.execute("""INSERT OR IGNORE INTO candidate_jobs
            (pan_id, file_id, pdf_sha256, status, updated_at)
            VALUES (?, ?, ?, 'queued', ?)""", (*key, now()))
        job = db.execute("""SELECT status, updated_at FROM candidate_jobs
            WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", key).fetchone()
        status = job["status"]
        if (status == "ready" or status == "preparing" and stale(job["updated_at"], 10)
                or status == "error" and stale(job["updated_at"], 5)):
            db.execute("""UPDATE candidate_jobs SET status='queued', error=NULL, updated_at=?
                WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", (now(), *key))
            status = "queued"
    if status == "queued":
        marker = (str(db_path), *key)
        with _INFLIGHT_LOCK:
            if marker not in _INFLIGHT:
                _INFLIGHT.add(marker)
                _WORKERS.submit(_prepare_job, key, db_path, candidates_dir)
    deadline = monotonic() + wait_seconds
    while True:
        with connect(db_path) as db:
            version = db.execute("""SELECT * FROM notice_versions
                WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", key).fetchone()
            job = db.execute("""SELECT status FROM candidate_jobs
                WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", key).fetchone()
        result = as_result(version)
        result["candidate_status"] = job["status"] if job else "queued"
        if result["status"] != "pending" or result["candidate_status"] == "error":
            return result
        if monotonic() >= deadline:
            return result
        sleep(0.1)


def retry_candidate(pan_id, file_id, digest, *, columns=1, db_path=DEFAULT_DB,
                    candidates_dir=DEFAULT_CANDIDATES):
    """실패하거나 중단된 후보 색인을 검토자가 다시 시작합니다."""
    key = (pan_id, file_id, digest)
    if columns not in (1, 2):
        raise ValueError("PDF 배치는 1단 또는 2단이어야 합니다.")
    with connect(db_path) as db:
        row = db.execute("""SELECT v.status AS version_status, j.status AS job_status,
                j.updated_at
            FROM notice_versions v LEFT JOIN candidate_jobs j
              ON (v.pan_id, v.file_id, v.pdf_sha256) = (j.pan_id, j.file_id, j.pdf_sha256)
            WHERE v.pan_id=? AND v.file_id=? AND v.pdf_sha256=?""", key).fetchone()
        if (row is None or row["version_status"] != "pending" or
                row["job_status"] == "preparing" and not stale(row["updated_at"], 10)):
            raise ValueError("다시 준비할 수 있는 검증 대기 버전이 없습니다.")
        db.execute("""INSERT INTO candidate_jobs
            (pan_id, file_id, pdf_sha256, status, columns, updated_at)
            VALUES (?, ?, ?, 'queued', ?, ?)
            ON CONFLICT(pan_id, file_id, pdf_sha256) DO UPDATE SET
                status='queued', columns=excluded.columns, error=NULL, updated_at=excluded.updated_at""",
            (*key, columns, now()))
    return schedule_candidate(dict(notice_url=f"{DETAIL}?panId={pan_id}",
                                   pdf=f"{PDF}?fileid={file_id}", pdf_sha256=digest),
                              db_path, candidates_dir)


def prepare_candidate(pan_id, file_id, digest, *, columns=1, db_path=DEFAULT_DB,
                      candidates_dir=DEFAULT_CANDIDATES):
    """대기 PDF를 다시 받아 색인·기준 초안을 만들되 승인하지 않습니다."""
    if columns not in (1, 2):
        raise ValueError("PDF 배치는 1단 또는 2단이어야 합니다.")
    with connect(db_path) as db:
        row = db.execute("""SELECT title, status FROM notice_versions
            WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", (pan_id, file_id, digest)).fetchone()
        if row is None or row["status"] != "pending":
            raise ValueError("검증 대기 중인 버전이 없습니다.")
        title = row["title"] or "청년 매입임대 모집공고"
    detail_url = f"{DETAIL}?aisTpCd=26&ccrCnntSysDsCd=03&panId={pan_id}&uppAisTpCd=13"
    if revision_info(dict(notice_url=detail_url))["status"] != "current":
        raise ValueError("현재 공고의 정정 관계를 확인하지 못했습니다.")
    downloaded = _download_lh(f"{PDF}?fileid={file_id}", LH_XLSX_MAX_BYTES)
    if downloaded is None or sha256(downloaded[0]).hexdigest() != digest:
        raise ValueError("다운로드한 PDF가 검색 당시 버전과 다릅니다.")
    data = downloaded[0]
    page_count = len(PdfReader(BytesIO(data), strict=False).pages)
    source = dict(key=f"candidate_{pan_id}", notice_id=pan_id, file_id=file_id,
                  title=title, published="", columns=columns, page_count=page_count, sha256=digest)
    document = extract_document(data, source)
    candidates_dir = Path(candidates_dir)
    candidates_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = candidates_dir / f"{digest}.pdf"
    if pdf_path.exists():
        if sha256(pdf_path.read_bytes()).hexdigest() != digest:
            raise ValueError("저장된 PDF가 같은 이름의 해시와 다릅니다.")
    else:
        atomic_write(pdf_path, data)
    document["local_pdf"] = pdf_path.name
    index_path = candidates_dir / f"{digest}.index.json"
    atomic_write(index_path, (json.dumps(dict(schema_version=2, documents=[document]),
                                         ensure_ascii=False, indent=2) + "\n").encode())
    rules = extract_document_rules(index_path, document)
    rules_path = candidates_dir / f"{digest}.rules.json"
    atomic_write(rules_path, (json.dumps(dict(schema_version=1, rules=rules),
                                         ensure_ascii=False, indent=2) + "\n").encode())
    checks = boundary_checks(data, pan_id, file_id, digest, title, rules)
    if not all(check["passed"] for check in checks):
        raise ValueError("금액 상한 경계 검사에 실패했습니다. 후보 색인과 PDF를 직접 확인하세요.")
    return index_path, rules_path


def boundary_checks(data, pan_id, file_id, digest, title, rules):
    """후보 기준의 금액 바로 아래·위에서 실제 자격 비교 결과를 확인합니다."""
    from eligibility import NO, OK, compare

    source = dict(notice_id=pan_id, file_id=file_id, sha256=digest, rules=rules)
    notice = dict(title=title, notice_url=f"{DETAIL}?panId={pan_id}",
                  pdf=f"{PDF}?fileid={file_id}", pdf_sha256=digest,
                  pages=_normalize_pages(_notice_pages(data)),
                  verification=dict(status="approved", source=source))
    base = dict(age=29, home="무주택", marriage="미혼", national="대한민국 국적",
                alternative="해당 없음", priority="해당 없음", monthly=400,
                assets=0, car=0, members=2, family_monthly=0, family_assets=0, family_car=0)
    checked = []
    for rule in rules:
        rank, kind, ceiling = rule["rank"], rule["kind"], rule["ceiling_won"]
        field = ("family_" if rank == 2 else "") + {
            "월평균소득": "monthly", "총자산": "assets", "자동차가액": "car"}[kind]
        phrase = "차량가액" if kind == "자동차가액" else kind
        results = []
        for amount in (ceiling, ceiling + 1):
            values = dict(base, **{field: amount / 10000})
            if rank == 2:
                values["members"] = rule["verified_people"] if kind == "월평균소득" else 2
            review = compare(notice, values)
            matches = [check for check in review.get("checks", [])
                       if check["확인 항목"].startswith(f"{rank}순위 ")
                       and phrase in check["확인 항목"]]
            results.append(matches[0]["결과"] if len(matches) == 1 else "검사 불가")
        checked.append(dict(rule_id=rule["id"], rank=rank, kind=kind,
                            people=rule["verified_people"], ceiling_won=ceiling,
                            at=results[0], over=results[1],
                            passed=results == [OK, NO]))
    return checked


def candidate_review(pan_id, file_id, digest, *, db_path=DEFAULT_DB,
                     candidates_dir=DEFAULT_CANDIDATES):
    """원문 위치·각주·금액 변경과 PDF 쪽별 차이를 검토 화면에 제공합니다."""
    key = (pan_id, file_id, digest)
    index_path = Path(candidates_dir) / f"{digest}.index.json"
    index = load_index(index_path)
    matches = [doc for doc in index["documents"] if
               (doc["notice_id"], doc["file_id"], doc["sha256"]) == key]
    if len(matches) != 1:
        raise ValueError("검증 후보의 공고 ID·파일 ID·해시가 일치하지 않습니다.")
    document = matches[0]
    pdf_path = index_path.parent / document["local_pdf"]
    data = pdf_path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("검증 후보 원문 PDF 해시가 일치하지 않습니다.")
    rules = extract_document_rules(index_path, document)
    with connect(db_path) as db:
        previous = db.execute("""SELECT * FROM notice_versions WHERE
            (pan_id=? OR replacement_id=?) AND NOT
            (pan_id=? AND file_id=? AND pdf_sha256=?) AND rules_json IS NOT NULL
            ORDER BY seen_at DESC LIMIT 1""", (pan_id, pan_id, *key)).fetchone()
    old_rules = json.loads(previous["rules_json"]) if previous else []
    old_map = {(r["rank"], r["kind"], r["verified_people"]): r for r in old_rules}
    rows = []
    for rule in rules:
        prior = old_map.get((rule["rank"], rule["kind"], rule["verified_people"]))
        source = rule["source"]
        changed = ("신규" if prior is None else "금액 변경" if prior["ceiling_won"] != rule["ceiling_won"]
                   else "대상 변경" if prior["subjects"] != rule["subjects"]
                   else "원문 위치·내용 변경" if prior["source"]["cell_text"] != source["cell_text"]
                   or prior["source"]["pdf_page"] != source["pdf_page"]
                   else "각주 변경" if [note["text"] for note in prior["footnotes"]]
                   != [note["text"] for note in rule["footnotes"]] else "동일")
        rows.append(dict(rank=rule["rank"], kind=rule["kind"], people=rule["verified_people"],
                         subjects=rule["subjects"], old_ceiling_won=prior["ceiling_won"] if prior else None,
                         ceiling_won=rule["ceiling_won"], change=changed,
                         pdf_page=source["pdf_page"], printed_page=source["printed_page"],
                         row_label=source["row_label"], column_label=source["column_label"],
                         cell_text=source["cell_text"], source_url=source["source_url"],
                         footnotes=rule["footnotes"]))
    old_path = (Path(candidates_dir) / f"{previous['pdf_sha256']}.pdf"
                if previous else None)
    if old_path and not old_path.exists():
        old_path = DEFAULT_DB.parent / "notice_sources" / old_path.name
    changes = []
    if old_path and old_path.exists():
        old_pages = [page.extract_text() or "" for page in PdfReader(old_path, strict=False).pages]
        new_pages = [page.extract_text() or "" for page in PdfReader(BytesIO(data), strict=False).pages]
        for number in range(max(len(old_pages), len(new_pages))):
            old = old_pages[number] if number < len(old_pages) else ""
            new = new_pages[number] if number < len(new_pages) else ""
            if old != new:
                diff = list(unified_diff(old.splitlines(), new.splitlines(), lineterm=""))
                changes.append(dict(pdf_page=number + 1, diff="\n".join(diff[:120])))
    return dict(index_path=index_path, pdf_path=pdf_path, rules=rows,
                boundary_checks=boundary_checks(data, *key, document["title"], rules),
                previous_pan_id=previous["pan_id"] if previous else None,
                previous_sha256=previous["pdf_sha256"] if previous else None,
                pdf_changes=changes)


def approve_from_index(pan_id, file_id, digest, *, reviewed=False, automatic=False,
                       db_path=DEFAULT_DB, index_path=DEFAULT_INDEX, revision=None):
    """원문 대조 또는 자동 검사를 통과한 지정 PDF 버전의 기준을 승인합니다."""
    if not reviewed and not automatic:
        raise ValueError("원문 대조 뒤 --reviewed를 지정하거나 자동 검사를 통과해야 합니다.")
    index = load_index(index_path)
    matches = [doc for doc in index["documents"] if (doc["notice_id"], doc["file_id"], doc["sha256"])
               == (pan_id, file_id, digest)]
    if len(matches) != 1:
        raise ValueError("색인에 일치하는 공고 ID·PDF 파일 ID·해시가 없습니다.")
    document = matches[0]
    pdf = Path(index_path).parent / document["local_pdf"]
    data = pdf.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("색인 원문 PDF 해시가 일치하지 않습니다.")
    rules = extract_document_rules(index_path, document)
    if len(rules) != 8:
        raise ValueError("2·3순위 기준 8건이 완전하지 않습니다.")
    if not all(check["passed"] for check in boundary_checks(
            data, pan_id, file_id, digest, document["title"], rules)):
        raise ValueError("금액 상한 경계 검사를 통과하지 못했습니다.")
    if automatic:
        if current_pdf_file_id(pan_id) != file_id:
            raise ValueError("현재 공고 상세의 PDF 파일 ID가 검색 당시와 다릅니다.")
        latest = _download_lh(f"{PDF}?fileid={file_id}", LH_XLSX_MAX_BYTES)
        if latest is None or sha256(latest[0]).hexdigest() != digest:
            raise ValueError("승인 직전 공식 PDF의 해시가 달라졌습니다.")
    link = f"{DETAIL}?aisTpCd=26&ccrCnntSysDsCd=03&panId={pan_id}&uppAisTpCd=13"
    revision = revision if revision is not None else revision_info(dict(notice_url=link))
    if revision["status"] != "current":
        raise ValueError("현재 공고의 정정 관계를 확인하지 못했습니다.")
    with connect(db_path) as db:
        seed_approved(db)
        row = db.execute("""SELECT status FROM notice_versions
            WHERE pan_id=? AND file_id=? AND pdf_sha256=?""", (pan_id, file_id, digest)).fetchone()
        if row is None or row["status"] != "pending":
            raise ValueError("검증 대기 중인 공고 버전만 승인할 수 있습니다.")
        db.execute("""UPDATE notice_versions SET status='approved', rules_json=?, seen_at=?
            WHERE pan_id=? AND file_id=? AND pdf_sha256=?""",
            (json.dumps(rules, ensure_ascii=False), now(), pan_id, file_id, digest))
    return rules


def main():
    parser = argparse.ArgumentParser(description="LH 청년매입임대 공고 버전 검증 대기 관리")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("pending", help="검증 대기 중인 버전 표시")
    prepare = commands.add_parser("prepare", help="검증 대기 PDF의 색인·기준 초안 생성")
    prepare.add_argument("pan_id")
    prepare.add_argument("file_id")
    prepare.add_argument("pdf_sha256")
    prepare.add_argument("--columns", type=int, choices=(1, 2), default=1)
    approve = commands.add_parser("approve", help="원문 대조를 마친 색인 버전 승인")
    approve.add_argument("pan_id")
    approve.add_argument("file_id")
    approve.add_argument("pdf_sha256")
    approve.add_argument("--reviewed", action="store_true", help="표·각주와 PDF 쪽을 원문으로 대조함")
    approve.add_argument("--index", type=Path, help="검증한 후보 색인 경로")
    args = parser.parse_args()
    if args.command == "pending":
        for row in pending():
            print(row["pan_id"], row["file_id"], row["pdf_sha256"], row["title"] or "")
        return
    try:
        if args.command == "prepare":
            index_path, rules_path = prepare_candidate(args.pan_id, args.file_id, args.pdf_sha256,
                                                       columns=args.columns)
            print(f"검증 초안을 저장했습니다 · {index_path} · {rules_path}")
            return
        index_path = args.index or DEFAULT_CANDIDATES / f"{args.pdf_sha256}.index.json"
        rules = approve_from_index(args.pan_id, args.file_id, args.pdf_sha256,
                                   reviewed=args.reviewed, index_path=index_path)
    except (OSError, ValueError) as error:
        parser.exit(1, f"승인하지 못했습니다 · {error}\n")
    print(f"공고 {args.pan_id}의 기준 {len(rules)}건을 승인했습니다.")


if __name__ == "__main__":
    main()
