# 기존 공공임대 파이프라인 기준 통합 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 이번 요청은 계획 작성이다. 구현은 후속 요청에서 시작한다.

**Goal:** 기존 공고 동기화·검색·검증·판정 흐름에 새 문서 처리와 청약 분석 기능을 통합하고, 공고 버전·승인·조건 선택의 중복을 제거한다.

**Architecture:** `notice_sync.py`와 `notice_search_graph.py`를 실행의 기준으로 유지한다. 기존 기관별 수집기·표 검증기·유형별 계산을 재사용하고, 원문 묶음과 승인 상태는 `notice_repository.py`에서 일관되게 조회한다. 공공임대 개인 판정과 청약 일반 분석은 도메인별로 유지하며 문서 준비·작업 잠금·버전 검증·공개 관리를 공유한다.

**Tech Stack:** 현재 프로젝트의 Python, Streamlit, LangGraph, SQLite/PostgreSQL, 문서 파서와 `solar.chat`. 이 통합을 위해 새 프레임워크나 외부 큐를 도입하지 않는다.

**Spec:** `requirements.md`, `docs/screen-data-spec.md`, `docs/superpowers/specs/2026-12-28-apt-subscription-analysis-design.md`, 사용자 요청인 “기존 파이프라인을 기준으로 오늘 만든 기능을 통합하고 중복을 정리”. 기존 두 구현 계획의 제품 요구는 유지하되, 중복 파이프라인의 연결·전환 순서는 이 문서로 대체한다.

## Global Constraints

- “작업 전에 requirements.md 를 먼저 읽는다”, “Solar 호출은 solar.py 의 chat 함수를 쓴다”, “답, 화면 글, commit 메시지는 한국어로 쓴다”.
- “.env 를 열거나 고치지 않는다”, “.github 폴더는 고치지 않는다”, “묻지 않고 파일을 지우지 않는다”, “app.py 의 "바꿀 자리" 주석은 지우지 않는다”.
- 기존 사용자 변경·스테이징·신규 파일을 보존한다. 전체 checkout/reset/stash/일괄 add로 작업본을 교체하지 않는다.
- 파일 변경 요청은 README 수정 이력에 추가한다. 기존 기록은 수정하지 않는다.
- 화면 계약: 금액은 원 단위 정수, 미확인은 `null`과 사유, 0은 실제 0. 자격 상태 5종과 기존 카드·비교·추가 입력·입지 기능을 유지한다.
- 공공임대 접수 상태 정책은 기존대로 유지한다. 서울·경기 및 접수 시작일이 오늘 또는 이후라는 청약 정책을 공공임대에 일괄 적용하지 않는다.
- 공고 규칙 준비·공개 검토에 개인 프로필을 넣지 않는다. 개인 자격은 코드로 비교한다.
- 정정·취소·원문 충돌·승인 불일치는 최신 결과로 공개하지 않는다. 조회 장애와 확인된 정정은 서로 다른 상태다.
- 계획 단계에서는 앱 코드·DB·테스트를 변경하거나 실행하지 않는다. 구현 단계의 검증은 아래 작업별로 수행한다.

## Review Focus

1. 같은 LH 공고가 마이홈 ID·LH panId·파일 ID로 들어오는 경우: 명시적 별칭으로 연결하고 제목 유사성으로 합치지 않는다. Task 1.
2. 본문은 그대로인데 공급표가 바뀌는 경우: 새 묶음 버전으로 판단하고 이전 금액·승인을 재사용하지 않는다. Task 2·3.
3. 기존 원문 가리기 단계가 새 승인 규칙을 막거나, 새 저장소 기록이 기존 판정을 덮는 경우: 명시된 엔진과 승인 버전으로만 분기한다. Task 4.
4. 여러 사용자·예약 작업·운영자 재처리가 동시에 실행되는 경우: 같은 작업 중복 실행과 늦게 끝난 구버전의 공개를 막는다. Task 5·6.
5. 프로필만 수정하거나 저장소가 일시 실패하는 경우: 불필요한 LLM 호출, 다른 엔진으로의 조용한 전환, 근거 없는 신청 가능 판정을 막는다. Task 4·8.

## 1. 현재 코드에서 확인한 출발점

2026-12-29 작업본을 읽어 확인했다. 테스트 실행 결과를 새로 확인한 것은 아니다. 작업본에는 다른 작업의 staged/unstaged 변경과 신규 파일이 함께 있다.

