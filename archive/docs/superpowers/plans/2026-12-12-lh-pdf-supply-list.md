# LH 공급주택목록 PDF 대체 추출 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task-by-task.

**Goal:** LH 공고에 공급주택목록 XLSX가 없을 때 전용 PDF 첨부에서 주택 행을 추출해 기존 세대 상세 표에 표시한다.

**Architecture:** 기존 LH 공식 페이지 첨부 탐색에서 공급주택목록 XLSX를 우선한다. XLSX를 찾지 못하면 이름에 `공급주택목록`이 포함된 PDF를 `pypdf`로 읽고, 페이지 좌표와 표의 순번을 사용해 세대 행으로 변환한다. 결과는 현재 XLSX 추출기와 같은 딕셔너리 키를 사용한다.

**Tech Stack:** Python 3.12, Streamlit, requests, openpyxl, pypdf, `uv`.

**Spec:** `docs/superpowers/specs/2026-12-12-lh-pdf-supply-list-design.md`

## Global Constraints

- 작업 전에 `requirements.md`를 읽는다.
- Solar 호출은 `solar.py`의 `chat` 함수를 쓴다.
- 화면 글과 답은 한국어로 쓴다.
- `.env`를 열거나 고치지 않고, API 키를 코드·로그·화면에 노출하지 않는다.
- `.github`을 고치거나 파일을 사용자 확인 없이 삭제하지 않는다.
- `app.py`의 `바꿀 자리` 주석을 보존한다.
- 의존성은 `uv add`로 추가한다.
- 사용자가 테스트를 요청하지 않았으므로 테스트를 추가하거나 실행하지 않는다.
- PDF가 스캔형이거나 표 형식이 지원되지 않으면 세대 값을 추정하지 않고 기존 API 대체 결과와 `확인 필요`를 유지한다.

## Review Focus

- 공급주택목록 XLSX가 있으면 PDF보다 XLSX를 먼저 사용한다.
- 첨부 파일명에 공급주택목록이 없는 일반 PDF는 공급 데이터로 읽지 않는다.
- 모든 페이지의 세대 행을 읽고, 표 헤더나 순번을 찾을 수 없는 페이지는 데이터로 오인하지 않는다.
- 주소·면적·임대료처럼 여러 텍스트 조각으로 나뉜 셀은 같은 주택 행 안에서 결합한다.
- 스캔 PDF, 암호 PDF, 파손 PDF는 앱 오류 없이 `확인 필요` 경로로 돌아간다.

---

### Task 1: 공급목록 PDF 첨부 발견 및 행 추출

**Files:**
- Modify: `pyproject.toml`
- Modify: `uv.lock`
- Modify: `app.py`

**Interfaces:**
- Consumes: PDF 바이트와 `announcement`의 `start_date`, `end_date`, `locations`.
- Produces: `_extract_lh_supply_pdf_rows(pdf_bytes, announcement) -> list[dict]`. 각 PDF 데이터 행은 기존 XLSX 경로와 같은 키(`serial`, `address`, `building`, `unit`, 주택 상세, 요금 키, `start_date`, `end_date`, `household_count`)를 반환한다.

- [x] `uv add pypdf`로 PDF 텍스트 추출 의존성을 추가한다.
- [x] `_LHAttachmentParser`가 파일명과 첨부 ID를 함께 보관하고, 이름에 `공급주택목록`이 포함된 XLSX와 PDF를 구분한다.
- [x] pypdf의 텍스트 위치 정보로 표 헤더를 확인하고, 순번 텍스트의 세로 위치로 행 범위를 구성한다. 한 셀의 여러 줄 텍스트를 합치고, 면적·동·호·층·승강기·주택유형·청년 순위별 임대조건을 기존 XLSX 키에 대응한다.
- [x] 필수 열과 유효한 주택 행을 확인하지 못하면 빈 리스트를 반환한다. PDF에서 얻지 못한 날짜는 공고 API 일정으로 채운다.

### Task 2: XLSX 부재 시 PDF 대체 경로 연결

**Files:**
- Modify: `app.py`

**Interfaces:**
- Consumes: Task 1의 `첨부 파일 목록`과 `_extract_lh_supply_pdf_rows(pdf_bytes, announcement)`.
- Produces: `fetch_lh_unit_rows(announcement)`가 XLSX 결과를 우선 반환하고, XLSX가 없거나 읽을 수 없으면 공급주택목록 PDF를 반환한다.

- [x] 파일 목록에서 공급주택목록 XLSX가 있으면 기존 경로를 시도한다.
- [x] XLSX 결과가 없으면 공급주택목록 PDF를 내려받아 행 추출을 시도한다. 요청은 기존 `apply.lh.or.kr` 호스트 제한과 크기 제한을 따른다.
- [x] XLSX와 PDF 모두 없거나 파싱에 실패하면 예외를 화면에 노출하지 않고 기존 API 값과 `확인 필요` 안내로 돌아간다.

### Task 3: 변경 검토

**Files:**
- Review: `app.py`, `pyproject.toml`, `uv.lock`, `README.md`

- [x] `uv run python -m py_compile app.py`로 문법을 확인한다.
- [x] `git diff --check`로 공백 오류를 확인한다.
- [x] README 수정 이력과 XLSX 우선, PDF 대체, 미지원 PDF 안전 처리 여부를 검토한다.
