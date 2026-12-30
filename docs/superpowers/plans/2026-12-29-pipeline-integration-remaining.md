# 파이프라인 통합 잔여 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 실행 방식은 사용자가 선택한 직접 순차 구현을 유지한다. 2026-12-29 구현 중이며 완료한 검증 항목만 체크한다.

**Goal:** 승인된 공공임대 규칙이 실제 사용자 판정까지 연결되도록 완성하고, 기존 GitHub Actions 실행 아래 공공임대·청약의 중복 처리·정정·재처리를 일관되게 관리한다.

**Architecture:** 기존 `notice_sync.py`, `notice_search_graph.py`, 유형별 판정 코드를 유지한다. 분석의 공개와 판정 출처 활성화를 하나의 버전 검사·저장 작업으로 묶고, 기존 공통 dispatcher에 문서 전달과 작업 소유 관리를 보완한다. 운영·검색·청약 화면은 동일한 영속 상태를 읽는다.

**Tech Stack:** 기존 Python·Streamlit·LangGraph·SQLite/PostgreSQL·문서 파서·`solar.chat`. 새로운 실행 프레임워크를 도입하지 않는다.

**Spec:** `requirements.md`, `docs/screen-data-spec.md`, `docs/superpowers/plans/2026-12-29-existing-pipeline-consolidation.md`. 이 문서는 이전 통합 계획의 잔여 작업과 불완전한 구현을 대체하는 실행 순서다. 기존 문서·코드·이력은 보존한다.

## Global Constraints

- `requirements.md` 먼저 읽기, 한국어 화면·설명·커밋, Solar 호출은 `solar.py`의 `chat` 사용.
- `.env`를 열거나 고치지 않는다. API 키·실명·연락처를 파일·로그·응답에 출력하지 않는다.
- `.github`를 수정하지 않는다. 기존 예약 명령 `uv run python notice_sync.py`와 평일 UTC 00:10·04:10 실행을 유지한다. 두 제품을 이 진입점 안에서 실행한다.
- 기존 staged/unstaged/new 파일을 보존한다. 파일 삭제·전역 checkout/reset·혼합 변경 일괄 커밋을 하지 않는다.
- 금액 0과 미확인, 원과 만원, 개인과 세대 소득·주택 여부를 구별한다. 개인 입력을 공고 분석·검토 LLM에 보내지 않는다.
- 공공임대의 기존 접수 상태 정책과 청약의 서울·경기/오늘 이후 접수 시작 정책을 별도로 유지한다.
- 계획 작업에서는 소스 코드·DB·테스트를 변경/실행하지 않는다. 구현 요청에서 아래 검증을 수행한다.
- README 수정 이력은 새 행으로 추가한다. 기존 행을 고치지 않는다.

## Review Focus

1. 분석이 승인됐지만 화면은 구형 규칙을 쓰는 경우: 실제 분석 진입점부터 승인 저장·검색 비교까지 연결을 검사한다. Task 2.
2. 같은 PDF 버전의 재검토·취소·근거 교체: 이전 ready 기록을 재사용하지 않고 현재 공개 상태와 대조한다. Task 1·2.
3. 같은 PDF를 다른 공고·URL에서 재사용: 내용 캐시는 공유하되 근거 URL과 공고 ID가 섞이지 않는다. Task 3.
4. 동시 실행·작업자 중단·늦은 완료: 소유권을 잃은 작업은 상태 변경이나 공개를 할 수 없다. Task 4.
5. 공공임대 조회가 실패한 예약 실행: 청약 실행도 시도하고 제품별 실패를 숨기지 않는다. Task 5.

## 1. 현재 코드에서 다시 확인한 미완성 지점

2026-12-29 파일을 읽어 확인했다. 기존 458개 통과 기록은 이전 회귀 실행 결과이며 이번 계획 작성에서 재실행한 결과가 아니다.

