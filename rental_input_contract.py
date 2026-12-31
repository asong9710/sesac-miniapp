"""승인 임대 규칙에 맞는 추가 질문과 입력 의존 관계를 만든다."""
from datetime import date


_INPUTS = {
    'spouse_registration': ('배우자 여부·국내 거주 및 등록 상태', ['배우자 없음','국내 거주 내국인','등록된 외국인 배우자','미등록 외국인·해외 거주 재외국민','모름'], '공고의 배우자 국내 거주·외국인 등록 요건을 확인합니다.'),
    'family_home': ('세대구성원 모두 무주택인가요?', ['모두 무주택', '주택 보유', '모름'],
                    '공고의 무주택 기준은 세대구성원 전체를 봅니다.'),
    'registered_district': ('현재 주민등록 시·군·구', [], '공고에 적힌 모집 대상 지역을 확인합니다.'),
    'application_district': ('신청할 지역', [], '신청 지역이 주민등록 지역 기준과 맞는지 비교합니다.'),
    'general_prior_resident': ('일반 매입임대주택에 현재 입주 중인가요?', ['아니요', '예', '모름'],
                               '공고에서 일반 매입임대 기입주자 신청을 제한합니다.'),
    'general_priority': ('복지·주거지원 우선 자격',
                         ['해당 없음', '생계·의료급여 수급', '지원대상 한부모가족', '주거지원 시급가구', '저소득 고령자', '모름'],
                         '원문에서 정한 1순위 자격 경로를 선택합니다.'),
    'general_disability': ('장애인등록 대상인가요?', ['예', '아니요', '모름'],
                           '장애인 전용 소득 경로의 적용 여부를 확인합니다.'),
    'general_members': ('소득 검증 가구원 수', [], '공고의 가구원 수별 소득 기준을 적용합니다.'),
    'family_members': ('소득 검증 가구원 수 (태아 포함)', [], '공고의 가구원 수별 소득 기준을 적용합니다.'),
    'household_monthly': ('세대 합산 월평균소득 (만원)', [], '공고의 합산 대상에 맞춘 세전 월평균소득을 입력합니다.'),
    'family_monthly': ('본인·부모 합산 월평균소득 (만원)', [], '공고에서 정한 본인·부모 합산 소득을 입력합니다.'),
    'household_assets': ('세대 합산 총자산 (만원)', [], '부동산·금융자산·자동차에서 부채를 뺀 세대 합산액입니다.'),
    'household_car': ('세대 자동차 최고가액 (만원)', [], '세대구성원 보유 차량 중 최고가액을 입력합니다.'),
    'both_earn': ('본인과 배우자 모두 근로·사업소득이 있나요?', ['예', '아니요', '모름'],
                  '맞벌이 소득 기준 적용 여부를 확인합니다.'),
    'recent_children': ('자산 기준에 적용할 출생자녀 수', ['없음', '1명', '2명 이상', '모름'],
                        '원문 기준일·태아·입양·동일 세대 조건에 따른 적용 구분입니다.'),
    'marriage_7years': ('혼인신고 후 7년 이내인가요?', ['예', '아니요', '모름'],
                        '신혼Ⅱ 공급 순위 경로를 확인합니다.'),
    'wedding': ('입주 전 혼인 예정인가요?', ['예', '아니요', '모름'],
                '예비신혼부부 공급 경로를 확인합니다.'),
    'single_parent': ('한부모가족에 해당하나요?', ['예', '아니요', '모름'],
                      '신혼Ⅱ의 한부모 공급 경로를 확인합니다.'),
    'child_under6': ('6세 이하 자녀가 있나요?', ['예', '아니요', '모름'],
                     '혼인 7년 초과 또는 한부모 공급 순위에서 적용 여부를 확인합니다.'),
    'housing_urgent_proof': ('주거지원 시급가구 원문 요건을 충족하나요?', ['예', '아니요', '모름'],
                             '본인이 공고에 적힌 주거 곤란·지원 요건 충족 여부를 입력합니다. 서류의 진위는 앱이 확인하지 않습니다.'),
    'low_income_senior_proof': ('저소득 고령자 원문 요건을 충족하나요?', ['예', '아니요', '모름'],
                                '본인이 공고에 적힌 지원 요건 충족 여부를 입력합니다. 서류의 진위는 앱이 확인하지 않습니다.'),
    'minor_exception': ('미성년 신청 예외를 적용할 수 있나요?',
                        ['해당 없음', '예외 적용 가능성 있음', '모름'],
                        '예외 가능성을 선택해도 자동 충족 처리하지 않습니다. 기관에 원문과 증빙을 확인해야 합니다.'),
    'newborn': ('2년 이내 출산·입양 자녀가 있나요? (태아 포함)', ['예', '아니요', '모름'],
                '신혼Ⅱ 1순위의 출생 자녀 요건을 확인합니다.'),
    'children': ('양육 중인 자녀가 있나요? (태아 포함)', ['없음', '1명', '2명 이상', '모름'],
                 '신혼Ⅱ 공급 순위 경로를 확인합니다.'),
    'marriage': ('현재 혼인 상태', ['미혼', '기혼', '모름'],
                 '신혼Ⅱ 공급 순위 경로를 확인합니다.'),
}

