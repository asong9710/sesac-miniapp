"""후보 전체의 원문 연결과 정답 커버리지를 점검한다."""
from collections import Counter
import json
from io import BytesIO
from pathlib import Path

import pdfplumber
from document_sources import parse_pdf
from document_condition_candidates import income_candidates, payment_candidates
from evaluate_document_condition_candidates import match_income, match_payment

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / 'data/goldens/notice_condition_reference.json'
OUTPUT = ROOT / 'data/evaluations/condition_candidate_audit.json'
EXPANSION = ROOT / 'data/goldens/jinwi_payment_expansion.json'
INCOME_DOCS = {'lease1', 'lease2', 'youth'}


def main():
    reference = json.loads(REFERENCE.read_text())
    expansion = json.loads(EXPANSION.read_text())
    expected_by_document = {key: [] for key in reference['documents']}
    for case in reference['cases']:
        key = reference['evidence'][case['evidence_ids'][-1]]['document']
        expected_by_document[key].append(case)

    documents, unreviewed = {}, []
    totals = Counter()
    for key, source in reference['documents'].items():
        source_pdf = (ROOT / source['path']).read_bytes()
        parsed = parse_pdf(source_pdf, key)
        candidates = income_candidates(parsed) if key in INCOME_DOCS else payment_candidates(parsed, source_pdf)
        candidate_cases = expected_by_document[key]
        matched = set()
        reviewed_candidates = set()
        broken_evidence = []
        invalid_dates = []
        for case in candidate_cases:
            if case['expected']['state'] != 'verified':
                continue
            observed = (match_income(case, candidates) if key in INCOME_DOCS
                        else match_payment(case, candidates))
            if observed is not None and observed['value'] == case['expected']['value']:
                matched.add(case['id'])
                reviewed_candidates.add(id(observed))
        expansion_rows = 0
        if key == 'jinwi':
            for expected in expansion['rows']:
                row_candidates = [item for item in candidates
                                  if item.get('pdf_page') == expected['page']
                                  and item.get('row') == expected['line']]
                price = next((item for item in row_candidates if item['field'] == 'price'), None)
                payments = sorted((item for item in row_candidates if item['field'] == 'payment_amount'),
                                  key=lambda item: item.get('installment_index', -1))
                wanted = [expected['payment']] * 7 + [expected['payment'] * 3]
                if price and price['value'] == expected['price'] and [item['value'] for item in payments] == wanted:
                    reviewed_candidates.update(id(item) for item in row_candidates)
                    expansion_rows += 1
        raw_pdf = pdfplumber.open(BytesIO(source_pdf)) if key not in INCOME_DOCS else None
        for index, candidate in enumerate(candidates):
            page = parsed['pages'][candidate['pdf_page'] - 1]
            if candidate['field'] == 'monthly_income':
                source_ok = candidate['quote'] in page.get('text', '')
            else:
                table_id = candidate['table_id']
                table_index = int(table_id.rsplit(':', 1)[1])
                raw_page = raw_pdf.pages[candidate['pdf_page'] - 1]
                tables = raw_page.find_tables({'vertical_strategy': 'lines',
                                               'horizontal_strategy': 'lines'})
                row = tables[table_index].extract()[candidate['row']]
                quote = ' | '.join(str(cell).strip().replace('\n', ' / ')
                                   for cell in row if cell and str(cell).strip())
                source_ok = quote == candidate['quote']
                if candidate['field'] == 'payment_amount' and candidate.get('reference_date'):
                    table = tables[table_index].extract()
                    if candidate['reference_date'] not in ' '.join(str(cell or '') for source_row in table for cell in source_row):
                        invalid_dates.append(index)
            if not source_ok:
                broken_evidence.append(index)
            if id(candidate) not in reviewed_candidates:
                unreviewed.append({'document': key, 'candidate_index': index,
                                   'field': candidate['field'], 'scope': candidate.get('scope', candidate.get('unit_scope')),
                                   'value': candidate['value'], 'page': candidate['pdf_page'],
                                   'source_ok': source_ok,
                                   'installment_index': candidate.get('installment_index'),
                                   'reference_date': candidate.get('reference_date'),
                                   'effective_period': candidate.get('effective_period'),
                                   'quote': candidate['quote']})
        expected_verified = [case for case in candidate_cases if case['expected']['state'] == 'verified']
        missing = [case['id'] for case in expected_verified if case['id'] not in matched]
        documents[key] = {'title': source['title'], 'candidate_count': len(candidates),
                          'candidate_source_links_ok': len(candidates) - len(broken_evidence),
                          'broken_source_links': broken_evidence,
                          'reference_cases': len(candidate_cases),
                          'verified_cases_matched': len(matched),
                          'verified_cases_missing': missing,
                          'date_source_issues': invalid_dates,
                          'expanded_gold_rows_matched': expansion_rows}
        if raw_pdf is not None:
            raw_pdf.close()
        totals['candidates'] += len(candidates)
        totals['source_links_ok'] += len(candidates) - len(broken_evidence)
        totals['verified_reference_cases'] += len(expected_verified)
        totals['verified_reference_cases_matched'] += len(matched)
    report = {'totals': dict(totals), 'documents': documents,
              'unreviewed_candidates': unreviewed,
              'limitations': ['후보의 원문 연결은 독립적인 사실 정확도 평가와 구분한다.',
                              '확장 정답은 진위역 납부 행을 페이지·표 행 위치로 대조한다.']}
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'totals': report['totals'],
                      'candidate_counts': {key: value['candidate_count'] for key, value in documents.items()},
                      'unreviewed_count': len(unreviewed),
                      'broken_source_links': sum(len(value['broken_source_links']) for value in documents.values())},
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