| 영역 | 기존과 신규 코드의 현재 연결 | 통합에서 해결할 점 |
|---|---|---|
| 공공임대 검색 | `app.py.search_graph()` → `notice_search_graph.py` → `prepare_doc` → `screen_source` → `type_result` | 기존 그래프를 유지하고 규칙 선택을 공통화 |
| 새 규칙 사용 | `eligibility.type_result()`가 이미 `rental_conditions.stored_rental_result()` 호출 | “연결이 전혀 없음”이 아니다. 기존 `screen_source`가 먼저 차단할 수 있고, 새 묶음 존재 여부가 엔진 선택에 영향을 줌 |
| 기존 LH 검증 | `notice_registry.py`가 PDF 버전·후보 작업·표 검사·자동 승인을 SQLite와 색인 자료로 관리 | 표 검증 자산은 유지하고, 사용자에게 보일 승인 상태의 독립 소유는 제거 |
| 신규 저장소 | `notice_repository.py`가 SQLite/PostgreSQL의 묶음·현재 버전·분석·검토·작업 관리 | 기존 목록·검색 색인과 역할을 분리하고 승인 기준의 단일 조회 창구로 사용 |
| 동기화 | `notice_sync.main()`이 기존 `sync()` 후 전체 저장 목록에 `process_rental_notice()` 실행 | 이미 받은 원문을 다시 수집·파싱할 수 있으며 새 작업은 기존 sync 잠금과 별도 위치에 있음 |
| 공통 문서 준비 | 공공임대가 `subscription_pipeline.verified_documents()`를 가져다 사용 | 공통 코드가 청약 파이프라인에 종속됨. 공통 문서 모듈로 이동 |
| 공공임대 검토 | `rental_pipeline.py`가 청약의 `review_analysis()`와 저장소 공개를 직접 사용 | 공통 검토 실행과 도메인별 검토 기준 분리 |
| 청약 | `app.py` → `subscription_view.py` → `process_notice()` 연결 | 현금·입지·시세·결론 기능은 재작성하지 않고 공통 준비/공개 경계만 정리 |
| 운영 화면 | `review_app.py`에 기존 LH 후보 화면과 새 처리 화면이 함께 있음 | 하나의 현재 버전/상태에서 출발하고 기존 상세 검증 자료를 하위 근거로 제공 |

계획 체크박스가 비어 있다는 사실만으로 미구현을 판단하지 않는다. 기존 구현과 테스트를 먼저 확인하고 부족한 동작만 작업한다.

## 2. 통합 후 책임과 승인 원칙

| 유지할 중심 | 통합 후 책임 | 흡수하거나 정리할 중복 |
|---|---|---|
| `notice_sync.py` | 기존 예약 실행 입구와 공고별 갱신 순서 | main 뒤에 별도로 전체 목록을 다시 분석하는 루프 |
| `notice_search_graph.py` | 저장 목록/실시간 조회, 후보 선택, 개인 비교 | 화면별·직접 compare 호출의 다른 규칙 선택 순서 |
| `housing.py`, `subscription_api.py` | 기존 기관별 목록·주택형·첨부 어댑터 | 새 수집기가 기존 공식 다운로드 기능을 다시 구현하는 부분 |
| `document_sources.py`, `document_ocr.py` | 첨부 역할·전체 문서 구조·OCR·문서 캐시 | 청약 파이프라인 내부의 공통 문서 준비 |
| `notice_registry.py`, `notice_rules.py` | 기존 LH 표 추출·경계 검사·검증 증빙 | 별도 공개 승인/작업 예약 권한은 공통 서비스로 위임 |
| `eligibility.py`, 기존 유형별 모듈 | 기존 자격 계산과 화면 결과 변환 | 저장소 접속·묶음 존재 여부에 따른 엔진 선택 |
| `rental_conditions.py` | 새 RuleSet 정규화·코드 비교 | 저장소 조회와 버전/승인 선택 책임 |
| `notice_repository.py` | 원문 이력·승인 스냅샷·현재 버전·작업 소유 | 기존 검증 DB와 별개인 사용자 표시 승인 결정 |
| `notice_pg.py`, `notice_store.py` | 기존 목록·검색 청크·입지의 조회용 저장 | 승인 원본 저장소로 사용하지 않음. 스키마를 무리하게 하나로 합치지 않음 |
| `subscription_pipeline.py` | 청약 사실·현금·입지·시세·일반 분석 | 공통 수집/문서/작업 관리 |
| `rental_pipeline.py` | 공공임대 규칙 준비 단계 | 독립 수집·작업 큐·공개 결정 |