_BASE_DEPENDENCIES = {
    'home': {'family_home'},
    'children': {'recent_children', 'child_under6'},
    'newborn': {'recent_children', 'general_priority', 'child_under6'},
    'marriage': {'marriage_7years', 'wedding', 'both_earn', 'single_parent', 'child_under6'},
    'priority': {'general_priority', 'housing_urgent_proof', 'low_income_senior_proof'},
    'household': {'general_members', 'family_members', 'household_monthly'},
    'income': {'household_monthly'},
}

_INPUT_DEPENDENCIES = {
    'registered_district': {'application_district'},
    'general_priority': {'housing_urgent_proof', 'low_income_senior_proof'},
    'marriage': {'marriage_7years', 'wedding', 'single_parent', 'child_under6', 'both_earn'},
    'marriage_7years': {'children', 'child_under6'},
    'wedding': {'children'},
    'newborn': {'general_priority', 'child_under6'},
    'children': {'recent_children', 'child_under6'},
}


def clear_dependent_answers(answers: dict, changed_base_fields) -> dict:
    """첫 화면 조건이 바뀌면 종속 입력만 지운다."""
    invalid = set().union(*(_BASE_DEPENDENCIES.get(key, set()) | _INPUT_DEPENDENCIES.get(key, set())
                            for key in changed_base_fields))
    base_changed=any(not field.startswith('contract_') for field in changed_base_fields)
    return {key: value for key, value in answers.items()
            if key not in invalid and not (base_changed and key.startswith('contract_'))}


def normalize_rental_answer(key: str, value, profile: dict):
    """화면 응답을 결정 엔진의 저장값으로 바꾼다. 미입력은 거짓이나 0이 아니다."""
    if key in ('housing_urgent_proof', 'low_income_senior_proof'):
        return {'예': True, '아니요': False}.get(value)
    if key == 'application_district' and value == '주민등록 지역 기준':
        return profile.get('registered_district')
    if key in ('household_monthly', 'family_monthly', 'household_assets', 'household_car'):
        try:
            amount = int(str(value).replace(',', '').strip()) if str(value).strip() else None
            return amount if amount is not None and amount >= 0 else None
        except (TypeError, ValueError):
            return None
    return value


def _source(rule, rules):
    identity = next((item for item in rule.evidence_ids if item in rules.evidence), None)
    evidence = rules.evidence.get(identity) if identity else None
    return {'quote': evidence.quote if evidence else '',
            'page': (evidence.printed_page or evidence.pdf_page) if evidence else None,
            'url': evidence.source_url if evidence else '',
            'document_sha256': evidence.document_sha256 if evidence else ''}


def _add(output, rules, key, depends_on=(), *, options=None, reason=None, kind='choice', source_rule=None):
    label, standard_options, standard_reason = _INPUTS[key]
    output.append({'key': key, 'label': label, 'kind': kind,
                   'options': list(options if options is not None else standard_options),
                   'reason': reason or standard_reason,
                   'source': _source(source_rule, rules) if source_rule else {'quote': '', 'page': None, 'url': '', 'document_sha256': ''},
                   'depends_on': list(depends_on)})


