# 살펴집 API 명세

`main.py`는 공공임대 검색·자격 비교, 주변 환경, 청약 공고와 승인 분석을 제공한다.
app.py를 수정하거나 import하지 않는다. 화면 세션 대신 요청마다 현재 조건 전체를 받는다.
Solar 호출은 기존 `solar.chat`을 사용한다. 사용자 신청 조건과 현금 입력은 저장하지 않는다.
자유 대화와 대화 이력은 이번 API의 입력 항목에 포함하지 않는다.

## 실행과 환경 변수

Python 3.12와 uv를 사용한다. 프로젝트 루트에서 실행한다.

```bash
uv sync --locked
uv run uvicorn main:app --host 127.0.0.1 --port 8000 --reload --no-access-log
```

로컬에서는 main.py 옆 .env를 시작 시 읽으며, 이미 주입된 환경 변수가 우선한다.
`PYTHON_DOTENV_DISABLED=1`이면 비밀 파일을 읽지 않는다. 설정 변경 후 서버를 다시 시작한다.
실제 값은 코드·문서·요청 파일·명령 인자에 기록하지 않는다.

| 환경 변수 | 용도 / 기본값 |
|---|---|
| `SERVICE_API_KEY` | 기능 요청 접근 인증. 충분히 긴 무작위 값을 환경 변수로 설정 |
| `API_URL` | REST Client의 기본 URL. 로컬 직접 실행은 `http://127.0.0.1:8000`, Compose는 `http://127.0.0.1:8002`. 마지막 `/` 제외 |
| `UPSTAGE_API_KEY` | 근거 추출, 청약 분석, 선택한 AI 입지 의견 |
| `MYHOME_API_KEY` | 마이홈·청약홈 API 공통 인증 |
| `KAKAO_MAP_REST_API_KEY` | 선택한 국내 주소·시설 검색. 기존 이름 `KAKAO_REST_API_KEY`도 지원 |
| `RATE_LIMIT_PER_MINUTE` | 인증된 기능 요청 전체의 분당 상한. 기본 30, 1~10000 |
| `MAX_CONCURRENT_REQUESTS` | 동시 기능 요청 상한. 기본 2, 1~16 |
| `HOUSING_PIPELINE_DB_PATH` | 외부 DB가 없을 때 SQLite 경로. 기본 `data/housing_pipeline.sqlite` |
| `SUPABASE_DB_URL` | 선택한 외부 PostgreSQL 저장소. 설정하면 기존 저장소 선택 방식을 따름 |
| `API_LOCAL_PORT` | Compose의 호스트 루프백 포트. 기본 8002 |
| `API_DOMAIN` | HTTPS를 공개할 실제 도메인. 프로토콜·경로 없이 설정 |

지도 화면과 지도 JavaScript 키는 이 API의 실행에 필요하지 않다. 공개 주소 검색 연결이
실패하면 오류를 반환하며, 찾지 못한 시설·환경 값을 추정해서 채우지 않는다.

## 공통 규약

- `GET /health`만 인증 없이 사용할 수 있다. 다른 경로는 `X-API-Key`가 서버 설정과 같아야 한다.
- 서버 키 미설정·공백은 기능 요청을 503으로 차단한다. health는 계속 응답한다.
- POST 본문은 `Content-Type: application/json`이어야 한다. 알 수 없는 필드는 거부한다.
- 본문 상한은 UTF-8 전송 크기 기준 65536바이트다. Content-Length가 없는 본문에도 적용한다.
- 본문 수신 제한 시간은 10초다. 개별 외부 호출은 기존 모듈의 제한 시간을 따른다.
  Solar의 연결 제한은 5초, 읽기 제한은 90초이며, 여러 단계를 거치는 전체 분석은 더 오래 걸릴 수 있다.