**판정 엔진은 둘을 당장 하나로 다시 쓰지 않는다.** 기존 복잡한 가구·순위·가산 계산은 `legacy` 엔진으로 보존한다. 새 RuleSet 평가기는 `normalized` 엔진이다. 공고 버전·적용 계층별 검증을 통과한 엔진만 승인 스냅샷에 지정한다. 저장소에 행이 생겼다는 이유로 엔진을 바꾸지 않는다. 같은 입력에 두 엔진의 유리한 결과만 골라 반환하지 않는다.

**승인은 한 곳에서 조회한다.** 새 판정에는 `notice_repository`의 현재 버전에 연결된 스냅샷만 사용한다. 기존 LH 승인도 원문·표 검증 증빙과 함께 이 창구에 등록한다. 기존 승인 자료는 이관했다고 새 에이전트 검토를 받은 것으로 표기하지 않는다. 이관 당시 승인 방식과 검증 범위를 보존하며, 신규·정정 버전의 자동 공개에는 코드 검사와 독립 검토를 적용한다.

```mermaid
flowchart TD
  SYNC[기존 notice_sync] --> P[공통 공고 처리 서비스]
  SEARCH[기존 검색 그래프] --> READ[현재 버전·승인 스냅샷 조회]
  SEARCH -->|처리되지 않은 공고 등록| P
  OPS[기존 운영 화면의 재처리] --> P
  P --> DOC[기존 수집기 + 공통 첨부·문서 준비]
  DOC --> R[공공임대 규칙 준비: 기존 표 검증 또는 새 추출]
  DOC --> S[청약 사실·현금·입지·시세·분석]
  R --> REVIEW[코드 검증·독립 검토·현재 버전 확인]
  S --> REVIEW
  REVIEW --> STORE[공통 버전·승인 저장소]
  STORE --> READ
  READ --> E[기존 자격 판정 진입점: 승인 엔진 실행]
  E --> UI[기존 공공임대 카드·근거·비교]
  STORE --> SU[기존 청약 화면]
```

## 3. 작업 순서와 인터페이스

**순서: Task 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8.** 새 파일은 공통 실행 서비스 `notice_processing.py`, 승인 선택 어댑터 `rental_dispatch.py`, 이관 도구와 해당 테스트로 한정한다. 큰 폴더 재배치·디자인 개편은 이 통합에 포함하지 않는다.

### Task 1 — 공고 식별과 승인 스냅샷 계약 확정

**Files:** 수정 `notice_contracts.py`, `notice_repository.py`; 신규 `test_pipeline_consolidation.py`, `docs/migrations/20261229-pipeline-consolidation.sql`.

**Interfaces:** 기존 `NoticeKey`는 유지. `NoticeRepository.canonical_notice_key(key: NoticeKey) -> NoticeKey`는 명시 등록 별칭을 해석한다. `RuleSourceSnapshot(key, bundle_version, engine, state, evidence_version, evaluator_version, rules, legacy_source, issues)` 추가. `engine`은 `legacy | normalized | none`, `state`는 `ready | pending | missing | conflict | superseded | cancelled | error`. `rules: RuleSet | None`, `legacy_source: dict | None`, `issues: list[str]`. 저장소의 `get_rule_source(key, expected_version=None) -> RuleSourceSnapshot`, `save_rule_source(snapshot) -> None` 제공.

- [ ] 동일 제목·서로 다른 공고, 마이홈 ID↔LH 공식 ID 별칭, 승인 버전 불일치 테스트 작성. `test_aliases_resolve_only_explicit_identity`는 명시적 별칭만 같은 키를 반환하고 충돌은 등록 거부, `test_source_requires_current_version`은 구버전 스냅샷의 state가 ready가 아님을 단언한다.
- [ ] 위 테스트를 실행해 새 계약이 없는 지점에서 실패하는지 확인한다.
- [ ] 기존 `(provider, notice_id)` 키를 보존하고 공식 URL에서 검증한 식별자만 별칭으로 등록한다. `LH:` 접두사 제거·제목 기반 자동 합치기 금지. 새 계약과 추가형 DB 마이그레이션을 구현한다. state와 engine은 서로 독립된 필드다.
- [ ] `uv run pytest test_notice_contracts.py test_notice_repository.py test_pipeline_consolidation.py -q` 통과. 승인 조건에는 현재 묶음·근거·평가 버전 일치를 포함한다.
- [ ] 파일별 변경과 검증 결과를 기록한다. 기존 staged 변경은 포함시키지 않고 이 작업의 변경 단위로 검토한다.

