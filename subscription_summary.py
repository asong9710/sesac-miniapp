"""분양 청약 상세 '요약' 탭의 질문과 답, 한눈에 보기 표와 목록 카드의 시세·역 한마디.

모델이 쓴 글이 아니라, 저장된 시세 비교·생활시설·물량·납부 자료를 정해진 틀에 넣어 만듭니다.
그래서 공고를 다시 분석하지 않아도 되고, 자료에 없는 말은 나오지 않습니다."""
import re
from datetime import date
from html import escape

from search import money
from subscription_conditions import _flag

UNKNOWN = '공고문에서 확인'
NEAR = {'공원': 500, '전철역': 800, '버스정류장': 300}  # 직선거리(m). 이보다 멀면 가깝다고 적지 않습니다.
RULES = [('resale_restriction', '전매 제한'), ('rewinning_restriction', '재당첨 제한'), ('residence_obligation', '거주 의무')]


def _won(value):
    return money(value).removesuffix(' 원').removesuffix('원')


def _span(values):
    """9억 4,500만 ~ 12억 9,700만 원. 값이 하나면 하나만 적습니다."""
    low, high = min(values), max(values)
    return f'{_won(low)} 원' if low == high else f'{_won(low)}~{_won(high)} 원'


def _sizes(labels):
    sizes = sorted({int(found.group()) for label in labels if (found := re.match(r'\d+', label.lstrip('0')))})
    return '·'.join(map(str, sizes)) + '㎡' if sizes else ''


def short_type(scope):
    """059.9569A → 59A"""
    found = re.match(r'0*(\d+)(?:\.\d+)?\s*([A-Za-z]*)', str(scope or '').strip())
    return found.group(1) + found.group(2).upper() if found else str(scope or '')


def supply_types(facts, selection=None):
    """이 공급 유형에 물량이 있는 주택형: [{label, count, price}]. 가격은 원 단위입니다."""
    if selection is not None:
        return [{'label': short_type(item['type']), 'count': item['count'],
                 'price': item['price'] * 10000 if type(item.get('price')) is int else None}
                for item in selection.get('items') or []]
    return [{'label': short_type(item.get('type')), 'count': item.get('special_units'), 'price': item.get('price_won')}
            for item in facts.get('housing_types') or [] if item.get('special_units') != 0]


def compare_groups(market):
    """주택형을 시세보다 낮음 · 높음 · 비교 못 함으로 나눕니다. 거래가 3건 미만이면 견주지 않습니다."""
    groups = {'low': [], 'high': [], 'unknown': []}
    for row in (market or {}).get('unit_comparisons') or []:
        label = short_type((row.get('comparison') or {}).get('unit_scope'))
        price, median, deals = row.get('supply_price_won'), row.get('median_price_won'), len(row.get('transactions') or [])
        if not label:
            continue
        if type(price) is not int or type(median) is not int or deals < 3:
            # 분양가를 모르는 것과 거래가 모자란 것은 다른 말입니다. 거래가 모자랄 때만 그렇게 적습니다.
            groups['unknown'].append({'label': label, 'few': deals < 3})
        elif price != median:
            groups['low' if price < median else 'high'].append(
                {'label': label, 'gap': abs(median - price), 'median': median, 'deals': deals,
                 'scope': str(row.get('scope_label') or '같은 법정동')})
    return groups


def compare_size_rows(comparisons):
    """시세 표의 줄: 크기와 견준 거래가 같은 타입끼리 묶고, 분양가는 그중 가장 비싼 것으로 둡니다.
    gap 은 분양가 - 거래 중간값이고, 거래가 3건 미만이거나 값을 모르면 None 입니다."""
    found = {}
    for row in comparisons or []:
        label = re.match(r'(\d+)(.*)', short_type((row.get('comparison') or {}).get('unit_scope')))
        if not label:
            continue
        price, median, deals = row.get('supply_price_won'), row.get('median_price_won'), len(row.get('transactions') or [])
        median = median if type(median) is int and deals >= 3 else None
        line = found.setdefault((int(label.group(1)), median, deals),
                                {'size': label.group(1), 'kinds': [], 'price': None, 'median': median, 'deals': deals})
        if label.group(2) and label.group(2) not in line['kinds']:
            line['kinds'].append(label.group(2))
        if type(price) is int:
            line['price'] = max(price, line['price'] or 0)
    for line in found.values():
        line['gap'] = line['price'] - line['median'] if line['price'] is not None and line['median'] is not None else None
    return [found[key] for key in sorted(found, key=lambda key: (key[0], key[1] or 0, key[2]))]


