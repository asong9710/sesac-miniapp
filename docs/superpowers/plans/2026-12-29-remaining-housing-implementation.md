# 공공임대·청약 남은 기능 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 이번 요청 범위는 계획 작성이다. 구현 요청을 받으면 아래 순서대로 진행한다.

**Goal:** 이미 구현된 조회·문서 추출 기능을 재사용해 공공임대 자격 비교와 청약 일반 분석을 승인·정정·공개까지 완성한다.

**Architecture:** 공통 문서 파이프라인에서 검증된 규칙과 버전별 근거를 만들고, 공공임대 비교와 청약 분석으로 나눈다. 수집·추출·작성·검토는 저장된 작업으로 처리하고 사용자 화면은 승인 결과를 조회한다. 정정 발견과 공개는 같은 저장소의 버전 조건을 검사한다.

**Tech Stack:** 기존 Python·Streamlit·PDF 파서·Solar·저장소를 재사용한다. 새 라이브러리 호출과 설정은 구현 시 Context7으로 확인한다. 실제 API 데이터와 권한은 해당 공식 문서·응답으로 별도 확인한다.

**Spec:** `requirements.md`, `docs/superpowers/specs/2026-12-28-apt-subscription-analysis-design.md`, `docs/superpowers/plans/2026-12-28-rental-subscription-document-pipeline.md`.

## Global Constraints

- Solar 호출은 solar.py 의 chat 함수를 쓴다
- 답, 화면 글, commit 메시지는 한국어로 쓴다
- .env 를 열거나 고치지 않는다
- .github 폴더는 고치지 않는다
- 묻지 않고 파일을 지우지 않는다
- app.py 의 "바꿀 자리" 주석은 지우지 않는다
- 패키지는 uv add 로 더한다. pip 은 쓰지 않는다
- 기존 작업 중인 변경은 보존한다. 커밋·외부 배포는 자동으로 하지 않는다.
- 청약 목록은 서울·경기, 공급 경로별 접수 시작일이 한국 시각 오늘 또는 이후인 공고만 표시한다. 공공임대 기간 정책에 이 제한을 전파하지 않는다.
- 사용자 PDF 업로드를 요구하지 않는다. 공식 첨부 후보가 여러 개면 제목과 실제 내용을 대조한다.
- 청약은 개인정보 없는 일반 분석이 기본이다. 생활과 투자 관점은 각각 50%이며 통합 결론은 하나다.
- 기본 승인자는 운영자 에이전트다. 같은 공고·근거 버전에서 자동 수정은 최대 두 차례이며 새 초안·재시작으로 초기화하지 않는다.
- 미확인을 0·미적용·비추천으로 바꾸지 않는다. 원문과 승인 이력은 보존한다.
- 기능 우선의 단순 화면으로 구현한다. 이번 계획에 디자인 개편을 넣지 않는다.
- 파일 변경 요청마다 README의 기존 이력을 보존하고 새 행을 추가한다.

## Review Focus

1. 본문 제목은 같고 별첨 가격표만 변경됨 → 묶음 버전 변경과 구승인 비공개 처리. Task 2·11.
2. 본인/부모/세대 소득 및 표 각주가 혼합됨 → 합산 범위와 예외를 구분하고 불명확하면 미확인. Task 4·5·6.
3. 잔여세대가 최초 공고의 일부 조건만 인용함 → 인용하지 않은 가격·일정을 상속하지 않음. Task 7.
4. 승인 도중 정정 또는 프로세스 재시작 → 구버전 공개 차단, 수정 횟수 유지. Task 9·11.
5. 스캔 숫자 오독 또는 시세 API 장애 → 잘못된 금액 승인 차단, 자료 부족과 불리한 판단 구분. Task 3·8·9.

## 출발점과 완료의 의미

기존 번호는 유지한다. 체크박스가 비어 있다는 이유만으로 기능이 없다고 보지 않고, 코드 연결과 완료 기준으로 판정한다. 이번 계획은 이미 있는 파일을 다시 만드는 작업이 아니다.

