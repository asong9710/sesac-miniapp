"""공공임대 소득표 구조별 정답 범위·금액 후보를 비교한다."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from document_condition_candidates import income_candidates
from document_sources import parse_pdf

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / 'data/goldens/income_scope_expansion.json'
REPORT = ROOT / 'data/evaluations/income_scope_expansion.json'


def compact(value):
    return ''.join(str(value or '').split())


def matches(case, candidate):
    scope = candidate.get('scope') or {}
    if candidate.get('field') != 'monthly_income' or candidate.get('value') != case['amount_won']:
        return False
    if candidate.get('pdf_page') != case['page'] or scope.get('household_size') != case['household_size']:
        return False
    if 'threshold_percent' in case and scope.get('base_percent') != case['threshold_percent']:
        return False
    if 'rank' in case and scope.get('rank') != case['rank']:
        return False
    if 'subject' in case and scope.get('subject') != case['subject']:
        return False
    return True


def run():
    gold = json.loads(GOLD.read_text())
    report_documents = []
    all_cases = []
    for spec in gold['documents']:
        path = ROOT / 'data/notice_sources' / f"{spec['id']}.pdf"
        source_pdf = path.read_bytes()
        if sha256(source_pdf).hexdigest() != spec['id']:
            raise ValueError(f"PDF 해시 불일치: {spec['title']}")
        document = parse_pdf(source_pdf, spec['id'])
        candidates = income_candidates(document)
        page_text = {page['pdf_page']: compact(page.get('text')) for page in document.get('pages', [])}
        details = []
        for case in spec['cases']:
            matching = [candidate for candidate in candidates if matches(case, candidate)]
            evidence_ok = compact(case['quote']) in page_text.get(case['page'], '')
            expected_links = spec.get('expected_links_by_threshold', {}).get(
                str(case.get('threshold_percent')), None)
            actual_links = (matching[0].get('scope') or {}).get('target_links', []) if matching else []
            if expected_links is None:
                links_match = None
            else:
                project = lambda links: sorted((item.get('route'), item.get('label'),
                                                item.get('profile_requirements') or {}) for item in links)
                links_match = project(actual_links) == project(expected_links)
            exact = bool(matching) and evidence_ok and links_match is not False
            details.append({
                'page': case['page'], 'household_size': case['household_size'],
                'threshold_percent': case.get('threshold_percent'), 'rank': case.get('rank'),
                'expected_won': case['amount_won'],
                'actual_won': matching[0]['value'] if matching else None,
                'candidate_count': len(matching), 'source_quote_found': evidence_ok,
                'target_links_match': links_match,
                'target_links': actual_links,
                'outcome': ('correct' if exact else 'missed' if not matching else
                            'scope_mismatch' if not links_match else 'source_mismatch'),
            })
            all_cases.append((spec['category'], details[-1]))
        counts = Counter(item['outcome'] for item in details)
        report_documents.append({
            'title': spec['title'], 'category': spec['category'], 'format': spec['format'],
            'expected_cases': len(details), 'candidate_count': len(candidates),
            'correct': counts['correct'], 'missed': counts['missed'],
            'source_mismatch': counts['source_mismatch'],
            'scope_mismatch': counts['scope_mismatch'],
            'source_quotes_found': sum(item['source_quote_found'] for item in details),
            'target_link_cases': sum(item['target_links_match'] is not None for item in details),
            'target_links_correct': sum(item['target_links_match'] is True for item in details),
            'recall': round(counts['correct'] / len(details), 4) if details else None,
            'cases': details,
        })

    by_category = defaultdict(Counter)
    for category, item in all_cases:
        by_category[category][item['outcome']] += 1
    expected = len(all_cases)
    correct = sum(item['outcome'] == 'correct' for _, item in all_cases)
    candidates = sum(item['candidate_count'] for _, item in all_cases)
    source_quotes_found = sum(item['source_quote_found'] for _, item in all_cases)
    report = {
        'document_count': len(report_documents), 'expected_cases': expected,
        'correct': correct, 'missed': sum(item['outcome'] == 'missed' for _, item in all_cases),
        'source_mismatch': sum(item['outcome'] == 'source_mismatch' for _, item in all_cases),
        'scope_mismatch': sum(item['outcome'] == 'scope_mismatch' for _, item in all_cases),
        'candidate_count': candidates,
        'source_quotes_found': source_quotes_found,
        'target_link_cases': sum(item.get('target_links_match') is not None for _, item in all_cases),
        'target_links_correct': sum(item.get('target_links_match') is True for _, item in all_cases),
        'recall': round(correct / expected, 4) if expected else None,
        'precision_on_candidates': round(correct / candidates, 4) if candidates else None,
        'by_category': {key: {'expected': sum(value.values()), 'correct': value['correct'],
                              'missed': value['missed'], 'source_mismatch': value['source_mismatch'],
                              'scope_mismatch': value['scope_mismatch'],
                              'recall': round(value['correct'] / sum(value.values()), 4)}
                        for key, value in by_category.items()},
        'documents': report_documents,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: report[key] for key in ('document_count', 'expected_cases', 'correct',
                                                   'missed', 'candidate_count', 'recall',
                                                   'precision_on_candidates', 'source_quotes_found',
                                                   'target_links_correct', 'scope_mismatch',
                                                   'by_category')}, ensure_ascii=False))
    return report


if __name__ == '__main__':
    run()
