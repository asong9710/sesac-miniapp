# 공공임대 판정 화면 연결과 운영 적용 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 사용자가 선택해 온 직접 순차 구현 방식을 유지한다.

**Goal:** 검증한 임대 규칙을 사용자가 화면에서 입력·비교·원문 확인할 수 있게 완성하고, 기존 예약 동기화에서 버전별로 안전하게 처리해 운영 적용한다.

**Architecture:** 현재 원문 준비→규칙 추출→결정적 보강→검토→승인 저장→검색 판정 흐름을 유지한다. 지원 조건의 범위와 화면 입력 계약을 먼저 명시하고, 현재 판정 결과 어댑터와 입력 창을 연결한다. 기존 `notice_sync.py` 예약 진입점과 저장소의 작업 소유권 API를 사용하며 새로운 동기화 파이프라인은 만들지 않는다.

**Tech Stack:** 기존 Python, Streamlit, SQLite/PostgreSQL, PDF 파서, `solar.chat`, 기존 검색 그래프·동기화 코드. 새 패키지는 기본적으로 추가하지 않는다.

**Spec:** `requirements.md`, `docs/screen-data-spec.md`, `docs/condition-candidate-audit.md`, `data/goldens/rental_full_profiles.json`. 이 문서는 공공임대 운영 적용에 한정한다. 청약 기능 확장과 디자인 재구성은 별도 작업이다.

## Global Constraints

- 작업 전에 `requirements.md`를 읽는다. 답·화면 글·커밋 메시지는 한국어로 작성한다.
- Solar 호출은 `solar.py`의 `chat`을 사용한다. 개인정보 입력을 공고 추출·검토 모델에 보내지 않는다.
- `.env`를 열거나 수정하지 않는다. 앞서 승인한 QA 실행의 런타임 로드는 키를 출력하지 않는 범위에서만 사용한다.
- `.github`는 수정하지 않는다. 기존 예약 진입점은 `uv run python notice_sync.py`다.
- 원문에 없는 숫자를 보완하거나 가산율로 금액을 재계산하지 않는다. 입력 없음과 0을 구별한다.
- 원문 해시·묶음·평가기·승인 ID의 일치를 유지한다. 정정·취소·재검토 중 과거 승인을 사용하지 않는다.
- 미성년 예외·증빙 미확인을 자동 충족으로 바꾸지 않는다. 사용자 확인이 필요한 입력과 원문 추출 실패를 구분한다.
- 기존 파일을 삭제하지 않는다. 현재 다른 작업의 `app.py`, `style.css`, `test_app.py` 변경을 보존한다. 파일 전체를 이전 커밋으로 되돌리지 않는다.
- 요청마다 README 이력 표에 새 행만 추가한다. 단계별 커밋으로 변경을 나눈다.

## 확인한 현재 상태

2026-12-30 코드와 저장된 실제 QA 결과를 읽었다. 계획 작성 중 테스트·외부 API·운영 DB 실행은 하지 않았다.

| 이미 확인한 것 | 다음에 해결할 것 |
|---|---|
| 일반 매입임대 34개·전세임대Ⅱ 20개 규칙, 실제 Solar 승인과 임시 SQLite 저장·조회 | 운영 저장소와 화면에서 같은 승인 규칙을 소비하는지 검증 |
| 저장된 전체 규칙을 사용한 34개 조건 조합 통과 | 화면에서 동일한 입력을 넣어 같은 결과가 나오는지 검증 |
| 관련 회귀 101건 통과 | 이 수치는 해당 실행 범위의 결과이며 전 앱·모든 공고 형식의 완전성을 의미하지 않음 |
| 자산표 3형식과 소득표·순위 연결 지원 | 지원 유형의 필수 조건·예외 누락을 판별하는 커버리지 계약 필요 |
| `app.py`가 `resolve_rental_context()`를 이미 조회 | 새 필드 일부 미노출, 일반 매입 추가 입력이 구형 `extract_general_purchase()` 성공 여부에 의존 |
| `legacy_result()`가 기존 상태값으로 변환 | `rank=None`, 입력값 대신 일반 문구, 근거가 쪽 번호 위주라 실제 기준·인용이 부족 |
| `notice_sync.run_scheduled_sync()`가 이미 임대·청약을 실행 | 임대의 held/needs_review를 운영 요약에서 구별하고 실제 예약 입력으로 검증 |
| 저장소에 소유권·임대 갱신·조건부 공개 API 존재 | 임대 파이프라인에서 잠금 획득·갱신·공개 소유권을 실제로 연결 |

