"""실제 청약 PDF 2건의 추가 납부표 정답과 후보를 대조한다."""
from hashlib import sha256
import json
from pathlib import Path

from document_condition_candidates import payment_candidates
from document_sources import parse_pdf

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / 'data/goldens/additional_payment_expansion.json'
REPORT = ROOT / 'data/evaluations/additional_payment_expansion.json'


def compact(value):
    return ''.join(str(value or '').split())


def run():
    gold = json.loads(GOLD.read_text())
    documents = {}
    for spec in gold['documents']:
        path = ROOT / 'data/notice_sources' / f"{spec['id']}.pdf"
        source_pdf = path.read_bytes()
        digest = sha256(source_pdf).hexdigest()
        if digest != spec['id']:
            raise ValueError(f"PDF 해시 불일치: {spec['title']}")
        document = parse_pdf(source_pdf, spec['id'])
        documents[spec['id']] = (document, payment_candidates(document, source_pdf=source_pdf))

    rows_report = []
    all_checks = []
    for spec in gold['documents']:
        document, candidates = documents[spec['id']]
        for expected in spec['rows']:
            row_candidates = [item for item in candidates
                              if item['pdf_page'] == expected['page'] and item['row'] == expected['line']]
            price = next((item for item in row_candidates if item['field'] == 'price'), None)
            payments = sorted((item for item in row_candidates if item['field'] == 'payment_amount'),
                              key=lambda item: item['installment_index'])
            expected_payments = expected['payments']
            amounts_match = [item['value'] for item in payments] == expected_payments
            actual_periods = [item.get('effective_period') or item.get('reference_date') for item in payments]
            expected_periods = spec.get('schedule') or expected['periods']
            periods_match = [compact(item) for item in actual_periods] == [compact(item) for item in expected_periods]
            conflict_indices = [item['installment_index'] for item in payments if item['state'] == 'conflict']
            expected_conflicts = [int(index) for index in expected.get('conflicts', {})]
            conflict_safe = conflict_indices == expected_conflicts
            literal_match = all(next((item.get('source_literal') for item in payments
                                      if item['installment_index'] == int(index)), None) == literal
                                for index, literal in expected.get('conflicts', {}).items())
            quote_match = (bool(row_candidates) and price['quote'] in [item['quote'] for item in row_candidates]
                           and compact(expected['scope']) in compact(price['unit_scope'])
                           and all(item['quote'] == price['quote'] for item in row_candidates))
            passed = (price is not None and price['value'] == expected['price']
                      and amounts_match and periods_match and conflict_safe and literal_match
                      and quote_match and len(payments) == len(expected_payments))
            rows_report.append({
                'document': spec['title'], 'page': expected['page'], 'line': expected['line'],
                'scope': expected['scope'], 'expected_price': expected['price'],
                'actual_price': price['value'] if price else None,
                'payment_count': len(payments), 'expected_payment_count': len(expected_payments),
                'amounts_match': amounts_match, 'periods_match': periods_match,
                'conflict_safe': conflict_safe, 'conflict_literal_match': literal_match,
                'source_quote_match': quote_match, 'passed': passed,
            })
            all_checks.append(passed)

    report = {
        'document_count': len(gold['documents']),
        'gold_row_count': sum(len(item['rows']) for item in gold['documents']),
        'candidate_facts': sum(len(values) for _, values in documents.values()),
        'evaluated_facts': sum(len(row['payments']) + 1 for spec in gold['documents']
                               for row in spec['rows']),
        'passed_rows': sum(row['passed'] for row in rows_report),
        'all_checks_pass': all(all_checks),
        'rows': rows_report,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: report[key] for key in ('document_count', 'gold_row_count',
                                                   'candidate_facts', 'evaluated_facts',
                                                   'passed_rows', 'all_checks_pass')}, ensure_ascii=False))
    return report


if __name__ == '__main__':
    run()