| 재사용 자산 | 남은 연결 |
|---|---|
| `subscription_api.py` | 서울·경기/접수 시작일 필터를 유지하며 자동 수집 작업에 연결 |
| `document_sources.py`, `notice_index.py` | 한 PDF를 넘어 별첨 묶음, OCR, 다른 기관 원문 처리 |
| `notice_conditions.py` | 후보 캐시·병렬 호출 유지, 누락/범위/예외 검증 확장 |
| `subscription_cash.py` | 계산기 입력을 실제 공고 가격·납부일·대출 시나리오로 구성 |
| `subscription_analysis.py` | 현금·시세·입지를 실제로 전달하고 결론·별점 정책 연결 |
| `notice_registry.py`, `notice_sync.py` | 기존 공공임대 경로와 새 규칙·청약 버전 처리 연결 |
| `app.py`, `review_app.py` | 세션 안의 임시 분석 대신 영속 승인 결과 조회 |

직전 검토에서 관련 기존 테스트 52개가 통과했다. 이 수치는 누락된 기능의 완료 증거가 아니다. 실제 API·LLM·원문 검증은 마지막 Task의 별도 보고서로 기록한다.

## 구현 순서와 파일 경계

**순서: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 11 → 10 → 12.**

Task 1~4는 공통 기반 보완, 5~6은 공공임대, 7~9는 청약 분석과 공개다. 자동 갱신을 먼저 연결하기 위해 Task 11을 화면 Task 10보다 먼저 진행한다. 각 묶음은 아래 완료 기준으로 개별 검증한다.

새 파일은 책임별로 한정한다. `document_ocr.py`는 OCR, `rental_conditions.py`는 공공임대 규칙 정규화·평가 연결, `subscription_market.py`는 비교 거래, `subscription_location.py`는 입지 근거, `subscription_pipeline.py`는 실행 흐름, `notice_repository.py`는 영속 저장, `notice_publication.py`는 검토·공개 정책, `evaluate_document_conditions.py`는 평가를 담당한다. 기존 최상위 파일 구조를 유지한다.

### Task 1 — 공통 자료형과 영속 저장 계약 보완

**파일:** 수정 `notice_contracts.py`, `test_notice_contracts.py`, `data/goldens/document_manifest.json`; 신규 `notice_repository.py`, `test_notice_repository.py`.

**입출력:** 기존 `NoticeBundle`, `RuleSet`, `Evidence`를 확장하고 `CashScenario`, `CashPlan`, `AnalysisDraft`, `ReviewDecision`을 정의한다. `NoticeRepository.save_bundle(bundle)`, `get_current_bundle(key)`, `save_analysis(draft)`, `save_review(decision)`, `get_published(key)`를 공통 인터페이스로 제공한다. 분석에는 `analysis_id`, `bundle_version`, `evidence_version`, `policy_version`을 보존한다.

- [ ] 0/None 왕복, 동일 공고 ID의 기관 구분, 원문 이력 보존, 저장소 재개 후 결과 일치 테스트를 추가한다.
- [ ] `Rule`에 주택형/호수 범위와 적용기간, 검증 결과에 누락·충돌 필드를 추가한다. 기존 호출의 호환성을 유지한다.
- [ ] 불변 원문/분석/검토와 가변 현재 버전 포인터를 분리한다. 기존 운영 저장소 어댑터와 로컬 SQLite 어댑터에 같은 저장소 계약 테스트를 적용한다. 운영 DB 변경은 적용 가능한 마이그레이션 파일로 제공한다.
- [ ] manifest의 실제 원문 해시·유형·공식 URL 유무를 점검한다. 원문 없는 항목은 검증 표본으로 세지 않는다.
- [ ] `uv run pytest test_notice_contracts.py test_notice_repository.py -q` 통과를 기록한다.

**완료:** 앱 재시작 뒤에도 공고·근거·분석·검토 이력을 복원할 수 있고 미확인 값이 보존된다.

### Task 2 — 공식 본문·별첨 수집 완성

**파일:** 수정 `document_sources.py`, `housing.py`, `subscription_api.py`, `test_document_sources.py`, `test_subscription_api.py`.

**입출력:** `resolve_notice_bundle(notice: dict) -> NoticeBundle`. 첨부 역할은 본문/정정/공급목록/가격·옵션/안내/신청서로 저장한다. Task 1 저장소에 원문 바이트의 보관 위치와 전체 해시를 등록한다.

