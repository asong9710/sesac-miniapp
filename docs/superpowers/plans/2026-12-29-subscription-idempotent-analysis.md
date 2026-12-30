# 청약 분석 멱등성 및 근거 검색 개선 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task by task.

**Goal:** 같은 공고 버전의 분석·검토를 되풀이하지 않고, 정정되거나 검증 보류된 공고만 정확한 원문 근거와 함께 다시 처리한다.

**Architecture:** 청약 API 목록 동기화와 공식 원문 해시를 분석 캐시의 입력 버전으로 삼는다. 이미 공개된 동일 버전 결과는 저장된 결과를 반환하고, 입력 해시·스키마·분석 프롬프트·검증기 버전이 바뀐 경우에만 기존 파이프라인을 재실행한다. 보류 공고는 사유와 원문 상태를 기록해 같은 실패를 매 실행마다 반복하지 않으며 새 PDF나 명시적 재시도 때 다시 처리한다. 임베딩은 필요한 페이지·표 후보를 찾는 단계에 한해 실험하고, 표 셀과 값의 정확성은 구조화 추출 및 원문 대조로 판정한다.

**Tech Stack:** Python, 기존 `notice_sync.py` / `subscription_pipeline.py` / `notice_repository.py` 흐름, SQLite·기존 저장소 인터페이스, 기존 PDF 추출기 `pdfplumber`, pytest. GitHub Actions 설정은 변경하지 않는다.

## 현재 관찰된 기준선

- `notice_sync.py`는 청약 동기화를 예약 실행 진입점에 연결하고, `subscription_pipeline.py`는 공고별 처리를 수행한다.
- 청약 문서 처리 버전과 규칙 스키마 버전이 있으나, 공개 결과·원문 해시·외부 분석 입력이 동일한 경우 전체 공고별 처리를 생략한다는 보장은 아직 명시되지 않았다.
- 표가 있는 PDF에 이미 설치된 `pdfplumber`의 텍스트 정렬 기반 분할을 적용했다. 실제 ApplyHome 첨부 PDF에서 표를 추출해 납부 금액 310개 규칙의 행·값 검증이 통과했다.
- 임베딩 검색은 표의 숫자/열 관계를 증명하지 않는다. 표 유형·층·금액·납부 열은 지금처럼 구조적으로 추출하고 정확히 검증해야 한다.

## 구현 작업

### 1. 처리 입력 버전과 재사용 판정의 단일 계약을 만든다

**수정 파일:** `subscription_pipeline.py`, `notice_processing.py`, `notice_repository.py`, 필요 시 `notice_contracts.py` 및 대응 테스트.

- 공고 식별자와 아래 값을 결합한 `analysis_input_fingerprint`를 만든다: 청약 API 주요 사실, 공식 첨부 PDF SHA-256, 문서 처리 버전, 조건 스키마 버전, 프롬프트 해시, 검증기 버전.
- 저장된 공개 결과의 fingerprint가 현재 fingerprint와 같고 상태가 공개 완료이면 초안 생성·LLM·시장/입지 추가 조회·검토 에이전트 호출 없이 저장 결과를 반환한다.
- 공개 전에 필요한 API 사실의 변경도 fingerprint에 포함해 PDF가 같아도 분석을 재실행한다.
- 캐시 hit/miss 및 재사용 사유를 구조화된 처리 결과에 포함한다. 공고별 한 요청 안에서의 메모리 캐시는 저장 결과 재사용과 구분한다.
- 테스트는 mock repository와 mock 외부 호출로 구성하고 네트워크나 키를 요구하지 않는다.

**확인 명령:**

```bash
uv run pytest -o addopts= -q --tb=short test_subscription_pipeline.py test_notice_repository.py test_pipeline_consolidation.py
```

### 2. 검토 보류 결과에 근거 기반 재시도 정책을 둔다

**수정 파일:** `subscription_pipeline.py`, `notice_processing.py`, `notice_repository.py`, `subscription_view.py` 및 대응 테스트.

- 보류 사유, 마지막 처리 fingerprint, 원문 수집 상태, 마지막 시도 시각, 재시도 가능 조건을 저장한다.
- 동일 fingerprint에 같은 원문이 존재하고 이전 보류 사유가 미해결이면 예약 실행에서 LLM을 다시 호출하지 않고 기존 보류 결과를 유지한다.
- PDF 해시, API 사실, 파서·스키마·프롬프트·검증 버전이 바뀌거나 운영자가 명시적으로 재시도할 때 재처리한다.
- 사용자 화면에는 “공개 완료”, “새 자료 확인 대기”, “재검토 가능”을 구분하고 재시도 시 공고·원문 버전을 표시한다.
- 원문 다운로드 실패와 다운로드 성공 후 인용 검증 실패를 서로 다른 상태로 남긴다.

