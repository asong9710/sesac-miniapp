# 공공임대 공고 세대별 행 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task-by-task.

**Goal:** `fullAdres`가 없는 LH 공고를 공급주택목록의 개별 주택 행으로 펼쳐 주소와 접수 일정을 포함한 상세 비교 표를 제공한다.

**Architecture:** `app.py`에서 LH 공식 공고 URL을 검증하고 공고 HTML의 공급주택목록 XLSX를 찾아 내려받아 행 단위 주택 자료로 변환한다. 기존 공고 추천 카드에 세대별 표를 렌더링하고, 원문에서 확인할 수 없는 셀은 `확인 필요`로 채운다.

**Tech Stack:** Python 3.12, Streamlit, requests, openpyxl, `uv`.

**Spec:** `docs/superpowers/specs/2026-12-12-per-unit-notice-rows-design.md`

## Global Constraints

- 작업 전에 `requirements.md`를 읽는다.
- Solar 호출은 `solar.py`의 `chat` 함수를 쓴다.
- 화면 글과 답은 한국어로 쓴다.
- `.env`를 열거나 고치지 않고, API 키를 코드·로그·화면에 노출하지 않는다.
- `.github`을 고치거나 파일을 사용자 확인 없이 삭제하지 않는다.
- `app.py`의 `바꿀 자리` 주석을 보존한다.
- 의존성은 `uv add`로 추가한다.
- 사용자가 테스트를 요청하지 않았으므로 테스트를 추가하거나 실행하지 않는다.

## Review Focus

- `fullAdres`가 있는 API 항목은 기존 주소별 결과를 유지한다.
- URL의 호스트가 `apply.lh.or.kr`이 아니면 페이지를 요청하지 않고 `확인 필요`로 표시한다.
- 공식 페이지에 XLSX 링크가 없거나 파일을 읽지 못하면 주택 행을 지어내지 않는다.
- XLSX의 빈 주소와 API 접수 일정 누락은 각각 `확인 필요`로 표시한다.
- 파일의 헤더 또는 행이 비정형이거나 비어 있으면 렌더링 오류 대신 `확인 필요`로 안내한다.

---

### Task 1: LH 공급주택목록에서 세대 데이터 추출

**Files:**
- Modify: `pyproject.toml`
- Modify: `uv.lock`
- Modify: `app.py`

**Interfaces:**
- Consumes: `announcement` 딕셔너리의 `notice_url`, `start_date`, `end_date` 값.
- Produces: `fetch_lh_unit_rows(announcement) -> list[dict]`로, 각 XLSX 데이터 행을 세대 한 건으로 반환한다. 최소 키는 `address`, `start_date`, `end_date`, `household_count`이며 상세 키는 `serial`, `regional_office`, `local_government`, `supply_category`, `building`, `unit`, `housing_name`, `viewing_schedule`, `supply_type`, `gender_use`, `exclusive_area`, `common_area`, `total_area`, `room_count`, `floor`, `elevator`, `housing_type`, `api_deposit`, `api_monthly_rent`, `rank1_deposit`, `rank1_monthly_rent`, `rank1_max_deposit`, `rank1_max_monthly_rent`, `rank23_deposit`, `rank23_monthly_rent`, `rank23_max_deposit`, `rank23_max_monthly_rent`로 고정한다.

- [ ] `uv add openpyxl`로 XLSX 읽기 의존성을 추가한다.
- [ ] `app.py`에 공식 호스트 검사, 공고 페이지의 XLSX 첨부 `fileid` 추출, `/lhapply/lhFile.do?fileid=...` 다운로드, `openpyxl.load_workbook(..., data_only=True)` 행 변환을 구현한다. 모든 요청에는 제한 시간과 크기 상한을 적용하고, 키나 비밀값을 출력하지 않는다.
- [ ] 공고 기간은 각 세대 행에 복사하고, 공급 목록에 없는 셀과 날짜는 `확인 필요`로 정규화한다. 파일을 찾지 못하거나 파싱에 실패하면 예외를 화면에 노출하지 않고 빈 결과를 돌려준다.

### Task 2: 추천 공고에 세대별 상세 표 표시

**Files:**
- Modify: `app.py`

**Interfaces:**
- Consumes: Task 1의 `fetch_lh_unit_rows(announcement)` 반환값.
- Produces: 모든 공고 카드의 행별 표. `fullAdres`가 있으면 API 위치 행을 사용하고, 없으면 LH 공급주택목록의 실제 세대 행을 사용한다. 각 행에는 주소, 접수 시작, 접수 마감, 공급 건수, 출처에 있는 주택 상세를 표시한다.

- [ ] `render_recommendations()`에서 `fullAdres`가 있는 API 위치 행을 만들고, 없는 LH 공고는 `fetch_lh_unit_rows(announcement)`를 호출해 기존 모집 지역·공급 건수 영역에 주소·접수 시작·접수 마감·공급 건수와 상세 컬럼을 렌더링한다.
- [ ] 상세 표에서 공고 전체 모집 인원과 개별 세대 건수를 혼동하지 않게 세대 행의 공급 건수는 `1`로 표시하고, 청년 1순위와 2·3순위별 기본·최대전환 보증금/월임대료를 각각 구분해 표시한다.
- [ ] `fullAdres`가 있는 공고에는 파일을 조회하지 않고 기존 주소별 표시를 유지한다. XLSX가 없거나 읽기 실패이면 세대별 값을 임의로 만들지 않고 `확인 필요` 안내만 보여준다.

### Task 3: 변경 검토

**Files:**
- Review: `app.py`, `pyproject.toml`, `uv.lock`, `README.md`, `docs/superpowers/specs/2026-12-12-per-unit-notice-rows-design.md`

- [ ] `uv run python -m py_compile app.py`로 문법을 확인한다.
- [ ] `git diff --check`로 공백 오류를 확인하고 변경 파일 및 의존성 diff를 검토한다.
- [ ] 설계에 정한 `확인 필요` 처리, LH 호스트 제한, 기존 주석 보존 여부를 diff에서 확인한다.
