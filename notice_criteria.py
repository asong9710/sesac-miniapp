"""공고 자격 기준을 유형과 상관없이 한 모양(기준 틀)으로 적고, 원문과 맞는지 확인합니다.

유형별 함수가 '원문에서 찾기 → 숫자로 읽기 → 내 조건과 비교'를 한꺼번에 하던 것을 셋으로 나눕니다.
- 채우기: 원문에서 이 틀을 채웁니다(정규식, 나중에는 검색 + Solar 추출).
- 확인하기: verify 가 틀의 숫자·문장이 원문 그 쪽에 그대로 있는지 봅니다. 없으면 그 틀은 쓰지 않습니다.
- 판정하기: eligibility.judge_criteria 하나가 어떤 유형이든 틀과 내 조건을 비교합니다.

틀은 JSON 으로 저장할 수 있게 dict·list·문자열·숫자·참거짓만 씁니다(딕셔너리 키는 문자열).

    {
      "target": "일반",                          # 공급 대상(계층) 이름
      "home": {"scope": "세대", "page": 3, "quote": "무주택세대구성원"},
      "min_age": {"value": 19, "exception": true, "page": 3, "quote": "미성년자(19세미만)"},
                                                 # exception: 미성년 예외가 있으면 원문 확인으로 넘깁니다
      "age_range": {"min": 19, "max": 39, "exception": "사회초년생", "page": 7, "quote": "(청년)19세이상39세이하"},
                                                 # 범위를 벗어나면 exception 이 있으면 원문 확인, 없으면 미충족
                                                 # max 가 null 이면 '만 min세 이상'(예: 고령자 65세 이상)
      "nationality": {"page": 3, "quote": "외국인은신청불가"},
      "requires": [{"name": "미혼", "page": 7, "quote": "혼인중이아닐것"}],   # 모든 신청자 공통 자격(REQUIREMENTS)
      "income": {                                # 소득 기준 하나(모든 신청자 공통)
        "page": 6, "base": 70,                   # 기준 비율(%)
        "table": {"1": {"70": 2669354, …}, …},   # 가구원 수별 금액(원)
        "rules": [                               # 가산 규칙: 조건이 맞으면 차례로 더하거나(add) 정합니다(set)
          {"if": {"size": 1}, "add": 20},        # 조건: size(가구원 수), size_min, both_earn(맞벌이), births_min(출산자녀 수)
          {"if": {"births_min": 1}, "add": 10}],
        "sizes": [1],                            # 원문이 기준을 밝힌 가구원 수. 없으면 표의 모든 가구원 수
        "limits": {"1": 4500000},                # 비율 없이 가구원 수별 금액만 적힌 공고는 table 대신 씁니다
        "basis": "부모합산",                      # 누구 소득인지: 세대(기본) 또는 부모합산(부모와 본인 합계, 인원은 부모+본인)
        "min_size": 2,                           # 이보다 작은 가구는 이 가구원 수로 봅니다(예: 예비신혼부부)
        "unknown_size": 1,                       # 가구원 수를 입력하지 않으면 이 가구원 수로 봅니다(예: 청년)
        "adults": 2,                             # 출산자녀 가산은 가구원 수에서 어른 수를 뺀 만큼까지 셉니다(기본 1)
        "quotes": ["1인가구20%가산,2인가구10%가산"]},   # 비율이 적힌 원문 문장
      "routes": {                                # 갈래: 단지마다 다른 소득 기준, 또는 대상마다 다른 자격
        "kind": "단지",                          # 단지·대상은 아무 갈래나 되면 되고, 순위는 높은 순위부터 봅니다
        "items": [{"name": "A단지(59㎡)", "income": {…위와 같은 모양…}},
                  {"name": "장애인", "requires": [{"name": "장애인등록", "page": 6, "quote": "장애인등록을한자"}]}]},
                                                 # requires 이름: REQUIREMENTS 가운데 하나
      "assets": {"limit": 345000000, "page": 6, "quote": "총자산가액합산기준(345)백만원이하"},
                                                 # 원문 본문과 표의 금액이 다르면 "limits": [낮은 값, 높은 값], "quotes": [...]
                                                 # 출산자녀 수로 오르면 "births": {"1": …, "2": …}, 오르는 금액을 모르면 "births": "open"
                                                 # "shared": true 면 이 공고 입력이 없을 때 다른 공고에서 받은 세대 합산 값을 씁니다
                                                 # "label": 화면에 보일 항목 이름(기본: 총자산·차량가액)
      "car": {"limit": 45420000, "page": 6, "quote": "개별자동차가액(4,542)만원이하"},
      "exceptions": [{"label": "단독세대주", "page": 4}],   # 판정기가 원문 확인으로 넘기는 예외
      "note": "서류·면접 심사로 최종 선정됩니다.",          # 예비 비교를 통과했을 때 덧붙이는 안내
      "partial": "가구 유형만 비교했습니다. …"              # 틀이 일부 기준만 담았을 때: 미충족이 아니면 이 안내와 함께 원문 확인
    }
"""
import re

QUOTED = ("home", "min_age", "age_range", "nationality", "assets", "car")
CONDITIONS = ("size", "size_min", "both_earn", "births_min")
REQUIREMENTS = ("성년", "장애인등록", "미성년자녀양육", "미혼", "청약저축", "신혼부부", "예비신혼부부", "한부모가족",
                "대학생·취업준비생", "자동차미보유", "다자녀", "신혼·신생아가구")
BASES = ("세대", "부모합산")


