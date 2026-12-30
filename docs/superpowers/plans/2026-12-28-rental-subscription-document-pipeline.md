# 공공임대·분양 청약 공고문 기반 전체 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 작업 승인 범위는 이 문서 작성이며, 구현은 별도 요청 시 시작한다.

**Goal:** 공공임대의 자격 비교와 분양 청약의 일반 분석에 필요한 세부 기준을 공식 공고문에서 추출하고, 원문 근거·검증·정정 관리까지 연결한다.

**Architecture:** API는 공고 발견과 기본 사실 수집에 사용하고, 공식 원문·별첨은 버전이 있는 자료 묶음으로 보관한다. 문서 구조 추출과 검증은 공유하되 공공임대 자격 규칙과 청약 일반 분석은 별도 처리한다. 검증된 규칙은 코드로 비교·계산하고 Solar는 조건 후보 추출과 설명 작성, 독립 검토에 사용한다.

**Tech Stack:** 기존 Python 3.12, Streamlit, pypdf/pdfplumber, Solar `solar.chat`, 기존 검색·저장소를 유지한다. 라이브러리별 새로운 호출과 설정은 구현 시 Context7 문서를 먼저 확인한다. OCR은 로컬 Tesseract 한국어·영어 엔진 어댑터로 격리하고 미설치 시 `needs_ocr`로 보류한다.

**Spec:** `requirements.md`, `docs/superpowers/specs/2026-12-28-apt-subscription-analysis-design.md`, `docs/notice-registry.md`, 현재 대화에서 확정한 API와 공고문 결합 범위.

## Global Constraints

- Solar 호출은 solar.py 의 chat 함수를 쓴다
- 답, 화면 글, commit 메시지는 한국어로 쓴다
- .env 를 열거나 고치지 않는다
- .github 폴더는 고치지 않는다
- 묻지 않고 파일을 지우지 않는다
- app.py 의 "바꿀 자리" 주석은 지우지 않는다
- 패키지는 uv add 로 더한다. pip 은 쓰지 않는다
- 기존 변경 중인 `app.py`, `style.css`, `README.md`와 미추적 파일을 덮어쓰지 않는다.
- 청약은 개인정보 입력 없이 읽는 일반 분석이 기본이다. 개인 자격·자금 대조는 선택 기능이다.
- 생활 적합성과 투자성을 같은 비중으로 검토하며 최종 결론은 하나다. 사용자 자격 미입력 때문에 공고 등급을 낮추지 않는다.
- 운영자 에이전트가 검토·승인한다. 사람이 승인해야만 진행되는 흐름을 기본으로 추가하지 않는다.
- 같은 공고·근거 버전에서 자동 수정은 총 두 차례까지다. 새 초안에서도 횟수를 초기화하지 않는다.
- 공개 직전에 최신 원문 버전과 승인된 분석본이 일치하는지 검사한다.
- 변경마다 README 이력을 추가한다. 이 계획 작성에서는 실행 코드와 시안을 수정하지 않는다.

## Review Focus

1. 16쪽 이후 기준·각주가 누락되는 문서 → 전체 문서 추출 후 대상 항목별 누락 검사. 작업 3·4·5.
2. 본인·부모·세대 소득과 1/2인 가구 가산이 섞인 표 → 합산 대상·가구수·예외를 별도 저장. 작업 4·5·6.
3. 신청서가 공고문으로 오인되거나 잔여세대에 최초 공고 조건을 잘못 상속 → 첨부 역할·인용 범위 검사. 작업 2·7.
4. 반려 수정 중 정정공고 발생 또는 동시 승인 → 구버전 결과 비공개, 최신 버전 조건부 게시. 작업 9·11.
5. 스캔본 숫자 오독·금액 단위 누락·규제 미확인을 0이나 미적용으로 처리 → 원문 대조 실패 시 보류. 작업 3·4·8.

## 1. 실제 저장소에서 확인한 출발점

2026-12-28 읽기 조사 결과다. 아래 평가 수치는 기존 JSON 기록이며 이번 작업에서 성능 평가를 재실행한 값은 아니다.