## Review Focus

1. 원문 조건을 놓쳤는데 최소 필드 3개만 있어 승인되는 경우: 지원 유형별 원문 조건 커버리지로 차단한다. Task 1.
2. 백엔드의 unknown을 화면에서 해결할 입력이 없는 경우: 필요한 질문을 승인 규칙에서 생성한다. Task 3.
3. 금액·자녀·혼인 조건 변경 후 옛 답·순위가 남는 경우: 입력 의존 관계를 무효화하고 로컬 재비교한다. Task 2·3.
4. 다른 날짜·정정·예외 형식에 이전 정답을 과도하게 적용하는 경우: 보지 않은 실제 PDF와 경계값으로 평가한다. Task 4.
5. 동일 공고 동시 실행 또는 검토 보류가 예약 성공으로 뭉개지는 경우: 소유권과 결과 상태를 별도로 검사한다. Task 5·6.

## 실행 순서와 우선순위

**Task 1 → Task 2 → Task 3 → Task 4 → Task 5 → Task 6.**

Task 1~3은 실제 사용 경로 완성(P0), Task 4는 자동 적용 범위 검증(P1), Task 5~6은 운영 적용(P1)이다. 기존 예약 실행을 지금 다시 만드는 일과 동일한 정답 PDF에 대한 불필요한 반복 호출은 포함하지 않는다.

## 파일 책임

| 파일 | 책임 |
|---|---|
| 신규 `rental_coverage.py` | 공고 유형별 필수 조건·원문 근거·해결되지 않은 예외의 검증 보고서 |
| 신규 `rental_input_contract.py` | 승인 규칙이 요구하는 입력 키·값·날짜·질문 조건 |
| 신규 `rental_result_view.py` | 판정 상태·선택 순위·실제 기준값·원문 인용을 화면 데이터로 변환 |
| 기존 `rental_conditions.py` | 개인정보 비교, 기존 상태값 어댑터. 모델 호출 없음 |
| 기존 `app.py` | 질문·결과 렌더링과 입력 상태 연결. 규칙 판독·모델 호출을 추가하지 않음 |
| 기존 도메인 파이프라인·저장소·동기화 | 검증·승인·소유권·버전·예약 실행 |
| 신규 `diagnose_rentals.py` | 저장된 상태만 읽는 임대 진단 명령 |

### Task 1 — 지원 조건 커버리지와 승인 기준 고정 (P0)

**Files:** 신규 `rental_coverage.py`, `test_rental_coverage.py`; 수정 `rental_pipeline.py`, `rental_dispatch.py`, `rental_eligibility_scopes.py`, `notice_conditions.py`.

**Interfaces:**
- 입력: `NoticeBundle`, 준비된 문서 `list[dict]`, 검증된 `RuleSet`.
- 출력: `build_rental_coverage(bundle, documents, rules) -> dict`.
- 보고서 키: `program`, `required_conditions`, `verified_conditions`, `source_unresolved`, `input_keys`, `publishable`, `contract_version`.
- `source_unresolved`는 원문 조건을 구조화하지 못한 사유다. 사용자 정보 미입력은 이 목록에 넣지 않는다.

