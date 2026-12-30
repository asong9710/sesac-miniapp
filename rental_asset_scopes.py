"""원문 자산표의 기본·출생자녀 완화 열을 적용 대상과 함께 연결한다."""
from copy import deepcopy
from datetime import date
from hashlib import sha256
import re

from notice_contracts import Evidence, Rule

CHOICES = ('없음', '1명', '2명 이상')


def asset_scope_candidates(document):
    found = []
    for chunk in document.get('chunks', []):
        for table_index, table in enumerate(chunk.get('tables') or []):
            table_found = []
            sources = [(index, '\n'.join(str(cell or '') for cell in row),
                        (table.get('row_bboxes') or [None] * len(table['rows']))[index])
                       for index, row in enumerate(table.get('rows') or [])]
            # 중첩 셀의 값이 빠진 경우에도 같은 좌표로 잘라 얻은 표 원문을 대조한다.
            sources.append((None, table.get('text') or '', table.get('bbox')))
            for row_index, text, bbox in sources:
                if table_found:
                    break
                compact = re.sub(r'\s+', '', text)
                # 금액의 개수만으로 열을 추정하지 않고 지원하는 머리글·각주를 함께 확인한다.
                basic_header = ('자녀가없거나' in compact and '출생한자녀만있는경우' in compact
                                or '없음(기준)' in compact)
                if not all(token in compact for token in (
                        '1인(+10%p)', '2인이상(+20%p)', '태아', '입양', '기준일이전',
                        '기존미성년자녀', '같은세대별주민등록표')) or not basic_header:
                    continue
                if not re.search(r'최대2(?:인)?자녀', compact):
                    continue
                cutoff = re.search(r'(20\d{2}|\d{2})[.년]\s*(\d{1,2})[.월]\s*(\d{1,2})[.일]?\s*이후', text)
                if not cutoff:
                    continue
                year, month, day = map(int, cutoff.groups())
                try:
                    cutoff_date = date(year + 2000 if year < 100 else year, month, day).isoformat()
                except ValueError:
                    continue
                limits = {}
                for line in text.splitlines():
                    field = 'assets' if '총자산가액' in line else 'car_value' if '자동차가액' in line else None
                    if not field:
                        continue
                    values = re.findall(r'(\d{1,3}(?:,\d{3})+)\s*원\s*이하', line)
                    if len(values) == 3:
                        limits[field] = (line.strip(), [int(value.replace(',', '')) for value in values])
                # 자동차 기준이 없는 자산 단독 표도 그대로 읽고 없는 열은 생성하지 않는다.
                if not limits:
                    continue
                reference = ('공고일' if '공고일기준태아' in compact else
                             '신청일' if '신청일기준태아' in compact else None)
                if not reference:
                    continue
                explicit_base = re.search(r'\((\d{2,3})%\)', compact)
                for field, (quote, amounts) in limits.items():
                    for index, (choice, amount) in enumerate(zip(CHOICES, amounts)):
                        table_found.append({'field': field, 'value': amount, 'unit': '원',
                                      'pdf_page': table.get('pdf_page', chunk['pdf_page']),
                                      'quote': quote, 'scope_quote': text, 'bbox': bbox,
                                      'table_index': table_index, 'row_index': row_index,
                                      'asset_birth_scope': {'profile_key': 'recent_children', 'choice': choice,
                                          'bonus_pp': index * 10, 'cutoff_date': cutoff_date,
                                          'reference_event': reference,
                                          'base_percent': int(explicit_base.group(1)) if explicit_base else None,
                                          'includes_fetus_and_adoption': True,
                                          'includes_older_minor_if_qualifying_child': True,
                                          'same_household_required': True, 'maximum_children': 2}})
            found.extend(table_found)
    return found


def add_asset_scope_rules(bundle, documents, rules):
    result = deepcopy(rules)
    for document in documents:
        candidates = asset_scope_candidates(document)
        fields = {item['field'] for item in candidates}
        if not fields:
            continue
        # 같은 원문의 표로 뒷받침되는 금액만 교체하고 다른 자료·별도 기준은 보존한다.
        covered = {(item['field'], item['value']) for item in candidates}
        def replaced(rule):
            if rule.scope_constraints and not rule.scope_constraints.get('asset_birth_scope'):
                return False
            multiplier = {'원': 1, '만원': 10000, '천원': 1000}.get(rule.unit)
            if (rule.field not in fields or multiplier is None or type(rule.value) not in (int, float)
                    or (rule.field, rule.value * multiplier) not in covered):
                return False
            return any(result.evidence.get(identity)
                       and result.evidence[identity].document_sha256 == document.get('sha256')
                       for identity in rule.evidence_ids)
        result.rules = [rule for rule in result.rules if not replaced(rule)]
        for item in candidates:
            identity = sha256(repr((bundle.version, document.get('sha256'), item)).encode()).hexdigest()[:24]
            source_url = document.get('source_url') or ''
            result.evidence[identity] = Evidence(document_sha256=document.get('sha256', ''),
                pdf_page=item['pdf_page'], quote=item['quote'], bbox=item['bbox'],
                source_url=f'{source_url}#page={item["pdf_page"]}' if source_url else '',
                scope_page=item['pdf_page'], scope_quote=item['scope_quote'], scope_bbox=item['bbox'])
            result.rules.append(Rule(identity, bundle.key.provider, '공통', '전체', item['field'], '<=',
                item['value'], '원', [identity], subject='해당 세대',
                scope_constraints={'asset_birth_scope': item['asset_birth_scope']}))
    return result


def select_asset_scope_rules(profile, rules):
    """출생자녀 범위를 먼저 선택해 소득 경로마다 공통 자산 규칙으로 적용한다."""
    result = deepcopy(rules)
    other, groups = [], {}
    for rule in result.rules:
        scope = rule.scope_constraints.get('asset_birth_scope')
        if scope:
            key = (rule.field, rule.route, rule.target_group, rule.subject, scope['cutoff_date'])
            groups.setdefault(key, []).append(rule)
        else:
            other.append(rule)
    for group in groups.values():
        scope = group[0].scope_constraints['asset_birth_scope']
        # 기존 화면의 recent_children은 2023-03-28 기준으로 집계한 적용 자녀 수다.
        profile_cutoff = profile.get('asset_birth_cutoff_date', '2023-03-28')
        choice = profile.get(scope['profile_key']) if profile_cutoff == scope['cutoff_date'] else None
        matched = [rule for rule in group if rule.scope_constraints['asset_birth_scope']['choice'] == choice]
        selected = matched[0] if len(matched) == 1 else group[0]
        if len(matched) != 1:
            selected.exceptions.append('기준일 이후 출생자녀 자산 완화 구분 확인 필요')
        # 대상 선택은 끝났으므로 소득 가구원수/순위와 별개의 판정 경로를 만들지 않는다.
        selected.scope_constraints = ({'route_applicability': selected.scope_constraints['route_applicability']}
                                      if selected.scope_constraints.get('route_applicability') else {})
        selected.unit_scope = ''
        other.append(selected)
    result.rules = other
    return result