- 성공은 `{"data": ...}` 형식이다. health는 `{"status":"ok"}`를 반환한다.
- 오류는 `{"error":{"code":"invalid_input","message":"입력 형식과 허용 범위를 확인해 주세요."}}` 형식이다.
- 검증 오류에 요청 본문을 되돌려 주지 않는다. 응답은 `Cache-Control: no-store`를 사용한다.
- 원시 API 응답·전체 문서 본문·인증값은 공개하지 않는다. 근거의 연락처는 생략한다.
- 날짜는 `YYYY-MM-DD`, 시각과 기준일은 한국 시간이다. 별도 표시한 소득만 만원 단위다.
- 페이지는 1부터, `page_size`는 1~20이며 기본 8이다. 빈 페이지의 `items`는 빈 배열이다.
- `/docs`, `/redoc`, `/openapi.json`은 제공하지 않는다. 이 문서를 API 계약으로 사용한다.

| 상태 | 의미 |
|---|---|
| 400 | 요청 헤더 형식 오류 |
| 401 | 접근 인증 누락·불일치 |
| 404 | 경로 또는 공고를 찾지 못함 |
| 405 | 지원하지 않는 요청 방식 |
| 409 | 현재 승인 규칙·분석이 없거나 비교 중 공고가 변경됨 |
| 413 | 본문 상한 초과 |
| 415 | JSON 이외의 본문 |
| 422 | 필수값·범위·선택지·날짜 오류 또는 위치 확인 불가 |
| 429 | 빈도·동시 실행 상한 초과. `Retry-After` 초 후 재시도 |
| 500 | 내부 처리 실패. 원문 예외는 공개하지 않음 |
| 502 | 외부 서비스 또는 모델 응답 확인 실패 |
| 503 | 인증·기능 설정 누락 또는 저장소 연결 실패 |
| 504 | 본문 수신 또는 외부 호출 시간 초과 |

인증을 먼저 검사한 뒤 빈도·동시 실행·본문 크기·모델 검증을 적용한다.
프록시가 먼저 거부한 요청에는 프록시의 오류 형식이 적용될 수 있다.

## 인증과 실행 제한

정상 인증을 받은 기능 요청은 경로와 관계없이 하나의 60초 이동 구간에서 집계한다.
실행에 진입한 뒤 검증이나 외부 호출에 실패한 요청도 횟수에 포함한다.
동시 실행 상한에 걸린 요청은 대기시키지 않고 429를 반환한다.
검색 요청 하나의 내부 공고 준비는 최대 3개 스레드로 실행될 수 있다.
따라서 동시 기능 요청 2개는 외부 HTTP 호출 2개만을 뜻하지 않는다.
요청 처리가 끝날 때까지 실행 자리를 유지하며, health에는 이 제한을 적용하지 않는다.

제한 상태는 프로세스 메모리에 있고 재시작하면 초기화된다. Uvicorn 작업자와 앱 복제본은
각각 1개로 운영한다. 여러 작업자·복제본으로 늘리려면 공유 저장소 기반 제한으로 먼저 바꿔야 한다.

## GET /health

외부 서비스·DB·모델을 초기화하거나 검사하지 않는 생존 확인이다. 정상 응답은 200이다.
외부 기능의 준비 완료 여부를 뜻하지 않는다.

## POST /api/rentals/search

필수: `regions`와 `profile`. 지역은 서울·경기 중 중복 없이 1~2개다.

`profile`은 아래 항목을 받는다.

| 항목 | 형식 / 범위 |
|---|---|
| `birth` | 필수 생년월일. 1930-01-01부터 오늘까지 |
| `household` | 필수 정수 1~20. 문자열·불리언은 받지 않음 |
| `marriage` | 필수. `미혼`, `결혼 예정`, `7년 이내`, `7년 넘음` |
| `children` | 필수. `없음`, `1명`, `2명 이상` |
| `monthly_income_man` | 필수 정수 0~100000000. 본인 월평균소득, 만원 단위. 0도 정상 입력 |
| `home` | `무주택`, `보유`, `모름`. 기본 `모름` |
| `car` | `없음`, `있음`, `모름`. 기본 `모름` |
| `gender` | `남성`, `여성`, `모름`. 기본 `모름`. 성별 제한 주택에서 미입력은 확인 필요 |
| `national` | `대한민국 국적`, `외국 국적`, `모름`. 기본 `모름` |
| `newborn` | 최근 2년 출산·임신 자녀 여부. 불리언, 기본 false. 자녀 없음과 함께 true를 보낼 수 없음 |
| `priority` | `해당 없음`, `수급자 가구`, `지원대상 한부모 가족`, `차상위계층 가구`, `모름`. 기본 `모름` |
| `registered_district` | 선택. 서울·경기 시·군·구 이름 또는 `서울·경기 밖` |