| 확인된 코드 | 남은 문제 |
|---|---|
| `rental_pipeline.process_rental_notice()` | 분석 공개 후 `normalized` RuleSourceSnapshot을 기록하지 않는다. 화면에서 읽을 승인 출처 생산 경로가 빠져 있음 |
| `NoticeRepository.save_rule_source()` | 공고·묶음 버전당 기록 하나만 허용해 pending → 승인 또는 같은 원문의 평가기 교체를 표현하기 어려움 |
| `get_rule_source()` | 묶음 버전은 보지만 현재 취소·보류 상태와 활성 승인/근거 버전을 충분히 대조하지 않음 |
| `screen_source()`, `stored_rental_result()` | ready 이외에는 구형 흐름을 탈 수 있어, 단순 신규 기록과 확인된 정정·취소를 구분해야 함 |
| `register_legacy_source()` | 일반 처리 경로에서 호출되지 않으며, 본문 이외 첨부에 해시가 있어도 기존 승인을 등록할 수 있음 |
| `notice_processing.py` | 도메인 함수 선택만 하는 dispatcher. 수집·작업 소유·중복 실행을 실제로 관리하지 않음 |
| `notice_sync.main()` | `sync(force=True)` 후 전체 목록을 다시 임대 파이프라인에 전달. 원문 중복 수집이 남고 초기 sync 예외 시 청약에 도달하지 않음 |
| `claim_job()` / `finish_job()` | 소유 토큰·갱신이 없고, 청약 작업 잠금은 문서 추출·외부 문맥 조회 뒤에 획득함 |
| `prepare_documents()` | 내용 해시로 캐시하지만 캐시 결과에 공고 ID/URL이 포함될 수 있어 다른 출처로 재사용할 때 오인용 가능 |
| `rental_pipeline` 규칙 추출 | 프로세스 메모리 캐시는 있으나 재시작을 넘는 임대 규칙 캐시 경로를 보완해야 함 |
| 기존 승인 이관 스크립트 | LH panId를 키로 바로 사용하며 실제 원문 바이트·본문 역할·검증 범위 대조와 운영 DB 실행 검증이 부족 |

따라서 남은 일은 외부 연동 QA만이 아니다. **승인 결과의 실제 소비 연결과 무효화부터 완성하고, 중복 처리·운영 실행·실자료 QA를 이어서 진행한다.**

## 2. 실행 순서

**Task 1 → 2 → 3 → 4 → 5 → 6 → 7.** 각 단계의 지정 검증이 통과하면 다음 단계로 진행한다. 전체 테스트는 최종 단계와 공통 판정 계약 변경 시 실행하며, 동일 코드에 대한 불필요한 전체 재실행은 하지 않는다.

### Task 1 — 승인 출처의 저장·무효화 계약 수정

**Files:** 수정 `notice_contracts.py`, `notice_repository.py`, `notice_publication.py`, `test_notice_repository.py`, `test_notice_publication.py`; 신규 `docs/migrations/20261229-rule-source-lifecycle.sql`.

**Interfaces:** RuleSourceSnapshot에 `snapshot_id`, `approval_id`, `approval_kind`를 추가한다. `approval_kind`는 `agent_review | legacy_attestation`. `publish_rental_rules(decision: dict, snapshot: RuleSourceSnapshot) -> bool`은 분석 공개와 활성 규칙 출처 포인터를 같은 트랜잭션에서 갱신한다. `get_rule_source(key, expected_version=None)` 인터페이스는 유지한다.

- [x] `test_same_bundle_can_publish_new_review` 작성: 같은 원문에서 서로 다른 승인/평가기 이력을 보존하며 현재 포인터만 새 승인으로 전환한다. 취소와 근거 버전 교체 뒤 ready 반환 금지 테스트도 추가했다.
- [x] 불변 승인별 기록+현재 포인터 구조를 추가했다. snapshot_id는 키·묶음·근거·평가기·승인 ID·엔진을 포함한다. 승인 없이 `save_rule_source(ready)`로 활성화할 수 없다.
- [x] 임대 공개에서 저장된 검토 승인·현재 묶음·근거·정책·평가기 버전을 검사한다. 취소·정정·검증 보류는 활성 출처를 해제한다.
- [x] 저장소·공개·정정·통합 테스트를 실행했고 전체 회귀에서 통과했다.

**완료:** 같은 원문의 재검토가 가능하고, 취소·정정된 승인 출처는 재사용되지 않는다.

### Task 2 — 실제 공공임대 승인 → 검색 판정 연결 완성

**Files:** 수정 `rental_pipeline.py`, `rental_dispatch.py`, `rental_conditions.py`, `eligibility.py`, `notice_search_graph.py`, `app.py`; 테스트 `test_pipeline_consolidation.py`, `test_rental_conditions.py`, `test_rental_rule_evaluation.py`, `test_evidence_refresh.py`.

**Interfaces:** `resolve_rental_context(notice, repo)`는 Task 1 활성 출처를 반환한다. 기존 `legacy` 경로는 검증 범위가 맞는 호환 대상으로만 사용한다. 공공임대 승인 시 `publish_rental_rules()`에 실제 RuleSet을 넘긴다. `review_rental_rules(draft, facts, bundle)`는 빈 임시 bundle 대신 실제 첨부 묶음을 받는다.

