"""결정적 임대 판정을 화면에 필요한 기준값과 원문 근거로 바꾼다."""
import re

from notice_contracts import Profile
from rental_conditions import evaluate_rental, profile_values
from search import FAIL, PASS, REVIEW


def _rank(result):
    match = re.search(r'(?<!\d)([1-4])순위', result.route or '')
    return int(match.group(1)) if match else None


def _chosen_results(results):
    ranked = [(result, _rank(result)) for result in results]
    passed = [(result, rank) for result, rank in ranked if rank is not None and result.state == 'satisfied']
    if passed:
        best = min(rank for _result, rank in passed)
        return [result for result, rank in passed if rank == best], best, PASS
    unknown = [result for result, _rank_value in ranked if result.state == 'unknown']
    if unknown:
        return unknown, None, REVIEW
    failed = [(result, rank) for result, rank in ranked if rank is not None and result.state == 'not_satisfied']
    if failed:
        # 고르지 않은 복지 우선 자격보다 실제 적용 가능한 소득·자산 경로의 실패를 설명한다.
        applicable = [(result, rank) for result, rank in failed
                      if not any(check.get('field') == 'priority_eligible'
                                 and check.get('outcome') == 'not_satisfied'
                                 for check in result.checks)]
        failed = applicable or failed
        best = min(rank for _result, rank in failed)
        return [result for result, rank in failed if rank == best], None, FAIL
    states = {result.state for result in results}
    if 'satisfied' in states:
        return [result for result in results if result.state == 'satisfied'], None, PASS
    return results, None, REVIEW if not results or 'unknown' in states else FAIL


def _check_rows(selected, profile, rules, original_rules):
    output, seen = [], set()
    labels = {'homeless': '세대 무주택', 'monthly_income': '월 소득', 'assets': '총자산',
              'car_value': '차량가액', 'age': '나이', 'registered_district': '주민등록 지역',
              'not_prior_resident': '일반 매입임대 기입주', 'family_eligible': '공급 대상',
              'spouse_eligible':'배우자 거주·등록 요건','residence_eligible':'거주지역 제한',
              'priority_eligible':'우선공급 자격'}
    for result in selected:
        for detail in result.checks:
            identity = detail.get('rule_id')
            if identity in seen:
                continue
            seen.add(identity)
            evidence_id = next((item for item in detail.get('evidence_ids', []) if item in rules.evidence), None)
            evidence = rules.evidence.get(evidence_id) if evidence_id else None
            constraints = detail.get('scope_constraints') or {}
            scope = constraints.get('asset_birth_scope') or {}
            outcome = detail.get('outcome', 'unknown')
            value = detail.get('input_value')
            if detail.get('field') == 'homeless':
                value = '모두 무주택' if value is True else ('주택 보유' if value is False else None)
            elif detail.get('field') == 'not_prior_resident':
                value = '기입주 아님' if value is True else ('기입주' if value is False else None)
            reason = detail.get('reason') or '입력 또는 원문 적용 범위를 확인해야 합니다.'
            if outcome == 'satisfied' and detail.get('limit_value') is not None:
                reason = f"입력값 {value}이 원문 기준 {detail.get('limit_value')}{detail.get('unit') or ''}을 충족합니다."
            elif outcome == 'not_satisfied' and detail.get('limit_value') is not None:
                reason = f"입력값 {value}이 원문 기준 {detail.get('limit_value')}{detail.get('unit') or ''}을 넘거나 조건과 다릅니다."
            source = {
                'quote': evidence.quote if evidence else '',
                'page': (evidence.printed_page or evidence.pdf_page) if evidence else None,
                'url': evidence.source_url if evidence else '',
                'document_sha256': evidence.document_sha256 if evidence else '',
                'reference_date': (detail.get('reference_date')
                                   or (constraints.get('source_eligibility') or {}).get('as_of')),
                'birth_date': profile.get('birth') if detail.get('field') == 'age' else None,
                'scope': (scope or (original_rules.get(identity).scope_constraints.get('asset_birth_scope')
                                    if identity in original_rules else None)),
            }
            label = labels.get(detail.get('field'), str(detail.get('field') or '신청 조건'))
            limit = detail.get('limit_value')
            legacy_outcome = {'satisfied': '충족', 'not_satisfied': '미충족', 'unknown': '확인 필요'}[outcome]
            source_text = (f"모집공고문 {source['page']}쪽 · {source['quote']}" if source['page'] and source['quote'] else '')
            output.append({
                'rule_id': identity,
                'field': detail.get('field'),
                'input_value': value,
                'limit_value': detail.get('limit_value'),
                'unit': detail.get('unit') or '',
                'outcome': outcome,
                'reason': reason,
                'route': result.route,
                'source': source,
                '확인 항목': label,
                '내 조건': '입력 필요' if value is None else str(value),
                '공고 기준': (f'{limit:,}{detail.get("unit") or ""}' if isinstance(limit, (int, float))
                              else str(limit) if limit is not None else '원문 기준 확인 필요'),
                '결과': legacy_outcome,
                '근거': source_text,
            })
    return output


def build_rental_result_view(profile: dict, rules) -> dict:
    """한 프로필의 가장 좋은 충족 순위와 선택 규칙의 실제 한도·인용을 만든다."""
    from rental_auto_contracts import get_contract, contract_view
    if get_contract(rules):
        return contract_view(profile,rules)
    normalized_profile = profile_values(profile)
    original_rules = {rule.rule_id: rule for rule in rules.rules}
    results = evaluate_rental(Profile(normalized_profile), rules)
    selected, rank, status = _chosen_results(results)
    checks = _check_rows(selected, profile, rules, original_rules)
    if status == PASS:
        summary = f'{rank}순위 조건을 충족합니다.' if rank is not None else '입력한 조건을 충족합니다.'
    elif status == REVIEW:
        missing = list(dict.fromkeys(item for result in selected for item in result.missing_inputs))
        missing=[{'spouse_eligible':'배우자 거주·등록 요건','residence_eligible':'거주지역 조건',
                  'priority_eligible':'우선공급 자격','family_eligible':'공급 대상',
                  'age':'나이','homeless':'세대 무주택','assets':'총자산',
                  'car_value':'차량가액','monthly_income':'월 소득'}.get(item.rsplit('.',1)[-1],item) for item in missing]
        summary = '추가 입력 필요' + (f': {", ".join(missing)}' if missing else ': 조건 적용 범위 확인 필요')
    else:
        summary = '확인한 순위 경로에서 조건을 충족하지 않습니다.'
    return {
        'status': status,
        'rank': rank,
        'summary': summary,
        'checks': checks,
        'selected_rule_ids': list(dict.fromkeys(check['rule_id'] for check in checks if check.get('rule_id'))),
    }
