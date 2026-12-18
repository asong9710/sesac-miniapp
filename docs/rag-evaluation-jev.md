# 공고 RAG 평가 (DeepEval · RAGAS 6지표)

검토를 마친 골든 10개에 공고 RAG(Chroma 의미 검색 상위 4개 청크 + Solar 답변, 골든의 공고 안에서 검색)로 답하게 하고, DeepEval 지표 6개로 쟀다. 평가 방식: Jev(System One), 판정: jev (TypeSafe AI). 통과 기준 0.5.

> 평가 방식이 다른 결과(Jev ↔ 판사 모델)와는 점수를 견주지 않는다.

## 지표별 평균

| 지표 | DeepEval | 평균 | 통과 |
|---|---|---:|---:|
| 충실도 | Faithfulness | 0.843 | 10/10 |
| 답변 관련성 | AnswerRelevancy | 0.81 | 10/10 |
| 근거 정밀도 | ContextualPrecision | 0.717 | 9/10 |
| 근거 재현율 | ContextualRecall | 0.876 | 10/10 |
| 근거 관련성 | ContextualRelevancy | 0.227 | 0/10 |
| 답 정확도 | JevEval(답 정확도) | 0.822 | 10/10 |

## 문항별 점수

| 번호 | 유형 | 충실도 | 답변 관련성 | 근거 정밀도 | 근거 재현율 | 근거 관련성 | 답 정확도 |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | 금액·수치 | 0.83 | 0.84 | 0.75 | 0.91 | 0.21 | 0.76 |
| 2 | 금액·수치 | 0.91 | 0.86 | 0.79 | 0.91 | 0.21 | 0.64 |
| 3 | 자격 조건 (답 없음) | 0.79 | 0.77 | 0.71 | 0.83 | 0.26 | 0.92 |
| 4 | 자격 조건 | 0.64 | 0.80 | 0.66 | 0.86 | 0.31 | 0.69 |
| 5 | 일정·절차 | 0.97 | 0.84 | 0.84 | 0.93 | 0.12 | 0.79 |
| 6 | 일정·절차 | 0.94 | 0.84 | 0.75 | 0.94 | 0.27 | 0.89 |
| 7 | 제출서류 | 0.87 | 0.78 | 0.44 | 0.84 | 0.31 | 0.81 |
| 8 | 제출서류 | 0.85 | 0.70 | 0.68 | 0.90 | 0.18 | 0.89 |
| 9 | 비교 | 0.88 | 0.87 | 0.83 | 0.90 | 0.12 | 0.90 |
| 10 | 비교 | 0.74 | 0.80 | 0.72 | 0.74 | 0.29 | 0.92 |

## 문항별 답과 판정 이유

### 1. [금액·수치] 2순위 신청 시 1인 가구 월평균소득 기준액은 얼마인가요?

- 정답: 2순위의 경우 본인과 부모의 월평균소득이 전년도 도시근로자 가구원수별 가구당 월평균소득의 100% 이하이며, 1인 가구 기준액은 4,317,797원입니다. 이는 1인가구에 20%p 가산을 적용한 금액입니다.
- RAG 답: 2순위 신청 시 1인 가구 월평균소득 기준액은 4,317,797원입니다. 이는 전년도 도시근로자 가구원수별 가구당 월평균소득의 100% 기준이며, 1인가구는 20%p 가산 적용한 금액입니다.
- 근거 청크: #12 주자격 및 입주자 선정기준 > 소득·자산 기준 (0.6219), #11 준 > 입주순위 (신청 후 순위변경은 불가함) (0.5927), #15  > 동일 순위 내 경합 시 우선순위 결정방법 (0.5675), #13 격 및 입주자 선정기준 > 소득·자산 산정방법 (0.4942)