- [x] **Step 1:** `test_missing_required_eligibility_blocks_publication` 작성. 일반 매입임대에서 지역·기입주 제외 또는 순위 근거를 제거하면 `publishable is False`이며 해당 항목이 `source_unresolved`에 있어야 한다.
- [x] **Step 2:** `test_missing_user_answers_does_not_invalidate_notice_rules` 작성. 개인 프로필 없이도 원문 검증은 가능하고, 미성년 예외는 적용 조건이 남아 있어야 한다. 외국인 배우자 등 아직 다루지 않은 원문 예외가 발견되면 `verified`로 간주하지 않는다.
- [x] **Step 3:** 위 테스트를 실행해 새 커버리지 검사가 없으면 실패하는지 확인한다. 지원 계약은 일반 매입임대의 세대 무주택·지역·기입주·연령/예외·순위·소득·자산·차량, 신혼Ⅱ의 세대 무주택·가구 유형/순위·연령/예외·일반/맞벌이 소득·자산/기준일을 각각 열거한다. 신혼Ⅱ에 없는 자동차 한도는 필수로 만들지 않는다.
- [x] **Step 4:** `build_rental_coverage()`를 검증 뒤·검토 전에 연결한다. 보고서는 초안 facts에 저장하고, `publishable=False`면 검토 승인으로 우회하지 않는다. 계약 버전은 근거/평가기 버전에 포함한다. 이미 구현한 원문·값 대조는 유지한다.
- [x] **Step 5:** 활성 출처의 평가기/계약 버전이 현재 기준과 다르면 `resolve_rental_context()`가 `pending`을 반환하도록 연결한다. `test_old_policy_ready_never_becomes_current_pass`로 구형 판정 fallback 없이 재검토 안내가 나오는지 확인한다.
- [x] **Step 6:** `uv run pytest -o addopts='' -q test_rental_coverage.py test_rental_full_notices.py test_rental_service_publication.py` 실행. 커밋: `임대 지원 조건 커버리지와 승인 관문 추가`.

**완료:** 구조화된 조건이 빠진 공고와 사용자가 입력하지 않은 공고를 구분하며, 공개 범위를 테스트 가능한 계약으로 설명할 수 있다.

### Task 2 — 판정 결과를 실제 기준·인용·선택 순위로 변환 (P0)

**Files:** 신규 `rental_result_view.py`, `test_rental_result_view.py`; 수정 `rental_conditions.py`, `notice_contracts.py`(선택 기준값을 전달하는 데 필요한 경우만), `docs/screen-data-spec.md`.

**Interfaces:**
- 입력: 기존 `Profile`, 승인된 `RuleSet`, `evaluate_rental(profile, rules)` 결과.
- 출력: `build_rental_result_view(profile: dict, rules: RuleSet) -> dict`.
- 출력 키: 기존 `status`, `rank`, `summary`, `checks` 유지. `checks`는 `field`, `input_value`, `limit_value`, `unit`, `outcome`, `reason`, `source={quote,page,url,document_sha256}`를 함께 제공한다.
- 현재 `stored_rental_result()`의 호출 계약은 유지하고 내부 어댑터에 연결한다.

- [x] **Step 1:** `test_selected_limit_and_source_are_visible` 작성. 일반 매입 1자녀/3인 프로필에서 자산 한도는 `270000000`, 소득 한도는 `4084215`, 단위는 원/월 또는 원, 각각 실제 인용·쪽 번호가 있어야 한다. 전세임대Ⅱ 3인 맞벌이는 `16336858`을 표시한다.
- [x] **Step 2:** `test_best_satisfied_rank_and_unknown_do_not_conflict` 작성. 1순위가 미충족이고 2순위가 충족하면 rank=2, 모든 경로가 unknown이면 rank는 비우고 추가 입력 필요로 표시한다. 미성년 예외 unknown을 단순 미충족으로 바꾸지 않는다.
- [x] **Step 3:** `test_profile_change_uses_new_limit` 작성. 자녀 구분 변경 전후 기준이 245000000→270000000으로 바뀌고 이전 값이 남지 않아야 한다. 생년월일·기준일과 자산 기준일을 함께 표시한다.
- [x] **Step 4:** 결과 어댑터를 구현한다. 선택한 규칙의 ID·값·근거를 평가 결과에서 전달한다. UI에서 계산하거나 요약 문자열을 재파싱하지 않는다. 기본/완화·적용 대상 미확인은 구체적 사유로 표시한다.
- [x] **Step 5:** `uv run pytest -o addopts='' -q test_rental_result_view.py test_rental_rule_evaluation.py test_rental_full_notices.py` 실행. 커밋: `임대 판정 기준값과 원문 근거 표시 연결`.

