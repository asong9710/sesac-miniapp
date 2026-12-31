"""코드 검증을 통과한 초안만 독립 검토하고 특정 버전을 조건부 공개한다."""
from notice_repository import plain
from subscription_analysis import review_analysis
from subscription_cash import calculate_cash
import re


def contains_personal_eligibility(text):
    return bool(re.search(r'청약\s*자격|신청\s*자격|개인\s*자격|자격\s*(?:기준|충족|요건|조건|여부|심사|판정)|무주택|청약\s*통장|당첨\s*가능성|월\s*소득|소득\s*(?:기준|자격|인용)',str(text or '')))


def report_has_personal_eligibility(report):
    for field in ('summary','life','investment','branches','recommended_for','caution_for','strengths','risks'):
        value=report.get(field) or []
        if any(contains_personal_eligibility(text) for text in (value if isinstance(value,list) else [value])):
            return True
    return False


def report_has_uninformative_recommendations(report):
    recommendations=report.get('recommended_for') or []
    return any(re.search(r'(?:확인|비교|검토)(?:하려는|\s*(?:수요자|희망자|목적))',str(text)) and not re.search(r'생활권|실거주|거주|투자|자금|마련|납부|주택형|통근|통학',str(text)) for text in recommendations)


def report_has_supply_conflict(report):
    """특별공급 세부 유형 물량을 전체 물량으로 잘못 쓴 경우를 잡는다."""
    facts=report.get('facts') or {}
    rows=facts.get('housing_types') or []
    if not rows or not all(type(row.get('special_units')) is int for row in rows):
        return False
    total=sum(row['special_units'] for row in rows)
    for field in ('summary','life','investment','branches','recommended_for','caution_for','strengths','risks'):
        value=report.get(field) or []
        for item in value if isinstance(value,list) else [value]:
            text=str(item)
            for match in re.finditer(r'특별\s*공급(?:의|은|은\s*총|은\s*약|\s*총)?\s*(\d[\d,]*)\s*세대',text):
                prefix=text[max(0,match.start()-20):match.start()]
                if re.search(r'(신생아|기관\s*추천|다자녀(?:가구)?|신혼부부|노부모(?:부양)?|생애\s*최초)\s*$',prefix):
                    continue
                if int(match.group(1).replace(',','')) != total:
                    return True
    return False


def correct_supply_split(report):
    """일반·특별공급 전체 물량을 잘못 나눈 숫자를 청약홈 합계로 바로잡습니다.

    한 문장의 두 수를 더해 총 세대수가 될 때만 고칩니다. 그때만 공고 전체를 둘로 나눈 말이
    확실합니다. 이주대책 31세대를 특별공급 전체로 적고, 숫자를 알려 줘도 되풀이한 공고가
    있었습니다(구리갈매역세권 S-1블록). 그 밖의 불일치는 그대로 두어 검토에서 반려됩니다."""
    totals=(report.get('facts') or {}).get('supply_totals') or {}
    general,special=totals.get('general'),totals.get('special')
    if type(general) is not int or type(special) is not int:
        return report
    split=re.compile(r'(일반\s*(?:분양|공급)\s*)(\d[\d,]*)(\s*세대[^.\d]{0,12}특별\s*공급\s*)(\d[\d,]*)(?=\s*세대)')
    def fix(match):
        first,second=(int(match.group(n).replace(',','')) for n in (2,4))
        if first+second!=general+special or second==special:
            return match.group(0)
        return f'{match.group(1)}{general:,}{match.group(3)}{special:,}'
    fixed=dict(report)
    for field in ('summary','life','investment','branches','recommended_for','caution_for','strengths','risks'):
        value=report.get(field)
        if isinstance(value,str):
            fixed[field]=split.sub(fix,value)
        elif isinstance(value,list):
            fixed[field]=[split.sub(fix,item) if isinstance(item,str) else item for item in value]
    return fixed