def compact(text):
    return re.sub(r"\s+", "", text or "")


def amount_text(value):
    """원 단위 금액을 원문 표기(1,234,567)로 씁니다."""
    return f"{int(value):,}"


def money_texts(value):
    """원 단위 금액을 원문에 적힐 수 있는 표기들로 씁니다: 원, 만 원, 백만 원."""
    texts = [amount_text(value)]
    for unit in (10000, 1000000):
        if value % unit == 0:
            texts.append(amount_text(value // unit))
    return texts


def incomes(criteria):
    """틀 안의 소득 기준들: [(이름, 소득 기준)]."""
    if criteria.get("income"):
        return [("income", criteria["income"])]
    return [(f"routes {item.get('name')}", item["income"]) for item in (criteria.get("routes") or {}).get("items", [])
            if item.get("income")]


def verify(criteria, pages):
    """틀의 문장·금액·비율이 원문 그 쪽에 그대로 있는지 확인합니다. 문제 목록을 돌려주고, 비어 있으면 쓸 수 있습니다."""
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
        if not item:
            continue
        quotes = [item["quote"]] if item.get("quote") else item.get("quotes") or []
        for quote in quotes:
            on_page(item, quote, key)
        # 한도 금액은 원문 문장에 원·만 원·백만 원 가운데 한 단위로 적혀 있어야 합니다.
        written = compact("".join(quotes))
        births = item.get("births")
        extra = list(births.values()) if isinstance(births, dict) else []
        for limit in ([item["limit"]] if "limit" in item else item.get("limits", [])) + extra:
            if not any(text in written for text in money_texts(limit)):
                problems.append(f"{key}: 한도 {amount_text(limit)}원이 원문 문장에 없어요")
    routes = criteria.get("routes")
    if routes and not routes.get("items"):
        problems.append("routes: 갈래가 없어요")
    groups = [("requires", criteria)] + [(f"routes {item.get('name')}", item) for item in (routes or {}).get("items", [])]
    for what, group in groups:
        for need in group.get("requires", []):
            if need.get("name") not in REQUIREMENTS:
                problems.append(f"{what}: 모르는 자격이에요({need.get('name')})")
            if need.get("quote"):
                on_page(need, need["quote"], f"{what} {need.get('name')}")
    for what, income in incomes(criteria):
        if income.get("basis", "세대") not in BASES:
            problems.append(f"{what}: 누구 소득인지 알 수 없어요({income.get('basis')})")
        table = income.get("table") or {}
        if not table and not income.get("limits"):
            problems.append(f"{what}: 가구원 수별 금액이 없어요")
        for size, row in table.items():
            for pct, value in row.items():
                on_page(income, amount_text(value), f"{what} {size}인 {pct}%")
        for size, value in (income.get("limits") or {}).items():
            on_page(income, amount_text(value), f"{what} {size}인")
        quotes = income.get("quotes") or []
        for quote in quotes:
            on_page(income, quote, what)
        # 기준·가산 비율은 표의 열이거나 원문 문장에 '숫자%'·'숫자퍼센트'로 있어야 합니다.
        # 더하는 비율은 기준 비율에 더한 값이 표의 열이어도 됩니다(예: 기준 100% + 10% = 110% 열).
        if not table:
            continue
        columns = {int(pct) for row in table.values() for pct in row}
        written = compact("".join(quotes))
        base = income.get("base")
        values = [(base, False)] + [(rule.get("set", rule.get("add")), "add" in rule) for rule in income.get("rules", [])]
        for value, added in values:
            stated = value in columns or f"{value}%" in written or f"{value}퍼센트" in written
            if not stated and not (added and isinstance(base, int) and isinstance(value, int) and base + value in columns):
                problems.append(f"{what}: 비율 {value}%가 표나 원문 문장에 없어요")
        for rule in income.get("rules", []):
            unknown = set(rule.get("if", {})) - set(CONDITIONS)
            if unknown or ("set" in rule) == ("add" in rule):
                problems.append(f"{what}: 가산 규칙을 읽을 수 없어요({rule})")
    return problems


def sizes_of(income):
    """원문이 기준을 밝힌 가구원 수. 따로 적지 않았으면 표의 모든 가구원 수입니다."""
    return sorted(income.get("sizes") or [int(size) for size in (income.get("table") or income.get("limits") or {})])


def amount(income, size, pct):
    """가구원 수·비율의 금액. 표에 그 비율이 없으면 같은 가구원 수의 100% 금액(없으면 가장 낮은 비율)에서 셉니다."""
    row = {int(k): v for k, v in ((income.get("table") or {}).get(str(size)) or {}).items()}
    if pct in row:
        return row[pct]
    if not row:
        return None
    base, value = (100, row[100]) if 100 in row else min(row.items())
    return round(value * pct / base)


def uses(income, condition):
    """가산 규칙 가운데 이 조건(예: both_earn, births_min)을 쓰는 것이 있는지."""
    return any(condition in rule.get("if", {}) for rule in income.get("rules", []))


def matches(when, size, births, both):
    return (when.get("size", size) == size and size >= when.get("size_min", 0)
            and when.get("both_earn", both) == both and births >= when.get("births_min", 0))


def percent(income, size, births=0, both=False):
    """기준 비율에 가산 규칙을 차례로 적용한 비율(%)."""
    pct = income["base"]
    for rule in income.get("rules", []):
        if matches(rule.get("if", {}), size, births, both):
            pct = rule["set"] if "set" in rule else pct + rule["add"]
    return pct