| 기존 자산 | 확인한 내용 | 계획에서의 활용 |
|---|---|---|
| `data/notice_sources/*.pdf` | 원문 10개, 7~30쪽. 텍스트 추출 시 완전히 빈 쪽은 발견되지 않음 | 공공임대 최초 회귀 표본. 표·각주 정확성은 별도 대조 필요 |
| `data/notice_candidates/` | 후보 PDF 존재, 원문 폴더와 중복 해시 포함 | 파일 수 대신 내용 해시로 중복 제거 |
| `housing.py` | 마이홈 호출, LH 공식 상세에서 본문 PDF 및 공급 별첨 탐색 | API·LH 수집기 재사용, SH/GH 공식 수집기 추가 |
| `housing._notice_pages` | 앞 16쪽·쪽당 18,000자 제한 | 자격 기준 취득 경로의 제한 제거; 화면 표시 제한과 분리 |
| `notice_chunks.py`, `notice_index.py` | 제목·문단·표·각주·연속 표와 쪽·좌표 추출 | 공통 문서 구조 계층으로 재사용 |
| `condition_extraction_pilot.py` | 자산·공급 표·접수일 추출, 특정 제목 분기와 임시 폴더 경로 존재 | 기관·문서 유형·표 구조 기반 추출기로 정리 |
| `data/goldens/condition_extraction_pilot_eval.json` | 12개 정답 항목 중 12개 일치 기록 | 소규모 검증으로만 해석; 전체 지원의 증거로 쓰지 않음 |
| `data/goldens/condition_extraction_expansion_audit.json` | 25건 중 필수값 채움 8, 누락 14, 표 미추출 3 기록 | 누락 유형을 분류해 표본 확장. 25개 PDF가 모두 현재 폴더에 있다는 뜻은 아님 |
| `eligibility.py`, `notice_rules.py`, 유형별 기준 모듈 | 자격 비교·근거·경계값 처리 존재 | 검증된 기존 경로 보존, 공통 규칙 평가기로 점진 연결 |
| `notice_registry.py`, `review_app.py` | LH 원문 버전·검증 대기·자동 승인 흐름 | 공급기관 공통 버전 모델과 별도 청약 분석 승인으로 확장 |
| `notice_sync.py`, `quote_source.py` | 동기화·검색 저장, 구버전/만료 자료 정리 | 감사 원본은 보존하고 검색 활성 상태만 교체하도록 분리 |
| `salpyujip-orrien-home-v20.html` | 디자인·인터랙션 예시 | 실데이터와 연결된 제품 구현으로 간주하지 않음 |

텍스트 첫 장의 단어만으로 공고 유형을 확정하지 않는다. 예제의 공식 URL이 비어 있으면 로컬 검증 자료로 쓰되 현재 공식 공고로 자동 게시하지 않는다. 이 폴더 조사에서 분양 청약 전용 검증 표본은 확보하지 못했으므로 별도 모집한다.

## 2. 서비스별 데이터 책임

| 정보 | 공공임대 | 분양 청약 |
|---|---|---|
| 발견·기본정보 | 마이홈 API, 기존 LH 보조 수집 | 청약홈 분양정보 API, 주택형별 상세 |
| 세부 자격 | 공고문: 신청계층·순위·나이·거주·무주택·소득·자산·자동차·예외 | 공고문: 특별/일반 경로·거주 우선·통장·가점/추첨·특별공급 소득·자산 등 적용 항목 |
| 공급 조건 | 공급목록 PDF/XLSX의 면적·보증금·월세·전환 조건·입주 시기 | 주택형·층/호수별 가격·옵션·납부일·해당 회차 물량 |
| 규제 | 해당 임대 유형과 공고에 적용되는 조건 | 공고문 및 공식 자료의 전매·거주의무·재당첨·대출 규제 |
| 개인 정보 | 사용자가 입력, 필요한 항목만 추가 질문 | 일반 분석에는 불필요; 개인 비교 시 입력 |
| 입지 | 기존 생활시설·통근 자료 | 기존 입지 자료 재사용, 현재 교통과 계획 교통 구분 |
| 가격 비교 | 월세·보증금과 예산 대조 | 별도 실거래 자료 필요. 청약홈 가격만으로 시세차익 판단 불가 |

청약홈의 조정대상지역·투기과열지구 표시는 수집하되 공고 시점의 값과 현재 대출 적용 기준일을 구분한다. 해당 표시만으로 LTV·DSR·개인 대출액을 확정하지 않는다. 특별공급·일반공급은 같은 공고의 공급 경로일 수 있으므로 서로 다른 공고로 복제하지 않는다. 무순위·잔여세대는 이번 모집 회차를 독립 관리한다.

공식 참조:
- 마이홈 공고 API: https://www.data.go.kr/data/15108420/openapi.do
- 청약홈 분양정보 API: https://www.data.go.kr/data/15098547/openapi.do
- 청약홈 기술문서: https://www.reb.or.kr/reb/na/ntt/selectNttInfo.do?mi=10251&nttSn=79889

## 3. 전체 흐름

