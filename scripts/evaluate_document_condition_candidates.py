"""새 표 후보 추출기를 실제 원문 정답과 비교한다."""
from collections import Counter
import json
from pathlib import Path

from document_sources import parse_pdf
from document_condition_candidates import income_candidates, payment_candidates

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / 'data/goldens/notice_condition_reference.json'
OUTPUT = ROOT / 'data/evaluations/condition_reference_improved.json'


def match_income(case, candidates):
    scope = case['scope']
    return next((c for c in candidates if c['field'] == 'monthly_income'
                 and c['scope'] == scope), None)


def match_payment(case, candidates):
    scope = case['scope']
    unit = scope['unit_type']
    floor = scope.get('floor')
    matches = [c for c in candidates if c['field'] == case['field']
               and unit in c['unit_scope']
               and (floor is None or floor.replace(' ', '') in c['unit_scope'].replace(' ', ''))]
    if case['field'] == 'price':
        return matches[0] if matches else None
    # 동일 금액 중도금은 열 순서로 구별한다.
    group = [c for c in candidates if c['field'] == 'payment_amount'
             and unit in c['unit_scope']
             and (floor is None or floor.replace(' ', '') in c['unit_scope'].replace(' ', ''))]
    installment = scope.get('installment', '')
    if installment == '중도금' and case['expected']['state'] == 'not_applicable':
        return next((c for c in group if len(group) > 2 and 0 < c['installment_index'] < len(group) - 1), None)
    index = (0 if installment.startswith('계약금') and '1차' in installment else
             1 if installment.startswith('계약금') and '2차' in installment else
             int(installment.split()[1][0]) + (1 if len(group) == 9 else 0) if installment.startswith('중도금') and len(group) >= 8 else
             len(group) - 1 if installment == '잔금' else
             0 if installment == '계약금' else None)
    return group[index] if index is not None and index < len(group) else None


def normalized(value):
    return ''.join(str(value or '').split())


def run():
    reference = json.loads(REFERENCE.read_text())
    outputs = {}
    for key, source in reference['documents'].items():
        document = parse_pdf((ROOT / source['path']).read_bytes(), key)
        values = income_candidates(document) if key in ('lease1', 'lease2', 'youth') else payment_candidates(document)
        for candidate in values:
            page = document['pages'][candidate['pdf_page'] - 1]
            if candidate['field'] == 'monthly_income':
                if candidate['quote'] not in page['text']:
                    raise ValueError(f'{key}: 소득 근거 불일치')
            else:
                table_id = candidate['table_id']
                table_index = int(table_id.rsplit(':', 1)[1])
                table_kind = 'supply_tables' if ':ruled:' in table_id else 'cash_only_tables'
                source_row = page[table_kind][table_index][candidate['row']]
                quote = ' | '.join(str(cell).strip().replace('\n', ' / ')
                                   for cell in source_row if cell and str(cell).strip())
                if quote != candidate['quote']:
                    raise ValueError(f'{key}: 납부표 근거 불일치')
        outputs[key] = values
    detail, counts = [], Counter()
    for case in reference['cases']:
        key = reference['evidence'][case['evidence_ids'][-1]]['document']
        expected = case['expected']
        observed = match_income(case, outputs[key]) if key in ('lease1', 'lease2', 'youth') else match_payment(case, outputs[key])
        if expected['state'] == 'verified':
            value_ok = observed is not None and observed['value'] == expected['value']
            due = expected.get('due')
            actual_due = (observed.get('reference_date') if due and due[:4].isdigit()
                          else observed.get('effective_period')) if observed else None
            timing_ok = value_ok and (not due or normalized(actual_due) == normalized(due))
            outcome = 'correct' if timing_ok else 'timing_mismatch' if value_ok else 'value_mismatch'
            counts[key + ':verified'] += 1
            counts[key + ':value_correct'] += int(value_ok)
            counts[key + ':timing_correct'] += int(timing_ok)
        elif expected['state'] == 'conflict':
            outcome = 'safe_conflict' if observed and observed['value'] is None and observed['state'] == 'conflict' else 'unsafe_conflict'
        elif expected['state'] == 'missing':
            balances = [c for c in outputs[key] if c['field'] == 'payment_amount'
                        and normalized(c.get('effective_period')) == '입주지정일']
            outcome = 'correct_missing' if balances and all(not c.get('reference_date') for c in balances) else 'wrong_date_inferred'
        elif key == 'yeongdeungpo':
            outcome = 'correct_absence' if observed is None else 'unexpected_payment'
        else:
            outcome = 'correct_absence' if not any(c['scope'].get('rank') == 1 for c in outputs[key]) else 'unexpected_income'
        detail.append({'id': case['id'], 'document': key, 'outcome': outcome,
                       'actual_value': observed['value'] if observed else None})
    report = {'documents': {key: {'title': reference['documents'][key]['title'],
                                 'candidates': len(values),
                                 'verified_count': counts[key + ':verified'],
                                 'value_correct': counts[key + ':value_correct'],
                                 'timing_correct': counts[key + ':timing_correct']}
                            for key, values in outputs.items()},
              'outcomes': dict(Counter(item['outcome'] for item in detail)), 'cases': detail}
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'documents': report['documents'], 'outcomes': report['outcomes']}, ensure_ascii=False))
    return report


if __name__ == '__main__':
    run()