- [ ] 신청서가 먼저 오는 목록, 같은 제목의 두 회차, 첨부만 변경된 목록, 지역·자정 경계 회귀 테스트를 추가한다.
- [ ] 기존 LH·청약홈 경로를 재사용하고 SH/GH 공식 페이지 어댑터를 추가한다. 상세 페이지·조회 실패·다운로드 실패·식별 실패를 구분한다.
- [ ] 파일명으로 후보를 좁힌 후 필요한 후보를 모두 내려받아 공고 식별자·날짜·단지명·정정 관계를 대조한다. 불명확하면 `needs_source`로 남긴다.
- [ ] 본문과 별첨의 역할·해시·정정 관계를 정렬해 묶음 버전을 생성한다. 수집 시각만 달라진 중복은 새 버전으로 만들지 않는다.
- [ ] `uv run pytest test_document_sources.py test_subscription_api.py -q`와 기관별 실제 공식 첨부 1건씩의 대조 결과를 기록한다. 접근 불가 기관은 지원 완료로 표시하지 않는다.

**완료:** 사용자가 PDF를 제공하지 않아도 원문 묶음을 확보하며, 별첨 변경도 새 버전으로 감지한다.

### Task 3 — 전체 문서·표·OCR 처리 보완

**파일:** 수정 `document_sources.py`, `notice_index.py`, `notice_chunks.py`, `housing.py`; 신규 `document_ocr.py`, `test_document_structure.py`, `test_document_ocr.py`.

**입출력:** `ocr_pages(data: bytes, page_numbers: list[int]) -> list[dict]`. 출력은 텍스트·좌표·OCR 사용 여부·품질 상태를 가진다. 기존 `parse_pdf`가 공통 문서 구조로 병합한다.

- [ ] 뒤쪽 자격 조항, 두 단 편집, 이어지는 표·각주, 스캔 숫자 오류, OCR 엔진 미설치 사례를 고정한다.
- [ ] 공공임대 기준 취득 경로의 16쪽 제한을 제거한다. 화면 요약 길이와 추출 범위를 분리한다.
- [ ] 빈 쪽뿐 아니라 깨진 문자·숫자가 있는 쪽을 OCR 대상으로 판별한다. 한국어·영어 OCR 설치 여부와 복구 가능한 실패 상태를 반환한다.
- [ ] PDF 인쇄 쪽/실제 쪽, 표 셀·단위·각주를 유지한다. HWPX 본문/표와 기존 XLSX 별첨을 공통 구조로 연결하고 HWP만 있으면 `unsupported_format`으로 보류한다.
- [ ] `uv run pytest test_document_structure.py test_document_ocr.py test_document_sources.py -q` 통과와 실제 뒤쪽 조항·스캔 표본 대조를 기록한다.

**완료:** 전체 원문을 취득하고 읽지 못한 필수 영역을 명시한다. OCR 결과만으로 핵심 숫자를 승인하지 않는다.

### Task 4 — 필수 항목·예외·근거 검증 완성

**파일:** 수정 `notice_conditions.py`, `notice_contracts.py`, `test_notice_conditions.py`.

**입출력:** 기존 `extract_rules` 유지. `validate_rules(rules, documents, required_fields=None) -> ValidationReport`로 확장한다. 필수 항목은 임대 유형/계층 및 청약 공급 경로별로 정의한다.

- [ ] 서로 다른 첨부의 같은 쪽 번호, 금액은 맞지만 다른 계층인 인용, 80개 후보 밖 필수 조항, AND/OR·예외 누락을 검증 사례로 추가한다.
- [ ] 전체 문서에 대해 항목별 추출 대상 지도를 만든다. 현재 80개 후보·문자 절단으로 필수 조항이 조용히 빠지지 않도록 누락 영역을 추가 처리한다.
- [ ] 페이지를 문서 해시와 함께 식별한다. 표·각주·합산 대상·기준일·주택형 범위를 연결하고 정확히 읽히는 수치·날짜는 코드로 먼저 추출한다.
- [ ] 근거 인용 존재 여부에 더해 의미 범위·단위·표 합계·조건 충돌을 검사한다. JSON 형식 복구 요청은 최대 1회로 제한한다.
- [ ] 추출 캐시 키에 묶음 버전·추출 스키마·프롬프트 버전을 포함한다. 실패/부분 결과의 상태를 보존하고 동시 요청의 중복 실행을 막는다.
- [ ] `uv run pytest test_notice_conditions.py -q`에서 필수 누락·오인용은 검증 실패, 정상 조건은 검증 성공인지 확인한다.