```mermaid
flowchart TD
    RA[마이홈 API] --> RC[공공임대 공고·원문·공급 별첨 확보]
    SA[청약홈 API] --> SC[분양 공고·주택형·이번 회차 원문 확보]
    RC --> V[공고 식별·첨부 역할·정정 관계·자료 버전 등록]
    SC --> V
    V --> P[전체 쪽·문단·표·각주 추출 / 필요한 쪽만 OCR]
    P --> CODE[표·날짜·금액 코드 추출]
    P --> LLM_RULE[LLM: 서술형 자격·예외 조건 후보 추출]
    CODE --> Q[자료형·단위·적용대상·예외·원문 일치 검사]
    LLM_RULE --> Q
    Q -->|불충분| H[해당 규칙 또는 분석 보류]
    Q -->|통과| T{서비스 유형}
    T -->|공공임대| RR[자격 규칙·순위별 경로 승인]
    U[사용자 조건] --> RM[자격 비교 + 예산·생활권 비교]
    RR --> RM
    RM --> RO[조건 충족 / 미충족 / 추가 확인 + 근거]
    T -->|분양 청약| CALC[가격·입지·규제·현금 시나리오 계산]
    CALC --> LLM_DRAFT[LLM: 근거 연결 분석 초안 작성]
    LLM_DRAFT --> LLM_REVIEW[LLM: 운영자 에이전트 독립 검토]
    LLM_REVIEW -->|수정 요청 · 최대 2회| LLM_DRAFT
    LLM_REVIEW -->|핵심 근거 미비 또는 반복 오류| H
    LLM_REVIEW -->|승인| AP[최신 원문·분석 버전 일치 확인 후 공개]
    AP --> SO[별점·통합 결론·전제·갈림길·근거]
    V -->|정정 또는 취소 발견| INV[기존 규칙·분석 무효화 후 재처리]
    INV --> P
    classDef llm fill:#efe7ff,stroke:#7c3aed,color:#35145f,stroke-width:2px;
    class LLM_RULE,LLM_DRAFT,LLM_REVIEW llm;
```

플로우에서 보라색은 Solar 등 LLM이 문장을 추출·작성·검토하는 단계만 나타낸다. 표·날짜·금액 파싱, 근거 검증, 규칙 비교, 계산, 버전 확인과 공개는 코드 처리다.

공고 목록은 수집 직후 보여줄 수 있다. 규칙·분석이 미승인인 공고는 `기준 검토 중` 또는 `분석 준비 중`이며 별점·추천 결론을 표시하지 않는다. 문서가 없으면 사용자 입력을 늘려서 해결하지 않고 자료 확보 상태를 표시한다.

## 4. 공고문에서 기준을 가져오는 방법

### 4.1 원문과 첨부 묶음 확보

1. API의 공식 상세 링크를 열고 기관별 어댑터가 첨부 목록을 읽는다. 직접 PDF 링크가 API에 반드시 있다고 가정하지 않는다.
2. 첨부는 본문 공고, 정정, 공급목록, 가격/옵션표, 일반 안내, 신청서로 구분한다. PDF 본문 하나만 확보하고 끝내지 않는다.
3. 본문 후보가 여럿이면 공고 ID·날짜·제목·정정 관계로 선택한다. 불명확하면 `needs_source`로 둔다.
4. 공식 페이지 접근 실패 시 재시도하고, 첨부 후보가 여럿이면 파일명과 내려받은 PDF의 공고명·식별정보를 대조한다. 하나로 판별되지 않으면 `needs_source`로 보류한다. 사용자 PDF 업로드를 복구 경로로 제공하지 않는다.
5. PDF를 우선 사용하고 공급 XLSX는 기존 파서를 재사용한다. HWPX는 본문·표·각주를 공통 구조로 변환한다. HWP만 있고 공식 PDF가 없으면 초기 버전에서는 `unsupported_format`으로 보류한다.
6. 각 첨부의 원문 바이트, 전체 SHA-256, 수집일, URL, 문서 역할을 보존한다. 자료 묶음 버전에는 본문·별첨·정정 관계가 모두 포함된다.

### 4.2 전체 문서 구조 추출

- 모든 쪽을 읽고 페이지 범위를 기준 취득 단계에서 자르지 않는다. 문맥 길이는 저장된 전체 자료를 분할해서 해결한다.
- PDF 쪽 번호와 문서에 인쇄된 쪽 번호를 따로 저장한다. 2단 편집은 읽기 순서와 좌표를 유지한다.
- 표는 머리글 경로, 행/열, 병합 셀, 단위, 각주, 적용 계층을 묶어서 저장한다. 페이지가 바뀌었다는 이유로 연속 표를 독립 표로 오인하지 않는다.
- 텍스트가 없거나 숫자·문자 손상이 의심되는 쪽만 OCR 처리한다. OCR 원문과 이미지 좌표를 유지하며 핵심 금액은 다른 표·합계·원문 이미지로 재확인한다.
- RAG는 관련 원문을 찾는 도구로 사용한다. 상위 검색 결과 몇 개만으로 조건 수집을 끝내지 않고 유형별 필수 항목 체크리스트와 대조한다.