def _dong(facts, market):
    for row in (market or {}).get('unit_comparisons') or []:
        names = (row.get('comparison') or {}).get('districts') or []
        if names:
            return str(names[0])
    found = re.search(r'\s(\S+(?:동|읍|면|가))(?=\s|\d|$)', str(facts.get('address') or ''))
    return found.group(1) if found else ''


def _near(location):
    places = (location or {}).get('places') or {}
    return [name for name, limit in NEAR.items()
            if isinstance(places.get(name), (list, tuple)) and len(places[name]) == 2
            and isinstance(places[name][1], (int, float)) and places[name][1] <= limit]


def _where(rows, dong):
    """견준 거래가 어느 동네 것인지 적습니다."""
    scopes = {row['scope'] for row in rows}
    scope = next(iter(scopes)) if len(scopes) == 1 else ''
    return ('주변' if not scope else '이웃 동네' if scope.startswith('인접') else
            '같은 시·군·구' if scope.startswith('같은 시') else dong or '같은 동')


def _gap_sentence(rows, word, dong, lead=''):
    medians = {row['median'] for row in rows}
    # 거래가 몇 건 안 되면 건수를 드러내, 덜 확실한 비교임을 알 수 있게 합니다.
    few = min(row['deals'] for row in rows)
    deals = f'비슷한 집 거래 {few}건의 중간값' if few < 10 and len(medians) == 1 else '비슷한 집의 최근 거래 중간값'
    middle = f'({_won(next(iter(medians)))} 원)' if len(medians) == 1 else ''
    return (f"{lead}<b>{_sizes([row['label'] for row in rows])}</b>는 분양가가 {escape(_where(rows, dong))} {deals}{middle}보다 "
            f"{_span([row['gap'] for row in rows])} {word}")


def _size_set(rows):
    return {found.group() for row in rows if (found := re.match(r'\d+', row['label']))}


def _only(rows, unknown):
    """일부 크기만 견줬으면 그 크기를 앞에 적습니다. 크기로 가를 수 없으면 '일부'라고만 적습니다."""
    if not unknown:
        return ''
    return '일부 ' if _size_set(rows) & _size_set(unknown) else _sizes([row['label'] for row in rows]) + '만 '


def _limited(market, selection):
    """이 공급 유형에 물량이 있는 주택형의 비교만 남깁니다."""
    labels = {short_type(item['type']) for item in (selection or {}).get('items') or []}
    rows = (market or {}).get('unit_comparisons') or []
    return {'unit_comparisons': [row for row in rows if not labels
                                 or short_type((row.get('comparison') or {}).get('unit_scope')) in labels]}


def gap_label(market, selection=None):
    """목록 카드의 '비슷한 집 시세보다' 한마디: (색, 글). 견줄 수 없으면 까닭을 적습니다."""
    market = _limited(market, selection)
    groups = compare_groups(market)
    low, high, unknown = groups['low'], groups['high'], groups['unknown']
    if low and high:
        return '', '주택형마다 다름'
    if low or high:
        rows = low or high
        span = _span([row['gap'] for row in rows]).removesuffix(' 원')
        return ('lo', f'{_only(rows, unknown)}{span} 낮음') if low else ('hi', f'{_only(rows, unknown)}{span} 높음')
    if any(row['few'] for row in unknown):
        return 'unk', '비교할 거래 부족'
    return ('', '시세와 같음') if market['unit_comparisons'] and not unknown else ('unk', '시세 자료 없음')


def _place(location, kind):
    value = ((location or {}).get('places') or {}).get(kind)
    return (str(value[0]), int(value[1])) if isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[1], (int, float)) else None


