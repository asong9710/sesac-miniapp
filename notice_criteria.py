"""공고 자격 기준을 유형과 상관없이 한 모양(기준 틀)으로 적고, 원문과 맞는지 확인합니다.

유형별 함수가 '원문에서 찾기 → 숫자로 읽기 → 내 조건과 비교'를 한꺼번에 하던 것을 셋으로 나눕니다.
- 채우기: 원문에서 이 틀을 채웁니다(정규식, 나중에는 검색 + Solar 추출).
- 확인하기: verify 가 틀의 숫자·문장이 원문 그 쪽에 그대로 있는지 봅니다. 없으면 그 틀은 쓰지 않습니다.
- 판정하기: eligibility.judge_criteria 하나가 어떤 유형이든 틀과 내 조건을 비교합니다.

틀은 JSON 으로 저장할 수 있게 dict·list·문자열·숫자만 씁니다(딕셔너리 키는 문자열).

    {
      "target": "일반",                     # 공급 대상(계층) 이름
      "home": {"scope": "세대", "page": 3, "quote": "무주택세대구성원"},
      "min_age": {"value": 19, "page": 3, "quote": "미성년자(19세미만)"},
      "income": {"page": 6, "base": 70,      # 기준 비율(%)
                 "table": {"1": {"70": 2669354, "80": …}, "2": {…}},   # 가구원 수별 금액(원)
                 "size_bonus": {"1": 20, "2": 10},                   # 가구원 수 가산(%)
                 "birth_bonus": {"1": 10, "2": 20},                  # 출산자녀 수 가산(%), 없으면 {}
                 "quote": "1인가구20%가산,2인가구10%가산"},
      "assets": {"limit": 345000000, "page": 6, "quote": "총자산가액합산기준(345)백만원이하"},
      "car": {"limit": 45420000, "page": 6, "quote": "개별자동차가액(4,542)만원이하"},
      "exceptions": [{"label": "단독세대주", "page": 4}]    # 판정기가 원문 확인으로 넘기는 예외
    }
"""
import re

QUOTED = ("home", "min_age", "income", "assets", "car")


def compact(text):
    return re.sub(r"\s+", "", text or "")


def amount_text(value):
    """원 단위 금액을 원문 표기(1,234,567)로 씁니다."""
    return f"{int(value):,}"


def verify(criteria, pages):
    """틀의 문장·금액이 원문 그 쪽에 그대로 있는지 확인합니다. 문제 목록을 돌려주고, 비어 있으면 쓸 수 있습니다."""
    texts = [compact(page) for page in pages]
    problems = []

    def on_page(item, text, what):
        page = item.get("page")
        if not isinstance(page, int) or not 1 <= page <= len(texts):
            problems.append(f"{what}: 쪽 번호가 원문 범위 밖이에요({page})")
        elif compact(text) not in texts[page - 1]:
            problems.append(f"{what}: 원문 {page}쪽에 '{text}'가 없어요")

    for key in QUOTED:
        item = criteria.get(key)
        if item and item.get("quote"):
            on_page(item, item["quote"], key)
    income = criteria.get("income")
    if income:
        table = income.get("table") or {}
        if not table:
            problems.append("income: 가구원 수별 금액이 없어요")
        for size, row in table.items():
            for pct, value in row.items():
                on_page(income, amount_text(value), f"income {size}인 {pct}%")
        base = str(income.get("base"))
        if table and not any(base in row for row in table.values()):
            problems.append(f"income: 기준 비율 {base}%가 표에 없어요")
    return problems


def sizes_of(income):
    return sorted(int(size) for size in (income.get("table") or {}))


def amount(income, size, pct):
    """가구원 수·비율의 금액. 표에 그 비율이 없으면 같은 가구원 수의 100% 금액(없으면 가장 낮은 비율)에서 셉니다."""
    row = {int(k): v for k, v in ((income.get("table") or {}).get(str(size)) or {}).items()}
    if pct in row:
        return row[pct]
    if not row:
        return None
    base, value = (100, row[100]) if 100 in row else min(row.items())
    return round(value * pct / base)


def percent(income, size, births):
    """기준 비율에 가구원 수 가산과 출산자녀 가산을 더한 비율(%)."""
    size_bonus = {int(k): v for k, v in (income.get("size_bonus") or {}).items()}
    birth_bonus = {int(k): v for k, v in (income.get("birth_bonus") or {}).items()}
    birth = birth_bonus.get(min(births, max(birth_bonus))) if births and birth_bonus else 0
    return income["base"] + size_bonus.get(size, 0) + (birth or 0)