선택 검색 조건:

| 항목 | 형식 / 범위 |
|---|---|
| `districts` | 선택 지역에 속한 시·군·구 배열, 최대 56개 |
| `query` | 공고명 검색어, 최대 100자. 기본 빈 문자열 |
| `max_deposit_won`, `max_monthly_rent_won` | 0~10조 원 정수 또는 null |
| `min_area_m2` | 0 초과~1000㎡ 또는 null |
| `move_by` | 이번 달 이후 날짜. 해당 월까지 입주 예정인 공고를 비교 |
| `page`, `page_size` | 페이지와 페이지 크기 |

저장소에 최신 목록이 있으면 사용하고, 없으면 마이홈에서 조회한다. 접수 중·예정 공고를
대상으로 하며 상세 정보가 불명확하면 확인 필요로 남긴다. 요청당 공고 최대 100건을
비교하고, 잘렸으면 `issues`에 표시한다. `total`은 실제 비교 범위의 일치 공고 수다.

응답 data: `items`, `total`, `page`, `page_size`, `issues`, `synced_at`, `reference_date`.
각 item은 `notice`(공고 식별자·제목·공식 링크), `houses`(주택·가격·단위),
`review`(상태·요약·판단 근거), `questions`(추가 질문), `source`를 포함한다.
source에는 승인 기준의 `state`, `version`, `evidence_version`, `approval_id`가 있다.
국적 등 미입력 항목을 충족한 것으로 가정하지 않는다.
houses의 각 행에는 주택별 공급 대상·성별·신청 자치구까지 반영한 review가 있다.
item.review는 실제 반환한 주택 중 가장 우선한 주택의 최종 판정이다.

## POST /api/rentals/compare

`notice: {provider, notice_id}`, 검색과 같은 `profile`, 선택 `answers` 객체를 받는다.
식별자는 검색 응답 그대로 사용한다. 공고 ID에 공급기관 접두사가 있으면 함께 보낸다.

answers는 서버가 반환한 questions의 key와 선택지·수치만 받는다. 최대 64개,
질문 키 최대 100자, 문자열 값 최대 1000자다. 금액·수치는 0~1000000000의 정수이며
금액 단위는 질문의 설명을 따른다. 이전 답변을 서버가 기억하지 않으므로 현재 답변 전체를
보내고, 조건이 바뀌면 관련 추가 답변을 함께 갱신한다. 승인 질문이 없으면 임의 키를 적용하지 않는다.

응답 data는 검색 item과 같은 `notice`, `review`, `questions`, `source`다.

## POST /api/notices/quotes

임대 공고의 `{provider, notice_id}`를 받는다. 서버가 확보한 원문만 Solar에 전달하며
제공된 쪽의 원문과 일치하는 인용만 최대 5개 공개한다. 개인정보 신청 조건은 전달하지 않는다.

응답 data: `notice`, `items`(쪽 번호가 포함된 인용 문자열), `method`, `status`.
status는 `verified`, `not_found`, `needs_source` 중 하나다. 원문이 없으면 method는 생략한다.
이 경로는 근거 문장을 찾으며, 새로운 자격 판정이나 청약 분석 승인을 만들지 않는다.

## POST /api/neighborhood/analyze

`address`: 공백 제거 후 1~200자 주소·건물명. `with_ai`: 선택 불리언, 기본 false.
with_ai가 true면 추가 Solar 호출을 사용한다. 주소와 신청 조건은 AI 의견 입력에 넣지 않는다.

응답 data에는 `address`, `point`, `nearby`, `air`, `railway`, `noise`, `checked_at`,
`notes`와 기존 조회 모듈이 제공하는 출처·누락 상태가 포함된다.
nearby는 시설 종류별 최대 30개이며 거리의 단위는 m다. `walk_minutes_estimate`는
분당 80m·50m 기준으로 계산한 최소·최대 분 배열이고 실제 경로 시간이 아니다.
with_ai가 true면 `ai_comment`를 추가한다. 환경 정보의 null·빈 값은 미확인으로 표시한다.

