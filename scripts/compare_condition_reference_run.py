"""기존 추출기의 저장된 실행 결과를 원문 정답과 항목별로 대조합니다."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUBSCRIPTION = {'cheonggye', 'yeongdeungpo', 'jinwi'}


def compact(value):
    return ''.join(str(value or '').split()).replace('·', '')


def compare(reference, extraction):
    by_document = defaultdict(list)
    for item in reference['cases']:
        document = reference['evidence'][item['evidence_ids'][-1]]['document']
        by_document[document].append(item)
    output = {'documents': {}, 'cases': []}
    for document, cases in by_document.items():
        rules = extraction[document].get('rules', [])
        groups = defaultdict(list)
        for item in cases:
            groups[item['evidence_ids'][-1]].append(item)
        assigned = {}
        for group, items in groups.items():
            expected_scope = items[0]['scope']
            unit_type = expected_scope.get('unit_type')
            floor = expected_scope.get('floor')
            if not unit_type:
                continue
            candidates = [rule for rule in rules
                          if compact(unit_type) in compact(rule['unit_scope'])
                          and (not floor or compact(floor) in compact(rule['unit_scope']))]
            for field in ('price', 'payment_amount'):
                observed = [rule for rule in candidates if rule['field'] == field]
                expected = [item for item in items if item['field'] == field
                            and item['expected']['state'] == 'verified']
                for item, rule in zip(expected, observed):
                    assigned[item['id']] = rule
        scores = Counter()
        for item in cases:
            expectation = item['expected']
            state = expectation['state']
            rule = assigned.get(item['id'])
            outcome = 'not_evaluated'
            detail = None
            if state == 'verified':
                scores['expected_verified'] += 1
                if rule and rule['state'] == 'verified' and rule['value'] == expectation['value']:
                    scores['value_correct'] += 1
                    due = expectation.get('due')
                    if item['field'] != 'payment_amount' or (
                            compact(rule.get('reference_date') if due and due[:4].isdigit()
                                    else rule.get('effective_period')) == compact(due)):
                        scores['schedule_correct'] += 1
                        outcome = 'correct'
                    else:
                        outcome = 'schedule_mismatch'
                        detail = {'actual_due': rule.get('reference_date') or rule.get('effective_period')}
                elif rule:
                    outcome = 'value_mismatch'
                    detail = {'actual_value': rule['value'], 'actual_state': rule['state']}
                else:
                    outcome = 'missing'
            elif state == 'conflict':
                present = [rule for rule in rules if compact(item['scope']['unit_type']) in compact(rule['unit_scope'])
                           and compact(item['scope']['floor']) in compact(rule['unit_scope'])
                           and rule['field'] == item['field']]
                outcome = 'safe_hold' if not present else 'unsafe_value'
            elif state == 'missing' and document == 'cheonggye':
                balances = [rule for rule in rules if rule['field'] == 'payment_amount'
                            and rule.get('effective_period') == '입주 지정일']
                outcome = 'wrong_date_inferred' if any(rule.get('reference_date') for rule in balances) else 'correct_missing'
            elif state == 'not_applicable' and document == 'yeongdeungpo':
                actual = [rule for rule in rules if rule['field'] == 'payment_amount'
                          and compact(item['scope']['unit_type']) in compact(rule['unit_scope'])]
                outcome = 'correct_absence' if len(actual) == 2 else 'unexpected_payment'
            output['cases'].append({'id': item['id'], 'document': document, 'field': item['field'],
                                    'expected_state': state, 'outcome': outcome, 'detail': detail})
        output['documents'][document] = {'title': reference['documents'][document]['title'],
                                         'expected': dict(Counter(item['expected']['state'] for item in cases)),
                                         'extracted_rules': len(rules), 'score': dict(scores),
                                         'issue_types': extraction[document].get('issue_types', []),
                                         'elapsed_seconds': extraction[document].get('elapsed_seconds')}
    totals = Counter()
    for document, item in output['documents'].items():
        family = '청약' if document in SUBSCRIPTION else '공공임대'
        for metric, value in item['score'].items():
            totals[family + '_' + metric] += value
    output['totals'] = dict(totals)
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--extraction', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    reference = json.loads((ROOT / 'data/goldens/notice_condition_reference.json').read_text())
    extraction = json.loads(args.extraction.read_text())
    result = compare(reference, extraction)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'totals': result['totals'],
                      'outcomes': dict(Counter(item['outcome'] for item in result['cases']))},
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