### Task 2 — 수집·문서 준비를 한 번만 수행

**Files:** 수정 `housing.py`, `document_sources.py`, `notice_conditions.py`, `subscription_pipeline.py`, `rental_pipeline.py`; 테스트 `test_document_bundle.py`, `test_document_structure.py`, `test_document_cache.py`, `test_document_sources.py`.

**Interfaces:** `prepare_documents(bundle: NoticeBundle, repo: NoticeRepository) -> list[dict]`를 `document_sources.py`에 제공. `resolve_notice_bundle(notice, repo=None, *, supplied_attachments: list[Attachment] | None = None) -> NoticeBundle`로 확장. 공급된 첨부의 바이트는 repo에 저장된 해시로 조회한다. 공고 수집 결과를 재사용하되 첨부 목록 자체의 완전성 확인은 생략하지 않는다.

- [ ] 본문 동일·공급표 변경, 같은 문서 두 서비스 재사용, 링크만 변경, 수집 실패 테스트 작성. `test_supply_change_invalidates_bundle`은 새 버전, `test_same_bytes_parse_once`는 파서 호출 1회, `test_download_failure_keeps_history`는 실패한 재조회가 마지막 정상 원문을 빈 묶음으로 덮지 않음을 단언한다.
- [ ] 새 동작의 실패를 확인한다. 기존 전체 문서·OCR·첨부 선택 테스트도 기준선으로 기록한다.
- [ ] `subscription_pipeline.verified_documents`의 파싱 부분을 공통 문서 함수로 옮기고 기존 수집기가 받은 바이트·공급표를 전달한다. 추출은 별도 단계로 유지해 legacy 공고에 새 LLM 추출을 강제하지 않는다. 파싱 키는 문서 전체 해시·미디어 유형·파서/OCR 버전, 규칙 추출 키는 묶음·스키마·프롬프트 버전으로 고정한다.
- [ ] 임시 URL·조회 시각만 바뀐 경우와 내용/역할/정정 관계 변경을 구분한다. 자료 식별 실패와 통신 실패를 따로 반환한다. `uv run pytest test_document_bundle.py test_document_structure.py test_document_cache.py test_document_sources.py test_document_ocr.py -q` 통과.
- [ ] 호출자 목록을 기록한다. 기존 `verified_documents`는 전환 중 위임 함수로만 남기고 새로운 캐시/파서를 갖지 않게 한다.

### Task 3 — 기존 검증을 보존하고 승인·버전 조회 통일

**Files:** 신규 `rental_dispatch.py`; 수정 `notice_registry.py`, `notice_repository.py`, `notice_publication.py`, `rental_pipeline.py`, `subscription_analysis.py`; 테스트 `test_notice_registry.py`, `test_notice_publication.py`, `test_notice_revision_flow.py`, `test_pipeline_consolidation.py`.

**Interfaces:** `resolve_rental_context(notice: dict, repo: NoticeRepository) -> RuleSourceSnapshot`는 읽기 전용이다. `register_legacy_source(notice, verification: dict, repo) -> RuleSourceSnapshot`는 기존 표 검증 결과를 원문·묶음 버전에 결합한다. `review_rental_rules(draft: dict, facts: dict) -> dict`를 공공임대 검토로 제공하며 호출은 `notice_publication.review_draft`로 통일한다.