def report_has_detailed_unit_counts(report):
    """추천 대상에서 주택형별 세대수를 나열하는 표현은 표로 옮긴다."""
    return any(re.search(r'\d+(?:\s*[·,/・]\s*\d+)+\s*세대',str(item))
               for item in (report.get('recommended_for') or []))


def report_has_merged_numbers(report):
    """범위 구분자가 사라져 금액·주택 면적을 잘못 읽을 수 있으면 보류한다."""
    for field in ('summary', 'life', 'investment', 'branches', 'recommended_for', 'caution_for', 'strengths', 'risks'):
        value = report.get(field) or []
        for item in value if isinstance(value, list) else [value]:
            if re.search(r'만\s*\d+억|(?<![\d.,])\d{4,}\s*㎡', str(item)):
                return True
    return False


def report_has_balcony_conflict(report):
    """같은 보고서에서 발코니 비용을 포함과 별도로 동시에 단정하지 않는다."""
    parts = []
    for field in ('summary', 'life', 'investment', 'branches', 'recommended_for', 'caution_for', 'strengths', 'risks'):
        value = report.get(field) or []
        parts.extend(value if isinstance(value, list) else [value])
    text = '\n'.join(map(str, parts))
    included = re.search(r'확장[^.\n]{0,120}?(?<!미)포함(?:되어|됩니다|입니다|된|으로)', text)
    excluded = re.search(r'확장(?:비|\s*비용)?[^.\n]{0,35}?(?:별도|미포함)', text)
    return bool(included and excluded)


def report_has_restriction_as_strength(report):
    return any(re.search(r'(?:전매|재당첨)\s*제한\s*\d',str(text)) for text in (report.get('strengths') or []))


def is_neutral_strength(text):
    text=str(text or '')
    return bool(re.search(r'분양가\s*상한제.{0,15}(?:비해당|미적용)',text) or
                (re.search(r'(?:분양최고가|최고가|공급규모|일반분양)',text) and
                 re.search(r'(?:제시|공급됩니다|공급됨)',text) and
                 not re.search(r'저렴|낮은|가격\s*경쟁|비교\s*우위',text)))


def report_has_neutral_strengths(report):
    return any(is_neutral_strength(text) for text in (report.get('strengths') or []))


def report_has_duplicate_audience(report):
    items=[re.sub(r'\s+', '',str(item)) for item in (report.get('recommended_for') or [])]
    return len(items) != len(set(items))


def report_has_verbose_recommendations(report):
    return any(len(str(text)) > 100 for text in (report.get('recommended_for') or []))


