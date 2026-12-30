"""청약 공고가 왜 막혔는지 한 번에 봅니다.

실행:
    uv run python diagnose_subscriptions.py          막힌 공고만 자세히
    uv run python diagnose_subscriptions.py --all    공개된 공고도 자세히

공고 하나가 막힐 때마다 문서를 열고, 규칙을 꺼내고, 주택형 계획을 다시 세워 보던 일을
한 번에 합니다. 막힌 단계와 값, 그리고 이미 아는 유형이면 어디를 고치면 되는지까지
적습니다. 아는 유형에 들지 않으면 "새 유형"으로 적어, 새로 고칠 일인지 바로 알게 합니다.

저장소를 고치지 않습니다. 다만 규칙 추출 결과가 아직 없으면 파이프라인과 똑같이 한 번
뽑아 저장하므로, 그때는 Solar 를 부릅니다.
"""
import sys
from datetime import date, timedelta

PROVIDER = '한국부동산원 청약홈'
REGULATION_FIELDS = ('resale_restriction', 'residence_obligation', 'rewinning_restriction')
LABELS = {'price': '가격', 'payment_amount': '납부 금액', 'payment_date': '납부 일정',
          'resale_restriction': '전매 제한', 'residence_obligation': '거주 의무',
          'rewinning_restriction': '재당첨 제한'}

# 오늘까지 풀어 본 유형입니다. 앞에서부터 맞는 것을 모두 적습니다. 새 유형을 풀면
# 여기에 한 줄을 더해, 다음에 같은 일이 생기면 어디를 볼지 바로 나오게 합니다.
KNOWN_TYPES = (
    ('superseded', '자료 버전 경합',
     lambda r: r['status'] == 'superseded',
     '처리 중에 원문 버전이 바뀐 것입니다. 다시 돌리면 대개 풀립니다. 계속 되풀이되면 '
     'subscription_pipeline.py 에서 밀린 결과를 저장하거나 작업을 done 으로 닫지 않는지 보세요.'),
    ('no_table', '납부표를 못 찾음',
     lambda r: r['payment_rows'] == 0 and 'payment_amount' in r['missing'],
     'document_sources.py 의 표 관문(공급금액·약식표기 글자)이 그 쪽을 여는지, '
     'notice_conditions._supply_table_rows 가 머리글 줄(약식표기·주택형)과 "분양가격 계" 열을 찾는지 보세요.'),
    ('sum_mismatch', '주택형 가격과 회차 합이 다름',
     lambda r: any('가격·납부금 합계 대조' in reason for _, reasons in r['bad_plans'] for reason in reasons),
     '대지비·건축비를 분양가로 읽었는지, 회차가 빠졌는지, 주택형이 아닌 총액 줄이 끼었는지 보세요 '
     '(subscription_conditions.build_unit_plans).'),
    ('empty_regulation', '규제 값이 비어 있음',
     lambda r: bool(r['empty_regulations']),
     '1쪽 "단지 주요정보" 상자를 표로 읽었는지 보세요. 상자 표가 0개면 document_sources.py 의 '
     'summary_tables 관문을, 있으면 notice_conditions._summary_box_rows 의 칸 짝짓기를 보세요.'),
    ('quote_mismatch', '원문 인용이 안 맞음',
     lambda r: any('원문 인용 확인 실패' in issue for issue in r['issues']),
     '병합 칸이나 여러 줄 칸 때문에 이어 붙인 인용이 원문과 순서가 다른 경우가 많습니다. '
     '인용을 지어낼 때 원문에 없는 글자를 끼우지 않았는지도 보세요.'),
    ('date_mismatch', '납부일이 인용과 안 맞음',
     lambda r: any('납부일 인용 불일치' in issue for issue in r['issues']),
     '날짜가 표의 열 제목에 있는 공고입니다. 회차와 날짜를 열에서 1:1로 짝지었는지 보세요 '
     '(notice_conditions._supply_table_rows 의 reference_dates).'),
    ('special_held', '특별공급 검토 보류',
     lambda r: r['special_status'] in {'held', 'needs_review'},
     '특별공급 분석의 검토 사유는 special_analysis_checkpoint 기록에 원문 그대로 남아 있습니다. '
     '전문가 보고서가 비었는지(needs_review)부터 보세요.'),
    ('no_rating', '별점 조건이 빠짐',
     lambda r: r.get('verdict') == '판단 근거 부족',
     '공개는 됐지만 별점을 줄 수 없습니다. 아래 "별점 조건" 줄에서 ✗ 인 것을 모두 고쳐야 합니다 '
     '(subscription_analysis.draft_analysis 가 다섯 가지를 모두 요구합니다).'),
)