- [x] `test_rental_pipeline_activates_only_agent_approved_rules` 작성: 생산 파이프라인→저장소→기존 검색 그래프를 실행해 승인 규칙과 원문 쪽 근거가 판정에 쓰이는지 확인한다.
- [x] 승인 시 RuleSet·Evidence·평가기 버전을 출처에 기록한다.
- [ ] `test_revision_hold_never_falls_back_to_old_pass`와 `test_repository_error_is_manual` 추가. 새 저장소 기록이 전혀 없는 기존 지원 공고는 기존 원문 검증 경로를 유지하되, 확인된 정정/취소/충돌/저장소 장애는 구형 엔진으로 우회하지 않는다. 새 추출 작업의 단순 대기와 현재 승인의 무효화를 구분한다.
- [ ] `test_profile_edit_does_not_extract`, `test_personal_home_does_not_prove_household_home` 추가. 프로필만 수정하면 수집·추출·검토 호출 0회. `profile_values()`가 본인 무주택을 세대 전체 무주택으로 복사하지 않게 한다. 부모/세대 소득도 명시적 입력만 전달한다.
- [ ] `finish_review`와 행별 판정이 새 Evidence의 문서 해시·쪽·인용을 유지하도록 연결한다. 문서 부족(MANUAL)과 개인 입력 부족(REVIEW)을 구별하고 순위·가산·예외·대상 아님을 회귀 확인한다.
- [ ] `uv run pytest test_pipeline_consolidation.py test_notice_search_graph.py test_rental_conditions.py test_rental_rule_evaluation.py test_verified_eligibility.py test_family_criteria.py test_evidence_refresh.py -q`, 이후 `uv run pytest -q` 실행.

**완료:** 생산 코드로 승인한 규칙이 실제 카드 판정에 쓰이고, 이전 버전으로 우회하는 경로가 없다.

### Task 3 — 다운로드 재사용과 영속 문서·규칙 캐시 완성

**Files:** 수정 `housing.py`, `document_sources.py`, `notice_conditions.py`, `notice_processing.py`, `notice_sync.py`, 두 도메인 pipeline; 테스트 `test_document_bundle.py`, `test_document_cache.py`, `test_pipeline_consolidation.py`.

**Interfaces:** `FetchedAttachment(title, source_url, media_type, data)`를 계약에 추가. `resolve_notice_bundle(notice, repo=None, *, supplied_attachments=None)`로 기존 수집 바이트를 전달한다. `prepare_documents(bundle, repo)` 유지. `get_or_extract_rules(bundle, documents, repo, *, feedback=None) -> RuleSet`를 `notice_conditions.py`에 제공한다.

- [ ] `test_sync_downloads_main_pdf_once` 작성: 기존 sync 진입점부터 분석까지 실행해 같은 본문 다운로드 1회, 별첨 목록 확인 수행, 미제공 별첨 수집을 단언한다. 공급표만 변경한 경우에는 새 버전이 된다.
- [ ] 기존 sync의 수집 바이트를 공고별 콜백으로 전달하고, 이미 받은 파일은 공식 첨부 목록에서 확인 후 재사용한다. 본문이 있다는 이유로 별첨 확인을 생략하지 않는다. URL만 달라진 같은 내용과 실제 내용/역할/정정 변경을 구분한다.
- [x] `test_same_content_has_correct_source_binding` 작성. 파싱 캐시는 문서 구조를 공유하고 반환 시 현재 공고 ID·URL을 결합한다. 추출 규칙은 재시작 뒤 재사용하며 feedback 별로 분리한다.
- [ ] 일시 다운로드 실패는 마지막 정상 묶음을 삭제/빈 버전으로 교체하지 않는다. 최신성 확인 실패 사유와 마지막 확인일을 따로 기록한다. 명시된 정정본의 본문 확보 실패는 구버전 자동 판정을 보류한다.
- [ ] `uv run pytest test_document_bundle.py test_document_cache.py test_document_structure.py test_notice_conditions.py test_notice_sync.py test_pipeline_consolidation.py -q` 실행.

**완료:** 같은 실행의 수집·파싱이 중복되지 않고, 재시작 뒤 캐시가 유지되며 근거가 다른 공고로 섞이지 않는다.

### Task 4 — 작업 소유권과 중복 실행 방지

**Files:** 수정 `notice_repository.py`, `notice_processing.py`, `notice_publication.py`, 두 도메인 pipeline; 신규 `test_processing_concurrency.py`, `docs/migrations/20261229-job-ownership.sql`.