**완료:** 사용자에게 왜 그 결과인지, 어떤 한도를 적용했는지, 어느 원문인지 보이고 전체 경로를 길게 나열하는 중복 요약을 줄인다.

### Task 3 — 승인 규칙에 맞는 화면 추가 입력 연결 (P0)

**Files:** 신규 `rental_input_contract.py`, `test_rental_input_contract.py`; 수정 `app.py`의 추가 입력·상태 무효화 부분, `test_app.py`의 관련 사례만.

**Interfaces:**
- `required_rental_inputs(rules: RuleSet, profile: dict) -> list[dict]`.
- 각 항목: `key`, `label`, `kind`(choice/date/amount), `options`, `reason`, `source`, `depends_on`.
- 키는 현재 엔진과 동일: `family_home`, `registered_district`, `application_district`, `general_prior_resident`, `general_priority`, `general_disability`, `both_earn`, `recent_children`, `marriage_7years`, `wedding`, `single_parent`, `child_under6`, `housing_urgent_proof`, `low_income_senior_proof`, `minor_exception`. `birth`는 기존 생년월일을 재사용한다.
- 증빙 상태 질문은 원문 요건을 충족하는지에 대한 자기 입력이다. 문서의 진위를 AI가 확인했다는 표현을 쓰지 않는다.
- `housing_urgent_proof`·`low_income_senior_proof`는 화면의 예/아니요/모름을 각각 `True`/`False`/`None`으로 변환한다. `single_parent`·`child_under6`는 기존 엔진의 `예`/`아니요`/미입력 문자열 계약을 사용한다. 미성년 예외를 '충족' 체크 한 번으로 자동 승인하지 않는다.

- [x] **Step 1:** `test_questions_follow_selected_path` 작성. 혼인 7년 초과+유자녀 프로필은 6세 이하 여부를 질문하고, 주거지원 경로에만 해당 증빙 상태를 질문한다. 원문이 없는 요건은 질문하지 않는다.
- [x] **Step 2:** `test_normalized_notice_does_not_require_legacy_parser` 작성. 구형 해시/URL 전용 추출기가 None이어도 승인 규칙이 있으면 일반 매입 추가 입력을 생성해야 한다.
- [x] **Step 3:** `test_base_profile_change_clears_dependent_answers` 작성. 자녀·혼인·신생아 조건을 바꾸면 자산 적용 구분·6세 이하·증빙 경로의 종속 답만 무효화한다. 미입력을 '아니요'로 자동 채우지 않는다.
- [x] **Step 4:** 계약 생성 함수를 구현하고 `extras_form()`과 `FORM_LINKS`에 연결한다. 화면의 날짜·지역·가구원 범위는 승인 규칙을 사용한다. 미성년 예외는 현재 지원하는 조건을 명확히 설명하고 근거 불충분이면 확인 필요로 둔다.
- [ ] **Step 5:** `uv run pytest -o addopts='' -q test_rental_input_contract.py test_app.py` 실행 후 앱을 열어 기존 정답 프로필 중 일반 2순위, 신혼Ⅱ 2순위, 맞벌이, 자산 완화, 미입력 사례를 직접 입력한다. 결과는 Task 2의 값·원문과 일치해야 한다.
- [x] **Step 6:** 프로필 변경·재비교 중 Solar 호출이 0회인지 계측한다. 커밋: `승인 임대 규칙 기반 추가 입력 연결`.

