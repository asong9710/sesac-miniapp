# 전체 추출 후보 추가 검증 결과

기본 6개 공고 PDF의 후보 380건을 원문 표 또는 본문과 대조했다. 진위역은 공급금액 표가 3쪽에 이어지는 구조라, 8쪽 연속 표를 후보 모듈에서 보충해 7~9쪽의 가격 행을 페이지·표 행 위치 기준으로 평가했다. 이어 청약 서비스 문서 준비 단계에도 표 보충을 연결해 기존 규칙 추출기와 검증기가 새 행을 소비하도록 했다. 아래의 소득표 확장 표본은 별도 평가로 집계한다.

| 점검 | 결과 |
|---|---:|
| 전체 후보 | 380건 |
| 원문 표 행·본문에 연결 | 380/380건 |
| 기존 정답 기준 결과 | 81/82건 일치 |
| 진위역 확장 정답 | 34/34행, 306/306개 값·회차 확인 |
| 서비스 규칙 검증 | 26개 집계 행, 237/237개 규칙 확인 |
| 공공임대 검토 후보 | 신혼·신생아 전세임대Ⅰ 14개 후보를 검토 초안에 전달 |
| 확장 정답 밖 미검토 | 청계 공고의 오기 금액 1칸 |

추가 표본으로 민영 분양 1건과 무순위 1건을 평가했다. 7개 가격 행에서 분양가, 각 납부 금액, 납부 시기, 행 범위를 포함한 42개 사실을 확인했고 42/42개가 정답과 일치했다. 무순위 표의 `74,82600`은 금액 후보를 비워 충돌로 보존하며, 인접 값으로 보정하지 않는 동작도 확인했다. [추가 정답](/Users/song-aleum/sesac/sesac-miniapp/data/goldens/additional_payment_expansion.json)과 [평가 결과](/Users/song-aleum/sesac/sesac-miniapp/data/evaluations/additional_payment_expansion.json)은 재현 가능한 형태로 저장했다.

진위역 34개 행은 분양가, 계약금·중도금 6회·잔금, 각 납부 시기, 납부 합계, 원문 페이지와 표 행을 확인했다. 같은 주택형·층이라도 동별 라인에 따라 행과 가격이 다른 경우가 있어 행 위치를 함께 키로 삼았다. 합계는 34/34행에서 분양가와 일치했다.

기존 정답 대조에서 남은 1건(`jinwi-59A-5-8`)은 값 추출 실패가 아니라 비교기의 범위 선택 문제다. 59A 5~9층이 서로 다른 페이지·동 라인에 두 번 나오는데, 비교기가 주택형과 층만으로 첫 행을 골라 2세대 행의 잔금을 1세대 행의 정답과 비교했다. 확장 정답은 두 행을 각 페이지와 표 행 위치로 분리해 모두 통과했다.

청계 공고의 `74,82600`은 원문 오기 칸이므로 `None`·충돌 상태로 유지한다. 인접 금액으로 값을 추산하지 않았다. 따라서 380건 원문 연결 성공은 380건의 사실 정확도를 뜻하지 않으며, 확장 정답을 만들지 않은 다른 청약 표 구조까지 정확하다고 일반화할 수 없다.

진위역 확장 정답은 [JSON](/Users/song-aleum/sesac/sesac-miniapp/data/goldens/jinwi_payment_expansion.json), 결과는 [평가 보고서](/Users/song-aleum/sesac/sesac-miniapp/data/evaluations/jinwi_payment_expansion.json)에 있다. 전체 원문 연결 보고서는 [JSON](/Users/song-aleum/sesac/sesac-miniapp/data/evaluations/condition_candidate_audit.json)이다.

재현 명령:

```bash
PYTHONPATH=. uv run python scripts/evaluate_jinwi_payment_expansion.py
PYTHONPATH=. uv run python scripts/evaluate_additional_payment_expansion.py
PYTHONPATH=. uv run python scripts/audit_condition_candidates.py
```

## 공공임대 소득표 범위 확장 평가

청년 매입임대·다자녀 전세임대·일반 매입임대 PDF 3건에서 소득 기준 31개와 대상 연결 정답을 만들었다. 가구원 수 머리글의 열 개수를 동적으로 읽고 퍼센트 행의 금액을 같은 순서로 연결한 뒤, 자격 문장에 있는 순위·대상 단서를 소득 기준과 연결했다. 금액·가구원 수·기준 퍼센트·대상 연결·원문 인용이 모두 31/31건 일치했다.

| 공고 유형 | 구조 | 정확히 추출 | 정답 | 원인 |
|---|---|---:|---:|---|
| 청년 매입임대 | 순위별 서술과 `(1인) 금액` 목록 | 4 | 4 | 2·3순위와 본인/본인+부모 합산 범위를 보존 |
| 다자녀 전세임대 | 70% 단일 행, 3~8인 6열 | 6 | 6 | 신생아 2순위와 일반 소득 3순위로 연결 |
| 일반 매입임대 | 50·70·100% × 1~7인 7열 | 21 | 21 | 2순위 일반 50%, 1순위 장애인 70%, 2순위 장애인 100%로 연결 |

문서 안에서 연결을 증명하는 문장을 찾지 못하면 후보에 `scope_review_required`를 남기고 `신청 대상·순위 연결 확인 필요` 예외를 붙인다. 해당 경우는 공공임대 검토 초안에 원문 위치와 함께 전달하며 사용자 판정은 확인 필요로 남긴다. 대상 연결이 확인된 세 평가 공고는 가구원 수·신생아 여부·복지 대상·장애인 여부와 연결해 판정 경로를 만든다. 연결 근거 문장도 후보에 보존하며, 사용자 입력 조건이 없는 특정 경로는 미충족으로 처리하지 않고 해당 없음 또는 확인 필요로 구분한다.

정답은 [JSON](/Users/song-aleum/sesac/sesac-miniapp/data/goldens/income_scope_expansion.json), 결과는 [평가 보고서](/Users/song-aleum/sesac/sesac-miniapp/data/evaluations/income_scope_expansion.json)에 저장했다. 재현 명령:

```bash
PYTHONPATH=. uv run python scripts/evaluate_income_scope_expansion.py
```

서비스 연결 테스트는 실제 진위역 PDF를 임시 SQLite 저장소에 넣고 `subscription_pipeline.verified_documents`부터 기존 납부 규칙 검증까지 실행했다. 같은 PDF로 청약 파이프라인의 승인 결과와 공개 레코드 저장도 확인했으며, 초안 생성기·검토 에이전트 응답은 모의했다. 공공임대는 실제 신혼·신생아 전세임대Ⅰ PDF에서 14개 소득표 후보를 만들고, `rental_pipeline` 검토 초안에 원문 인용·가구 조건·기존 규칙 대조 결과를 전달하는 것까지 확인했다. 새 표 형식 후보는 원문 숫자와 근거를 규칙으로 보존하되, 대상·순위 연결이 풀리기 전에는 충족·미충족 판정으로 사용하지 않는다. 실제 Solar 호출, 청약 API 수집, 외부 저장소 공개는 실행하지 않았다. 후속 검증은 표 바깥 설명 문장과 동호수·공급 세대 범위 정답을 보강하고, 여러 공고 유형의 이어진 표와 정정공고를 평가하는 것이다.