**확인 명령:**

```bash
uv run pytest -o addopts= -q --tb=short test_subscription_pipeline.py test_notice_revision_flow.py test_subscription_analysis.py
```

### 3. 예약 동기화가 멱등하게 끝났는지 요약한다

**수정 파일:** `notice_sync.py`, `subscription_pipeline.py` 및 `test_notice_sync.py` / 파이프라인 테스트. `.github` 파일은 수정하지 않는다.

- 한 실행의 결과를 신규 분석, 공개 결과 재사용, 보류 재사용, 재시도, 실패로 집계한다.
- 로그에는 공고 식별자, 상태, fingerprint 축약값, 건너뛴 이유, 소요 시간을 남기되 키나 개인정보는 출력하지 않는다.
- API 목록 동기화 실패는 분석 건너뛰기와 구분해 실행 결과에 표시한다.
- 동일 목록을 연속 동기화했을 때 두 번째 실행은 공개 공고에 대한 LLM과 리뷰 호출이 0회인지 검증한다.

**확인 명령:**

```bash
uv run pytest -o addopts= -q --tb=short test_notice_sync.py test_subscription_pipeline.py
```

### 4. 임베딩 근거 검색은 정확도 평가 후 선택적으로 적용한다

**수정 파일:** 먼저 `docs/document-conditions-evaluation.json` 또는 새 고정 평가 fixture와 `evaluate_document_conditions.py` / `test_evaluate_document_conditions.py`만 추가한다. 평가가 기존 검색 대비 이득을 보일 때만 현재 문서 파이프라인 모듈 및 `requirements.md`를 수정한다. `.github` workflow는 건드리지 않는다.

- 기존 정답 문서에서 필수 조건, 납부 표, 규제 요약의 정답 페이지/청크를 작은 고정 평가셋으로 만든다.
- 키워드·표 구조 후보 검색과 임베딩 검색의 정답 페이지 재현율, 잘못된 표 후보 수, 호출 시간 및 비용을 같은 fixture로 비교한다.
- 임베딩은 후보 페이지/청크 순위에만 사용한다. PDF의 실제 표 행을 읽은 뒤 주택형·층·열·금액·날짜의 조합을 원문과 검증하는 현 규칙을 대체하지 않는다.
- 오프라인 평가에서 의미 있는 개선과 반복 가능한 결과가 나오기 전에는 새 임베딩 패키지와 외부 벡터 서비스 의존성을 추가하지 않는다.

**확인 명령:**

```bash
uv run pytest -o addopts= -q --tb=short test_evaluate_document_conditions.py test_notice_conditions.py
```

### 5. 회귀 및 앱 QA

- 처리 버전·API 사실·원문 해시 각각의 변화가 재실행을 유발하는지 검사한다.
- 같은 fingerprint의 공개 결과가 저장된 결과를 반환하고 외부 호출을 하지 않는지 검사한다.
- 보류 결과는 같은 자료에서 재호출하지 않고, 새 자료/버전 및 명시적 재시도에서는 다시 처리하는지 검사한다.
- 납부 표 테스트는 열 수, 병합 셀, 중복 동·호, 여러 층 범위, 총액 합계 불일치, 날짜 누락 사례를 포함한다.
- 기본 회귀 명령은 `uv run pytest -o addopts= -q --tb=short`로 실행한다. 앱 브라우저 QA와 실제 예약 실행 확인은 로컬 화면 및 사용 가능한 Actions 실행 기록의 범위를 분리해 기록한다.

## 전체 검토

- 같은 PDF여도 API 사실이 달라지면 재검토한다.
- 공개 완료 결과를 재사용해도 현재 공고 목록의 최신성 확인은 유지한다.
- 보류 사유가 영구 캐시처럼 굳지 않도록 버전 변경과 명시적 재시도 경로를 둔다.
- 임베딩 점수만으로 금액·규제·납부 일정을 승인하지 않는다.
- 개인 정보와 인증값은 fingerprint 입력, 로그, 평가 fixture에 넣지 않는다.
- 예약 실행은 기존 진입점에서 이어가며 `.github` 변경 없이 테스트한다.
