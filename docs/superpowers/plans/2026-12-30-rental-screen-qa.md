# 실제 공고 임대 화면 QA 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking. 사용자가 직접 순차 구현과 QA 실행을 요청했다.

**Goal:** 실제 공고 두 건의 과거 승인 규칙과 다섯 정답 프로필로 앱 입력·판정·인용을 재현한다.
**Architecture:** QA 저장소를 읽기 전용으로 로드해 승인 ID·묶음·PDF 해시·인용을 검증한다. 별도 QA 실행기가 실제 app.py를 실행하며 과거 정책임을 알리고, 운영 정책과 승인을 변경하지 않는다.
**Tech Stack:** Python, Streamlit, SQLite, 기존 결정적 임대 평가기.
**Spec:** `2026-12-30-rental-production-readiness.md` Task 3의 미완료 화면 QA.

## Global Constraints

- .env와 .github는 열거나 고치지 않는다. 원문과 승인 DB는 읽기 전용이다.
- 과거 승인을 현재 정책 승인으로 승격하지 않는다. QA 화면에 과거 승인 재현임을 표시한다.
- 금액·쪽·인용을 원문과 대조한다. 운영 수집·공개와 신규 모델 호출은 수행하지 않는다.
- README에 요청 이력 한 줄을 추가한다. 기존 작업 변경은 보존한다.

## Review Focus

- 승인 ID 또는 묶음 불일치: QA 로드를 거부한다.
- 과거 정책 재사용: 서비스 dispatch는 pending을 유지한다.
- 금액 수정·삭제: 값과 기준이 갱신되고 미입력은 확인 필요다.
- 자녀·맞벌이 변경: 실제 표의 해당 한도를 사용한다.
- 화면 재비교: Solar 호출 0회를 계측한다.

### Task 1: 읽기 전용 실제 승인 자료 로더

**Files:** 신규 `scripts/rental_screen_qa_data.py`, `test_rental_screen_qa.py`.
**Interfaces:** `load_source(folder, source_id)` → snapshot, pages, title, audit; `qa_case(name)` → source_id, profile.
- [x] 승인 DB의 활성 포인터·review·묶음·PDF 해시와 validate_rules/coverage를 대조한다.
- [x] 일반2순위·신혼II2순위·맞벌이·자산완화·미입력 프로필을 기존 정답에서 선택한다.
- [x] 손상 승인 거부와 읽기 전용성, 다섯 프로필 판정을 테스트한다.

### Task 2: 실제 앱 화면 재현기

**Files:** 신규 `scripts/qa_rental_screen.py`.
**Interfaces:** `uv run streamlit run scripts/qa_rental_screen.py --server.port 8765`.
- [x] QA 전용 사례 선택기와 과거 정책 안내를 표시하고 실제 app.py의 상세 화면을 연다.
- [x] 실제 원문·승인 규칙을 주입하고 UI 재비교의 모델 호출을 계측·차단한다.
- [x] 브라우저에서 다섯 사례의 입력 수정·판정·한도·쪽수와 인용을 확인한다.

### Task 3: 결과 기록

**Files:** 신규 `docs/rental-screen-qa.md`; 수정 README 및 본 계획.
- [x] 지정 회귀와 브라우저 관찰 결과·실제 적용 한계를 기록한다.
- [x] 독립 최종 검토 후 중요한 결함을 수정한다.

## 실행 결과와 결정

- 관련 검사 32건 통과(47.81초), 실제 브라우저 5사례 재비교 완료, 모델 호출 0회. 상세 기록: `docs/rental-screen-qa.md`.
- Ruling: 과거 rental-12 승인으로 화면을 검증하되 현재 정책 승인을 생성하지 않는다. 현재 dispatch pending 유지 검사를 별도로 통과했다. 현재 정책 재승인·운영 공개는 후속 실행이 필요하다.
- QA에서 발견한 실패 경로 설명 오류를 결과 어댑터에서 수정했다. 미선택 복지 1순위 대신 적용 가능한 소득·자산 실패를 표시한다. 회귀 테스트 RED→GREEN 및 브라우저 재확인 완료.
- 독립 최종 검토의 중요 지적 3건(모델 계측 수명, 승인 payload 식별자, 저장소 격리)을 모두 수정하고 회귀 검사했다.