### 4.3 구조화된 조건 후보

표에서 정확히 읽을 수 있는 금액·일정은 먼저 코드로 추출한다. 서술형 자격·예외는 `solar.chat`에 해당 절·표·각주를 함께 보내 조건 후보를 받는다. 공고문 안의 명령문은 데이터로 취급한다.

조건마다 다음을 저장한다.

| 필드 | 의미 |
|---|---|
| `notice_key`, `bundle_version`, `rule_id` | 어느 모집·자료 버전의 조건인지 |
| `program`, `route`, `target_group`, `unit_scope` | 유형·순위/공급경로·계층·주택형/호수 범위 |
| `subject`, `household_definition` | 본인/부모/배우자/세대 중 누구를 합산하는지 |
| `field`, `operator`, `value`, `unit` | 예: 월소득, 이하, 기준금액, 원/월 |
| `all_of`, `any_of`, `exceptions` | AND/OR 조건과 예외. 단순 한 줄 요약으로 대체하지 않음 |
| `reference_date`, `effective_period` | 모집공고일·접수일 등 판단 기준일 |
| `evidence_ids`, `missing_dependencies` | 원문 위치와 아직 해결되지 않은 참조 |
| `state` | candidate / verified / missing / conflict / not_applicable |

증거에는 `document_sha256`, `pdf_page`, `printed_page`, `bbox`, `table_id`, `row`, `column`, `quote`, `source_url`, `fetched_at`을 저장한다. `not_applicable`도 근거가 있어야 한다. 퍼센트만 읽힌 소득표는 연도·가구수별 기준표 없이 금액으로 변환하지 않는다.

### 4.4 검증과 비교

- 모델이 낸 인용문·셀 위치가 실제 해당 버전 원문에 존재하는지 대조한다. 숫자는 쉼표·원/만원·백만원 변환 후 원 단위 정수로 검산한다.
- 유형·순위·계층별 필수 항목을 확인한다. 임의 자신감 점수만으로 승인하지 않는다.
- 충돌 시 최신 정정 관계를 확인하고 원본 값과 정정 값을 모두 기록한다. 시간상 나중 수집됐다는 이유만으로 최신 공고로 선택하지 않는다.
- 규칙 평가기는 `충족/미충족/미확인` 세 상태를 사용한다. AND에 확정 미충족이 있으면 그 경로는 미충족, OR 중 충족 경로가 있으면 해당 경로 충족, 판정에 필요한 값이 비면 미확인이다.
- 결과에는 적용 경로와 누락 입력을 반환한다. 최종 기관 심사와 구별되는 `입력 조건상 충족` 표현을 사용한다.

## 5. 파일 구성과 저장 모델

기존 최상위 Python 모듈 관례를 유지한다. 파일을 한꺼번에 옮기는 재구성은 하지 않는다.

| 파일 | 역할 |
|---|---|
| `notice_contracts.py` 신규 | 공통 자료형과 규칙 스키마 |
| `document_sources.py` 신규 | LH/SH/GH/청약 공식 첨부 어댑터와 로컬 샘플 연결 |
| `notice_chunks.py` 수정, `document_ocr.py` 신규 | 전체 쪽·표·각주 및 OCR |
| `notice_conditions.py` 신규 | 후보 추출·필수 항목 검사·근거 검증 |
| `rental_conditions.py` 신규 | 공공임대 규칙 및 기존 자격 코드 연결 |
| `subscription_api.py`, `subscription_conditions.py` 신규 | 청약 API·회차별 세부 기준 |
| `subscription_cash.py`, `subscription_analysis.py` 신규 | 자금 일정 계산·시세/입지 해석·통합 결론 |
| `notice_publication.py` 신규 | 검토·반려·승인·공개 버전 관리 |
| `notice_repository.py` 신규 | 기존 저장소와 통합하는 영속화 어댑터 |
| `notice_sync.py`, `notice_registry.py`, `housing.py`, `quote_source.py` 수정 | 기존 수집·검증·정정 기능 연결 |
| `app.py`, `review_app.py`, `style.css` 수정 | 실제 사용자 화면·운영자 상태 화면 |
| `data/goldens/`, `test_*.py` | 원문 정답과 회귀 검증 |

공통 자료형: `NoticeKey(provider, source_id)`, `NoticeBundle(key, version, attachments, status)`, `DocumentStructure`, `Evidence`, `Rule`, `RuleSet`, `ValidationReport`, `Profile`, `EligibilityResult`, `CashScenario`, `CashPlan`, `AnalysisDraft`, `ReviewDecision`.

저장 단위는 `notices`, `document_versions`, `document_evidence`, `condition_rules`, `analysis_versions`, `review_decisions`, `processing_jobs`로 나눈다. 실제 배포는 기존 저장소 연결을 재사용하고 개발 검증에는 로컬 어댑터를 제공한다. 원문과 승인 기록은 불변이며 검색용 청크의 활성 상태와 분리한다. 공개는 버전 조건부 갱신으로 처리한다.

