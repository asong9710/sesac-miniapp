# 전체 추출 후보 추가 검증 결과

6개 공고 PDF의 전체 후보를 원문 표 또는 본문과 대조했다. 진위역은 공급금액 표가 3쪽에 이어지는 구조라, 8쪽 연속 표를 후보 모듈에서 보충해 7~9쪽의 가격 행을 페이지·표 행 위치 기준으로 평가했다. 이어 청약 서비스 문서 준비 단계에도 표 보충을 연결해 기존 규칙 추출기와 검증기가 새 행을 소비하도록 했다.

| 점검 | 결과 |
|---|---:|
| 전체 후보 | 380건 |
| 원문 표 행·본문에 연결 | 380/380건 |
| 기존 정답 기준 결과 | 81/82건 일치 |
| 진위역 확장 정답 | 34/34행, 306/306개 값·회차 확인 |
| 서비스 규칙 검증 | 26개 집계 행, 237/237개 규칙 확인 |
| 확장 정답 밖 미검토 | 청계 공고의 오기 금액 1칸 |

진위역 34개 행은 분양가, 계약금·중도금 6회·잔금, 각 납부 시기, 납부 합계, 원문 페이지와 표 행을 확인했다. 같은 주택형·층이라도 동별 라인에 따라 행과 가격이 다른 경우가 있어 행 위치를 함께 키로 삼았다. 합계는 34/34행에서 분양가와 일치했다.

기존 정답 대조에서 남은 1건(`jinwi-59A-5-8`)은 값 추출 실패가 아니라 비교기의 범위 선택 문제다. 59A 5~9층이 서로 다른 페이지·동 라인에 두 번 나오는데, 비교기가 주택형과 층만으로 첫 행을 골라 2세대 행의 잔금을 1세대 행의 정답과 비교했다. 확장 정답은 두 행을 각 페이지와 표 행 위치로 분리해 모두 통과했다.

청계 공고의 `74,82600`은 원문 오기 칸이므로 `None`·충돌 상태로 유지한다. 인접 금액으로 값을 추산하지 않았다. 따라서 380건 원문 연결 성공은 380건의 사실 정확도를 뜻하지 않으며, 확장 정답을 만들지 않은 다른 청약 표 구조까지 정확하다고 일반화할 수 없다.

진위역 확장 정답은 [JSON](/Users/song-aleum/sesac/sesac-miniapp/data/goldens/jinwi_payment_expansion.json), 결과는 [평가 보고서](/Users/song-aleum/sesac/sesac-miniapp/data/evaluations/jinwi_payment_expansion.json)에 있다. 전체 원문 연결 보고서는 [JSON](/Users/song-aleum/sesac/sesac-miniapp/data/evaluations/condition_candidate_audit.json)이다.

재현 명령:

```bash
PYTHONPATH=. uv run python scripts/evaluate_jinwi_payment_expansion.py
PYTHONPATH=. uv run python scripts/audit_condition_candidates.py
```

서비스 연결 테스트는 실제 진위역 PDF를 임시 SQLite 저장소에 넣고 `subscription_pipeline.verified_documents`부터 기존 납부 규칙 검증까지 실행했다. Solar 초안·검토 에이전트와 DB 공개 승인까지 실행한 테스트는 아니다. 후속 검증은 표 바깥 설명 문장과 동호수·공급 세대 범위 정답을 보강하고, 여러 공고 유형의 이어진 표와 정정공고를 평가하는 것이다.