# 별점(적극 검토~비추천)을 주려면 다섯 가지가 모두 채워져야 합니다. 하나씩 고치면 다음
# 조건이 새로 드러나 같은 "판단 근거 부족"이 되풀이되므로, 진단은 다섯 가지를 한꺼번에 보여 줍니다.
RATING_GATES = ('현금 납부표', '시세 비교', '입지 자료', '전문가 보고서', '상한제 출처 일치')


def rating_gates(analysis):
    """공개 분석에서 별점 조건 다섯 가지의 상태(✓, △ 일부, ✗)를 읽습니다."""
    facts = analysis.get('facts') or {}
    contexts = analysis.get('contexts') or facts.get('contexts') or {}
    reports = facts.get('expert_reports') or {}
    def mark(status):
        return '✓' if status == 'verified' else '△' if status == 'partial' else '✗'
    report_states = [(reports.get(kind) or {}).get('status') for kind in ('market', 'location')]
    conflict = (((facts.get('regulation') or {}).get('price_cap_sources') or {}).get('conflict'))
    return {'현금 납부표': '✗' if '현금 납부표' in (analysis.get('missing') or []) else '✓',
            '시세 비교': mark((contexts.get('market') or {}).get('status')),
            '입지 자료': mark((contexts.get('location') or {}).get('status')),
            '전문가 보고서': ('✓' if all(state == 'verified' for state in report_states) else
                         '△' if all(state in {'verified', 'partial'} for state in report_states) else '✗'),
            '상한제 출처 일치': '✗' if conflict else '✓'}


def classify(report):
    """진단 결과에 맞는 아는 유형을 모두 돌려줍니다. 없으면 새 유형 하나를 돌려줍니다."""
    # 특별공급 분석을 아직 안 돌린 것(not_run)은 막힌 것이 아닙니다. 화면에서 누르면 돕니다.
    if report['status'] == 'published' and report['special_status'] in {
            None, 'published', 'not_applicable', 'not_run'} and report.get('verdict') != '판단 근거 부족':
        return []
    found = [(label, hint) for _, label, test, hint in KNOWN_TYPES if test(report)]
    return found or [('새 유형', '아는 유형에 들지 않습니다. 아래 사유와 값을 보고 원인을 찾아야 합니다. '
                               '풀고 나면 KNOWN_TYPES 에 한 줄을 더해 주세요.')]


def notice_names():
    """접수번호를 아파트 이름으로 바꿀 표입니다. 못 받으면 빈 표로 둡니다."""
    try:
        from subscription_api import fetch_subscription_notices
        today = date.today()
        return {str(n['notice_id']).split(':')[0]: n['name']
                for n in fetch_subscription_notices(today - timedelta(days=365), today)}
    except Exception:
        return {}


