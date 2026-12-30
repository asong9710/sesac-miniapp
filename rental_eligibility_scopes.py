"""확인 가능한 공고 자격 문구를 판정 입력과 연결한다. 미확인 입력은 추정하지 않는다."""
from copy import deepcopy
from datetime import date
from hashlib import sha256
import re

from notice_contracts import Rule, Evidence


def eligibility_candidates(document):
    pages = document.get('pages') or []
    text = '\n'.join(page.get('text') or '' for page in pages)
    from rental_program_variants import direct_purchase_candidates
    direct = direct_purchase_candidates(document)
    if direct:
        return direct + spouse_candidates(document)
    family = (all(token in text for token in ('신혼', '전세임대Ⅱ', '예비신혼부부', '4순위'))
              and (all(token in text for token in ('130%', '200%')) or all(token in text for token in ('100%', '120%'))))
    general = all(token in text for token in ('일반 매입임대주택', '기입주자는 신청 불가', '사업대상지역', '장애인'))
    if not (family or general):
        return []
    found = []
    def add(field, operator, value, unit, page, quote, kind, **params):
        found.append({'field': field, 'operator': operator, 'value': value, 'unit': unit,
                      'pdf_page': page, 'quote': quote,
                      'scope': {'kind': kind, **params}})
    for page in pages:
        body = page.get('text') or ''
        if '신청자격' not in body or '무주택세대구성원' not in re.sub(r'\s+', '', body):
            continue
        match = re.search(r'(?:무주택\s*세대\s*구성원[^\n]*|아래의 세대구성원에 해당하는 사람 전원이 주택을 소유하고 있지 않은[^\n]*)', body)
        if match:
            add('homeless', 'required', None, '여부', page['pdf_page'], match.group(), 'household_home')
        if family:
            end = body.find('■ 소득')
            qualification = body[:end] if end > 0 and all(t in body[:end] for t in ('혼인 7년 이내','4순위')) else body
            if all(token in qualification for token in ('혼인 7년 이내', '2년 이내 출산', '6세 이하', '4순위')):
                add('family_eligible', 'required', None, '여부', page['pdf_page'], qualification,
                    'family_membership', program='신혼Ⅱ', requires_vehicle=bool(re.search(r'자동차\s*[\d,]+만원\s*이하',qualification)))
        if general:
            districts = re.search(r'서울시 해당 자치구\(([^)]+)\)', body)
            if districts:
                values = districts.group(1).split('/')
                if values and all(re.fullmatch(r'[가-힣]+구', value) for value in values):
                    add('registered_district', 'in', values, '자치구', page['pdf_page'], districts.group(), 'district')
            previous = re.search(r'일반 매입임대주택 기입주자는 신청 불가[^\n]*', body)
            if previous:
                add('not_prior_resident', 'required', None, '여부', page['pdf_page'], previous.group(), 'prior_resident')
            age = re.search(r'미성년자\((?:만\s*)?(\d+)세 미만\)[^\n]*', body)
            as_of = re.search(r'모집공고일\((20\d{2})\.(\d{1,2})\.(\d{1,2})\)', body)
            if age and as_of:
                cutoff = date(*map(int, as_of.groups())).isoformat()
                quote = body[min(as_of.start(), age.start()):max(as_of.end(), age.end())]
                add('age', '>=', int(age.group(1)), '세', page['pdf_page'], quote,
                    'notice_age', as_of=cutoff, minor_exceptions=True)
    if family:
        for page in pages:
            age = re.search(r'미성년자\((?:만\s*)?(\d+)세 미만\)[^\n]*', page.get('text') or '')
            if age:
                add('age', '>=', int(age.group(1)), '세', page['pdf_page'], age.group(),
                    'notice_age', as_of='신청일', minor_exceptions=True)
                break
    if general:
        for page in pages:
            body = page.get('text') or ''
            if all(token in body for token in ('신청자격 세부내역', '주거지원', '고령자', '장애인', '1순위')):
                quote = body.split('■ 소득')[0]
                elderly_age = re.search(r'(\d+)세 이상인 자', quote)
                as_of = next((item['scope']['as_of'] for item in found if item['scope']['kind'] == 'notice_age'), None)
                for route, case in [('1순위 복지', 'benefit'), ('1순위 주거지원', 'housing_urgent'),
                                    ('1순위 저소득 고령자', 'low_income_senior')]:
                    add('priority_eligible', 'required', None, '여부', page['pdf_page'], quote,
                        'general_priority', case=case, route=route,
                        minimum_age=int(elderly_age.group(1)) if elderly_age else None, as_of=as_of)
                break
    kinds = {item['scope']['kind'] for item in found}
    if family and (not {'household_home', 'family_membership', 'notice_age'}.issubset(kinds)
                   or '사업대상지역 : 전국' not in text):
        return []
    if general and not {'household_home', 'district', 'prior_resident', 'notice_age', 'general_priority'}.issubset(kinds):
        return []
    return found + spouse_candidates(document)