- [ ] `test_registry_approval_does_not_publish_wrong_bundle`, `test_registered_pending_does_not_switch_engine`, `test_rental_review_requires_rule_evidence` 작성. 각각 별첨 변경 뒤 기존 PDF 승인만으로 ready가 되지 않음, pending 등록만으로 기존 엔진 종류가 바뀌지 않음, 원문 증빙 없는 규칙은 공개되지 않음을 단언한다.
- [ ] 기존 `boundary_checks`, 소득/자산 원문·표 검증의 기준선과 새 실패를 확인한다.
- [ ] 기존 registry의 승인 결과를 검사 증빙으로 받아 공통 승인 스냅샷에 연결한다. registry와 repo에 독립적으로 최신 상태를 쓰는 경로를 없앤다. 신규/정정 공고는 도메인 코드 검증과 독립 검토 후 현재 버전 조건부 공개를 거친다. 기존 에이전트 재검토 횟수 제한과 정정 금액의 원문 보존을 유지한다.
- [ ] `uv run pytest test_notice_registry.py test_verified_eligibility.py test_notice_publication.py test_notice_revision_flow.py test_pipeline_consolidation.py -q` 통과. 부정/보류/취소된 원문은 구버전 승인으로 우회하지 않는다.
- [ ] 기존 registry DB는 증빙 이력으로 보존한다. 저장소 장애는 error로 반환하고 “자료 없음”으로 처리하지 않는다.

### Task 4 — 기존 검색 그래프에서 승인 엔진을 한 번만 선택

**Files:** 수정 `notice_search_graph.py`, `app.py`, `eligibility.py`, `rental_conditions.py`, `rental_dispatch.py`; 테스트 `test_notice_search_graph.py`, `test_rental_rule_evaluation.py`, `test_evidence_refresh.py`, `test_app.py`, `test_pipeline_consolidation.py`.

**Interfaces:** `SearchSteps`에 `resolve: Callable[[dict], RuleSourceSnapshot]` 추가. screen/type_result/finish 콜백은 마지막 인자로 context를 받는다. `eligibility.screen_source(notice, context=None)`, `type_result(notice, profile, rules=None, context=None)`, `finish_review(notice, profile, result, rules=None, context=None)`로 확장한다. 직접 호출 `compare(notice, profile, *, context=None)`도 같은 context 선택을 거친다.

- [ ] `test_approved_normalized_rules_survive_legacy_gate`, `test_search_and_compare_share_context`, `test_profile_edit_never_extracts_rules`, `test_income_scope_not_inferred_from_personal_home` 작성. 새 승인본은 옛 페이지 유무만으로 거절되지 않고, 검색/직접 비교의 결과·버전이 같고, 개인 입력 변경 시 추출/LLM 호출 0회이며, 본인 무주택 답을 세대 전체 무주택으로 자동 확장하지 않음을 단언한다.
- [ ] 테스트가 현재 선행 `screen_source`와 저장소 내부 조회에서 실패하는지 확인한다.
- [ ] 그래프를 `prepare_doc → resolve_context → check_source → type_rules → finish`로 정리한다. 공통 context 확인 뒤 legacy 엔진에만 기존 표·본문 검사를 적용한다. `type_result` 내부의 `stored_rental_result` 자동 조회를 제거하고 선택된 엔진만 실행한다. 모든 `SearchSteps` 생성 지점을 함께 갱신한다.
- [ ] `profile_values`와 결과 어댑터에서 본인/세대/부모, 원/만원, 구간 소득, 계층·주택형을 보존한다. missing은 원문 부족(MANUAL)과 사용자 입력 부족(REVIEW)을 나눈다. pending/error를 추가 소득 입력으로 해결하라고 안내하지 않는다. 근거는 문서 해시+쪽+원문 인용을 유지하고 기존 `review_sources`가 다른 PDF의 같은 쪽으로 재연결하지 않게 한다.
- [ ] `uv run pytest test_notice_search_graph.py test_rental_rule_evaluation.py test_evidence_refresh.py test_verified_eligibility.py test_general_purchase.py test_family_criteria.py test_pipeline_consolidation.py -q` 통과. 공고 카드·행별 판정·추가 질문·순위·가산 비교는 기존 결과 계약을 유지한다.

### Task 5 — 기존 동기화 안에 공고별 처리와 재시도 통합

**Files:** 신규 `notice_processing.py`; 수정 `notice_sync.py`, `notice_registry.py`, `notice_repository.py`, `rental_pipeline.py`, `subscription_pipeline.py`, `app.py`; 테스트 `test_notice_sync.py`, `test_notice_repository.py`, `test_pipeline_consolidation.py`.