def station_label(location):
    """목록 카드의 가까운 역. 생활시설은 반경 1km까지만 찾으므로, 없으면 그 범위에서 없다고 적습니다."""
    station = _place(location, '전철역')
    if station:
        return f'{station[0]} {station[1]:,}m'
    return '역 1km 안에 없음' if (location or {}).get('places') else '위치 자료 없음'


def _price_answer(facts, market, selection, dong):
    groups = compare_groups(market)
    low, high, unknown = groups['low'], groups['high'], groups['unknown']
    prices = [item['price'] for item in supply_types(facts, selection) if type(item['price']) is int]
    price = f'분양가는 {_span(prices)}(타입별 최고가)이에요.' if prices else ''
    if low and high:
        head, tone = '주택형마다 달라요', ''
        body = [_gap_sentence(low, '낮아요.', dong), _gap_sentence(high, '높아요.', dong, '반대로 ')]
    elif low or high:
        rows = low or high
        gaps = [row['gap'] for row in rows]
        # 10억 원이 넘는 차이는 억 단위로 줄여 적습니다. 정확한 값은 시세 탭에 있습니다.
        ends = [f'{round(value / 1e8)}억' for value in (min(gaps), max(gaps))]
        span = _span(gaps) if min(gaps) < 1e9 else '약 ' + '~'.join(dict.fromkeys(ends)) + ' 원'
        head, tone = f"{_only(rows, unknown)}비슷한 집 시세보다 {span} {'낮아요' if low else '높아요'}", 'lo' if low else 'hi'
        deals = min(row['deals'] for row in rows)
        few = f' 비교한 거래가 {deals}건뿐인 주택형이 있어요.' if deals < 10 else ''
        body = [price, f'{escape(_where(rows, dong))} 비슷한 집의 최근 거래 중간값과 견줬어요.{few}']
    elif unknown or not market['unit_comparisons']:
        return '시세보다 싼지 비싼지 아직 알 수 없어요', 'unk', [price, '비교할 거래가 부족해요.']
    else:
        return '비슷한 집 시세와 같아요', '', [price]
    missing = [row for row in unknown if not _size_set([row]) & _size_set(low + high)]
    lack = f"{_sizes([row['label'] for row in missing])}는 비교할 자료가 부족해요. " if missing else ''
    return head, tone, body + [lack + '거래 시점·연식·층이 달라 차이는 확정 수익이 아니에요.']


def _contract_days(facts):
    """모든 주택형의 계약 기간이 같을 때만 '2027년 1월 30일~2월 13일'로 적습니다."""
    days = {(p.get('due_from'), p.get('due_to')) for plan in facts.get('unit_plans') or []
            for p in plan.get('payments') or [] if p.get('days_after_contract') == 0}
    try:
        start, end = (date.fromisoformat(str(value)) for value in next(iter(days))) if len(days) == 1 else (None, None)
    except ValueError:
        return ''
    if not start:
        return ''
    tail = '' if start == end else f'~{end.month}월 {end.day}일' if start.year == end.year else f'~{end.year}년 {end.month}월 {end.day}일'
    return f'{start.year}년 {start.month}월 {start.day}일{tail}'


def _money_answer(facts):
    deposit = _deposit(facts)
    if not deposit:
        return '계약금은 공고문에서 확인해 주세요', 'unk', ['공고문 납부표에서 계약금을 확실히 읽지 못했어요.']
    main, small = deposit
    head = f'계약할 때 {main}' if small == '계약 때 내는 돈' else small.replace('계약 때', '계약할 때', 1)
    share = f'계약금은 {main}예요.' if main.startswith('분양가의') else ''
    days = _contract_days(facts)
    return head, '', [' '.join(part for part in (share, f'계약 기간은 {days}이에요.' if days else '') if part),
                      '중도금과 잔금은 납부 일정 탭에서 볼 수 있어요.']