**완료:** 몇 개 규칙이 맞았다는 이유만으로 공고 전체 기준이 검증 완료되지 않는다.

### Task 5 — 공공임대 유형별 조건 정규화

**파일:** 신규 `rental_conditions.py`, `test_rental_conditions.py`; 수정 `notice_rules.py`, `family_criteria.py`, `general_purchase.py`.

**입출력:** `build_rental_rules(bundle: NoticeBundle, rules: RuleSet) -> RuleSet`. 기존 유형별 로직의 검증된 부분을 재사용한다.

- [ ] 로컬 예제에서 청년·신혼·매입·전세·행복·국민·영구임대 지원 표본을 분류한다. 없는 유형은 공식 표본 확보 전까지 미지원으로 둔다.
- [ ] 본인/부모/배우자/세대 소득, 자산·자동차, 1·2인 가산, 거주·연령·통장·가점·순위·공급 경로별 필수 필드를 정의한다.
- [ ] 연도·가구수별 기준표를 연결하지 못한 소득 비율을 금액으로 바꾸지 않는다. 원문의 예외와 우선순위가 일반 조건을 덮는 범위를 보존한다.
- [ ] `uv run pytest test_rental_conditions.py -q`에서 표 각주·계층 혼동·미지원 유형·기준 연도 불일치 사례를 검사한다.

**완료:** 지원 목록의 유형마다 필요한 규칙과 근거가 있으며, 기존 고정값으로 원문 누락을 채우지 않는다.

### Task 6 — 검증된 공공임대 규칙과 개인 비교 연결

**파일:** 수정 `eligibility.py`, `rental_conditions.py`, `app.py`, `notice_registry.py`; 신규 `test_rental_rule_evaluation.py`.

**입출력:** `evaluate_rental(profile: Profile, rules: RuleSet) -> list[EligibilityResult]`. 경로별 충족/미충족/미확인, 누락 입력, 근거를 반환한다.

- [ ] 경계값, 입력 누락, AND의 확정 미충족, OR의 충족 경로, 예외가 있는 조건을 검사한다.
- [ ] 기존 판정 진입점에서 승인된 최신 규칙을 읽게 한다. 새 규칙이 불완전할 때 이전 고정 기준으로 확정 판정하지 않는다.
- [ ] 필요한 추가 입력만 요청하고 소득·자산을 LLM에 보내지 않고 코드로 비교한다. 결과 표현은 `입력 조건상 충족` 등으로 구분한다.
- [ ] `uv run pytest test_rental_rule_evaluation.py test_notice_registry.py -q`와 예제 공고의 정상/미충족/미확인 사용자 여정을 확인한다.

**완료:** 실제 화면의 자격 결과가 해당 공고의 최신 승인 규칙과 원문 근거로 설명된다.

### Task 7 — 청약 회차·호수별 사실 완성

**파일:** 수정 `subscription_conditions.py`, `test_subscription_conditions.py`; 신규 `data/goldens/subscription_facts.json`.

**입출력:** 기존 `build_subscription_facts(notice, models, rules)`에 주택형/호수별 가격·필수/선택 옵션·납부 일정·규제·출처를 추가한다. 버전과 공급 경로 식별자를 함께 전달한다.

- [ ] 민영·국민, 특별·일반·무순위/잔여가 포함된 실제 모집 회차 최소 6건을 확보한다. 정정/최초 공고 연결 사례를 포함한다.
- [ ] 주택형 API의 최고가를 모든 호수 가격으로 사용하지 않는다. 면적 소수점을 보존하고 이번 회차 공급수·층/호수·날짜를 원문으로 대조한다.
- [ ] 잔여세대는 이번 회차 가격·지정 옵션·잔금일을 우선한다. 최초 공고에서 명시적으로 참조한 항목만 근거 관계로 연결한다.
- [ ] 전매·거주·재당첨·규제지역별 대상/기산점/기간/예외를 기록한다. 공고의 사업주체 대출 알선과 개인 실행 가능액을 분리한다.
- [ ] `uv run pytest test_subscription_conditions.py -q`에서 합계·일정 순서·최고가 오용·무단 상속·핵심 규제 누락을 검사한다.

