"""공급 유형별 물량과 공고문 주택형의 보수적인 연결."""
from collections import Counter
from decimal import Decimal, InvalidOperation
import re


def _count(value):
    if value is None or isinstance(value, bool) or str(value).strip() == '':
        return None
    text = str(value).strip().replace(',', '')
    return int(text) if text.isdigit() else None


def supply_selection(rows, kind):
    selected, unknown = [], []
    for row in rows:
        general = _count(row.get('SUPLY_HSHLDCO'))
        special = _count(row.get('SPSPLY_HSHLDCO'))
        if kind == 'special':
            count = special
        elif kind == 'general':
            count = general
        else:
            count = general
        item = {'type': str(row.get('HOUSE_TY') or row.get('TP') or ''),
                'count': count, 'price': _count(row.get('LTTOT_TOP_AMOUNT') or row.get('SUPLY_AMOUNT'))}
        if count is None:
            unknown.append(item)
        elif count > 0:
            selected.append(item)
    return {'items': selected, 'unknown': unknown, 'total': sum(item['count'] for item in selected) if rows and not unknown else None,
            'complete': bool(rows) and not unknown, 'kind': kind}


def route_selection(rows, route, routes):
    """카드의 접수 일정에 맞는 물량입니다.

    신혼희망타운은 전부 특별공급으로 집계되면서 접수 일정은 1·2순위로만 나옵니다. 일반공급이
    0세대로 확인되고 특별공급 접수 일정이 따로 없을 때만, 그 일정에 특별공급 물량을 보여 줍니다."""
    selection = supply_selection(rows, route['kind'])
    if (route['kind'] == 'general' and selection['complete'] and not selection['items']
            and not any(item.get('kind') == 'special' for item in routes)):
        return supply_selection(rows, 'special')
    return selection


def _type_key(value):
    match = re.match(r'^\s*0*(\d+(?:\.\d+)?)([A-Za-z]?)', str(value or ''))
    if not match:
        return None
    try:
        return int(Decimal(match.group(1))), match.group(2).upper()
    except InvalidOperation:
        return None


def scope_allowed(scope, selection, all_rows):
    """약식 주택형이 유일하게 연결되는 경우에만 해당 공급 유형에 표시."""
    key = _type_key(scope)
    if key is None:
        return False
    counts = Counter(_type_key(row.get('HOUSE_TY') or row.get('TP')) for row in all_rows)
    return counts[key] == 1 and key in {_type_key(item['type']) for item in selection['items']}