**완료:** 현재 백엔드 정답 사례를 실제 화면에서도 같은 값으로 입력·수정할 수 있고, 계속 해결되지 않는 추가 입력 상태를 줄인다.

### Task 4 — 보지 않은 공고와 예외 정답을 추가해 적용 범위 검증 (P1)

**Files:** 신규 `data/goldens/rental_holdout_profiles.json`, `scripts/qa_rental_holdout.py`, `test_rental_holdout.py`; 확장이 필요한 경우에만 `rental_eligibility_scopes.py`, `rental_asset_scopes.py`, `document_condition_candidates.py` 수정.

**Interfaces:** 기존 `process_rental_notice(notice, repo, supplied_attachments=...)`, `validate_rules()`, `build_rental_result_view()`를 그대로 사용한다. 평가 결과는 `data/evaluations/rental_holdout.json`에 저장한다.

- [x] **Step 1:** 실제 원문 최소 4개를 추가 선정한다. 동일 유형 다른 지역본부 1개, 다른 연도/기준금액 1개, 본문과 정정본 한 쌍 2개를 기본 구성으로 한다. 로컬에 없으면 공식 출처에서 확보하고 파일 해시·공고 식별자·쪽·역할을 기록한다. 확보하지 않은 정정 PDF를 가상 버전 변경 시험으로 대체해 실제 정정 검증이라고 쓰지 않는다.
- [x] **Step 2:** 추출 결과를 보기 전에 원문의 소득·자산·가구 유형·날짜·예외와 조건 조합을 직접 라벨링한다. 스캔 PDF가 포함되면 OCR 필요 여부를 별도 평가하고 읽지 못한 숫자를 추정하지 않는다.
- [x] **Step 3:** `test_conflicting_household_answers_stay_unknown` 작성. 자녀 없음+신생아 예 등 모순된 입력은 성공으로 판정하지 않는다. 예비신혼의 세대 합산, 기준일 전후 출생, 배우자 예외처럼 현재 표본이 충분하지 않은 항목을 별도 사례로 기록한다.
- [x] **Step 4:** 원문 자동 연결·검증·검토를 실행한다. 실패 항목은 미추출/오추출/대상 불일치/검토 응답 불일치로 나눠 고친다. 필요한 형식만 확장하고 기존 판정 경로를 우회해 승인시키지 않는다.
- [x] **Step 5:** 통과 기준은 정답 범위의 검증·공개된 금액/대상/기준일 불일치 0건, 미확인 값을 충족으로 처리한 사례 0건이다. 보류율·호출 수·토큰은 별도 집계한다. `uv run pytest -o addopts='' -q test_rental_holdout.py test_rental_full_notices.py test_rental_asset_scopes.py test_rental_asset_expansion.py` 실행.
- [x] **Step 6:** 정답/보류 이유를 함께 보고하고 형식별 변경으로 커밋한다. 커밋 예: `정정 공고와 기준일 예외 평가 확대`.

**완료:** 이미 반복 시험한 두 PDF만으로 자동화 가능 범위를 판단하지 않으며, 아직 지원하지 못한 예외를 구체적으로 설명한다.

### Task 5 — 기존 예약 동기화의 소유권·실패 상태·관측 연결 (P1)

**Files:** 수정 `rental_pipeline.py`, `notice_processing.py`, `notice_sync.py`, `test_notice_sync.py`, `test_processing_concurrency.py`; 신규 `test_rental_processing_lifecycle.py`. `.github` 변경 없음.