**Interfaces:** `process_notice(notice, repo, *, product: Literal['rental','subscription'], supplied_attachments=None) -> dict`; `schedule_notice(notice, repo, *, product) -> str`는 영속 job_id 반환. `process_rental_bundle(bundle, documents, repo) -> dict`, `process_subscription_bundle(bundle, documents, repo) -> dict`는 각 도메인 파이프라인에 두며 원문을 다시 수집하지 않는다. 기존 청약 `process_notice`는 공통 서비스로 위임하고, 공통 서비스는 이 위임 함수를 다시 호출하지 않는다. `sync(..., process_prepared=None)`의 선택 콜백은 공고·첨부·읽은 문서를 받아 처리한다.

**GitHub Actions 경계:** 현재 `.github/workflows/notice-sync-workflow.yml`은 평일 UTC 00·04시에 `uv run python notice_sync.py`를 실행한다. 이 스케줄과 워크플로 정의는 바꾸지 않는다. `notice_sync.main()`이 공공임대 갱신 뒤 청약 예정 공고 수집·분석도 호출하되, 한 제품의 실패가 다른 제품 실행을 막지 않게 결과와 실패 상태를 각각 기록한다. Actions에서 필요한 인증 설정·권한 변경이 코드만으로 해결되지 않으면 실제 QA 제한에 기록하고 비밀값을 출력하지 않는다.

- [ ] `test_sync_reuses_downloaded_document`, `test_search_and_sync_claim_one_job`, `test_partial_source_failure_does_not_cancel`, `test_expired_worker_cannot_publish` 작성. 첨부당 수집 1회, 동일 작업 실제 실행 1회, 일부 조회 실패 시 기존 공고 취소 없음, 임대가 만료된 작업자의 결과 공개 없음이 기준이다.
- [ ] 실패를 확인하고 현재 sync의 일일/동시 실행 잠금 테스트를 유지한다.
- [ ] 기존 sync의 공고별 처리 안으로 새 처리를 넣고 main의 전체 공고 재수집 루프를 없앤다. 목록이 그대로여도 이전 보류/실패/처리 버전 변경은 재시도 대상이며, 원문/첨부 변경 확인 정책을 목록 해시와 분리한다. 서명 없는 페이지는 일일 원문 확인, 명시적 재처리는 즉시 확인한다.
- [ ] 기존 ThreadPoolExecutor와 영속 jobs를 사용하되 공고 발견 단계 잠금과 묶음 버전별 분석 잠금을 분리한다. 작업 소유 토큰·임대 갱신·완료 시 소유 검사를 추가한다. 전역 force로 기존 잠금을 우회하지 않는다. 프로필 입력 변경은 schedule을 다시 만들지 않는다. 캐시 적중/진행 중은 실패가 아닌 별도 결과다.
- [ ] `uv run pytest test_notice_sync.py test_notice_repository.py test_notice_registry.py test_subscription_pipeline.py test_pipeline_consolidation.py -q` 통과. `.github` 수정 없이 기존 실행 명령으로 두 서비스 처리가 이어지는지 확인한다.

### Task 6 — 청약·운영 화면을 같은 처리·승인 경로에 연결

**Files:** 수정 `subscription_pipeline.py`, `subscription_view.py`, `notice_publication.py`, `review_app.py`, `app.py`; 테스트 `test_subscription_pipeline.py`, `test_subscription_analysis.py`, `test_housing_journey.py`, `test_screen_data_spec.py`.

**Interfaces:** 청약의 `prepare_analysis(key, repo)`와 기존 계산기 계약 유지. `prepare_analysis`는 저장된 현재 묶음·문서를 읽어 Task 5의 `process_subscription_bundle`에 위임하는 호환 진입점이다. 내부 문서 준비는 Task 2, 작업 실행은 Task 5를 사용한다. `get_processing_status(key, repo) -> dict`를 `notice_processing.py`에 추가해 현재 버전·단계·사유·시도 횟수·공개 결과 ID를 반환한다. 화면은 이를 조회하며 별도 승인 상태를 작성하지 않는다.