def _place_answer(location):
    station, school = _place(location, '전철역'), _place(location, '학교')
    rest = [f'{kind} {found[1]:,}m' for kind in ('편의점', '약국', '공원', '버스정류장') if (found := _place(location, kind))]
    if not (station or school or rest):
        return '주변 시설을 아직 확인하지 못했어요', 'unk', ['단지 위치를 확인하면 역과 학교까지의 거리를 보여 드려요.']
    head = ', '.join(f'{escape(name)} {meters:,}m' for name, meters in filter(None, (station, school)))
    if not station:
        head = '1km 안에 전철역이 없어요' + (f', {head}' if head else '')
    return head, '', [' · '.join(rest), '모두 직선거리라 실제로 걷는 거리는 더 길어요.']


def _care_answer(facts):
    known, unread = _restrictions(facts)
    head = ' · '.join(escape(item) for item in known) or '전매·거주 제한은 공고문에서 확인해 주세요'
    body = [f"{' · '.join(unread)}: 공고문에서 확인해 주세요."] if known and unread else []
    return head, '' if known else 'unk', body + ['확장비와 옵션이 분양가에 들어 있는지도 공고문에서 확인하세요.']


def question_markup(facts, contexts, selection=None):
    """처음 보는 사람이 궁금해할 네 가지를 묻고 답합니다. 자료가 없으면 답을 지어내지 않고 그렇게 적습니다."""
    market = _limited(contexts.get('market'), selection)
    rows = [('가격은 어떤가요?', _price_answer(facts, market, selection, _dong(facts, market))),
            ('돈은 언제 드나요?', _money_answer(facts)),
            ('살기는 어떤가요?', _place_answer(contexts.get('location'))),
            ('조심할 점은요?', _care_answer(facts))]
    return '<dl class="s-qa">' + ''.join(
        f'<div><dt>{ask}</dt><dd><b{f" class={tone}" if tone else ""}>{head}</b>'
        + ''.join(f'<span>{line}</span>' for line in body if line) + '</dd></div>'
        for ask, (head, tone, body) in rows) + '</dl>'


def summary_sentences(facts, contexts, selection=None, route_label='특별공급', today=None):
    """검토할 분 · 다른 선택부터 볼 분의 문장 목록입니다. 값은 이미 HTML로 안전하게 바꾼 것입니다."""
    today = today or date.today()
    market, location = _limited(contexts.get('market'), selection), contexts.get('location') or {}
    groups, dong, near = compare_groups(market), _dong(facts, market), _near(location)
    high, unknown = groups['high'], groups['unknown']
    move_in = re.match(r'(20\d{2})\D?(0[1-9]|1[0-2])', str(facts.get('move_in') or ''))
    place = escape(dong)

    fit = []
    if place or near:
        fit.append(' '.join(part for part in (f'{place} 주변에서 생활하고,' if place and near else f'{place} 주변에서 생활하는' if place else '',
                                              f"{'과 '.join(near[:2])}이 가까운 곳을 찾는" if near else '', '가구.') if part))
    types = [item for item in supply_types(facts, selection) if type(item['count']) is int]
    most = max((item['count'] for item in types), default=0)
    top = [item for item in types if item['count'] == most]
    # 시세보다 비싼 타입을 물량이 많다는 까닭으로 먼저 보라고 하지 않습니다.
    if len(types) > 1 and len(top) == 1 and top[0]['label'] not in {row['label'] for row in high}:
        size = re.match(r'\d+', top[0]['label'])
        why = '작은 집을 찾는다면' if size and int(size.group()) <= 60 else '당첨 물량을 먼저 본다면'
        fit.append(f"{why} {escape(route_label)} 물량이 {most:,}세대로 가장 많은 {escape(top[0]['label'])}{'를' if re.search('[A-KO-QS-Z]$', top[0]['label']) else ' 타입을'} 먼저 살펴볼 만해요.")

    other = []
    if high:
        near_home = {row['scope'] for row in high} == {'같은 법정동'} and place
        other.append(f"{_sizes([row['label'] for row in high])}를 시세보다 싸게 사고 싶은 분은 {place if near_home else '주변'}의 기존 아파트부터 비교해보세요.")
    few = [row['label'] for row in unknown if row['few']]
    if few:
        other.append(f'{_sizes(few)}는 비교할 거래가 3건도 안 돼서, 시세를 더 알아본 뒤 정하는 게 좋아요.')
    if len(other) < 2 and move_in and (int(move_in.group(1)) - today.year) * 12 + int(move_in.group(2)) - today.month >= 12:
        other.append(f'입주가 급한 분은 입주 예정이 {move_in.group(1)}년 {int(move_in.group(2))}월이라, 이미 지어진 집부터 비교해보세요.')

    return {'fit': fit, 'other': other}