## GET /api/subscriptions

쿼리: 선택 `start`, `end`(공고일 조회 범위), `page`, `page_size`, `within_days`.
공고일은 기본 오늘 이전 90일부터 오늘까지, 최대 366일이다. within_days는 기본 30, 1~366이다.
서울·경기 중 접수 시작일이 오늘부터 within_days 이내인 공급 경로만 제공한다.
이미 접수가 시작된 공급 경로는 이 목록에서 제외한다.

응답 data: `items`, `total`, `page`, `page_size`, `reference_date`.
각 item에는 `house_manage_no`, `pblanc_no`, 공고명, 지역과 `routes`가 있다.

## GET /api/subscriptions/{house_manage_no}/{pblanc_no}/analysis

각 경로 식별자는 숫자 문자열 1~20자리다. 쿼리 `supply`는 `general`(기본),
`special`, `residual`이다. 특별공급은 해당 범위의 별도 검토 승인도 확인한다.

현재 공고 버전·근거 버전·정책 버전과 검토 승인이 맞는 분석만 공개한다.
수집되지 않은 공고는 404, 저장은 되어 있으나 공개할 수 없으면 200과 `analysis: null`을 반환한다.
응답 data: `status`(`published` 또는 `needs_review`), `version`, `analysis`.
analysis에는 결론·요약·원문 근거·검증된 facts·분석 맥락이 포함되며 사용자 신청 자격이나 당첨을 보장하지 않는다.
정정 사실이 저장소에 반영되면 이전 승인 결과는 숨겨진다. 새 정정 공지를 실시간으로 감시하는 API는 아니다.

## POST /api/subscriptions/analyze

본문: `house_manage_no`, `pblanc_no`, 선택 `supply`. 최근 1년의 공식 서울·경기
공고 목록에서 식별자를 확인한 뒤 기존 원문 수집·분석·독립 검토 절차를 실행한다.
사용자가 원문 URL·문서·승인 여부·모델 파라미터를 직접 주입할 수 없다.

응답 data는 승인 분석 조회와 같으며 `processing_status`를 추가한다.
실행이 끝나도 근거가 부족하거나 검토가 보류되면 analysis는 null이다.
오래 걸릴 수 있는 동기 요청이며, 재시도 시 기존 파이프라인의 작업 소유권과 버전 검증을 따른다.

## POST /api/subscriptions/compare-cash

본문: 청약 식별자·선택 supply, `unit_scope`, `route`, `available_cash_won`.
주택형과 경로는 승인 analysis의 `facts.unit_plans`에서 그대로 선택한다.
선택 `loan_executions`, `existing_loan_repayments`는 각각 최대 50개의
`{date, amount_won}` 배열이다. 모든 금액은 0~10조 원 정수다.

납부금과 필수 비용은 서버의 검증된 납부표를 사용한다. 계산 불가한 날짜 구간은 추정하지 않는다.
응답 data: `unit_scope`, `route`, `version`, `calculation`, `shortfall_won`, `notes`.
일별 최대 필요 현금을 구할 수 없으면 shortfall_won도 null이다.
대출 입력은 사용자의 가정이며 실제 실행 가능 여부·개인 자격은 별도 확인이 필요하다.

## requests.http 사용

VS Code REST Client 확장이 `{{$dotenv API_URL}}`과 `{{$dotenv SERVICE_API_KEY}}`를
실행 시 같은 폴더의 .env에서 읽는다. 서버는 API_URL을 인증이나 내부 외부 호출 주소로 사용하지 않는다.
주소를 먼저 확인한 뒤 요청을 실행한다. 참조하는 목록이 비었거나 분석이 null이면 후속 요청을 실행하지 않는다.
근거 추출·AI 의견·청약 분석에는 외부 호출 비용이 발생할 수 있다.

## Docker와 영속 저장