**Interfaces:** `JobLease(job_id, owner_token, lease_until)` 추가. `acquire_job(job_id, payload) -> JobLease | None`, `renew_job(lease) -> bool`, `finish_owned_job(lease, error=None) -> bool`. 신규 작업 공개 함수에는 lease를 전달한다. 예전 claim/finish API는 모든 호출 전환 후 위임 또는 사용 중단한다.

- [x] 독립 저장소 연결 두 개의 중복 획득과 만료 소유자 완료 거부 테스트를 추가했다.
- [x] 소유 토큰·임대 갱신·소유 확인 완료 API와 SQL을 추가했다. 도메인 파이프라인에서 잠금을 사용하도록 전환하는 일은 남아 있다.
- [ ] 작업 소유 확인과 결과 공개는 동일 트랜잭션 경계에서 검사한다. 동일 현재 버전이라도 임대를 잃은 작업자는 공개하지 못한다. 완료된 작업의 재조회는 진행 중 대신 저장 결과를 반환한다. 보류 재처리는 기록된 재시도 정책을 따른다.
- [ ] `uv run pytest test_processing_concurrency.py test_notice_repository.py test_notice_revision_flow.py test_subscription_pipeline.py test_pipeline_consolidation.py -q` 실행. 테스트 전용 PostgreSQL에서도 두 연결의 동일 시나리오를 반복한다.

**완료:** 중복 실행 시 추출/검토는 한 작업만 수행하고, 늦은 완료가 최신 결과를 덮지 않는다.

### Task 5 — 기존 GitHub Actions 아래 두 서비스 실행·운영 상태 통합

**Files:** 수정 `notice_sync.py`, `notice_processing.py`, `subscription_pipeline.py`, `subscription_view.py`, `review_app.py`; 테스트 `test_notice_sync.py`, `test_housing_journey.py`.

**Interfaces:** `run_scheduled_sync(store, repo, as_of=None) -> dict`를 `notice_sync.py`에 추가한다. 결과는 rental/subscription별 상태·성공·보류·실패·캐시 건수와 전체 ok를 가진다. `get_processing_status(key, repo) -> dict`는 단계·현재 버전·사유·시도 수·승인 ID·최종 확인일을 반환한다.

- [x] `test_rental_failure_still_attempts_subscription` 추가. 예약 wrapper가 임대 실패 뒤 청약을 시도함을 확인했다.
- [x] 제품별 예외 경계를 두고 양쪽을 시도한 뒤 결과를 합치며 치명적 실패 시 종료 코드를 실패로 반환하도록 했다. 예약 잠금 공유와 `sync(force=True)` 제거는 남아 있다.
- [ ] main 뒤 전체 공고 재수집 루프를 Task 3 공고별 처리로 흡수한다. 변경 없음도 미완료/정정/처리 버전 변경이면 필요한 단계부터 재처리한다. 청약 sync 내부도 공통 dispatcher와 작업 소유 경로를 사용하게 한다.
- [ ] 운영 화면과 청약 카드의 상태는 영속 작업 결과에서 읽는다. 세션 상태만으로 성공/보류를 결정하지 않는다. 재시작 후 같은 승인 ID·버전을 표시하고 진행 중 작업에 중복 실행 버튼을 안내한다.
- [ ] `.github`를 수정하지 않고 기존 실행 명령으로 모의 의존성을 주입한 예약 경로를 검증한다. 실제 Actions가 실행된 사실은 코드 테스트와 구별해서 보고한다. 환경 설정이 부족하면 누락된 설정의 이름만 기록한다.
- [ ] `uv run pytest test_notice_sync.py test_housing_journey.py test_subscription_pipeline.py test_processing_concurrency.py -q` 실행.

**완료:** 기존 Action 진입점에서 두 제품이 각각 실행·기록되고, 화면/운영 재처리가 같은 상태를 사용한다.

### Task 6 — 식별자 매핑·이관 도구 보강과 PostgreSQL 리허설

**Files:** 수정 `scripts/migrate_notice_approvals.py`, `notice_repository.py`, `rental_dispatch.py`, 관련 SQL; 신규 `test_notice_approval_migration.py`, `docs/pipeline-migration-report.md`.

**Interfaces:** `migrate_legacy_approvals(registry_path, repo, *, apply=False) -> dict` 유지. 보고서에 공고별 이관 가능/이미 이관/식별 충돌/원문 없음/정정/검증 범위 부족 사유를 추가한다. dry-run은 원본·대상 DB 내용과 스키마를 변경하지 않는다.

