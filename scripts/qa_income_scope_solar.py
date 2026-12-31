"""실제 PDF의 자동 연결을 임시로 비워 Solar 재검토 경로를 정답과 대조한다."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from dotenv import load_dotenv
from document_condition_candidates import (income_candidates, resolve_unmapped_income_scopes,
                                            add_income_candidate_rules, INCOME_SCOPE_PROMPT_VERSION)
from document_sources import parse_pdf
from notice_contracts import NoticeKey, NoticeBundle, RuleSet
from notice_conditions import validate_rules
from notice_repository import NoticeRepository
from solar import chat

ROOT = Path(__file__).resolve().parents[1]


def run():
    load_dotenv(ROOT / '.env', override=False)  # 사용자 승인: 키를 출력하지 않고 런타임에만 로드
    gold = json.loads((ROOT / 'data/goldens/income_scope_expansion.json').read_text())
    spec = next(item for item in gold['documents'] if item['category'] == '다자녀 전세임대')
    pdf = ROOT / 'data/notice_sources' / (spec['id'] + '.pdf')
    doc = parse_pdf(pdf.read_bytes(), spec['id'])

    def pending():
        items = income_candidates(doc)
        for item in items:
            item['scope'].pop('target_links', None)
            item['scope']['scope_review_required'] = True
        return items

    calls = []
    def metered(messages, **settings):
        started = perf_counter()
        response = chat(messages, **settings)
        request = json.loads(messages[1]['content'])
        calls.append({'role': 'reviewer' if 'proposed_mappings' in request else 'mapper',
                      'seconds': round(perf_counter() - started, 3),
                      'usage': response.get('usage', {}),
                      'output': json.loads(response['choices'][0]['message']['content']),
                      'validation_issues': request.get('deterministic_validation_issues', [])})
        return response

    with TemporaryDirectory() as folder:
        repo = NoticeRepository(Path(folder) / 'qa.sqlite')
        items = resolve_unmapped_income_scopes([doc], {doc['sha256']: pending()},
                                               repo=repo, chat_func=metered)[doc['sha256']]
        projection = lambda links: sorted((link['route'], sorted(link['profile_requirements'].items()))
                                           for link in links)
        expected = projection(spec['expected_links_by_threshold']['70'])
        correct = sum(not item['scope'].get('scope_review_required') and
                      projection(item['scope'].get('target_links', [])) == expected for item in items)
        key = NoticeKey('공공임대', 'solar-income-qa')
        bundle = NoticeBundle(key, 'qa', [])
        rules = add_income_candidate_rules(bundle, [doc], RuleSet(key, 'qa', []),
                                          candidates_by_document={doc['sha256']: items})
        validation = validate_rules(rules, [doc], required_fields=['monthly_income'])
        replay = resolve_unmapped_income_scopes([doc], {doc['sha256']: pending()}, repo=repo,
            chat_func=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError('cache miss')))[doc['sha256']]
        cache_ok = all(item['scope'].get('scope_resolution_source') == 'llm_exact_quote_cache'
                       for item in replay)
    report = {'prompt_version': INCOME_SCOPE_PROMPT_VERSION, 'pdf_sha256': doc['sha256'],
              'candidate_count': len(items), 'gold_correct': correct,
              'rule_count': len(rules.rules), 'rules_verified': validation.passed,
              'cache_replay_ok': cache_ok, 'calls': calls,
              'total_tokens': sum(call['usage'].get('total_tokens', 0) for call in calls),
              'hold_reasons': sorted({item['scope'].get('scope_review_reason', '') for item in items}),
              'passed': correct == len(items) == 6 and validation.passed and cache_ok}
    path = ROOT / 'data/evaluations' / f'solar_income_scope_{INCOME_SCOPE_PROMPT_VERSION}.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key != 'calls'}, ensure_ascii=False))
    return report


if __name__ == '__main__':
    raise SystemExit(0 if run()['passed'] else 1)