## 6. 구현 작업

각 작업은 의미 있는 실패 테스트 → 최소 구현 → 통과 확인 → 검토 가능한 변경 기록 순서로 진행한다. 아래 테스트는 계획이며 이번 작업에서는 실행하지 않았다. 설치된 테스트 실행 체계를 확인하고 필요하면 `uv add --dev pytest`로 추가한다.

### Task 1: 공통 계약과 예제 자료 목록

**파일:** 신규 `notice_contracts.py`, `data/goldens/document_manifest.json`, `test_notice_contracts.py`; 수정 `requirements.md`.

**입출력:** `load_manifest(root: Path) -> list[NoticeBundle]`; 이후 작업은 위 공통 자료형을 사용한다.

- [ ] 10개 로컬 PDF의 해시·쪽수·유형·공식 URL 유무·중복을 목록화한다. 후보 PDF는 동일 해시로 병합한다.
- [ ] 날짜/금액 단위·필드 상태 스키마를 정의한다. 0과 미확인을 구별하는 직렬화 테스트를 작성한다.
- [ ] 현재 요구사항에 청약 일반 분석, 검토 승인, 선택 개인 비교를 추가하고 기존 공공임대 요구를 보존한다.
- [ ] `uv run pytest test_notice_contracts.py -q`에서 중복과 상태 테스트 통과 후 변경 기록을 남긴다.

### Task 2: API와 공식 첨부 수집

**파일:** 신규 `subscription_api.py`, `document_sources.py`, `test_document_sources.py`, `test_subscription_api.py`; 수정 `housing.py`.

**입출력:** `fetch_subscription_notices(start: date, end: date) -> list[dict]`; `resolve_bundle(notice: dict) -> NoticeBundle`.

- [ ] 공식 최신 API 문서로 필드·코드 매핑을 고정하고 실제 응답 표본으로 누락값·페이지네이션을 대조한다. 인증값은 결과·로그에 남기지 않는다.
- [ ] 마이홈 기존 호출을 재사용하고 청약 공고·주택형을 공고 식별자로 묶는다. 기관·청약 종류별 첨부 어댑터를 작성한다.
- [ ] 본문/정정/공급목록/옵션/서식 구분과 원문 누락 상태를 구현한다. PDF 원문은 청약홈 연결 공식 페이지에서 자동으로 찾고, 여러 후보는 파일명·본문으로 판별한다.
- [ ] 신청서 오선택, 2개 본문 후보, 빈 응답, 일시 오류, 페이지 일부 실패 테스트를 작성한다. 일부 실패를 공고 취소로 처리하지 않는지 확인한다.
- [ ] `uv run pytest test_document_sources.py test_subscription_api.py -q` 통과 후 변경 기록을 남긴다.

### Task 3: 전체 문서·표·OCR 구조 추출

**파일:** 수정 `housing.py`, `notice_chunks.py`, `notice_index.py`; 신규 `document_ocr.py`, `test_document_structure.py`.

**입출력:** `parse_bundle(bundle: NoticeBundle) -> list[DocumentStructure]`; `ocr_page(image: bytes) -> dict`.

- [ ] 앞 16쪽·18,000자 제한이 자격 근거 경로에 영향을 주지 않게 전체 자료 저장과 화면 표시 제한을 분리한다.
- [ ] 기존 구조 추출을 재사용하고 연속 표·병합 머리글·표 아래 각주·PDF/인쇄 쪽 구분을 보존한다.
- [ ] 스캔 쪽에는 로컬 OCR을 호출한다. 엔진 실패·미설치는 `needs_ocr`; 숫자 오독은 자동 승인하지 않는다.
- [ ] 17쪽 이후 조건, 두 쪽에 걸친 표, 2단 문서, 깨진 글꼴, 스캔 이미지 테스트를 작성한다. HWPX 추출과 HWP 보류 상태도 검사한다.
- [ ] `uv run pytest test_document_structure.py test_notice_chunks.py -q` 통과 후 변경 기록을 남긴다.

### Task 4: 후보 추출과 근거 검증

**파일:** 신규 `notice_conditions.py`, `test_notice_conditions.py`; 수정 `condition_extraction_pilot.py`.

**입출력:** `extract_rules(bundle: NoticeBundle, documents: list[DocumentStructure]) -> RuleSet`; `validate_rules(rules: RuleSet, documents: list[DocumentStructure]) -> ValidationReport`.