**Interfaces:** 기존 `run_scheduled_sync(store, repo, as_of=None)`, `process_notice(notice, repo, product='rental', ...)` 유지. `NoticeRepository.acquire_job(job_id,payload,lease_seconds=900)`, `renew_job(lease,lease_seconds=900)`, `finish_owned_job(lease,error=None)`, `publish_rental_rules(decision,snapshot,lease=...)`를 사용한다.

- [x] **Step 1:** `test_same_rental_version_has_one_model_owner` 작성. 같은 DB의 독립 연결 2개가 동일 원문·정책 버전을 처리할 때 유효 소유자는 한 명이고 다른 호출은 저장 상태를 반환한다.
- [x] **Step 2:** `test_expired_rental_owner_cannot_publish` 작성. 소유권을 잃은 작업은 같은 원문이어도 공개할 수 없다. job ID에는 provider·공고 ID·묶음 버전·평가기/계약 버전을 포함한다.
- [x] **Step 3:** 잠금은 원문 묶음 확인과 승인 캐시 확인 뒤, 추출/검토 전 획득한다. 비싼 단계 앞뒤에 갱신하고 공개 시 lease를 전달한다. 보류/실패 재처리는 현재 최대 검토 3회와 버전별 시도 기록을 따른다. 만료를 이유로 검토 횟수를 초기화하지 않는다.
- 잠금 미획득 응답은 이미 공개됐으면 `published`와 캐시 결과, 유효 소유자가 작업 중이면 `in_progress`, 소유권을 잃은 작업의 공개 시도는 `superseded`로 반환한다. 이는 분석 처리 상태이며 사용자 자격 판정 상태와 혼용하지 않는다.
- [x] **Step 4:** `test_sync_reports_published_held_needs_review_separately` 작성. 결과에 `published`, `held`, `needs_review`, `needs_source`, 실행 오류 수를 구분하고, 검토 보류가 있어도 단순 '전체 승인 성공'으로 표시하지 않는다. 동기화 실행 성공 여부와 공개 승인율은 별도 값이다.
- [x] **Step 5:** 기존 다운로드 전달과 파싱·규칙 캐시를 계측한다. 동일 승인 공고 재처리의 Solar 호출 0회, 프로필 재비교 0회, 같은 실행 본문 다운로드 중복 0회를 확인한다. 새 원문/정정은 캐시로 숨기지 않는다.
- [x] **Step 6:** `uv run pytest -o addopts='' -q test_notice_sync.py test_processing_concurrency.py test_rental_processing_lifecycle.py test_rental_service_publication.py` 실행. 커밋: `임대 예약 처리 소유권과 결과 상태 연결`.

**완료:** 기존 예약 실행이 두 제품을 계속 처리하며, 중복 모델 호출·늦은 공개·보류 상태 은폐를 방지한다.

실행 기록(2026-12-31): 독립 PostgreSQL 소유권·실제 Solar 승인·만료 차단·동일 원문 승인 복원 통과. 최종 예약 실제 실행은 임대14건(공개1/검토필요9/원문필요4), 청약11건(공개7/기타상태4), 실행오류0. 임대 모델0회·본문 중복0회·기존2개 승인 재조회와 프로필비교 모델0회. 상세는 `docs/rental-scheduled-qa.md`. 원격 Actions 배포는 별도다.

### Task 6 — 운영 진단·테스트 DB·한정 운영 적용 (P1)

**Files:** 신규 `diagnose_rentals.py`, `test_diagnose_rentals.py`, `docs/rental-release-checklist.md`; 수정 `docs/test-suite.md`, 필요한 경우 `conftest.py`의 기본 스모크 목록만.

**Interfaces:** `diagnose_rental(notice: dict, repo) -> dict`는 조회 전용이다. 결과 키는 `status`, `bundle_version`, `policy_version`, `approval_id`, `coverage`, `review_issues`, `attempts`, `last_checked_at`. 원문/LLM 재추출은 수행하지 않는다.