def summary_markup(sentences):
    lines = lambda items: ''.join(f'<span>{item}</span>' for item in items)
    boxes = ''.join(f'<div class="{tone}"><h6>{title}</h6><p>{lines(sentences[key])}</p></div>'
                    for key, tone, title in (('fit', 'good', '이런 분은 검토해보세요'), ('other', 'other', '이런 분은 다른 선택부터 보세요'))
                    if sentences[key])
    return f'<div class="s-duo">{boxes}</div>' if boxes else ''


def _contract_payments(plan):
    """(계약 때 내는 회차, 계약 며칠 뒤 이어 내는 회차 또는 None). 회차가 날짜순이 아닐 수 있어 순서로 짐작하지 않습니다."""
    payments = plan['payments']
    at_contract = [p for p in payments if p.get('days_after_contract') == 0]
    if len(at_contract) != 1:
        return None
    later = sorted((p for p in payments if p.get('days_after_contract')), key=lambda p: p['days_after_contract'])
    return at_contract[0], later[0] if later else None


def _deposit(facts):
    """(굵은 값, 작은 설명). 계약금으로 보기 어려운 비율(20% 초과)이면 적지 않습니다."""
    plans = [plan for plan in facts.get('unit_plans') or []
             if plan.get('amount_status') == 'verified' and type(plan.get('price_won')) is int and plan['price_won'] > 0
             and all(type(p.get('amount_won')) is int for p in plan.get('payments') or [])]
    pairs = [_contract_payments(plan) for plan in plans]
    if not pairs or None in pairs:
        return None
    first = [now['amount_won'] for now, _ in pairs]
    one = {amount * 100 / plan['price_won'] for amount, plan in zip(first, plans)}
    if max(one) > 20:
        return None
    if len(one) == 1 and next(iter(one)).is_integer():
        return f'분양가의 {int(next(iter(one)))}%', f'계약 때 {_span(first)}'
    if all(later for _, later in pairs):
        two = {(now['amount_won'] + later['amount_won']) * 100 / plan['price_won'] for (now, later), plan in zip(pairs, plans)}
        days = {later['days_after_contract'] for _, later in pairs}
        if len(two) == 1 and next(iter(two)) in (10, 20) and len(days) == 1:
            return f'분양가의 {int(next(iter(two)))}%', f'계약 때 {_span(first)}, 나머지는 {next(iter(days))}일 안에'
    return _span(first), '계약 때 내는 돈'


def with_notice_rules(facts, base_facts):
    """특별공급 분석에 빠진 전매·재당첨·거주 의무를 같은 공고의 전체 분석에서 채웁니다.

    공고 전체에 걸린다고 적힌 규칙만 가져옵니다. 특정 주택형에만 붙은 값은 유형이 달라질 수 있어 두고 옵니다."""
    rules = list(facts.get('verified_rules') or [])
    have = {rule.get('field') for rule in rules if str(rule.get('value') or '').strip()}
    whole = {'', '전체', '공통'}
    extra = [rule for rule in (base_facts or {}).get('verified_rules') or []
             if rule.get('field') in {field for field, _ in RULES} - have
             and str(rule.get('unit_scope') or '').strip() in whole]
    return {**facts, 'verified_rules': rules + extra}


def _restrictions(facts):
    """전매 · 재당첨 · 거주 의무: (읽은 것, 공고문에서 확인할 것)"""
    known, unread = [], []
    for field, label in RULES:
        found = {re.sub(r'\s+', ' ', f"{rule.get('value') or ''} {rule.get('unit') or ''}").strip()
                 for rule in facts.get('verified_rules') or [] if rule.get('field') == field and str(rule.get('value') or '').strip()}
        # 값이 여럿이거나 문장째 들어온 값은 표에 줄여 적으면 틀릴 수 있어 공고문으로 넘깁니다.
        value = found.pop() if len(found) == 1 else ''
        since = re.search(r'당첨자\s*발표일.*로부터\s*(\d+\s*(?:년|개월))$', value)
        value = f'당첨 발표일부터 {since.group(1)}' if since else value
        if value and len(value) <= 24:
            known.append(f'{label} {value}')
        else:
            unread.append(label)
    return known, unread