- [ ] `test_ui_and_operator_show_same_version`, `test_subscription_preserves_cash_and_review`, `test_restart_restores_processing_status` 추가. 두 화면의 버전·승인 ID 일치, 현금 계산/독립 검토 입력 유지, 세션 초기화 뒤 상태 복원을 단언한다.
- [ ] 현재 청약·운영 화면 테스트와 새 실패를 확인한다.
- [ ] 청약 카드 분석 버튼·운영자 재처리를 공통 서비스에 연결한다. 기존 LH 후보 검토 화면은 공통 공고 아래 표 검증 상세로 연결한다. 세션의 subscription_outcomes는 표시 캐시만 맡고 저장소 상태를 덮지 않는다. 렌탈 검토가 청약 필수 필드나 별점을 요구하지 않도록 도메인 검토를 분리한다.
- [ ] 청약의 특별/일반/무순위 구분, 서울·경기/오늘 이후 접수, 승인 결과만 별점 공개, 현금 시나리오·규제·입지·시세·근거·오타 검토를 회귀 확인한다. 시세/대출 필수 자료가 없으면 통합 작업으로 승인 기준을 완화하지 않는다.
- [ ] `uv run pytest test_subscription_pipeline.py test_subscription_analysis.py test_subscription_cash.py test_subscription_context.py test_notice_corrections.py test_housing_journey.py test_screen_data_spec.py -q` 통과.

### Task 7 — 기존 자료 이관과 중복 경로 정리

**Files:** 신규 `scripts/migrate_notice_approvals.py`, `test_notice_approval_migration.py`; 수정 `notice_registry.py`, `rental_conditions.py`, `subscription_pipeline.py`, `review_app.py`, `README.md`; 신규 `docs/pipeline-consolidation-status.md`.

**Interfaces:** `migrate_legacy_approvals(registry_path, repo, *, apply=False) -> dict`는 기본 dry-run이며 읽은 수/매핑 가능/보류/이미 이관됨/실제 적용 수를 반환한다. 결정된 식별자·원문·규칙·검사 증빙의 해시로 재실행 멱등성을 보장한다.

- [ ] `test_migration_preserves_legacy_attestation`, `test_migration_twice_is_idempotent`, `test_missing_bytes_stay_unverified` 작성. 기존 승인 방식·범위 유지, 두 번째 적용 증가 0, 원문 없는 자료를 ready로 올리지 않음을 단언한다.
- [ ] dry-run 테스트를 먼저 실행해 신규 동작의 실패를 확인한다. 이 단계에서 실제 운영 DB 쓰기는 하지 않는다.
- [ ] 기존 공고·PDF·파일 ID와 별칭을 대조하고 본문 해시·정정 상태·검증 범위가 맞는 기존 승인만 등록한다. 전체 묶음 검증이 없었던 승인은 검증 범위를 확대하지 않는다. 새 별첨이나 정정이 확인되면 재검토로 둔다. 새 normalized 엔진으로 전환하려면 유형/계층별 동등성 검증과 승인 기록이 필요하다.
- [ ] 중복 공개·원문 재파싱·저장소 자동 선택 호출을 제거한다. `stored_rental_result`, `verified_documents`, 기존 CLI는 남은 호출자가 있으면 공통 서비스로 위임하는 얇은 호환 함수로 남긴다. 파일과 기존 DB/원문은 삭제하지 않는다. 검색 청크 정리는 승인 증빙 원문 삭제와 분리한다.
- [ ] `uv run pytest test_notice_approval_migration.py test_notice_registry.py test_pipeline_consolidation.py -q` 통과. 현행 호출 경로·호환 함수·미지원 유형·수동 확인 필요 자료를 상태 문서에 기록한다. 롤백은 엔진 선택을 이전 검증 엔진으로 되돌리되 확인된 정정/취소를 되돌리지 않는다.

### Task 8 — 통합 회귀·실제 자료 검증과 완료 판정

**Files:** 수정 `test_housing_journey.py`, `test_pipeline_consolidation.py`, `evaluate_document_conditions.py`; 신규 `docs/pipeline-consolidation-qa.md`; 수정 기존 두 계획의 진행 기록과 README.

**Interfaces:** 평가 결과는 공고/버전/계층/선택 엔진/구·신 결과/차이 원인/원문 근거/처리 시간/외부 연동 여부를 기록한다. 개인 프로필은 가상 입력만 사용한다.