def required_rental_inputs(rules, profile: dict) -> list[dict]:
    """승인 규칙에서 화면이 받을 질문을 추린다. 지원하지 않는 원문 조건은 질문으로 위장하지 않는다."""
    from rental_auto_contracts import get_contract, contract_inputs
    if get_contract(rules):
        return contract_inputs(rules)
    output = []
    source_rules = {}
    for rule in rules.rules:
        scope = (rule.scope_constraints or {}).get('source_eligibility') or {}
        source_rules.setdefault(scope.get('kind'), []).append((rule, scope))
    fields = {rule.field for rule in rules.rules}
    if source_rules.get('spouse_registration'):
        _add(output,rules,'spouse_registration',source_rule=source_rules['spouse_registration'][0][0])
    direct=bool(source_rules.get('direct_purchase_priority'))

    if source_rules.get('household_home'):
        _add(output, rules, 'family_home', source_rule=source_rules['household_home'][0][0])
    district_rules = source_rules.get('district') or []
    if district_rules:
        district_rule = district_rules[0][0]
        _add(output, rules, 'registered_district', source_rule=district_rule,
             options=list(district_rule.value or []))
        _add(output, rules, 'application_district', ['registered_district'], source_rule=district_rule,
             options=['주민등록 지역 기준', *list(district_rule.value or [])])
    if source_rules.get('prior_resident'):
        _add(output, rules, 'general_prior_resident', source_rule=source_rules['prior_resident'][0][0])

    priority_rules = source_rules.get('general_priority') or []
    if direct:
        _add(output,rules,'general_priority',source_rule=source_rules['direct_purchase_priority'][0][0],
             options=['해당 없음','생계·의료급여 수급','주거·교육급여 수급','차상위계층','지원대상 한부모가족','모름'])
    family_path = bool(source_rules.get('family_membership'))
    if not family_path and any(rule.route in ('1순위 장애인', '2순위 장애인') for rule in rules.rules):
        disability_rule = next(rule for rule in rules.rules if rule.route in ('1순위 장애인', '2순위 장애인'))
        _add(output, rules, 'general_disability', source_rule=disability_rule)
    if priority_rules or family_path:
        priority_source = priority_rules[0][0] if priority_rules else source_rules['family_membership'][0][0]
        _add(output, rules, 'general_priority', source_rule=priority_source)
    priority = profile.get('general_priority')
    for route, key in (('housing_urgent', 'housing_urgent_proof'), ('low_income_senior', 'low_income_senior_proof')):
        matching = [(rule, scope) for rule, scope in priority_rules if scope.get('case') == route]
        selected = (priority == '주거지원 시급가구' and route == 'housing_urgent'
                    or priority == '저소득 고령자' and route == 'low_income_senior')
        if selected and matching:
            _add(output, rules, key, ['general_priority'], source_rule=matching[0][0])

    if family_path:
        family_source = source_rules['family_membership'][0][0]
        _add(output, rules, 'newborn', source_rule=family_source)
        _add(output, rules, 'marriage', source_rule=family_source,
             options=['미혼', '기혼', '모름'])
        first_priority = profile.get('newborn') == '예' or profile.get('general_priority') == '지원대상 한부모가족'
        marriage, wedding = profile.get('marriage'), profile.get('wedding')
        couple = (marriage == '기혼' and profile.get('marriage_7years') == '예'
                  or marriage == '미혼' and wedding == '예')
        if marriage == '미혼':
            _add(output, rules, 'wedding', ['marriage'], source_rule=family_source)
        elif marriage == '기혼':
            _add(output, rules, 'marriage_7years', ['marriage'], source_rule=family_source)
        if couple:
            _add(output, rules, 'children', ['marriage', 'marriage_7years', 'wedding'], source_rule=family_source)
        if not first_priority and not couple:
            unmarried_path = marriage in (None, '', '모름', '미혼', '예비신혼')
            if unmarried_path:
                _add(output, rules, 'single_parent', ['marriage'], source_rule=family_source)
            if unmarried_path or marriage == '기혼':
                _add(output, rules, 'child_under6', ['marriage', 'single_parent'], source_rule=family_source)

    age_rules = source_rules.get('notice_age') or []
    if age_rules and profile.get('birth'):
        age_rule, age_scope = age_rules[0]
        try:
            born = date.fromisoformat(str(profile['birth']))
            as_of = profile.get('application_date') or age_scope.get('as_of')
            if as_of in (None, '', '신청일'):
                as_of = date.today().isoformat()
            cutoff = date.fromisoformat(str(as_of))
            age = cutoff.year - born.year - ((cutoff.month, cutoff.day) < (born.month, born.day))
        except (TypeError, ValueError):
            age = None
        if age is not None and age < int(age_rule.value or 0) and age_scope.get('minor_exceptions'):
            _add(output, rules, 'minor_exception', source_rule=age_rule)

    income_rules = [rule for rule in rules.rules if rule.field == 'monthly_income']
    if income_rules:
        key = 'family_members' if family_path else 'general_members'
        _add(output, rules, key, source_rule=income_rules[0], kind='choice',
             options=[f'{value}인' for value in range(2, 9)] if family_path else [f'{value}인' for value in range(1, 8)])
        if any((rule.scope_constraints or {}).get('income_band') == '본인·배우자 모두 소득 있음'
               for rule in income_rules):
            _add(output, rules, 'both_earn', source_rule=next(rule for rule in income_rules
                 if (rule.scope_constraints or {}).get('income_band') == '본인·배우자 모두 소득 있음'))
        subject = next((rule.subject for rule in income_rules if rule.subject), '')
        key = 'family_monthly' if '부모' in subject else 'household_monthly'
        _add(output, rules, key, ['general_members' if not family_path else 'family_members'],
             kind='amount', source_rule=income_rules[0])

    asset_rules = [rule for rule in rules.rules if (rule.scope_constraints or {}).get('asset_birth_scope')]
    if asset_rules:
        _add(output, rules, 'recent_children', source_rule=asset_rules[0])
    if 'assets' in fields:
        asset_rule = next(rule for rule in rules.rules if rule.field == 'assets')
        _add(output, rules, 'household_assets', ['recent_children'], kind='amount', source_rule=asset_rule)
    if 'car_value' in fields:
        car_rule = next(rule for rule in rules.rules if rule.field == 'car_value')
        _add(output, rules, 'household_car', ['recent_children'], kind='amount', source_rule=car_rule)

    return output
