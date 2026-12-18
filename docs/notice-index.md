# 공고 원문 색인 사용법

2025년 서울 3차 정정공고·경기남부 4차와 2026년 서울 4차 신규 공고·경기남부 3차 원본·정정본, 총 5개 PDF 버전을 색인했다. 공식 PDF 원본은 `data/notice_sources/`에 SHA-256 파일명으로 저장하고, 검색용 본문과 표는 `data/notice_index.json`에 저장한다.

## 실행

저장한 원문에서 색인을 다시 만들려면 다음 명령을 실행한다. 원문 파일이 없으면 공식 LH 첨부파일을 내려받고 정답표의 해시와 대조한다.

```sh
uv run python notice_index.py build
```

공고별 소득 기준을 검색한다. 검색어는 띄어쓰기로 구분하며, 모든 검색어를 포함하는 결과를 반환한다.

```sh
uv run python notice_index.py search "2순위 소득" --notice seoul --limit 1 --context 0
uv run python notice_index.py search "3순위 자산" --notice gyeonggi --limit 1 --context 0
uv run python notice_index.py search "2순위 4,576,036원" --notice gyeonggi_2026_3_corrected --limit 1 --context 0
uv run python notice_index.py search "자동차 보조금" --notice seoul --limit 1
```

`--notice`에는 `seoul`, `gyeonggi`, `seoul_2026_4`, `gyeonggi_2026_3_original`, `gyeonggi_2026_3_corrected` 또는 LH 공고 ID를 쓴다. 생략하면 다섯 버전을 검색한다. 검색 결과는 제목·본문 문단·표 중 하나의 요소다. 연속 표는 `--context 0`에서도 전체가 반환된다. `--context`의 기본값은 1로, 결과가 속한 부모 쪽과 앞뒤 인쇄 쪽을 함께 출력한다. CLI는 연락처를 생략해 표시하며 저장된 원문은 보존한다.

이미 받은 파일을 쓰려면 위 다섯 공고 키 이름의 PDF가 있는 폴더를 지정한다.

```sh
uv run python notice_index.py build --pdf-dir /원문/폴더
```

## 데이터 구조

| 필드 | 저장 내용 |
|---|---|
| `schema_version` | 요소 단위 형식 버전 2 |
| 공고 메타데이터 | 공고 ID, 제목, 공고일, PDF 파일 ID, 원문 URL, SHA-256, 로컬 PDF 경로 |
| `documents[].pages` | 인쇄 쪽별 전체 원문을 담은 부모 문맥 |
| `documents[].chunks` | 제목·문단·표를 독립된 검색 단위로 저장한 배열 |
| `kind` | `heading`, `paragraph`, `table` |
| `heading` | 해당 요소의 제목 문맥과 제목의 원문 위치 |
| `sources` | 요소를 구성하는 각 부분의 PDF 파일 쪽·인쇄 쪽·영역·좌표·원문 링크 |
| `pdf_page`, `printed_page` | 요소 첫 부분의 파일 쪽과 인쇄 쪽. 연속 표의 전체 쪽 목록은 `sources` 사용 |
| `side`, `bbox` | 전체·왼쪽·오른쪽 영역과 원본 PDF 좌표. 좌표는 왼쪽 위 기준 포인트 단위 |
| `text` | 해당 요소의 본문. 표는 모든 이어진 부분과 연결된 각주를 포함 |
| `tables` | 한 표를 구성하는 원래 쪽별 조각. 각 조각의 본문·머리글·행·셀·좌표를 보존 |
| `tables[].row_bboxes`, `tables[].cell_bboxes` | 원래 행과 셀의 좌표. 같은 조각의 쪽 정보와 함께 사용 |
| `tables[].nested_tables` | 바깥 표 안에 포함된 작은 표의 배열과 좌표 |
| `footnotes` | 표 아래 각주의 본문과 원래 쪽·좌표·링크 |
| `previous_id`, `next_id` | 같은 공고 버전의 앞뒤 요소. 부모 `pages`에서는 앞뒤 인쇄 쪽 |
| `search_text` | 검색용으로 제목 문맥과 요소 본문을 정규화한 문자열 |

표 배열의 `null`은 추출기가 인식한 셀 부재를 그대로 보존한다. 선이 불완전하거나 병합된 셀의 내용은 같은 조각의 전체 `text`에서도 확인할 수 있다. 쪽 경계의 반복 머리글과 잘린 행은 원래 조각별 행·셀 배열을 유지하며, 검색할 때는 모든 조각을 포함한 하나의 표 청크를 반환한다.

본문은 제목, 글머리표와 문단 간격을 기준으로 나눈다. 표 뒤에 바로 이어지는 각주를 표에 연결하고 다음 절의 제목은 새 요소로 유지한다. 같은 표 안에 검색어가 모여 있으면 우선순위를 높인다.

연속 표는 같은 버전의 인접 인쇄 쪽에서 앞 표가 쪽 하단까지 이어지고 다음 표가 상단에서 시작하는지 확인한다. 반복 머리글의 의미 있는 열 이름과 표 폭도 대조하며, 사이에 다른 본문·제목·각주가 있으면 병합하지 않는다. 여러 쪽에 걸친 표는 이어서 하나의 청크로 묶는다.