def diagnose(row, repo, names):
    """공고 하나를 파이프라인과 같은 순서로 따라가며 막힌 자리를 모읍니다."""
    from collections import Counter
    from notice_conditions import _payment_schedule_rows, _summary_box_rows, validate_rules
    from notice_contracts import NoticeKey
    from subscription_api import fetch_house_types
    from subscription_conditions import build_subscription_facts
    from subscription_pipeline import CORE_FIELDS, verified_documents
    from subscription_special_analysis import special_result
    from subscription_supply import supply_selection

    key = NoticeKey(row['provider'], row['source_id'])
    receipt = row['source_id'].split(':')[0]
    report = {'name': names.get(receipt, receipt), 'receipt': receipt, 'status': row.get('status'),
              'pages': 0, 'payment_rows': 0, 'summary_tables': 0, 'summary_rows': 0,
              'issues': [], 'missing': [], 'plans': {}, 'bad_plans': [], 'regulations': {},
              'empty_regulations': [], 'special_status': None, 'verdict': None, 'gates': {}, 'error': None}
    try:
        bundle = repo.get_current_bundle(key)
        docs, rules = verified_documents(bundle, repo)
        report['pages'] = sum(len(doc.get('pages', [])) for doc in docs)
        report['payment_rows'] = sum(len(_payment_schedule_rows(doc)[0]) for doc in docs)
        report['summary_tables'] = sum(len(page.get('summary_tables') or [])
                                       for doc in docs for page in doc.get('pages', []))
        report['summary_rows'] = sum(len(_summary_box_rows(doc)) for doc in docs)
        checked = validate_rules(rules, docs, required_fields=CORE_FIELDS, excluded_fields=set())
        report['issues'] = [str(issue) for issue in checked.issues]
        models = fetch_house_types(bundle.facts)
        facts = build_subscription_facts(bundle.facts, models, rules)
        report['missing'] = list(facts.get('missing_fields') or [])
        plans = facts.get('unit_plans') or []
        report['plans'] = dict(Counter(plan['amount_status'] for plan in plans))
        report['bad_plans'] = [(plan['unit_scope'], plan.get('missing') or [])
                               for plan in plans if plan['amount_status'] != 'verified']
        for rule in rules.rules:
            if rule.field in REGULATION_FIELDS:
                report['regulations'].setdefault(rule.field, []).append((rule.state, rule.value))
        report['empty_regulations'] = sorted(
            field for field, values in report['regulations'].items()
            if values and all(state != 'verified' or value is None for state, value in values))
        base = repo.get_published(key)
        if base:
            report['verdict'] = base.get('verdict')
            report['gates'] = rating_gates(base)
        if base and supply_selection(models, 'special')['items']:
            scoped = special_result(repo, base, models)
            report['special_status'] = (scoped or {}).get('status', 'not_run')
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    return report


def render(report, detail):
    """진단 결과를 사람이 읽는 글로 바꿉니다."""
    types = classify(report)
    mark = '공개' if not types and not report['error'] else '막힘'
    lines = [f"■ {report['name']}  [{mark}]  상태 {report['status']}"
             + (f" · 특별공급 {report['special_status']}" if report['special_status'] else '')]
    if report['error']:
        lines.append(f"  진단 중 오류: {report['error']}")
        return '\n'.join(lines)
    if report.get('gates'):
        lines.append('  별점 조건  ' + ' · '.join(f"{name} {report['gates'][name]}" for name in RATING_GATES)
                     + f"  → {report['verdict']}")
    if not detail and not types:
        return '\n'.join(lines)
    for label, hint in types:
        lines.append(f"  유형  {label}")
        lines.append(f"        → {hint}")
    lines.append(f"  문서  {report['pages']}쪽 · 납부표 줄 {report['payment_rows']}개 · "
                 f"요약 상자 표 {report['summary_tables']}개(값 {report['summary_rows']}개)")
    if report['missing']:
        lines.append('  빠짐  ' + ', '.join(LABELS.get(field, field) for field in report['missing']))
    if report['plans']:
        lines.append(f"  주택형 계획  {report['plans']}")
    for scope, reasons in report['bad_plans'][:5]:
        lines.append(f"    · {scope}: {', '.join(dict.fromkeys(reasons))}")
    for field in REGULATION_FIELDS:
        for state, value in report['regulations'].get(field, []):
            lines.append(f"  규제  {LABELS[field]:<6} {state:<9} {str(value)[:60]}")
    for issue in report['issues'][:6]:
        lines.append(f"  사유  {issue[:160]}")
    if len(report['issues']) > 6:
        lines.append(f"  사유  … 그 밖 {len(report['issues']) - 6}건")
    return '\n'.join(lines)


def main(argv):
    from pathlib import Path
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().with_name('.env'), override=False)
    from notice_repository import open_repository
    detail = '--all' in argv
    repo = open_repository()
    rows = [row for row in repo.current_list() if row['provider'] == PROVIDER]
    names = notice_names()
    reports = [diagnose(row, repo, names) for row in rows]
    blocked = [r for r in reports if classify(r) or r['error']]
    print(f'청약 공고 {len(reports)}건 · 공개 {len(reports) - len(blocked)}건 · 막힘 {len(blocked)}건\n')
    for report in sorted(reports, key=lambda r: (not (classify(r) or r['error']), r['name'])):
        print(render(report, detail))
        print()
    unknown = [r['name'] for r in blocked if any(label == '새 유형' for label, _ in classify(r))]
    if unknown:
        print('새 유형이라 원인을 찾아야 하는 공고: ' + ', '.join(unknown))
    return 1 if blocked else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