- [ ] **Step 1:** `test_diagnose_is_read_only_and_never_calls_solar` 작성. 진단 전후 저장 기록 수가 같고, 키·접속 문자열·사용자 입력이 출력되지 않는다. CLI는 `--provider`, `--notice-id`를 받아 동명이거나 동일 ID인 다른 기관 공고를 섞지 않는다.
- [ ] **Step 2:** 테스트 PostgreSQL 저장소에서 승인·재조회·정정·취소·같은 원문 정책 교체·중복 처리 시나리오를 SQLite와 동일하게 실행한다. 새로운 테이블이 필요 없다면 기존 스키마를 재사용한다. 실제 연결이 없으면 모의 결과를 실연결 검증이라고 표시하지 않는다.
- [ ] **Step 3:** 브라우저에서 Task 3의 5개 대표 프로필을 검증하고 원문 링크·인용·적용 한도·확인 필요 이유가 일치하는지 기록한다. 미입력 상태와 주택 보유/소득 초과 상태를 혼동하지 않아야 한다.
- [ ] **Step 4:** 같은 승인 공고의 반복 조회 20회와 프로필 수정 10회를 계측한다. Solar 호출 0회는 필수, 조회 지연은 중앙값·p95를 보고한다. 초기 목표 p95 3초 이내는 측정 환경을 명시해 평가한다. 신규/정정 분석은 별도 측정한다.
- [ ] **Step 5:** 운영 적용 전에 대상 DB와 공고 목록·현재 버전·신규 공개 예정 상태를 조회해 구체적 목록을 만든다. 최초 범위는 검증한 일반 매입임대·전세임대Ⅱ 두 공고로 제한한다. 사용자에게 운영 적용이 지시된 범위에서만 저장하고, 실패하면 구형 판정으로 자동 대체하지 않고 해당 버전만 비활성화한다. 키는 채팅에 요청하거나 출력하지 않는다.
- [ ] **Step 6:** 기본 스모크는 현재 앱 경로에 필요한 대표 사례만 유지하고, 임대/공통 저장소 관련 회귀와 직접 화면 QA를 완료한다. 커밋: `임대 운영 진단과 적용 QA 기록`.

**완료:** 임시 SQLite 결과뿐 아니라 실제 서비스 저장소·화면·예약 진입점에서 같은 승인 ID와 판단 근거를 확인하고 운영 결과를 진단할 수 있다.

## 최종 완료 기준

- [ ] 새 규칙이 필요로 하는 모든 입력을 해당 화면에서 제공하고 수정할 수 있다.
- [ ] 결과에 적용 한도·선택 순위·원문 인용·기준일·확인 필요 이유가 함께 표시된다.
- [ ] 원문 해석 실패와 사용자 정보 미입력을 구별하고 미확인 정보를 충족으로 표시하지 않는다.
- [ ] 보지 않은 실제 원문 4개를 포함해 금액·대상·날짜 오승인 0건이다.
- [ ] 동일 승인 버전·프로필 수정으로 Solar를 다시 호출하지 않는다.
- [ ] 정정·취소·평가기 교체·소유권 상실에서 오래된 승인을 재사용하지 않는다.
- [ ] 테스트 PostgreSQL과 브라우저 QA 결과를 운영 적용 여부와 분리해 기록한다.
- [ ] 운영 적용은 선택된 공고 목록과 실제 확인 결과를 남기며, 전체 유형 자동화 완료라고 확대해 표현하지 않는다.

## 계획 자체 점검

화면 입력 누락은 Task 3, 근거/순위 표시는 Task 2, 검증 범위는 Task 1·4, 기존 예약 경로는 Task 5, 실제 DB·화면은 Task 6에 배치했다. 과거 계획의 이미 끝난 기능을 재구현하지 않는다. 후속 구현은 작은 단계별 커밋과 지정 검증으로 진행하고 같은 전체 테스트를 근거 없이 반복하지 않는다. 현재 문서의 체크박스는 모두 미실행 상태다.
