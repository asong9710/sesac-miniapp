"""AI 가 쓴 문장의 세대수와 분양가를 저장된 공식 값과 대조합니다.

바로잡는 것은 답이 하나로 정해질 때뿐입니다. 그 밖의 불일치는 그대로 두고 검토에서 돌려보냅니다."""
import re

TEXT_FIELDS = ('summary', 'life', 'investment', 'branches', 'recommended_for', 'caution_for', 'strengths', 'risks')
EXPERT_FIELDS = ('findings', 'suitable_for', 'cautions', 'decision_factors')
# '24.476억'처럼 소수로 적은 금액도 읽습니다. '7억원대'·'6억 2천만'은 어림한 말이라 재지 않습니다.
AMOUNT = re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)\s*억(?!\s*\d+\s*천)(?!\s*원?\s*대)(?:\s*(\d[\d,]*)\s*만)?')
GENERAL = re.compile(r'(일반\s*(?:분양|공급)\s*)(\d[\d,]*)(\s*세대)')
SPLIT = re.compile(r'(일반\s*(?:분양|공급)\s*)(\d[\d,]*)(\s*세대[^.\d]{0,12}특별\s*공급\s*)(\d[\d,]*)(?=\s*세대)')
# 분양가가 아닌 금액이 함께 나오는 문장입니다. 이런 문장의 금액은 분양가 범위로 재지 않습니다.
OTHER_AMOUNT = re.compile(r'차이|낮|높|계약|중도|잔금|납부|거래|시세|중[앙위]|옵션|확장|비교|대출|보다')


def number(text):
    return int(str(text).replace(',', ''))


def won_text(value):
    """804000000 을 8억 400만원으로 적습니다."""
    big, small = divmod(value // 10_000, 10_000)
    return ' '.join(filter(None, [f'{big}억' if big else '', f'{small:,}만' if small else ''])) + '원'


def official_prices(facts):
    return sorted({row['price_won'] for row in (facts or {}).get('housing_types') or []
                   if type(row.get('price_won')) is int and row['price_won'] > 0})


def _amount(match):
    return round(float(match.group(1)) * 10_000) * 10_000 + (number(match.group(2)) if match.group(2) else 0) * 10_000


def fix_price_digits(text, prices):
    """8억 400만원을 8억 4,000만원으로 적은 것처럼 만 단위 자릿수만 어긋난 분양가를 고칩니다."""
    known = {price // 10_000 for price in prices}

    def fix(match):
        written = _amount(match) // 10_000
        big, small = divmod(written, 10_000)
        if not match.group(2) or not small or written in known:
            return match.group(0)
        found = [price for price in known if price // 10_000 == big and price % 10_000
                 and (price % 10_000 * 10 == small or small * 10 == price % 10_000)]
        if len(found) != 1:
            return match.group(0)
        return match.group(0).replace(match.group(2), f'{found[0] % 10_000:,}')
    return re.sub(r'[^.。!?]*(?:[.。!?]|$)', lambda part: (
        part.group(0) if OTHER_AMOUNT.search(part.group(0)) else AMOUNT.sub(fix, part.group(0))), str(text))


def price_outside_official(text, prices):
    """분양가를 말하는 문장에 공식 분양가 범위를 벗어난 금액이 있으면 그 문장을 돌려줍니다."""
    if not prices:
        return None
    for part in re.split(r'(?<!\d)\.(?!\d)|[!?。;]', str(text)):
        if not re.search(r'분양\s*(?:최고)?\s*(?:금액|가격|가)', part) or OTHER_AMOUNT.search(part):
            continue
        for match in AMOUNT.finditer(part):
            if not prices[0] * .99 <= _amount(match) <= prices[-1] * 1.01:
                return part.strip()
    return None


def wrong_general_count(text, totals):
    """일반공급 전체보다 큰 세대수입니다. 총 세대수를 일반분양이라 부른 말은 그대로 둡니다."""
    general, special = (totals or {}).get('general'), (totals or {}).get('special')
    if type(general) is not int or type(special) is not int:
        return None
    return next((match for match in GENERAL.finditer(str(text))
                 if general < number(match.group(2)) != general + special), None)


def fix_supply_counts(text, totals):
    general, special = (totals or {}).get('general'), (totals or {}).get('special')
    if type(general) is not int or type(special) is not int:
        return text

    def split(match):
        first, second = number(match.group(2)), number(match.group(4))
        if first + second != general + special or second == special:
            return match.group(0)
        return f'{match.group(1)}{general:,}{match.group(3)}{special:,}'
    text = SPLIT.sub(split, str(text))
    wrong = wrong_general_count(text, totals)
    if not wrong or not general:
        return text
    # 맞는 일반공급 수가 같은 글에 이미 있으면 틀린 말만 빼고, 없으면 숫자를 바로잡습니다.
    right = re.search(rf'일반\s*(?:분양|공급)\s*{general:,}\s*세대', text)
    rest = re.match(r'\s*[,·]\s*', text[wrong.end():])
    if right and rest:
        return text[:wrong.start()] + text[wrong.end() + rest.end():]
    return text[:wrong.start(2)] + f'{general:,}' + text[wrong.end(2):]


def _each(value, change):
    if isinstance(value, str):
        return change(value)
    return [change(item) if isinstance(item, str) else item for item in value] if isinstance(value, list) else value


def correct_expert(report, prices):
    """전문가 보고서 한 장의 분양가 자릿수를 바로잡은 사본입니다."""
    if not isinstance(report, dict):
        return report
    return {**report, **{field: [{**item, 'text': fix_price_digits(item['text'], prices)}
                                 if isinstance(item, dict) and isinstance(item.get('text'), str) else item
                                 for item in report[field]]
                         for field in EXPERT_FIELDS if isinstance(report.get(field), list)}}


def correct_figures(report):
    """분석 초안과 거기 딸린 전문가 보고서의 숫자를 바로잡은 사본입니다. 원본 기록은 바꾸지 않습니다."""
    if not report:
        return report
    facts = report.get('facts') or {}
    prices, totals = official_prices(facts), facts.get('supply_totals')
    fixed = {**report, **{field: _each(report[field], lambda text: fix_price_digits(fix_supply_counts(text, totals), prices))
                          for field in TEXT_FIELDS if report.get(field)}}
    for holder in ('facts', 'contexts'):
        reports = (report.get(holder) or {}).get('expert_reports')
        if isinstance(reports, dict):
            fixed[holder] = {**report[holder], 'expert_reports': {
                kind: correct_expert(value, prices) for kind, value in reports.items()}}
    return fixed


def figure_issues(report):
    """바로잡지 못하고 남은 불일치입니다. 검토에서 초안을 돌려보낼 때 옳은 값을 함께 알려 줍니다."""
    facts = report.get('facts') or {}
    prices, totals = official_prices(facts), facts.get('supply_totals')
    issues = []
    for field in TEXT_FIELDS:
        value = report.get(field) or []
        for text in value if isinstance(value, list) else [value]:
            if wrong_general_count(text, totals):
                issues.append(f'일반공급 세대수가 청약홈 합계({totals["general"]:,}세대)보다 많습니다. 이 숫자를 그대로 쓰세요.')
            wrong = price_outside_official(text, prices)
            if wrong:
                issues.append(f'분양가가 청약홈 분양최고금액 범위({won_text(prices[0])}~{won_text(prices[-1])})를 벗어났습니다: {wrong[:100]}')
    return list(dict.fromkeys(issues))