def _regulation(facts):
    regulation = facts.get('regulation') or {}
    flags = [(_flag(regulation.get('overheated')), '투기과열지구'), (_flag(regulation.get('adjustment')), '조정대상지역')]
    names = [name for value, name in flags if value]
    lines, unread = [], []
    if names:
        lines.append(' · '.join(names))
    elif all(value is False for value, _ in flags):
        lines.append('규제지역 아님')
    else:
        unread.append('규제지역')
    caps = regulation.get('price_cap_sources') or {}
    values = {(caps.get(name) or {}).get('value') for name in ('api', 'document')} - {None}
    if len(values) == 1 and not caps.get('conflict'):
        lines.append('분양가상한제 ' + ('적용' if values.pop() else '미적용'))
    else:
        unread.append('분양가상한제')
    known, missing = _restrictions(facts)
    unread += missing
    if known:
        lines.append(' · '.join(known))
    return lines, unread


def overview_table(facts, selection=None, route_label='특별공급'):
    """공고 뼈대를 여덟 칸(2×4)으로 요약합니다. 읽지 못한 칸은 비우지 않고 공고문에서 확인하라고 적습니다."""
    cell = lambda value, small='', strong=True: ((f'<b>{escape(value)}</b>' if strong else escape(value))
                                                 + (f'<br><small>{escape(small)}</small>' if small else ''))
    unknown = f'<span class="s-unk">{UNKNOWN}</span>'
    totals = facts.get('supply_totals') or {}
    special, general = (totals.get(key) if type(totals.get(key)) is int else None for key in ('special', 'general'))
    whole = special + general if special is not None and general is not None else facts.get('total_units')
    types = supply_types(facts, selection)
    prices = [item['price'] for item in types if type(item['price']) is int]
    sizes = _sizes([item['label'] for item in types])
    found = re.match(r'(20\d{2})\D?(0[1-9]|1[0-2])', str(facts.get('move_in') or ''))
    deposit = _deposit(facts)
    lines, unread = _regulation(facts)
    rules = '<br>'.join(escape(line) for line in lines)
    if unread:
        rules += ('<br>' if rules else '') + f"<small>{escape(' · '.join(unread))}</small> {unknown}"
    # 무순위처럼 특별공급 없이 남은 물량만 파는 공고는 일반공급이라고 부르지 않습니다.
    rest = '일반공급' if special or route_label in {'특별공급', '1순위', '2순위'} else route_label
    parts = [f'{name} <b>{count:,}세대</b>' if name == route_label else f'{name} {count:,}세대'
             for name, count in (('특별공급', special), (rest, general)) if count]
    cells = [('공급 위치', escape(str(facts.get('address') or '')) or unknown),
             ('입주 예정', cell(f'{found.group(1)}년 {int(found.group(2))}월') if found else unknown),
             ('공급 규모', f'이번 분양 <b>{int(whole):,}세대</b>' if whole else unknown),
             ('공급 구성', ' · '.join(parts) or unknown),
             ('주택형', cell('전용 ' + sizes, f'{route_label} {len(types)}개 타입', False) if sizes else unknown),
             ('분양가', cell(_span(prices).replace('~', ' ~ '), '타입별 최고가') if prices else unknown),
             ('계약금', cell(*deposit) if deposit else unknown),
             ('규제 사항', rules)]
    rows = ''.join('<tr>' + ''.join(f'<th scope="row">{name}</th><td>{value}</td>' for name, value in cells[i:i + 2]) + '</tr>'
                   for i in range(0, len(cells), 2))
    return f'<h5 class="s-h">한눈에 보기</h5><table class="s-t"><tbody>{rows}</tbody></table>'