def code_issues(draft):
    facts = draft.get('facts', {})
    issues = []
    if facts.get('core_status') != 'verified':
        issues.append('핵심 공고 사실 미검증')
    evidence = facts.get('evidence', {})
    if not draft.get('citations') or any(e not in evidence for e in draft['citations']):
        issues.append('원문 인용 연결 누락')
    if not draft.get('summary'):
        issues.append('생활권·가격·자금·규제에 근거한 결론 요약이 필요합니다.')
    reports=(draft.get('contexts') or {}).get('expert_reports') or {}
    if reports and any(not draft.get(field) for field in ('recommended_for','caution_for','strengths','risks')):
        issues.append('추천 대상·신중할 대상·장점·위험을 각각 작성해야 합니다.')
    if report_has_detailed_unit_counts(draft):
        issues.append('추천 대상에서 주택형별 세대수를 나열하지 말고 생활 방식과 자금 조건으로 설명하세요.')
    if report_has_supply_conflict(draft):
        total=sum(row['special_units'] for row in facts['housing_types'])
        issues.append('특별공급 전체 세대수가 청약홈 주택형별 합계와 다릅니다. 세부 유형의 공급량과 구분하세요. '
                      f'→ 청약홈에서 확인한 특별공급 합계는 {total}세대입니다. 전체 물량을 적을 때는 이 숫자를 그대로 쓰세요.')
    if report_has_merged_numbers(draft):
        issues.append('면적 또는 가격 범위의 숫자 구분이 불명확하여 원문 확인이 필요합니다.')
    if report_has_balcony_conflict(draft):
        issues.append('발코니 확장 비용의 포함 여부가 보고서에서 서로 다릅니다. 원문을 확인해야 합니다.')
    if report_has_uninformative_recommendations(draft):
        issues.append('추천 대상은 단순히 확인하려는 사람이 아니라 확인된 생활권·주택형·자금 조건으로 구체화해야 합니다.')
    if report_has_restriction_as_strength(draft):
        issues.append('전매·재당첨 제한 기간은 장점이 아니라 규제 또는 위험 항목에 표시해야 합니다.')
    if report_has_neutral_strengths(draft):
        issues.append('단순한 공급 규모·가격 표시나 분양가상한제 비해당은 장점으로 분류하지 마세요.')
    if report_has_duplicate_audience(draft):
        issues.append('추천 대상의 생활권·문구가 중복됩니다. 주택형별 가격을 나열하지 말고 서로 다른 생활 방식과 자금 조건으로 묶으세요.')
    if report_has_verbose_recommendations(draft):
        issues.append('추천 대상은 각 항목을 100자 이내로 작성하세요.')
    from subscription_experts import unsupported_walkability
    if unsupported_walkability(reports.get('location'),(draft.get('contexts') or {}).get('location')):
        issues.append('직선거리만으로 도보 접근성을 단정했습니다.')
    for field in ('summary','life','investment','branches','recommended_for','caution_for','strengths','risks'):
        value=draft.get(field) or []
        for text in value if isinstance(value,list) else [value]:
            if isinstance(text,str) and re.search(r'20\d{2}-\d{2}-\d{2}\d',text):
                issues.append('납부일 또는 일정의 날짜 표기가 연결되어 원문 확인이 필요합니다.')
                break
            if isinstance(text,str) and contains_personal_eligibility(text):
                issues.append('개인 청약 자격이나 당첨 가능성을 추천 근거에서 제외해야 합니다.')
                break
            if isinstance(text,str) and re.search(r'(?<![A-Za-z0-9_])(?:missing_fields|payment_date|needs_source|needs_review|verified|unit_scope)(?![A-Za-z0-9_])',text):
                issues.append('내부 필드명이나 처리 상태를 일반적인 한국어로 바꿔야 합니다.')
                break
    for kind,report in reports.items():
        for field in ('findings','suitable_for','cautions','decision_factors'):
            for item in report.get(field,[]):
                ids=item.get('evidence_ids',[])
                if report.get('status') in {'verified','partial'} and (not any(e in evidence and evidence[e].get('field') == kind for e in ids) or any(e not in evidence or evidence[e].get('field') not in {kind,'price'} for e in ids)):
                    issues.append('전문가 의견의 근거 연결 누락')
    for scenario in (draft.get('contexts', {}).get('cash_plan') or {}).get('scenarios', []):
        recalculated = calculate_cash(**scenario['inputs'])
        if any(recalculated.get(k) != scenario.get(k) for k in ('schedule','max_cash_need_won','cumulative_cash_won')):
            issues.append('현금 납부표 재계산 불일치')
    return issues


def review_draft(draft, bundle, *, allow_editorial_issues=False):
    draft = plain(draft)
    identity = {k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')}
    issues = code_issues(draft)
    if allow_editorial_issues:
        editorial = {
            '추천 대상은 단순히 확인하려는 사람이 아니라 확인된 생활권·주택형·자금 조건으로 구체화해야 합니다.',
        }
        issues = [issue for issue in issues if issue not in editorial]
    if draft['bundle_version'] != bundle.version:
        issues.append('검토 대상 원문 버전 불일치')
    if issues:
        return {**identity, 'approved':False, 'issues':issues}
    review = review_analysis(draft, draft['facts'])
    return {**identity, **review}


def publish_if_current(decision, repo, *, lease=None):
    return repo.publish_if_current(decision, lease=lease)