- **충실도 0.83**: Decided by jev (TypeSafe AI), minimum confidence 0.60.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> likely holds (P(yes)=0.80, confidence=0.60, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> likely holds (P(yes)=0.81, confidence=0.62)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Fully grounded" (expected level=0.92 of 1.00, confidence=0.76)
Score: 0.83 (weighted mean of 3 applicable questions).
- **답변 관련성 0.84**: Decided by jev (TypeSafe AI), minimum confidence 0.52.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.76, confidence=0.52, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> clearly holds (P(yes)=0.92, confidence=0.84)
3. How much of `actual_output` is relevant to addressing `input`? -> "All of it" (expected level=0.91 of 1.00, confidence=0.73)
Score: 0.84 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.75**: Decided by jev (TypeSafe AI), minimum confidence 0.18.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> unclear (P(yes)=0.59, confidence=0.18, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> clearly holds (P(yes)=0.98, confidence=0.96)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are all first" (expected level=0.84 of 1.00, confidence=0.52)
Score: 0.75 (weighted mean of 3 applicable questions).
- **근거 재현율 0.91**: Decided by jev (TypeSafe AI), minimum confidence 0.72.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> clearly holds (P(yes)=0.86, confidence=0.72, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.95, confidence=0.90)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it" (expected level=0.98 of 1.00, confidence=0.94)
Score: 0.91 (weighted mean of 3 applicable questions).
- **근거 관련성 0.21**: Decided by jev (TypeSafe AI), minimum confidence 0.68.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> clearly fails (P(yes)=0.13, confidence=0.74, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> likely fails (P(yes)=0.16, confidence=0.68)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Less than half" (expected level=0.40 of 1.00, confidence=0.78)
Score: 0.21 (weighted mean of 3 applicable questions).
- **답 정확도 0.76**: Decided by jev (TypeSafe AI), minimum confidence 0.58.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> likely holds (P(yes)=0.79, confidence=0.58)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실은 대부분 맞고 일부가 빠졌다" (expected level=0.74 of 1.00, confidence=0.76)
Score: 0.76 (weighted mean of 2 applicable questions).

### 2. [금액·수치] 2순위 소득기준에서 1인 가구 월평균소득 상한은 얼마인가요?

- 정답: 4,576,036원입니다. 이는 2순위 소득기준에서 본인과 부모의 월평균소득이 전년도 도시근로자 가구원수별 가구당 월평균소득의 100% 이하일 때의 1인 가구 금액입니다.
- RAG 답: 2순위 소득기준에서 1인 가구 월평균소득 상한은 4,576,036원입니다. 이는 전년도 도시근로자 가구원수별 가구당 월평균소득의 100% 이하 기준입니다.
- 근거 청크: #8 주자격 및 입주자 선정기준 > 소득·자산 기준 (0.5779), #12  > 동일 순위 내 경합 시 우선순위 결정방법 (0.5142), #7 2. 입주자격 및 입주자 선정기준 > 입주순위 (0.5015), #9 격 및 입주자 선정기준 > 소득·자산 산정방법 (0.4402)

- **충실도 0.91**: Decided by jev (TypeSafe AI), minimum confidence 0.78.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> clearly holds (P(yes)=0.89, confidence=0.78, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> clearly holds (P(yes)=0.90, confidence=0.80)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Fully grounded" (expected level=0.96 of 1.00, confidence=0.88)
Score: 0.91 (weighted mean of 3 applicable questions).
- **답변 관련성 0.86**: Decided by jev (TypeSafe AI), minimum confidence 0.62.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.81, confidence=0.62, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> clearly holds (P(yes)=0.92, confidence=0.84)
3. How much of `actual_output` is relevant to addressing `input`? -> "All of it" (expected level=0.89 of 1.00, confidence=0.67)
Score: 0.86 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.79**: Decided by jev (TypeSafe AI), minimum confidence 0.34.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> likely holds (P(yes)=0.67, confidence=0.34, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> clearly holds (P(yes)=0.98, confidence=0.96)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are all first" (expected level=0.84 of 1.00, confidence=0.54)
Score: 0.79 (weighted mean of 3 applicable questions).
- **근거 재현율 0.91**: Decided by jev (TypeSafe AI), minimum confidence 0.72.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> clearly holds (P(yes)=0.86, confidence=0.72, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.97, confidence=0.94)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it" (expected level=0.96 of 1.00, confidence=0.89)
Score: 0.91 (weighted mean of 3 applicable questions).
- **근거 관련성 0.21**: Decided by jev (TypeSafe AI), minimum confidence 0.70.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> clearly fails (P(yes)=0.14, confidence=0.72, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> likely fails (P(yes)=0.15, confidence=0.70)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Less than half" (expected level=0.40 of 1.00, confidence=0.80)
Score: 0.21 (weighted mean of 3 applicable questions).
- **답 정확도 0.64**: Decided by jev (TypeSafe AI), minimum confidence 0.10.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> unclear (P(yes)=0.55, confidence=0.10)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실은 대부분 맞고 일부가 빠졌다" (expected level=0.72 of 1.00, confidence=0.77)
Score: 0.64 (weighted mean of 2 applicable questions).

### 3. [자격 조건] 서울에서 30대 1인 직장인으로 공공임대 신청을 하려는데, 세대구성원 전원이 무주택이어야 한다는 조건이 저 같은 경우에도 해당되는지 궁금합니다.

- 정답: 검증 대상은 본인뿐 아니라 배우자·직계존속·직계비속 등 세대구성원 전원의 주택 소유 여부입니다. 주신 정보만으로는 판단할 수 없습니다.
- RAG 답: 근거상 신청자격은 ‘신청일 기준 아래의 순위에 해당하는 무주택세대구성원’으로서 소득·자산기준 등을 충족하는 경우이며, 검증대상은 신청자, 신청자의 배우자(세대 분리된 배우자 포함), 신청자의 직계존속·직계비속 및 그 배우자 등 세대구성원에 해당하는 사람 전원이 주택을 소유하고 있지 않은 세대의 구성원을 말합니다. 따라서 1인 세대라도 세대구성원 전원이 무주택이어야 하는 조건이 적용되는지 여부는 해당 공고의 신청자격·순위와 본인의 세대구성 상태를 확인해야 판단할 수 있습니다. 다만 주신 정보만으로는 본인의 구체적 세대구성이나 신청 대상 공고의 해당 여부를 확인할 수 없습니다.
- 근거 청크: #6 산기준 및 자격검증대상(’세대구성원’을 말함) (0.5591), #5 4. 신청자격 및 순위 (0.5333), #24 10. 유의사항 > 기타사항 (0.5168), #15 8. 지원대상 주택 및 규모 > 지원불가주택 (0.4684)

- **충실도 0.79**: Decided by jev (TypeSafe AI), minimum confidence 0.44.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> likely holds (P(yes)=0.72, confidence=0.44, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> clearly holds (P(yes)=0.87, confidence=0.74)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Fully grounded" (expected level=0.86 of 1.00, confidence=0.58)
Score: 0.79 (weighted mean of 3 applicable questions).
- **답변 관련성 0.77**: Decided by jev (TypeSafe AI), minimum confidence 0.46.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.73, confidence=0.46, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> likely holds (P(yes)=0.80, confidence=0.60)
3. How much of `actual_output` is relevant to addressing `input`? -> "Most of it", leaning "All of it" (expected level=0.83 of 1.00, confidence=0.50)
Score: 0.77 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.71**: Decided by jev (TypeSafe AI), minimum confidence 0.14.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> unclear (P(yes)=0.57, confidence=0.14, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> clearly holds (P(yes)=0.96, confidence=0.92)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are all first", leaning "Useful documents are mostly first" (expected level=0.75 of 1.00, confidence=0.24)
Score: 0.71 (weighted mean of 3 applicable questions).
- **근거 재현율 0.83**: Decided by jev (TypeSafe AI), minimum confidence 0.49.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> likely holds (P(yes)=0.78, confidence=0.56, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.93, confidence=0.86)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it", leaning "Most of it" (expected level=0.82 of 1.00, confidence=0.49)
Score: 0.83 (weighted mean of 3 applicable questions).
- **근거 관련성 0.26**: Decided by jev (TypeSafe AI), minimum confidence 0.42.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> likely fails (P(yes)=0.16, confidence=0.68, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> likely fails (P(yes)=0.29, confidence=0.42)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Less than half" (expected level=0.43 of 1.00, confidence=0.70)
Score: 0.26 (weighted mean of 3 applicable questions).
- **답 정확도 0.92**: Decided by jev (TypeSafe AI), minimum confidence 0.78.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> clearly holds (P(yes)=0.89, confidence=0.78)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실을 모두 같은 값으로 담았다" (expected level=0.95 of 1.00, confidence=0.85)
Score: 0.92 (weighted mean of 2 applicable questions).

### 4. [자격 조건] 29세 1인가구인데, 부모가 생계급여 수급자이고 따로 살고 있다면 공공임대 신청이 가능한지, 그리고 필요한 서류는 무엇인지 알려줄 수 있나요?

- 정답: 가능합니다. 신청자 본인이 수급자가 아니면 수급자인 부모와 같은 주민등록표에 있어야 하지만, 30세 미만은 부모와 따로 살아도 신청할 수 있어 29세는 이 조건에 해당합니다. 필요한 서류는 본인 또는 부모의 생계·의료·주거·교육급여 수급자 증명서이며, 행정복지센터에서 발급받습니다.
- RAG 답: 근거상 1순위 수급자 가구 요건은 「국민기초생활보장법」 제7조에 따른 생계·의료·주거급여 중 어느 하나에 해당하는 급여를 받는 수급자 가구이며, 신청자 본인이 수급자가 아닌 경우 수급자인 부모와 동일 주민등록표에 등재되어 있어야 하고 30세 미만인 경우에 한하여 부모와 분리 거주 시에도 신청할 수 있습니다. 따라서 29세 1인가구이고 본인이 수급자가 아니며 부모가 생계급여 수급자라면, 부모와 동일 주민등록표 등재 또는 30세 미만 분리거주 요건을 충족하는지 확인이 필요합니다. 서류는 1순위 및 수급자 배점 자격요건 확인 서류로, 본인 또는 부모의 생계·의료·주거·교육급여 수급자 증명서를 행정복지센터에서 발급해 제출해야 합니다. 다만 본인의 수급자 여부 등 최종 자격 판단은 주신 정보만으로 확인할 수 없습니다.
- 근거 청크: #11 준 > 입주순위 (신청 후 순위변경은 불가함) (0.6266), #37 한 개인정보 수집･이용 및 제3자 제공 동의서 (0.5897), #22 요건 확인 서류 (아래 표에 해당하는 자만 제 (0.584), #42 한 개인정보 수집･이용 및 제3자 제공 동의서 (0.5666)

- **충실도 0.64**: Decided by jev (TypeSafe AI), minimum confidence 0.06.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> unclear (P(yes)=0.47, confidence=0.06, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> likely holds (P(yes)=0.81, confidence=0.62)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Mostly grounded", leaning "Fully grounded" (expected level=0.82 of 1.00, confidence=0.51)
Score: 0.64 (weighted mean of 3 applicable questions).
- **답변 관련성 0.80**: Decided by jev (TypeSafe AI), minimum confidence 0.38.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.69, confidence=0.38, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> clearly holds (P(yes)=0.91, confidence=0.82)
3. How much of `actual_output` is relevant to addressing `input`? -> "All of it" (expected level=0.90 of 1.00, confidence=0.70)
Score: 0.80 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.66**: Decided by jev (TypeSafe AI), minimum confidence 0.08.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> unclear (P(yes)=0.54, confidence=0.08, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> clearly holds (P(yes)=0.97, confidence=0.94)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are mostly first", leaning "Useful documents are mixed with irrelevant ones" (expected level=0.58 of 1.00, confidence=0.43)
Score: 0.66 (weighted mean of 3 applicable questions).
- **근거 재현율 0.86**: Decided by jev (TypeSafe AI), minimum confidence 0.52.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> likely holds (P(yes)=0.76, confidence=0.52, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.95, confidence=0.90)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it" (expected level=0.97 of 1.00, confidence=0.91)
Score: 0.86 (weighted mean of 3 applicable questions).
- **근거 관련성 0.31**: Decided by jev (TypeSafe AI), minimum confidence 0.42.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> likely fails (P(yes)=0.17, confidence=0.66, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> likely fails (P(yes)=0.29, confidence=0.42)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Most of it" (expected level=0.60 of 1.00, confidence=0.66)
Score: 0.31 (weighted mean of 3 applicable questions).
- **답 정확도 0.69**: Decided by jev (TypeSafe AI), minimum confidence 0.26.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> unclear (P(yes)=0.63, confidence=0.26)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실은 대부분 맞고 일부가 빠졌다" (expected level=0.75 of 1.00, confidence=0.52)
Score: 0.69 (weighted mean of 2 applicable questions).

### 5. [일정·절차] 서류제출대상자 발표는 언제인가요?

- 정답: 2026.12.18.(금) 14:00 이후에 발표합니다. 신청자 본인이 LH청약플러스 홈페이지나 앱의 청약결과 확인 → 서류제출대상자 명단에서 직접 확인해야 합니다.
- RAG 답: 서류제출대상자 발표는 2026.12.18.(금) 14:00 이후입니다. 신청자 본인이 발표일에 결과를 직접 확인하셔야 합니다.
- 근거 청크: #14 : 2026.12.18.(금) 14:00 이후 (0.6219), #13 4. 서류제출 대상자 접수서류 안내 (0.5514), #18 요건 확인 서류 (아래 표에 해당하는 자만 제 (0.4918), #17 9세 청년이 아닌 경우에 한하여 대학생 또는  (0.4864)

- **충실도 0.97**: Decided by jev (TypeSafe AI), minimum confidence 0.94.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> clearly holds (P(yes)=0.97, confidence=0.94, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> clearly holds (P(yes)=0.97, confidence=0.94)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Fully grounded" (expected level=0.99 of 1.00, confidence=0.98)
Score: 0.97 (weighted mean of 3 applicable questions).
- **답변 관련성 0.84**: Decided by jev (TypeSafe AI), minimum confidence 0.46.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.73, confidence=0.46, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> clearly holds (P(yes)=0.96, confidence=0.92)
3. How much of `actual_output` is relevant to addressing `input`? -> "All of it" (expected level=0.94 of 1.00, confidence=0.83)
Score: 0.84 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.84**: Decided by jev (TypeSafe AI), minimum confidence 0.52.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> likely holds (P(yes)=0.76, confidence=0.52, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> clearly holds (P(yes)=0.98, confidence=0.96)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are all first" (expected level=0.85 of 1.00, confidence=0.56)
Score: 0.84 (weighted mean of 3 applicable questions).
- **근거 재현율 0.93**: Decided by jev (TypeSafe AI), minimum confidence 0.76.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> clearly holds (P(yes)=0.88, confidence=0.76, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.97, confidence=0.94)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it" (expected level=0.99 of 1.00, confidence=0.98)
Score: 0.93 (weighted mean of 3 applicable questions).
- **근거 관련성 0.12**: Decided by jev (TypeSafe AI), minimum confidence 0.90.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> clearly fails (P(yes)=0.05, confidence=0.90, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> clearly fails (P(yes)=0.04, confidence=0.92)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Less than half" (expected level=0.36 of 1.00, confidence=0.90)
Score: 0.12 (weighted mean of 3 applicable questions).
- **답 정확도 0.79**: Decided by jev (TypeSafe AI), minimum confidence 0.58.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> likely holds (P(yes)=0.79, confidence=0.58)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실은 대부분 맞고 일부가 빠졌다" (expected level=0.80 of 1.00, confidence=0.60)
Score: 0.79 (weighted mean of 2 applicable questions).

### 6. [일정·절차] 2025년 9월 26일부터 30일까지 등기우편으로만 서류를 어떻게 제출해야 하나요?

- 정답: 신청서류 일체를 등기우편으로 (06100) 서울시 강남구 선릉로121길 12, LH 서울지역본부 주거서비스팀 “청년 매입임대 담당자” 앞으로 보냅니다. 제출기간 마감일인 2025.09.30.의 우체국 소인이 찍힌 등기우편까지만 유효하게 접수됩니다.
- RAG 답: 서류제출 기간은 2025.09.26.(금) ~ 2025.09.30.(화)이며, 등기우편으로만 접수합니다. 일반우편 및 현장접수로는 접수받지 않으니 신청서류 일체를 반드시 등기우편으로 보내주시기 바랍니다. 수신처는 (06100) 서울시 강남구 선릉로121길 12, LH 서울지역본부 주거서비스팀 “청년 매입임대 담당자” 앞입니다. 마감일(‘25.09.30.)의 우체국 소인이 찍힌 등기우편까지만 유효하게 접수처리되며, 미제출 및 서류미비 등으로 인한 불이익은 신청자 본인에게 있습니다.
- 근거 청크: #15 서류 안내 > 서류제출 방법 : 등기우편 접수 (0.6493), #14 발표 : 2025.09.26.(금) 10:00 (0.5383), #13 4. 서류제출 대상자 접수서류 안내 (0.4941), #19 타 제출서류 (아래 표에 해당하는 자만 제출) (0.4622)

- **충실도 0.94**: Decided by jev (TypeSafe AI), minimum confidence 0.82.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> clearly holds (P(yes)=0.91, confidence=0.82, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> clearly holds (P(yes)=0.94, confidence=0.88)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Fully grounded" (expected level=0.98 of 1.00, confidence=0.96)
Score: 0.94 (weighted mean of 3 applicable questions).
- **답변 관련성 0.84**: Decided by jev (TypeSafe AI), minimum confidence 0.44.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.72, confidence=0.44, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> clearly holds (P(yes)=0.95, confidence=0.90)
3. How much of `actual_output` is relevant to addressing `input`? -> "All of it" (expected level=0.97 of 1.00, confidence=0.93)
Score: 0.84 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.75**: Decided by jev (TypeSafe AI), minimum confidence 0.26.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> unclear (P(yes)=0.63, confidence=0.26, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> clearly holds (P(yes)=0.98, confidence=0.96)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are all first", leaning "Useful documents are mostly first" (expected level=0.76 of 1.00, confidence=0.28)
Score: 0.75 (weighted mean of 3 applicable questions).
- **근거 재현율 0.94**: Decided by jev (TypeSafe AI), minimum confidence 0.78.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> clearly holds (P(yes)=0.89, confidence=0.78, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.98, confidence=0.96)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it" (expected level=0.98 of 1.00, confidence=0.96)
Score: 0.94 (weighted mean of 3 applicable questions).
- **근거 관련성 0.27**: Decided by jev (TypeSafe AI), minimum confidence 0.50.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> likely fails (P(yes)=0.17, confidence=0.66, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> likely fails (P(yes)=0.25, confidence=0.50)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Less than half" (expected level=0.47 of 1.00, confidence=0.59)
Score: 0.27 (weighted mean of 3 applicable questions).
- **답 정확도 0.89**: Decided by jev (TypeSafe AI), minimum confidence 0.62.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> likely holds (P(yes)=0.81, confidence=0.62)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실을 모두 같은 값으로 담았다" (expected level=0.97 of 1.00, confidence=0.91)
Score: 0.89 (weighted mean of 2 applicable questions).

### 7. [제출서류] 서류제출대상자가 공통으로 내야 하는 서류는 무엇인가요?

- 정답: 주민등록표등본(상세), 가족관계증명서(상세), 개인정보 수집·이용 및 제3자 제공 동의서를 내야 합니다. 등본과 가족관계증명서는 행정복지센터에서 발급받고, 동의서는 첨부 양식에 순위별 검증대상 전원이 서명합니다. 본인 행정정보 제공요구서는 MyMy 서비스(공공 마이데이터)를 이용하려는 경우에만 내는 선택 서류입니다.
- RAG 답: 공통 제출서류는 주민등록표등본(상세), 가족관계증명서(상세), 개인정보 수집·이용 및 제3자 제공 동의서입니다. 주민등록표등본은 신청자 본인의 것으로 세대구성원과 세대주와의 관계, 전입일/변동일 사유, 세대 구성 사유, 세대구성원 이름 등이 전부 표기되도록 발급해야 하며, 가족관계증명서도 신청자 본인의 것을 제출합니다. 개인정보 수집·이용 및 제3자 제공 동의서는 순위별 검증대상 전원이 서명하고 모든 동의란에 체크해야 하며, 본인 행정정보 제공요구서(선택사항)는 공공 마이데이터를 활용해 서류 제출을 희망하는 자가 제출하는 선택 서류입니다.
- 근거 청크: #21 안내 > 온라인(PC, 모바일) 서류제출 방법 (0.586), #14 4. 서류제출대상자 제출서류 안내 (0.5355), #16 서류제출대상자 제출서류 안내 > 공통 제출서류 (0.5323), #19 9세 청년이 아닌 경우에 한하여 대학생 또는  (0.5161)

- **충실도 0.87**: Decided by jev (TypeSafe AI), minimum confidence 0.64.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> likely holds (P(yes)=0.82, confidence=0.64, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> clearly holds (P(yes)=0.87, confidence=0.74)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Fully grounded" (expected level=0.96 of 1.00, confidence=0.90)
Score: 0.87 (weighted mean of 3 applicable questions).
- **답변 관련성 0.78**: Decided by jev (TypeSafe AI), minimum confidence 0.32.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.66, confidence=0.32, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> clearly holds (P(yes)=0.94, confidence=0.88)
3. How much of `actual_output` is relevant to addressing `input`? -> "All of it" (expected level=0.86 of 1.00, confidence=0.58)
Score: 0.78 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.44**: Decided by jev (TypeSafe AI), minimum confidence 0.12.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> unclear (P(yes)=0.56, confidence=0.12, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> likely fails (P(yes)=0.26, confidence=0.48)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are mixed with irrelevant ones" (expected level=0.37 of 1.00, confidence=0.65)
Score: 0.44 (weighted mean of 3 applicable questions).
- **근거 재현율 0.84**: Decided by jev (TypeSafe AI), minimum confidence 0.50.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> likely holds (P(yes)=0.75, confidence=0.50, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.95, confidence=0.90)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it" (expected level=0.93 of 1.00, confidence=0.80)
Score: 0.84 (weighted mean of 3 applicable questions).
- **근거 관련성 0.31**: Decided by jev (TypeSafe AI), minimum confidence 0.32.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> likely fails (P(yes)=0.22, confidence=0.56, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> likely fails (P(yes)=0.34, confidence=0.32)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Less than half" (expected level=0.46 of 1.00, confidence=0.63)
Score: 0.31 (weighted mean of 3 applicable questions).
- **답 정확도 0.81**: Decided by jev (TypeSafe AI), minimum confidence 0.53.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> likely holds (P(yes)=0.80, confidence=0.60)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실은 대부분 맞고 일부가 빠졌다", leaning "핵심 사실을 모두 같은 값으로 담았다" (expected level=0.82 of 1.00, confidence=0.53)
Score: 0.81 (weighted mean of 2 applicable questions).

### 8. [제출서류] 세대구성원과 세대주 관계, 전입일 등이 모두 표기되도록 주민등록표등본을 행정복지센터에서 발급받으려면 어떻게 해야 하나요?

- 정답: 주민등록표등본은 주소변동을 제외한 모든 사항이 공개되도록 발급해야 하며, 세대구성원과 세대주와의 관계, 세대구성원의 전입일/변동일 사유, 세대구성 사유, 세대주 및 세대구성원 전원의 주민등록번호, 세대구성원 이름 등이 전부 표기되도록 발급해야 합니다. 발급처는 행정복지센터입니다.
- RAG 답: 근거에 따르면, 주민등록표등본은 **주소변동을 제외한 모든 사항 공개**로 발급해야 하며, 세대구성원과 세대주와의 관계, 세대구성원의 전입일/변동일 사유, 세대구성 사유, 세대주 및 세대구성원 전원의 주민등록번호, 세대구성원 이름 등이 전부 표기되도록 발급해야 합니다. 발급처는 **행정복지센터**입니다. 구체적인 발급 절차나 방법은 공고문에 제시되어 있지 않아 확인할 수 없습니다.
- 근거 청크: #10 6. 신청 시 제출서류 > 첨부서류 (0.6819), #11 6. 신청 시 제출서류 > 첨부서류 (0.5727), #4  자격 검증 대상(이후 ‘세대구성원’을 말함) (0.5457), #29 설명 및 소득자료 출처 > 금융자산 조회 안내 (0.4717)

- **충실도 0.85**: Decided by jev (TypeSafe AI), minimum confidence 0.57.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> likely holds (P(yes)=0.81, confidence=0.62, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> clearly holds (P(yes)=0.92, confidence=0.84)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Fully grounded" (expected level=0.86 of 1.00, confidence=0.57)
Score: 0.85 (weighted mean of 3 applicable questions).
- **답변 관련성 0.70**: Decided by jev (TypeSafe AI), minimum confidence 0.32.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.66, confidence=0.32, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> likely holds (P(yes)=0.79, confidence=0.58)
3. How much of `actual_output` is relevant to addressing `input`? -> "Most of it" (expected level=0.68 of 1.00, confidence=0.77)
Score: 0.70 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.68**: Decided by jev (TypeSafe AI), minimum confidence 0.08.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> unclear (P(yes)=0.54, confidence=0.08, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> clearly holds (P(yes)=0.98, confidence=0.96)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are mostly first", leaning "Useful documents are mixed with irrelevant ones" (expected level=0.66 of 1.00, confidence=0.39)
Score: 0.68 (weighted mean of 3 applicable questions).
- **근거 재현율 0.90**: Decided by jev (TypeSafe AI), minimum confidence 0.64.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> likely holds (P(yes)=0.82, confidence=0.64, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.97, confidence=0.94)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it" (expected level=0.99 of 1.00, confidence=0.97)
Score: 0.90 (weighted mean of 3 applicable questions).
- **근거 관련성 0.18**: Decided by jev (TypeSafe AI), minimum confidence 0.78.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> clearly fails (P(yes)=0.11, confidence=0.78, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> clearly fails (P(yes)=0.09, confidence=0.82)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Less than half" (expected level=0.40 of 1.00, confidence=0.78)
Score: 0.18 (weighted mean of 3 applicable questions).
- **답 정확도 0.89**: Decided by jev (TypeSafe AI), minimum confidence 0.64.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> likely holds (P(yes)=0.82, confidence=0.64)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실을 모두 같은 값으로 담았다" (expected level=0.96 of 1.00, confidence=0.87)
Score: 0.89 (weighted mean of 2 applicable questions).

### 9. [비교] 최초 갱신 계약과 2회 이상 갱신 계약의 임대료 할증률이 소득 구간별로 어떻게 다른지 알려 주세요.

- 정답: 할증률은 입주자격의 소득 구간마다 정해진 할증구간에 따라 다르며, 2회차 이상 갱신계약 때는 최초 갱신계약의 두 배입니다.
• 입주자격 소득 구간 50% 이하: 할증구간 73.5% 초과 75% 이하 → 최초 10%, 2회차 이상 20%
• 입주자격 소득 구간 50% 초과 70% 이하: 할증구간 73.5% 초과 77% 이하 → 최초 10%, 2회차 이상 20% / 77% 초과 91% 이하 → 최초 20%, 2회차 이상 40% / 91% 초과 105% 이하 → 최초 40%, 2회차 이상 80%
• 입주자격 소득 구간 70% 초과 100% 이하: 할증구간 100% 초과 105% 이하 → 최초 40%, 2회차 이상 80%
- RAG 답: 근거에 따르면, 최초 갱신계약 시 할증구간별 할증율은 다음과 같습니다.

- 전년도 도시근로자 가구 월평균 소득의 50% 이하: 73.5% 초과 75% 이하 → 10%
- 50% 초과부터 70% 이하까지: 73.5% 초과 77% 이하 → 10%, 77% 초과 91% 이하 → 20%, 91% 초과 105% 이하 → 40%
- 70% 초과부터 100% 이하까지: 100% 초과 105% 이하 → 40%

2회차 이상 갱신계약 시에는 위 각 할증율이 20%, 20%·40%·80%, 80%로 적용됩니다.
- 근거 청크: #24 6. 기타 유의사항 (0.5927), #14 3. 임대기간 및 임대조건 (0.4714), #13 3. 임대기간 및 임대조건 (0.4686), #39  매입임대주택 업무처리지침 [별지 제2호서식] (0.4388)

- **충실도 0.88**: Decided by jev (TypeSafe AI), minimum confidence 0.70.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> clearly holds (P(yes)=0.85, confidence=0.70, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> clearly holds (P(yes)=0.87, confidence=0.74)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Fully grounded" (expected level=0.97 of 1.00, confidence=0.92)
Score: 0.88 (weighted mean of 3 applicable questions).
- **답변 관련성 0.87**: Decided by jev (TypeSafe AI), minimum confidence 0.66.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.83, confidence=0.66, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> clearly holds (P(yes)=0.89, confidence=0.78)
3. How much of `actual_output` is relevant to addressing `input`? -> "All of it" (expected level=0.95 of 1.00, confidence=0.84)
Score: 0.87 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.83**: Decided by jev (TypeSafe AI), minimum confidence 0.46.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> likely holds (P(yes)=0.77, confidence=0.54, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> clearly holds (P(yes)=0.98, confidence=0.96)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are all first" (expected level=0.81 of 1.00, confidence=0.46)
Score: 0.83 (weighted mean of 3 applicable questions).
- **근거 재현율 0.90**: Decided by jev (TypeSafe AI), minimum confidence 0.68.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> likely holds (P(yes)=0.84, confidence=0.68, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.96, confidence=0.92)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it" (expected level=0.95 of 1.00, confidence=0.86)
Score: 0.90 (weighted mean of 3 applicable questions).
- **근거 관련성 0.12**: Decided by jev (TypeSafe AI), minimum confidence 0.88.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> clearly fails (P(yes)=0.04, confidence=0.92, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> clearly fails (P(yes)=0.06, confidence=0.88)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Less than half" (expected level=0.36 of 1.00, confidence=0.89)
Score: 0.12 (weighted mean of 3 applicable questions).
- **답 정확도 0.90**: Decided by jev (TypeSafe AI), minimum confidence 0.72.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> clearly holds (P(yes)=0.86, confidence=0.72)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실을 모두 같은 값으로 담았다" (expected level=0.94 of 1.00, confidence=0.85)
Score: 0.90 (weighted mean of 2 applicable questions).

### 10. [비교] 재계약 기준 초과 시 재계약이 한 번 가능한지, 임대료 할증률은 어떻게 되는지 비교해 주세요.

- 정답: 재계약 시점에 재계약 기준(무주택세대구성원, 전년도 도시근로자 가구원수별 가구당 월평균소득의 105% 이하, 국민임대주택 자산기준)을 충족하지 못해도 소득 또는 자산이 기준을 초과한 경우 1회에 한하여 재계약이 가능하며, 이때 임대료 등이 80% 할증됩니다. 다만 재계약 시점에 입주당시 입주자격 소득요건을 초과한 경우에는 할증구간별 할증비율을 적용하며, 최초 갱신계약 시 73.5% 초과 77% 이하는 10%, 77% 초과 91% 이하는 20%, 91% 초과 105% 이하는 40%이고, 2회차 이상 갱신계약 시에는 각각 20%, 40%, 80%입니다. 소득구간별 할증비율은 「기존주택 전세임대 업무처리지침」에 따라 변경될 수 있습니다.
- RAG 답: 재계약 시점에 재계약 기준(무주택세대구성원, 전년도 도시근로자 가구원수별 가구당 월평균소득의 105% 이하, 국민임대주택 자산기준)을 충족하지 못해도, 소득 또는 자산이 기준을 초과한 경우 1회에 한하여 재계약이 가능하며 이때 임대료 등이 80% 할증됩니다. 또한 재계약 시점에 입주당시 입주자격 소득요건을 초과한 경우에는 아래 할증구간별 할증비율을 적용해 임대료 등을 할증합니다.

- 최초 갱신계약 시: 73.5% 초과 77% 이하 10%, 77% 초과 91% 이하 20%, 91% 초과 105% 이하 40%
- 2회차 이상 갱신계약 시: 73.5% 초과 77% 이하 20%, 77% 초과 91% 이하 40%, 91% 초과 105% 이하 80%

※ 단, 소득구간별 할증비율은 「기존주택 전세임대 업무처리지침」에 따라 변경될 수 있습니다.
- 근거 청크: #20 8. 임대조건 및 임대기간 > 재계약기준 (0.672), #19 . 임대조건 및 임대기간 > 임대기간 : 2년 (0.6316), #21 8. 임대조건 및 임대기간 > 재계약기준 (0.6006), #18  임대조건 및 임대기간 > 임대조건 산정 예시 (0.4157)

- **충실도 0.74**: Decided by jev (TypeSafe AI), minimum confidence 0.28.
1. Every factual claim in `actual_output` is supported by the facts in `retrieval_context`. -> unclear (P(yes)=0.64, confidence=0.28, weight=2)
2. No claim in `actual_output` contradicts the facts in `retrieval_context`. -> likely holds (P(yes)=0.76, confidence=0.52)
3. How much of `actual_output` is grounded in the facts in `retrieval_context`? -> "Fully grounded" (expected level=0.94 of 1.00, confidence=0.79)
Score: 0.74 (weighted mean of 3 applicable questions).
- **답변 관련성 0.80**: Decided by jev (TypeSafe AI), minimum confidence 0.44.
1. Every statement in `actual_output` is relevant to addressing `input`. -> likely holds (P(yes)=0.72, confidence=0.44, weight=2)
2. `actual_output` directly addresses what `input` asks for, rather than a different or broader topic. -> likely holds (P(yes)=0.84, confidence=0.68)
3. How much of `actual_output` is relevant to addressing `input`? -> "All of it" (expected level=0.93 of 1.00, confidence=0.81)
Score: 0.80 (weighted mean of 3 applicable questions).
- **근거 정밀도 0.72**: Decided by jev (TypeSafe AI), minimum confidence 0.28.
1. In `retrieval_context`, every document useful for arriving at `expected_output` for `input` is listed before every document that is not useful. -> unclear (P(yes)=0.64, confidence=0.28, weight=2)
2. The first document in `retrieval_context` is useful for arriving at `expected_output` for `input`. -> clearly holds (P(yes)=0.97, confidence=0.94)
3. How well are the documents in `retrieval_context` ordered, with the ones useful for arriving at `expected_output` for `input` first? -> "Useful documents are mostly first" (expected level=0.63 of 1.00, confidence=0.49)
Score: 0.72 (weighted mean of 3 applicable questions).
- **근거 재현율 0.74**: Decided by jev (TypeSafe AI), minimum confidence 0.16.
1. Every sentence in `expected_output` can be attributed to the facts in `retrieval_context`. -> unclear (P(yes)=0.58, confidence=0.16, weight=2)
2. `retrieval_context` contains the key facts needed to write `expected_output`. -> clearly holds (P(yes)=0.88, confidence=0.76)
3. How much of `expected_output` can be attributed to the facts in `retrieval_context`? -> "All of it" (expected level=0.93 of 1.00, confidence=0.80)
Score: 0.74 (weighted mean of 3 applicable questions).
- **근거 관련성 0.29**: Decided by jev (TypeSafe AI), minimum confidence 0.51.
1. Every statement in `retrieval_context` is relevant to addressing `input`. -> likely fails (P(yes)=0.21, confidence=0.58, weight=2)
2. Every node in `retrieval_context` contains at least one statement relevant to addressing `input`. -> likely fails (P(yes)=0.23, confidence=0.54)
3. How much of `retrieval_context` is relevant to addressing `input`? -> "Most of it", leaning "Less than half" (expected level=0.52 of 1.00, confidence=0.51)
Score: 0.29 (weighted mean of 3 applicable questions).
- **답 정확도 0.92**: Decided by jev (TypeSafe AI), minimum confidence 0.72.
1. 실제 답(actual output)에는 정답(expected output)의 금액·비율·날짜·서류 이름·가능 여부와 어긋나는 값이나 단정이 없다. -> clearly holds (P(yes)=0.86, confidence=0.72)
2. 실제 답(actual output)이 정답(expected output)의 핵심 사실(금액·비율·날짜·서류 이름·가능 여부)을 얼마나 같은 값으로 담고 있는가? 정답이 '판단할 수 없다'면 실제 답도 판단할 수 없다고 말하는지 본다. -> "핵심 사실을 모두 같은 값으로 담았다" (expected level=0.98 of 1.00, confidence=0.94)
Score: 0.92 (weighted mean of 2 applicable questions).

재실행: `uv run python evaluate_rag.py`