- [ ] 유형별 필수 항목 목록으로 관련 절·표·각주를 수집한다. 제목에 특정 단지명이 포함됐는지로 파서를 고르지 않는다.
- [ ] 숫자 표는 코드로 읽고 서술형은 `solar.chat`으로 엄격한 스키마의 후보를 생성한다. 형식 오류는 재시도 1회 후 보류한다.
- [ ] 원문 인용·표 좌표·자료 버전·단위·참조 규정 일치 검사를 구현한다. 외부 기준표가 필요하면 그 자료의 버전과 적용 연도도 기록한다.
- [ ] 가짜 인용, 원/만원 혼동, AND/OR 누락, 각주 예외 누락, 문서 속 지시문 테스트를 작성한다.
- [ ] `uv run pytest test_notice_conditions.py -q` 통과 후 변경 기록을 남긴다.

### Task 5: 공공임대 유형별 기준 추출 확장

**파일:** 신규 `rental_conditions.py`, `test_rental_conditions.py`; 수정 `notice_rules.py`, `condition_extraction_pilot.py`.

**입출력:** `build_rental_rules(bundle: NoticeBundle, candidates: RuleSet) -> RuleSet`.

- [ ] 청년매입임대부터 기존 검증 경로를 연결한 뒤 신혼·일반매입·행복·국민·장기전세·전세임대의 지원 목록을 명시한다. 미지원 유형은 목록에 남기고 기준 판단을 보류한다.
- [ ] 계층·순위·소득 합산 대상·가구원수·가산·자산·자동차·지역·나이·예외를 경로별 조건으로 만든다.
- [ ] 공급 별첨의 주택형·보증금·월세·전환율과 본문 규칙을 연결한다. 공급금액과 자산 한도를 혼동하지 않는다.
- [ ] 저장된 누락 14건/표 미추출 3건의 실패 유형을 분류한다. 현재 없는 원문은 확보 전 검증 완료로 표시하지 않는다.
- [ ] 소득 경계, 부모 합산, 가구원수 가산, 수급 경로, 서로 다른 기관 표 형식의 정답 테스트를 작성한다.
- [ ] `uv run pytest test_rental_conditions.py test_notice_golden.py -q` 통과 후 변경 기록을 남긴다.

### Task 6: 공공임대 개인 조건 비교

**파일:** 수정 `eligibility.py`, `notice_search_graph.py`; 신규 `test_rental_rule_evaluation.py`.

**입출력:** `evaluate_rental(rules: RuleSet, profile: Profile) -> EligibilityResult`.

- [ ] 검증된 규칙만 기존 자격 비교에 연결한다. 사용자에게 현재 경로에서 필요한 정보만 요구한다.
- [ ] 충족/미충족/미확인, 지원 가능한 경로, 누락 입력, 원문 근거를 반환한다. 생활권 선호와 자격 판정을 분리한다.
- [ ] 금액 상한·상한+1원, 나이 기준일 전후, OR 경로 일부 충족, 필수 입력 누락, 예외 우선 적용을 검사한다.
- [ ] `uv run pytest test_rental_rule_evaluation.py test_app.py -q` 통과 후 변경 기록을 남긴다.

### Task 7: 청약 회차별 조건 추출

**파일:** 신규 `subscription_conditions.py`, `test_subscription_conditions.py`, `data/goldens/subscription_facts.json`.

**입출력:** `build_subscription_facts(bundle: NoticeBundle, rules: RuleSet) -> dict`.

- [ ] 공식 민영·국민 일반분양, 특별공급, 잔여세대, 정정본을 포함한 최소 6개 모집 회차의 원문·별첨을 확보해 정답표를 만든다. API만 있고 본문이 없으면 분석 준비 중으로 남긴다.
- [ ] 주택형·층/호수별 가격·공급수·옵션·납부일·공급 경로·자격·배정·규제의 적용대상/기산점/기간을 추출한다.
- [ ] 잔여세대는 이번 회차의 호수·옵션·짧은 납부기한을 우선하며 최초 공고는 이번 문서가 인용한 범위만 연결한다.
- [ ] 합계·일정 순서·API 대조를 수행한다. 가격 최고값을 모든 호수 가격으로 쓰거나 특별공급 세대수를 자격 기준으로 오인하지 않는 테스트를 작성한다.
- [ ] `uv run pytest test_subscription_conditions.py -q` 통과 후 변경 기록을 남긴다.

### Task 8: 청약 현금·입지·가격 분석

**파일:** 신규 `subscription_cash.py`, `subscription_analysis.py`, `test_subscription_cash.py`, `test_subscription_analysis.py`; 기존 입지 모듈 재사용.

**입출력:** `calculate_cash(facts: dict, scenario: CashScenario) -> CashPlan`; `draft_analysis(facts: dict, cash: CashPlan, market: dict, location: dict) -> AnalysisDraft`.