**완료:** 선택한 공급 경로·주택형·호수에 대한 실제 계산 입력을 만든다.

### Task 8 — 현금·입지·시세와 통합 결론 연결

**파일:** 수정 `subscription_cash.py`, `subscription_analysis.py`, 관련 기존 테스트; 신규 `subscription_market.py`, `subscription_location.py`, `subscription_pipeline.py`, `test_subscription_context.py`, `test_subscription_pipeline.py`; 기존 `surroundings.py`, `commute.py`, `notice_areas.py` 재사용.

**입출력:** `build_cash_scenarios(facts: dict) -> list[CashScenario]`, 기존 `calculate_cash(payments, loan_executions, existing_loan_repayments, costs=None)` 유지. `fetch_market_context(facts, as_of) -> dict`, `build_location_context(facts, as_of) -> dict`. `prepare_analysis(key: NoticeKey, repo: NoticeRepository) -> AnalysisDraft`가 모든 입력을 모아 `draft_analysis(facts, cash_plan, market, location)`을 호출한다.

- [ ] 현금 시나리오 생성기를 구현한다. 기본/대출 축소/실행 지연을 구분하고 공고 확인값·가정·미포함 비용을 명시한다. 대출 불확실 시 특정 금액을 가능액으로 단정하지 않는다.
- [ ] 5억 원 예시의 추가 현금 0.5억/1억/1억, 누계 2.5억, 잔금 대출 축소 시 입주 추가 1.5억 및 지연 시 최대 필요 현금을 테스트한다.
- [ ] 공식 아파트 실거래 서비스의 사용 권한·필드·취소거래 처리부터 확인한다. 청약홈과 같은 키라는 가정을 하지 않는다. 연결이 없으면 `needs_source`와 정확한 원인을 반환하고 일반 추천 완료로 세지 않는다.
- [ ] 같은 생활권·면적 ±10%·준공 차이 5년 이내·최근 12개월로 비교한다. 3건 미만이면 24개월까지 확장하고 범위 변경을 기록한다. 생활권은 검증 가능한 법정동/인접 동 목록으로 명시하고, 거래 날짜·취소 여부·연식·규모 차이를 함께 보존한다.
- [ ] 주소가 검증된 단지의 생활시설·현재 교통을 연결한다. 도보 경로가 없으면 직선거리로 표시한다. 계획 교통은 공식 근거·확인일과 함께 별도로 제공한다.
- [ ] 생활/투자 각 축의 근거·반대 근거·가정을 작성한다. 결론 정책 v1을 명시해 적극 검토/고민해볼 만함/신중 검토/비추천/판단 근거 부족을 검증하고 별점 5/4/3/2/없음으로 매핑한다. 별점은 승인 전 표시하지 않는다.
- [ ] 핵심 사실 미확인은 비공개 보류 대상으로, 핵심 사실은 확인됐으나 시세 등이 부족하면 한계를 밝힌 `판단 근거 부족` 초안으로 구분한다. `비추천`에는 확인된 불리한 근거를 요구한다.
- [ ] `uv run pytest test_subscription_cash.py test_subscription_analysis.py test_subscription_context.py test_subscription_pipeline.py -q`로 실제 준비 흐름이 세 가지 분석 입력을 모두 전달하는지 확인한다.

**완료:** 일반 독자가 개인정보 없이 언제 얼마를 마련해야 하는지, 어떤 생활권/가정에서 결론이 바뀌는지 읽을 수 있다. 자료가 없는 경우 이유가 정확히 드러난다.

### Task 9 — 독립 검토·수정·승인·공개 완성

**파일:** 신규 `notice_publication.py`, `test_notice_publication.py`; 수정 `notice_repository.py`, `subscription_analysis.py`, `subscription_pipeline.py`, `notice_registry.py`.

**입출력:** `review_draft(draft: AnalysisDraft, bundle: NoticeBundle) -> ReviewDecision`; `publish_if_current(decision: ReviewDecision, repo: NoticeRepository) -> bool`. 검토 결과에는 근거 버전·분석 ID·문제 필드·원문 확인값·통과 조건을 포함한다.