def spouse_candidates(document):
    for page in document.get("pages", []):
        text=page.get("text", "")
        match=re.search(r"배우자가\s*국내(?:에)?\s*거주하지\s*않는[\s\S]*?공급\s*신청이?\s*(?:불가|불가능)[^\n]*",text)
        if match:
            return [dict(field="spouse_eligible",operator="required",value=None,unit="여부",pdf_page=page["pdf_page"],quote=match.group(),scope={"kind":"spouse_registration"})]
    return []


def add_eligibility_rules(bundle, documents, rules):
    result = deepcopy(rules)
    for doc in documents:
        candidates = eligibility_candidates(doc)
        if not candidates:
            continue
        is_family = any(item['scope']['kind'] == 'family_membership' for item in candidates)
        direct = any(x['scope']['kind']=='direct_purchase_priority' for x in candidates)
        replaced_fields = {'age', 'homeless', 'residence', 'subscription_account', 'family_eligible',
                           'registered_district', 'not_prior_resident'} if is_family else {
                           'age', 'homeless', 'residence', 'registered_district', 'not_prior_resident'}
        replaced_fields |= {'spouse_eligible','priority_eligible','residence_eligible'}
        if direct:
            replaced_fields |= {'subscription_account'}
            # 숫자·별도 적용범위가 있는 제한은 없애지 않는다. 미지원 제한이 남으면
            # no_imported_asset_limits 관문에서 보류하며 원문 검토를 계속한다.
            result.rules=[r for r in result.rules if not (
                r.field in ('assets','car_value') and r.value is None
                and not r.scope_constraints and not r.exceptions and not r.missing_dependencies
                and any(result.evidence.get(e) and result.evidence[e].document_sha256==doc.get('sha256')
                        for e in r.evidence_ids))]
        # 자격 문구의 같은 원문만 대체한다. 다른 첨부에서 확인한 규칙을 지우지 않는다.
        result.rules = [rule for rule in result.rules if not (
            rule.field in replaced_fields and any(result.evidence.get(identity)
            and result.evidence[identity].document_sha256 == doc.get('sha256') for identity in rule.evidence_ids))]
        for item in candidates:
            identity = sha256(repr((bundle.version, doc.get('sha256'), item)).encode()).hexdigest()[:24]
            url = doc.get('source_url') or ''
            result.evidence[identity] = Evidence(doc.get('sha256', ''), item['pdf_page'], item['quote'],
                                                  f'{url}#page={item["pdf_page"]}' if url else '')
            route = item['scope'].get('route', '공통')
            result.rules.append(Rule(identity, bundle.key.provider, route, '전체', item['field'],
                item['operator'], item['value'], item['unit'], [identity], subject='본인',
                scope_constraints={'source_eligibility': item['scope']}))
        if not is_family and not direct:
            for rule in result.rules:
                if rule.scope_constraints.get('asset_birth_scope'):
                    rule.scope_constraints['route_applicability'] = ['1순위 장애인', '2순위 일반', '2순위 장애인']
    return result