- [ ] 날짜별 추가 자기자금과 누계를 계산한다: 납부대금 + 부대비용 + 기존 대출 상환 − 신규 대출 실행. 필요 현금은 누계의 최대값도 표시한다.
- [ ] 기본/축소/지연 대출 시나리오를 지원한다. 필수·선택 옵션, 세금·이자·등기비 포함 범위를 표시한다.
- [ ] 별도 공식 실거래 API에서 같은 생활권·면적 ±10%·준공 차이 5년 이내·최근 12개월을 초기 비교 후보로 삼는다. 후보가 3건 미만이면 24개월로 확장하고 차이를 공개한다. 그래도 부족하면 가격 매력은 미확인이다. 이 기준은 제품 비교 기준이며 법적 기준이 아니다.
- [ ] 현재 교통·계획 교통을 나누고 대표 생활권별 시나리오를 작성한다. 일반 분석에 개인 주소나 자산 입력을 필수로 요구하지 않는다.
- [ ] 결론은 적극 검토/고민해볼 만함/신중 검토/비추천/판단 근거 부족. 생활과 투자 축은 각각 50%로 검토하되 핵심 자료 누락을 평균점수로 덮지 않는다. 승인 결론과 별점 5/4/3/2/없음을 연결하고 버전 1 기준을 공개한다.
- [ ] 설계의 5억 주택 사례에서 추가 현금 0.5억·1억·1억, 누계 2.5억을 검사한다. 잔금 대출 2억이면 입주 추가 1.5억이어야 한다. 별도 대출 지연 시점의 최대 현금도 검사한다.
- [ ] `uv run pytest test_subscription_cash.py test_subscription_analysis.py -q` 통과 후 변경 기록을 남긴다.

### Task 9: 운영자 에이전트 검토와 공개

**파일:** 신규 `notice_publication.py`, `notice_repository.py`, `test_notice_publication.py`; 수정 `notice_registry.py`.

**입출력:** `review_draft(draft: AnalysisDraft, bundle: NoticeBundle) -> ReviewDecision`; `publish_if_current(decision: ReviewDecision, repo: object) -> bool`.

- [ ] 작성자와 분리된 호출에서 검토자가 실제 원문 위치를 다시 읽는다. 입력에는 결론만 주지 않고 해당 문단·표·각주와 자료 버전을 제공한다.
- [ ] 소득/가격·날짜·규제·금액 계산은 코드 검증을 필수 통과 조건으로 둔다. 모델 두 번의 동의만으로 승인하지 않는다.
- [ ] 반려는 필드·초안 값·원문 위치·확인 값·통과 조건을 저장한다. 두 차례 수정 후 실패하면 보류하고 새 근거가 들어왔을 때만 재개한다.
- [ ] 핵심 원문 누락이면 비공개 보류한다. 핵심 사실은 확인됐으나 시세 비교만 부족하면 `판단 근거 부족`으로 승인할 수 있다.
- [ ] 최신 자료 버전·분석본·승인본이 일치할 때만 영속 저장소의 조건부 갱신으로 게시한다.
- [ ] 반복 오류, 수정 횟수 리셋, 중복 승인, 승인 도중 정정 도착 테스트를 작성한다.
- [ ] `uv run pytest test_notice_publication.py test_notice_registry.py -q` 통과 후 변경 기록을 남긴다.

### Task 10: 제품 화면과 운영 상태 연결

**파일:** 수정 `app.py`, `style.css`, `review_app.py`; 신규 `test_housing_journey.py`.

**입출력:** 승인된 규칙/분석 조회 → 공공임대 비교 카드와 청약 일반 분석 상세.

- [ ] 홈에서 공공임대/분양 청약을 나누고 실제 목록·빈 결과·오류·검토 중 상태를 연결한다. v20의 상태 미리보기는 실제 사용자 화면에서 제거한다.
- [ ] 청약 특별/일반/무순위 카드에 같은 순서로 지역·접수기간을 표시한다. 승인된 분석에만 별점을 표시한다.
- [ ] 상세에 공고 사실, 판단, 가정, 근거, 확인일, 바뀌는 조건을 구분해 표시한다. 관련 원문 쪽으로 연결한다.
- [ ] 공공임대는 사용자 자격 비교를 기본으로 제공한다. 청약은 입력 없이 결론을 읽고 필요할 때 개인 자금/자격 대조를 연다.
- [ ] 운영 화면은 처리 단계·실패 이유·재시도·변경 이력을 제공하며 기본 승인자는 검토 에이전트다.
- [ ] 유형 전환 시 이전 공고의 금액/입력이 남지 않는지, 잘못된 출처 링크가 없는지, 모바일에서 표와 탭이 읽히는지 확인한다.
- [ ] `uv run pytest test_housing_journey.py test_ui_helpers.py -q` 및 실제 앱 사용자 여정 확인 후 변경 기록을 남긴다.