- [ ] 검토 입력을 초안뿐 아니라 저장된 해당 원문 문단·표·각주와 계산 입력으로 구성한다. 작성과 별도 Solar 호출로 검토한다.
- [ ] 원 단위 계산·필수 규제·날짜·근거 연결 검증을 공개 전 필수 조건으로 둔다. 응답 스키마의 boolean 승인값을 엄격히 검사한다.
- [ ] 반려와 두 차례 수정 횟수를 공고/근거 버전에 누적 저장한다. 형식 재시도와 내용 수정 횟수를 구분하고 새 초안 버튼으로 우회하지 못하게 한다.
- [ ] 핵심 사실이 검증된 `판단 근거 부족`은 별점 없이 승인 가능하게 수정한다. 핵심 가격·납부일·적용 규제 미확인은 공개하지 않는다.
- [ ] 최신 원문·근거·정책 버전과 승인 분석 ID를 트랜잭션에서 비교해 공개 포인터를 갱신한다. 실패하면 구버전을 노출하지 않는다.
- [ ] `uv run pytest test_notice_publication.py test_notice_repository.py test_notice_registry.py -q`에서 동시 승인·승인 중 정정·재시작·횟수 초기화 시도·수정 영향 범위를 검사한다.

**완료:** 모델의 승인 응답만으로 게시되지 않고, 최신 버전의 코드 검증과 독립 검토를 모두 통과한 분석만 공개된다.

### Task 11 — 자동 수집·정정·재처리 연결

**파일:** 수정 `notice_sync.py`, `quote_source.py`, `notice_repository.py`, `subscription_pipeline.py`; 신규 `test_notice_revision_flow.py`, `docs/notice-sync-operations.md`.

**입출력:** `sync_subscription_notices(repo, as_of) -> dict` 및 저장된 처리 작업. 작업 식별자는 공고·묶음 버전·처리 단계·처리기 버전으로 구성한다.

- [ ] API 수집 → 공식 첨부 확인 → 조건 검증 → 분석 → 검토 → 조건부 공개를 저장된 작업으로 실행한다. 화면 접속이 모든 분석의 실행 조건이 되지 않게 한다.
- [ ] 목록 값이 같아도 첨부를 확인한다. 바뀐 버전은 기존 분석을 즉시 비공개로 전환하고 관련 규칙·현금표·초안을 재처리한다.
- [ ] 목록 미노출과 공식 취소를 구분한다. 지역별 부분 수집 실패로 기존 공고가 삭제되거나 취소되지 않게 한다.
- [ ] 동시 작업 잠금·재시도·중단 재개를 구현한다. 원본/승인 이력은 보존하고 검색 청크 활성 상태만 갱신한다.
- [ ] 한국 시각 09:10·13:10·17:10 실행 명령과 외부 스케줄러 등록 절차를 문서화한다. `.github`는 변경하지 않는다. 실제 배포 스케줄 등록 여부는 코드 완료와 별도로 보고한다.
- [ ] `uv run pytest test_notice_revision_flow.py test_notice_sync.py -q`로 별첨만 교체·하루 내 정정·부분 실패·구버전 작업 지연 완료를 확인한다.

**완료:** 자동 실행 및 재시작이 가능하고 정정 후 예전 결론이 다시 공개되지 않는다.

### Task 10 — 기능 중심 화면 연결

**파일:** 수정 `app.py`, `review_app.py`; 신규 `test_housing_journey.py`.

**입출력:** Task 1 저장소의 현재 승인 규칙·분석·처리 상태를 읽는다. 운영 재시도는 Task 11 작업을 등록한다.

- [ ] 청약 탐색을 특별공급/일반공급/무순위·잔여세대로 구분하고 모든 카드의 지역·접수기간 순서를 통일한다. 오늘 기준 필터를 조회할 때 다시 적용한다.
- [ ] 승인된 결론과 별점만 표시한다. 미승인·자료 부족·오류를 별개 상태로 보여주고 준비 중 공고도 공식 원문 링크는 제공한다.
- [ ] 상세에 통합 결론·대상 생활권·현금 일정·대출 가정·시세·규제·갈림길·근거 쪽·확인일을 연결한다. 판단 근거 부족 승인본은 별점 대신 사유를 표시한다.
- [ ] 공공임대는 개인 조건 비교를 기본으로, 청약은 일반 분석을 기본으로 제공한다. 청약 개인 비교는 선택 입력이며 공고 일반 등급을 바꾸지 않는다.
- [ ] 운영 화면에 단계·실패 이유·수정 횟수·재시도·원문/승인 버전 이력을 표시한다. 사람이 승인하는 절차를 필수로 만들지 않는다.
- [ ] `uv run pytest test_housing_journey.py -q` 및 실제 브라우저에서 공급 유형 전환·입력 누출 방지·오류 복구·재시작 뒤 승인본 조회·좁은 화면 표 읽기를 확인한다.