- [ ] 먼저 테스트를 임시 저장소·고정 날짜·명시적 모의 API로 격리한다. 공공임대의 정상/미충족/입력 부족/원문 부족/정정/저장소 장애, 청약의 정상/자료 부족/반려/재처리 시나리오를 기존 그래프와 실제 화면 진입점으로 검증한다. 별도 평가기를 직접 부르는 테스트만으로 화면 연결 완료를 선언하지 않는다.
- [ ] 기존 검증된 LH 공고와 유형별 회귀 표본으로 엔진 전환의 차이를 대조한다. 지원 표본에서 순위·소득 합산·가산·자산·대상·근거의 설명되지 않은 변화가 없어야 한다. 실제 원문 없는 표본은 미검증으로 남긴다.
- [ ] 기존 계획의 실제 청약 6개 이상 회차와 공공임대 지원 유형 표본을 확인한다. 미확보/접근 불가 표본을 명시하고 구현 회귀 통과와 서비스 전체 유형 검증을 따로 기록한다. 실제 API/LLM 호출은 모의 테스트와 결과를 분리한다.
- [ ] 최초 처리, 같은 버전 캐시, 프로필 변경, 정정본 처리 시간을 각각 측정한다. 프로필 변경의 추출·검토 LLM 호출은 0회, 같은 버전 캐시는 추가 추출 0회, 정정은 구버전 공개 0건이 기준이다. 비용·시간 측정이 필요한 실제 처리만 반복한다.
- [ ] 관련 테스트 후 `uv run pytest -q`로 전체 회귀를 확인한다. 기존 실패와 신규 실패, 모의/실연동을 구분한다. 브라우저에서 기존 공공임대 입력·검색·카드·근거·비교·입지 및 청약 카드·승인·재처리를 확인한다. 실패 기대값을 낮추거나 근거 단언을 삭제해 통과시키지 않는다.
- [ ] 실제 실행·원문 대조 근거가 있는 항목만 완료 체크한다. 문서에는 “통합 구현 완료”, “자동 회귀 완료”, “실제 자료 검증 완료”를 따로 기록한다. 코드 존재·계획 체크박스·과거 README 테스트 숫자를 새 검증 결과로 사용하지 않는다.

## 4. 자체 검토 결과

- 현재 코드에 이미 있는 `type_result → stored_rental_result` 연결을 출발점에 반영했다. 이번 작업은 신규 연결보다 앞단 가드·승인 선택·저장소 책임을 바로잡는 일이다.
- 기존 파이프라인을 대체하는 별도 프레임워크를 만들지 않는다. 새 공통 서비스는 기존 동기화와 검색의 호출 대상이다.
- 기존 표 검증과 계산을 유지하면서, 새 일반 규칙 평가기로의 전환은 명시적인 승인 엔진 선택과 동등성 검증 뒤에 한다.
- 단일 승인 조회는 단일 물리 DB 파일을 뜻하지 않는다. 목록/벡터/입지 저장과 원문/승인 이력의 책임을 분리하고 기존 자료를 보존한다.
- Review Focus 5개를 해당 Task의 실패 테스트에 연결했다. 기존 공개 결과·범위·개인정보·금액 단위·정정/취소·버전 경쟁을 포함한다.
- 이 계획 작성으로 완료한 것은 코드 조사와 통합 설계뿐이다. 구현 체크박스는 전부 미완료로 유지하며, 실행 중인 앱·실제 외부 서비스에 대한 새 성공 주장은 하지 않는다.

## 구현 진행 기록 (2026-12-29)

- 완료한 코드 변경: 버전별 규칙 출처 계약·저장, 명시적 alias 저장, 공통 문서 파싱 캐시, 기존 검색 그래프의 승인 출처 선택, 기존/schedule/UI 진입점의 도메인 공통 dispatcher, 기존 승인 이력 dry-run 이관 스크립트.
- 확인한 회귀: `uv run pytest -q` → 458 passed, 3 warnings, 37 subtests passed (211.24s). Streamlit은 8502 포트에서 시작했고 `/` HTTP 200을 확인한 뒤 종료했다.
- 미완료: 실제 PostgreSQL 마이그레이션 적용/연결 검증, 실제 공식 API·LLM으로 공고 표본 검증, 동시 작업 lease 및 중복 처리 전체 요구, 운영 승인 이관의 실제 dry-run 결과 대조, browser-level 공공임대/청약 시나리오 QA. 이 때문에 통합 계획 전체 완료나 출시 검증 완료로 표시하지 않는다.
- 기존 `.github/workflows/notice-sync-workflow.yml`의 cron과 `uv run python notice_sync.py` 실행은 바꾸지 않았다. 예약 일정에서 두 도메인 처리가 호출되는 구조를 유지했다.