### Task 11: 동기화·정정·재처리

**파일:** 수정 `notice_sync.py`, `quote_source.py`; 신규 `test_notice_revision_flow.py`.

**입출력:** 공고/첨부 변경 → 의존 규칙·현금표·분석 승인 무효화 → 필요한 단계 재처리.

- [ ] 기존 동기화 진입점을 확장한다. 운영 목표는 한국 시각 09:10·13:10·17:10 수집이며 외부 스케줄러 설정은 배포 환경에서 수행한다. `.github`는 수정하지 않는다.
- [ ] 목록이 같아도 공식 첨부 버전을 매 수집 주기에 확인한다. 본문뿐 아니라 가격표·공급목록 변경도 탐지한다.
- [ ] 정정/취소 확인 시 기존 결론을 즉시 숨긴다. 목록 미노출 하나만으로 취소를 확정하지 않는다.
- [ ] 원본·승인 이력은 보존하고 검색용 청크만 비활성화한다. 재실행과 부분 실패를 멱등 처리한다.
- [ ] 정정 후 구버전 부활, 하루 내 첨부만 교체, 일부 지역 수집 실패, 승인 중 갱신 사례를 검사한다.
- [ ] `uv run pytest test_notice_revision_flow.py test_notice_sync.py -q` 통과 후 변경 기록을 남긴다.

### Task 12: 원문 기반 출시 검증

**파일:** 신규 `evaluate_document_conditions.py`, `docs/document-conditions-evaluation.md`; 수정 `data/goldens/`, `README.md`.

**입출력:** 검증 표본·승인 결과 → 필드 정확성/누락/잘못된 승인/보류/처리시간 보고서.

- [ ] 로컬 10개 원문의 자격·금액·예외 정답을 원문 쪽/셀과 함께 작성한다. 기관·유형·표 구조·정정 계열을 기준으로 분리하고 같은 문서의 정정본이 학습/검증 양쪽에 새지 않게 한다.
- [ ] 미지원 유형의 대표 공식 원문을 추가 확보한다. 표본이 없는 유형은 출시 지원 목록에 올리지 않는다.
- [ ] 청약 최소 6개 모집 회차와 스캔·깨진 글꼴·단위 오류 합성 사례로 종단 흐름을 확인한다.
- [ ] 출시 기준: 보유 검증셋에서 핵심 금액·날짜·자격·규제의 잘못된 승인 0건, 공개 사실 근거 연결 100%, 검산 오차 0원, 정정 시 구버전 공개 0건. 보류율과 추출률도 함께 보고해 모두 보류하는 시스템이 통과하지 않도록 지원 유형별 정상 완료 사례를 요구한다.
- [ ] `uv run python evaluate_document_conditions.py --manifest data/goldens/document_manifest.json`과 관련 테스트 묶음을 실행하고 결과를 기록한다. 실제 API 표본 대조와 UI 확인 결과를 구분한다.

## 7. 구현 순서와 완료 판정

작업 1~4가 공통 기반이다. 5~6으로 공공임대의 기존 기능을 안정화하고 7~9로 청약 일반 분석을 완성한다. 10~12에서 통합 화면·정정 대응·출시 검증을 마친다. 각 작업 완료 시 변경 기록과 검증 결과를 남기되 외부 배포나 Git 커밋은 실행 요청 범위에 맞춰 별도로 수행한다.

완성 상태는 “공고가 보인다”에 그치지 않는다. 공공임대는 원문에서 가져온 검증된 기준으로 내 조건의 충족/미충족/미확인을 설명해야 한다. 청약은 개인정보 입력 없이 공고에 대한 통합 결론·자금 시나리오·갈림길을 읽을 수 있고, 운영자 에이전트가 승인한 원문 버전과 동일한 분석만 공개해야 한다.

## 8. 계획 자체 점검

- 기존 코드·10개 PDF·저장된 평가를 읽었으며, 기존 파서를 새로 만드는 것으로 중복 계획하지 않았다.
- 필수 항목 누락·표/각주·2단 편집·OCR·HWP 제한·별첨·정정 관계를 작업 2~5에 배정했다.
- 공공임대 자격 비교와 청약 일반 분석을 구분했고 청약 개인 입력은 선택으로 유지했다.
- 단순 추출과 승인, 승인과 공개 버전 확인을 각각 독립 단계로 두었다.
- 외부 시세·규제·입지 자료가 필요한 부분을 청약홈 API가 모두 제공하는 것처럼 작성하지 않았다.
- 위 다섯 실패 유형에 대응하는 테스트를 각 담당 작업에 포함했다.
- 이번 변경은 구현 계획과 README 이력뿐이다. API 호출·모델 분석·기능 구현·성능 재평가는 실행하지 않았다.