**완료:** 수집·분석 버튼을 순서대로 눌러야만 결과가 생기는 임시 화면에서 벗어나 저장된 분석을 바로 읽는다.

### Task 12 — 실제 원문 평가와 출시 판정

**파일:** 신규 `evaluate_document_conditions.py`, `docs/document-conditions-evaluation.md`; 수정 `data/goldens/`, `README.md`, 원래 구현 계획의 완료 표시.

**입출력:** `uv run python evaluate_document_conditions.py --manifest data/goldens/document_manifest.json`이 항목 정확성·누락·오승인·보류·시간을 포함한 보고서를 만든다.

- [ ] 중복 제거한 로컬 공공임대 원문과 청약 6개 이상 모집 회차의 정답을 페이지/표 셀과 대조해 작성한다. 같은 계열의 정정본은 개발/평가 표본으로 분리하지 않는다.
- [ ] 미지원 유형과 접근 불가 기관을 보고서에 명시한다. 실제 표본 검증 없이 전체 유형 지원 완료를 선언하지 않는다.
- [ ] 핵심 금액·날짜·자격·규제 오승인 0건, 공개 사실 근거 연결 100%, 현금 검산 오차 0원, 정정 후 구버전 공개 0건을 요구한다.
- [ ] 지원 유형마다 정상 완료 사례를 요구하며 추출률·보류율·실패 원인을 함께 보고한다. 모두 보류하는 결과는 완료로 판정하지 않는다.
- [ ] 같은 공고/버전의 최초 처리·캐시 처리 시간을 따로 측정한다. 최소 6회차의 단계별 시간과 중앙값/최댓값을 기록하고 기존 캐시·병렬화가 유지되는지 확인한다.
- [ ] 관련 테스트와 전체 회귀 테스트를 실행한다. 이전부터 있던 실패와 새 실패를 구분하고 공개·자격·금액에 영향을 주는 실패를 해결한다. 실제 API/실제 LLM/모의 응답 결과를 구분한다.
- [ ] 실제 브라우저로 공공임대 정상/미충족/미확인, 청약 정상/근거 부족/반려/정정 시나리오를 확인한다. 작업별 근거가 있는 항목만 기존 계획에서 완료 처리한다.

**완료:** 테스트 통과뿐 아니라 실제 공고와 사용자 여정에서 두 서비스의 끝까지 이어지는 동작이 확인된다.

## 외부 연결과 구현 완료를 구분하는 기준

공식 실거래 API 접근, 기관별 원문 접근, OCR 실행 환경, 운영 저장소 마이그레이션, 외부 스케줄러 등록은 실제 환경 확인이 필요하다. 연결 상태를 확인할 때 비밀값을 읽거나 출력하지 않는다. 접근이 없으면 어댑터와 오류 상태까지 구현하고 해당 실제 연결을 미완료로 기록한다. 개발용 가짜 거래나 임의 대출값으로 출시 기준을 충족했다고 보고하지 않는다.

## 계획 자체 점검

- 기존 Task 번호와 대응시키고 기존 코드 재사용·부족한 연결을 구분했다.
- 공통 자료형/저장 계약을 먼저 정하고 모든 후속 단계가 같은 버전·분석 ID를 사용하도록 했다.
- 원문 묶음·OCR·HWPX·필수 누락·임대 유형·선택 개인 비교를 포함했다.
- 핵심 근거 부족의 비공개와 비교자료 부족의 승인 가능 상태를 분리했다.
- 현재의 현금·시세·입지 미전달 문제와 세션 한정 저장을 직접 해결하는 작업을 배정했다.
- 다섯 Review Focus 각각을 담당 Task의 검증 항목에 포함했다.
- 외부 API 접근 및 운영 배포를 실제 확인 없이 완료로 선언하지 않도록 기준을 정했다.
