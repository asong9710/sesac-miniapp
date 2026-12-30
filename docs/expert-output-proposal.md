# 전문가 에이전트 출력에 대한 의견

화면(`subscription_view.py`) 쪽에서 전문가 의견을 어떻게 보일지 시안을 짜다가, 출력 구조 때문에 못 그리는 것들이 나왔습니다. 그 목록입니다. 급한 순서로 적었습니다.

대상 파일: `subscription_experts.py` · 영향 받는 곳: `subscription_analysis.py`, `subscription_view.py`, `notice_publication.py`

## 지금 출력

```python
_FIELDS = ('findings', 'suitable_for', 'cautions', 'decision_factors')

{'status': 'verified' | 'partial' | 'needs_source' | 'needs_review',
 'findings':         [{'text': str, 'evidence_ids': [...]}],
 'suitable_for':     [{'text': str, 'evidence_ids': [...]}],
 'cautions':         [{'text': str, 'evidence_ids': [...]}],
 'decision_factors': [{'text': str, 'evidence_ids': [...]}]}
```

---

## 1. 어느 문장이 핵심인지 표시가 없습니다 ★

네 묶음이 다 평평한 문장 목록입니다. 화면에서 "결론 바로 아래에 전문가 한마디를 받치고 싶다"고 하면 **`findings[0]`을 쓸 수밖에 없습니다.** 모델이 두 문장을 어떤 차례로 낼지는 보장되지 않으므로, 첫 번째가 핵심이라는 근거가 없습니다.

제안 — `_FIELDS` 밖에 `headline` 한 칸:

```python
{'headline': {'text': '분양가가 같은 법정동 중앙값보다 4,100만 원 높습니다.',
              'evidence_ids': [...]},
 'findings': [...], ...}
```

- 한 문장, 전문가당 하나.
- 프롬프트에 "`findings`를 한 문장으로 줄인 것"이라고 못 박으면 새 판단이 생기지 않습니다.
- 검증은 기존과 같게: 없으면 보고서 폐기.

이게 없으면 결론 화면에서 전문가 의견은 "펼쳐 보세요" 버튼 뒤에만 머뭅니다. 대부분은 안 펼칩니다.

## 2. `evidence_ids`가 모든 문장에 같은 뭉치로 달립니다 ★

```python
ids = [evidence_id, *payload['additional_evidence_ids']]
return {..., field: [{'text': text, 'evidence_ids': ids} for text in result[field]]}
```

문장이 몇 개든 **전부 같은 id 목록**을 받습니다. 그래서 화면은 "이 문장은 어느 거래에서, 저 문장은 어느 시설에서 나왔다"를 가릴 수 없고, 출처를 보여 주려면 모든 문장 밑에 같은 줄을 반복하거나(지금 `seen_sources`로 중복을 막고 있는 이유) 카드 바닥에 뭉뚱그려 한 줄 다는 수밖에 없습니다.

제안 — 모델에게 문장마다 쓴 근거를 고르게 하고, **서버는 그것이 실제로 준 id 안에 있는지만 검사**합니다.

```python
# 모델 출력
{"findings": [{"text": "...", "used": ["ev_a3f…"]}, ...]}

# 서버: used ⊆ 허용된 ids 인지 확인, 아니면 폐기 (지금 폐기 규칙과 같은 자리)
```

모델이 id를 지어내면 지금처럼 보고서를 버리면 되므로 안전장치는 그대로입니다.

## 3. "최대 두 항목"이 프롬프트에만 있고 강제되지 않습니다

```
각 분류는 최대 두 항목으로 간결하게 작성하세요.
```

검증 쪽에는 개수 제한이 없습니다(`_FIELDS` 전부에 대해 list 여부와 빈 문자열만 봅니다). 모델이 다섯 개를 내면 화면에 다섯 개가 그대로 쌓입니다. 시안은 전부 "묶음당 두 줄"을 전제로 짰는데, 이게 깨지면 배치가 무너집니다.

제안 — 둘 중 하나. **잘라내기**(`result[field][:2]`)가 간단하고, 모델 말을 멋대로 자르는 게 싫으면 **세 개 이상이면 폐기**가 지금의 다른 검증들과 결이 같습니다.

## 4. `suitable_for`가 두 가지를 한 칸에 담고 있습니다

프롬프트의 정의가 "적합하거나 **확인할** 생활권과 조건"입니다. 화면은 이걸 "대상과 전제"라고 부르는데, 실제로 들어오는 문장은 두 종류가 섞입니다.

- 누구에게 맞는가 — "이 지역이 이미 생활권인 사람이라면 생활 반경이 크게 달라지지 않습니다."
- 무엇을 더 확인해야 하는가 — "통근지가 서울 도심이라면 이동시간을 따로 확인해야 합니다."

뒤의 것은 사실상 `decision_factors`(판단이 달라지는 조건)와 같은 말이라, 두 묶음에 비슷한 문장이 중복됩니다. 시안 3안(교차표)에서 두 칸이 같은 소리를 하는 게 눈에 띄었습니다.

제안 — `suitable_for`를 "누구에게"로 좁히고, "확인할 것"은 `decision_factors`로 몰아주도록 프롬프트를 고칩니다. 구조 변경은 필요 없습니다.

---

## 바꾸지 않아도 되는 것

처음에 "시세 숫자가 문장에만 녹아 있어 화면에서 대조를 못 그린다"고 봤는데, **틀렸습니다.** `subscription_analysis.py`가 `contexts`에 `market`·`location` 맥락을 통째로 저장하고 있어서, 화면은 `median_price_won`·`difference_won`·`period_months`·`nearby_apartments`를 그대로 읽을 수 있습니다. 시안 5안의 왼쪽 "본 자료" 칸은 지금 출력만으로 그려집니다. 전문가 보고서가 숫자를 따로 내보낼 필요는 없습니다. 남는 문제는 2번(어느 문장이 그 숫자를 썼는지)뿐입니다.

`unsupported_walkability`도 그대로 두면 됩니다. `notice_publication.py`에서 승인 직전에 한 번 더 거는 이중 장치로 쓰이고 있습니다.

---

## 우선순위

| | 항목 | 성격 | 화면에 주는 것 |
|---|---|---|---|
| 1 | `headline` 추가 | 구조 변경 | 결론 아래 전문가 한 줄 (시안 2안) |
| 2 | 문장별 `evidence_ids` | 구조 변경 | 문장마다 정확한 출처 |
| 3 | 두 항목 강제 | 검증 추가 | 배치가 깨지지 않음 |
| 4 | `suitable_for` 범위 | 프롬프트만 | 묶음 간 중복 제거 |

1·2번은 `EXPERT_VERSION`을 올려야 하고, 기존에 승인된 분석은 이전 구조로 남습니다. 화면은 `headline`이 없으면 `findings[0]`으로 물러서게 짜면 둘 다 받습니다.