Docker Compose 2.30 이상을 사용한다(`env_file.format: raw` 지원 필요).
컨테이너는 작업자 1개, 일반 사용자로 실행한다.

```bash
docker compose up -d --build
docker compose logs --tail 50 app
```

로컬 바인딩은 `127.0.0.1:8002`다. API_URL은 접속 방식에 맞게 환경에서 설정한다.
`app_data`는 `/app/data`에 연결해 SQLite DB·원문/승인 기록·검색 인덱스를 유지한다.
새 볼륨에는 이미지의 공개 초기 자료가 복사되지만, 기존 볼륨의 자료는 이미지 갱신으로 자동 교체되지 않는다.
`model_cache`는 임베딩 모델 캐시를 보관한다. 첫 검색에 모델 다운로드와 추가 메모리가 필요할 수 있다.
이미지에는 비밀 파일과 로컬 DB 사본을 넣지 않는다. 승인 분석을 사전에 싣지 않으며 빈 저장소로도 시작한다.
스캔 문서에 필요한 한국어 OCR 엔진이 없으면 기존 모듈이 needs_ocr로 보류한다.

일반적인 컨테이너 재생성은 볼륨을 유지한다. `docker compose down -v`는 저장 데이터를
삭제하므로 사용하지 않는다. SQLite 파일 하나만 실행 중 복사하지 말고 앱을 정지한 뒤
데이터 볼륨 전체를 백업한다. 백업은 저장소 밖의 접근이 제한된 경로에 보관한다.

```bash
docker compose stop app
docker compose run --rm --no-deps --user root --entrypoint tar app -czf - -C /app/data . > ../housing-data-backup.tar.gz
docker compose start app
```

복구는 앱을 정지하고 대상 볼륨의 기존 자료를 별도로 보관한 상태에서 진행한다.
검증한 백업을 `/app/data`에 풀고 실행 사용자 UID 10001의 쓰기 권한을 확인한 뒤 재시작한다.
외부 PostgreSQL을 사용하면 공식 원문·분석 DB 백업은 해당 DB의 백업 기능으로 따로 수행한다.

## HTTPS와 브라우저 연동

공개 도메인의 DNS를 서버로 연결하고 외부 80/443 포트를 준비한 뒤 API_DOMAIN을 설정한다.

```bash
docker compose --profile https up -d --build
```

Caddy가 인증서를 발급하고 HTTP를 HTTPS로 전환한다. 인증서와 설정 상태는
`caddy_data`, `caddy_config` 볼륨으로 보존한다. 실제 공개 도메인 없이 실행하는 로컬 구성은
공인 인증서 검증을 대신하지 않는다. 기존 프록시가 80/443을 쓰는 서버에서는 포트를 중복 점유하지 말고
기존 HTTPS 프록시를 루프백 API 포트에 연결한다.

브라우저 연동은 `브라우저 → 사용자 인증이 있는 웹 백엔드 → HTTPS API` 구조다.
서비스 공용 키는 웹 백엔드의 환경 변수에 보관한다. 브라우저 번들·localStorage·URL에 넣지 않는다.
웹 백엔드는 사용자 인증·권한 확인 후 허용한 기능과 입력만 API에 전달해야 한다.
이번 구현은 API와 HTTPS 프록시이며, 웹 백엔드의 사용자 인증은 별도로 연결한다.
API는 CORS를 열지 않고 임의 Origin을 허용하지 않는다. CORS 자체를 접근 인증으로 사용하지 않는다.

## 검증

```bash
PYTHON_DOTENV_DISABLED=1 uv run python -m pytest -q test_main.py
```

테스트는 임시 DB와 생성한 모의 인증값을 사용하고, 실제 외부 API 연결을 차단한다.
인증·입력 오류의 호출 차단, 요청 크기, 빈도·동시 실행, 오류 후 슬롯 해제,
프로필 격리, 정정 시 이전 분석 숨김과 검증된 납부금의 현금 계산을 확인한다.

문서 참조: [REST Client](https://github.com/huachao/vscode-restclient#system-variables),
[Caddy HTTPS](https://caddyserver.com/docs/automatic-https),
[FastAPI 동기 호출](https://fastapi.tiangolo.com/async/).