Python에서는 `notice_index.search_index(query, notice, limit, context)`를 호출한다. 반환값은 결과 목록이며 각 항목에 공고 ID·해시·요소 `chunk`·부모 및 인접 쪽 `context`가 있다. `local_pdf`는 색인 파일이 있는 폴더 기준 상대경로다. 버전 1 색인을 읽으면 저장된 원문의 해시를 확인하고 메모리에서 버전 2로 다시 추출한다. `build` 명령은 파일도 버전 2로 갱신한다.

## 소득·자산 기준 구조화

다음 명령은 각 PDF 버전의 2·3순위 소득·자산 기준표를 검색해 40개 기준을 `data/notice_rules.json`에 저장한다.

```sh
uv run python notice_rules.py
```

각 기준은 공고 ID·PDF 해시·순위·항목·원 단위 상한·`<=` 연산자를 갖는다. 소득 기준의 `subjects`는 본인과 검증 대상 부모 또는 본인이며, `verified_people`은 표에 적힌 1·2·3인 인원이다. 자산 기준표는 인원별 금액을 제시하지 않으므로 자산 기준의 `subjects`와 `verified_people`은 `null`이다. 자산 평가 대상을 확정할 때는 해당 공고의 입주순위와 검증 대상 부모 범위를 별도로 확인한다.

각 기준의 `source`는 검색된 표 청크 ID, 원문 행·열 번호와 이름, 셀 원문, 셀·행·표 좌표, PDF 파일·인쇄 쪽 번호와 공식 링크를 담는다. 표에서 머리글, 순위 행, 적용 대상·인원, 금액 단위 및 `이하`를 하나로 확인하지 못하면 출력을 갱신하지 않고 실패한다. 표에 연결된 각주는 `footnotes`에 원래 위치와 함께 담는다. 생성 과정은 생성형 모델을 호출하지 않는다.

```sh
uv run python -m unittest test_notice_rules -v
```

## 확인한 결과와 범위

- 5개 PDF의 부모 문맥 132개와 요소 청크 1,044개를 저장했다. 2025년 서울 199개·경기남부 209개, 2026년 서울 214개·경기남부 원본과 정정본 각각 211개다.
- 표 청크 206개 중 15개가 연속 표다. 2025년 서울은 인쇄 9~11쪽, 14~16쪽, 16~18쪽이며 2025년 경기남부는 인쇄 11~13쪽, 16~17쪽, 18~20쪽이다.
- 경기남부 소득·자산 기준은 PDF 2쪽 오른쪽, 인쇄 4쪽의 표 청크로 반환된다. 마지막 PDF 14쪽은 단면이다. 기존 좌우 분리 오류를 수정해 전체 영역과 인쇄 27쪽을 보존했다.
- 인쇄 쪽 번호가 확인되지 않은 영역은 서울 PDF 22쪽과 경기남부 PDF 12쪽 오른쪽이다. 번호를 추정해서 채우지 않았다.
- 2025·2026년 소득 정답 20건과 자산 정답 20건, 각주 위치, 연속 표, 다른 표와의 오병합 방지, 원문 문자 보존, 단면 예외, 구버전 변환과 공고 간 격리를 검사한다.
- 경기남부 2026년 원본과 정정본은 서로 다른 공고 ID·PDF 해시로 저장한다. 공식 상세의 정정 관계와 PDF 본문을 대조한 결과, 자격 기준표는 같고 공급 내용은 달라졌다. 원본은 검색·감사에 보존하되 자격 비교에는 정정본만 쓴다. [2026년 소득 정답표](lh-youth-2026-income-ground-truth.md)와 [자산 정답표](lh-youth-2026-asset-ground-truth.md)에 근거가 있다.
- 고정한 다섯 PDF 버전 밖의 새 공고는 배치와 표 구조를 검증한 뒤 추가한다.
- 자연어 질의 해석, 의미 검색, OCR은 후속 구축 범위다.

## 자격 비교 연결

앱은 LH 공식 공고 상세의 `panId`, 모집공고 PDF의 `fileid`, 내려받은 PDF의 SHA-256을 함께 대조한다. 세 값이 검증된 버전과 일치하면 `data/notice_rules.json`의 해당 공고 8개 기준을 자격 비교에 넣는다. 저장된 기준의 순위·행·열, `이하`, 금액, 각주가 어긋나거나 PDF 버전이 달라지면 자동 판단을 중단한다. 정정으로 대체된 경기남부 2026년 원본도 자동 판단하지 않고 정정공고 링크를 안내한다.

비교 화면은 기준표의 PDF 파일 쪽과 인쇄 쪽을 각각 표시하고 공식 PDF의 해당 쪽으로 연결한다. 2순위 부모 검증 대상 범위는 이번 표에서 확정하지 않았으므로 추가 확인으로 남긴다. 월평균소득의 검증 인원은 입주 가구원 수가 아니라 본인과 검증 대상 부모의 합산 인원으로 받는다.

```sh
uv run python -m unittest -q test_verified_eligibility test_notice_rules test_notice_index
```

검증 명령은 다음과 같다.

```sh
uv run python -m unittest test_notice_index -v
```

## 통합 평가

`uv run python evaluate_notice_pipeline.py`를 실행하면 실제 다섯 PDF의 해시를 확인하고, 저장된 색인에서 표를 다시 검색·구조화해 정답표 40건 및 자격 비교 경계값과 대조한다. 결과는 [평가 보고서](notice-evaluation.md)와 `data/notice_evaluation.json`에 기록한다. 원본·정정본이 섞이거나 PDF 버전과 공고 ID가 다를 때 자동 판단이 중단되는지도 검사한다.