- [ ] 원문 해시·바이트가 같은 본문인 것만 이관하도록 제한했다. 상세 별칭 확인·dry-run 비변경 전용 테스트·PostgreSQL 리허설은 남아 있다.
- [ ] 공식 상세 URL에서 입증한 별칭만 연결하고, 현재 본문 역할·저장 바이트의 전체 해시·정정 관계·표 검증 범위를 대조한다. 임의의 다른 첨부 해시 일치만으로 이관하지 않는다. 기존 승인 방식은 legacy_attestation으로 남긴다.
- [ ] 스크립트를 `uv run python -m scripts.migrate_notice_approvals`로 실행 가능하게 검증한다. 임시 복제 SQLite와 테스트 PostgreSQL에 추가형 마이그레이션을 적용하고 이관→재실행→앱 재시작 조회를 검사한다. 운영 DB 이관은 적용 대상·건수·보류 사유와 복구 절차를 먼저 제시한다.
- [ ] 접근 가능한 실제 로컬 자료로 dry-run 보고서를 만든다. 운영 DB 직접 적용 범위가 불명확하면 임의 적용하지 않고 리허설/운영 적용 상태를 구분한다. `.env`를 조회해 연결값을 찾지 않는다.
- [ ] `uv run pytest test_notice_approval_migration.py test_notice_repository.py test_pipeline_consolidation.py -q` 실행. 전후 원문 이력 보존, 이관 두 번째 적용 0건, 같은 현재 승인 복원 확인.

**완료:** 식별자·원문·승인 범위가 검증된 자료만 이관되며 운영 적용 여부와 리허설 결과가 명확하다.

### Task 7 — 실제 원문·브라우저 QA와 완료 판정

**Files:** 수정 `evaluate_document_conditions.py`, `test_housing_journey.py`, `test_pipeline_consolidation.py`; 신규 `docs/pipeline-integration-final-qa.md`; README와 계획 진행 기록 추가.

**Interfaces:** QA 기록은 공고/묶음/엔진/승인 ID/원문 쪽/결과/소요시간/실제·모의 연동 구분/미확인 사유를 갖는다. 사용자 입력은 가상 프로필만 사용한다.

- [x] 전체 회귀 `uv run pytest -q --tb=short`: 최종 455 passed, 3 warnings, 28 subtests passed.
- [ ] 실제 청약홈 API 목록 조회와 공급 유형 전환은 확인했다. 실제 원문·LLM 분석은 브라우저 실행에서 ValueError로 실패해 확인하지 못했다. 6회차 실자료 대조도 남아 있다.
- [x] 실제 브라우저에서 홈과 청약 공급 유형 전환·목록·상세 열기를 확인했다. 공공임대 전체 여정, 운영 이력 재시작 복원, 청약 분석 성공은 확인하지 못했다.
- [ ] 최초/캐시/프로필 수정/정정/동시 실행 시간을 측정한다. 프로필 수정 추출 LLM 호출 0회, 같은 버전 캐시 추가 추출 0회, 중복 분석 0회, 최신 원문과 다른 승인 공개 0건을 확인한다. 기존 1분 이상 소요 사례와 동일 공고/버전 조건으로 비교한다.
- [x] `docs/pipeline-integration-final-qa.md`에 코드 회귀, 실제 API 목록, LLM 분석 실패, PostgreSQL·Actions 미확인을 분리 기록했다.

**전체 완료 기준:** 실제 파이프라인이 승인 출처를 만들고 화면이 같은 버전을 사용한다. 중복 수집·중복 실행이 없으며, 정정/취소와 재시작을 견딘다. 실제 원문 판정과 화면을 대조한 QA 근거가 남는다.

## 3. 자체 검토

- 앞선 “실제 외부 QA만 남음”으로 해석될 수 있는 기록을 수정했다. 생산 경로의 normalized 승인 출처 저장, ready 무효화, 재검토 저장 계약을 우선 작업으로 넣었다.
- 기능을 다시 만드는 대신 기존 모듈의 생산자·소비자 연결을 검증한다. 공고 ID/본문 근거/개인정보 범위가 손실되는 경로를 회귀에 포함했다.
- 저장소 작업 소유권은 공개 단계까지 검증한다. 단순 잠금 함수 테스트와 API 선택 wrapper 테스트만으로 통합 완료를 판단하지 않는다.
- 사용자 요청의 GitHub Actions 실행은 Task 5에서 다룬다. 기존 명령·일정은 유지하며 `.github` 변경 없이 Python 실행 경계를 정리한다.
- 실제 자료·DB 접근이 없는 경우 구현 테스트와 실서비스 검증을 분리한다. 이 계획 작성 자체는 테스트 실행·실자료 검증의 증거가 아니다.