def family_status(profile):
    newborn, priority = profile.get('newborn'), profile.get('general_priority')
    if newborn == '예' or priority == '지원대상 한부모가족':
        return True, 1
    married, recent, wedding = profile.get('marriage'), profile.get('marriage_7years'), profile.get('wedding')
    couple = married == '기혼' and recent == '예' or married == '미혼' and wedding == '예'
    children = profile.get('children')
    if couple:
        if newborn not in ('아니요',) or priority in (None, '', '모름'):
            return True, None
        if children in ('1명', '2명 이상'):
            return True, 2
        if children == '없음':
            return True, 3
        return True, None
    young = profile.get('child_under6')
    if young == '예' and (married == '기혼' or profile.get('single_parent') == '예'):
        return True, 4 if married == '기혼' else 2
    if (newborn == '아니요' and children == '없음' and priority == '해당 없음'
            and (married == '미혼' and wedding == '아니요' or married == '기혼' and recent == '아니요')):
        return False, None
    return None, None


def source_profile_value(profile, rule):
    scope = rule.scope_constraints['source_eligibility']
    kind = scope['kind']
    if kind == 'spouse_registration':
        value=profile.get('spouse_registration')
        return (True if value in ('배우자 없음','국내 거주 내국인','등록된 외국인 배우자') else
                False if value=='미등록 외국인·해외 거주 재외국민' else None)
    if kind == 'residence_unrestricted':
        return True
    if kind == 'direct_purchase_priority':
        value=profile.get('general_priority')
        if value in (None,'','모름'):return None
        return value in ('생계·의료급여 수급','주거·교육급여 수급','차상위계층','지원대상 한부모가족')
    if kind == 'household_home':
        if profile.get('home') == '주택 보유' or profile.get('family_home') == '주택 보유':
            return False
        return True if profile.get('family_home') == '모두 무주택' else None
    if kind == 'prior_resident':
        return {'예': False, '아니요': True}.get(profile.get('general_prior_resident'))
    if kind == 'district':
        requested = profile.get('application_district')
        if requested and requested != profile.get('registered_district'):
            return '신청 자치구와 주민등록 자치구 불일치'
        return profile.get('registered_district')
    if kind == 'family_membership':
        eligible, rank = family_status(profile)
        return eligible if eligible is False or rank is not None else None
    if kind == 'general_priority':
        priority = profile.get('general_priority')
        if priority in (None, '', '모름'):
            return None
        if scope['case'] == 'benefit':
            return priority in ('생계·의료급여 수급', '지원대상 한부모가족')
        if scope['case'] == 'housing_urgent':
            proof = profile.get('housing_urgent_proof')
            return (proof if type(proof) is bool else None) if priority == '주거지원 시급가구' else False
        if scope['case'] == 'low_income_senior':
            if priority != '저소득 고령자':
                return False
            proof = profile.get('low_income_senior_proof')
            if proof is False:
                return False
            try:
                born = profile.get('birth')
                born = date.fromisoformat(born) if isinstance(born, str) else born
                cutoff = date.fromisoformat(scope['as_of'])
                age = cutoff.year - born.year - ((cutoff.month, cutoff.day) < (born.month, born.day))
                if age < scope['minimum_age']:
                    return False
                return True if proof is True else None
            except (TypeError, ValueError, AttributeError):
                return None
    if kind == 'notice_age':
        born = profile.get('birth')
        try:
            if isinstance(born, str):
                born = date.fromisoformat(born)
            if not isinstance(born, date):
                return None
            cutoff = (date.fromisoformat(str(profile.get('application_date') or date.today()))
                      if scope['as_of'] == '신청일' else date.fromisoformat(scope['as_of']))
            age = cutoff.year - born.year - ((cutoff.month, cutoff.day) < (born.month, born.day))
            if age < rule.value and profile.get('minor_exception') != '해당 없음':
                return None
            return age
        except (TypeError, ValueError):
            return None
    return None
