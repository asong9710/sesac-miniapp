"""진위역 정답 확장 표본과 모든 추출 납부 행을 대조한다."""
from hashlib import sha256
import json
from pathlib import Path

from document_sources import parse_pdf
from document_condition_candidates import payment_candidates

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / 'data/goldens/jinwi_payment_expansion.json'
REPORT = ROOT / 'data/evaluations/jinwi_payment_expansion.json'


def compact(text):
    return ''.join(str(text or '').split())


def run():
    gold = json.loads(GOLD.read_text())
    path = ROOT / 'data/notice_sources' / (gold['source_sha256'] + '.pdf')
    if sha256(path.read_bytes()).hexdigest() != gold['source_sha256']:
        raise ValueError('진위역 PDF 해시 불일치')
    source_pdf = path.read_bytes()
    doc = parse_pdf(source_pdf, gold['notice_id'])
    candidates = payment_candidates(doc, source_pdf=source_pdf)
    report_rows = []
    for expected in gold['rows']:
        scope = expected['unit'] + ' ' + expected['floor']
        rows = [candidate for candidate in candidates
                if candidate['pdf_page'] == expected['page'] and candidate['row'] == expected['line']]
        price = next((item for item in rows if item['field'] == 'price'), None)
        payments = sorted((item for item in rows if item['field'] == 'payment_amount'),
                          key=lambda item: item['installment_index'])
        actual_amounts = [item['value'] for item in payments]
        actual_due = [item.get('effective_period') or item.get('reference_date') for item in payments]
        expected_amounts = [expected['payment']] * 7 + [expected['payment'] * 3]
        expected_due = ['계약 시', *([gold['middle_due']] * 6), '입주 지정일']
        page_ok = bool(rows) and all(item['pdf_page'] == expected['page'] for item in rows)
        row_result = {
            'unit_scope': scope,
            'expected_price': expected['price'],
            'actual_price': price['value'] if price else None,
            'price_match': bool(price and price['value'] == expected['price']),
            'payment_amounts_match': actual_amounts == expected_amounts,
            'payment_dates_match': [compact(value) for value in actual_due] == [compact(value) for value in expected_due],
            'payment_sum_matches_price': sum(value or 0 for value in actual_amounts) == expected['price'],
            'all_source_pages_match': page_ok,
            'candidate_count': len(rows),
        }
        report_rows.append(row_result)
    covered = {(row['page'], row['line']) for row in gold['rows']}
    candidate_rows = {(item['pdf_page'], item['row']) for item in candidates if item['field'] == 'price'}
    extra_scopes = sorted(f"p{page}:r{line}" for page, line in candidate_rows - covered)
    report = {
        'notice_id': gold['notice_id'],
        'gold_rows': len(gold['rows']),
        'evaluated_facts': len(gold['rows']) * 9,
        'all_row_checks_pass': all(row['price_match'] and row['payment_amounts_match']
                                   and row['payment_dates_match'] and row['payment_sum_matches_price']
                                   and row['all_source_pages_match'] and row['candidate_count'] == 9
                                   for row in report_rows),
        'candidate_row_count': len(candidate_rows),
        'unlabelled_candidate_rows': extra_scopes,
        'rows': report_rows,
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: report[key] for key in ('gold_rows', 'evaluated_facts', 'all_row_checks_pass',
                                                   'candidate_row_count', 'unlabelled_candidate_rows')}, ensure_ascii=False))
    return report


if __name__ == '__main__':
    run()
