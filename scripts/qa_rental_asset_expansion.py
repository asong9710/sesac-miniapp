"""추가 PDF 자산 조건의 원문 검증·실제 Solar 부분 검토·DB 기록·경계 판정 QA."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from document_sources import parse_pdf
from notice_contracts import NoticeBundle, NoticeKey, RuleSet, Profile
from notice_repository import NoticeRepository, fingerprint, plain
from notice_conditions import validate_rules
from rental_asset_scopes import add_asset_scope_rules
from rental_conditions import evaluate_rental
from rental_dispatch import review_rental_rules
from solar import chat

ROOT = Path(__file__).resolve().parents[1]


def run():
    load_dotenv(ROOT / '.env', override=False)
    gold = json.loads((ROOT / 'data/goldens/rental_asset_scope_expansion.json').read_text())
    reports = []
    with TemporaryDirectory() as folder:
        repo = NoticeRepository(Path(folder) / 'qa.sqlite')
        for spec in gold['documents']:
            doc = parse_pdf((ROOT / 'data/notice_sources' / (spec['pdf_sha256'] + '.pdf')).read_bytes(), spec['pdf_sha256'])
            key = NoticeKey('공공임대', spec['pdf_sha256'][:12])
            bundle = NoticeBundle(key, doc['sha256'], [], status='fetched', facts={'title': spec['title']})
            repo.save_bundle(bundle)
            rules = add_asset_scope_rules(bundle, [doc], RuleSet(key, bundle.version, []))
            validation = validate_rules(rules, [doc], required_fields=['assets'])
            expected = {(field, row['choice']): amount for row in spec['choices']
                        for field, amount in row.items() if field != 'choice'}
            actual = {(rule.field, rule.scope_constraints['asset_birth_scope']['choice']): rule.value
                      for rule in rules.rules}
            metadata_correct = all(rule.scope_constraints['asset_birth_scope'][name] == spec[name]
                                   for rule in rules.rules for name in ('cutoff_date', 'reference_event', 'base_percent'))
            evidence_version = fingerprint(plain(rules))
            facts = {'core_status': 'verified' if validation.passed else 'needs_review',
                     'verified_rules': rules.rules, 'evidence': rules.evidence,
                     'scope': '자산·자동차 조건만의 부분 검토. 전체 공고 자격 승인 아님'}
            draft = {'analysis_id': fingerprint([key.source_id, evidence_version]), 'key': plain(key),
                     'bundle_version': bundle.version, 'evidence_version': evidence_version,
                     'policy_version': 'asset-expansion-1', 'facts': plain(facts),
                     'citations': list(rules.evidence), 'summary': facts['scope'], 'publishable': False}
            repo.save_analysis(draft)
            calls = []
            def metered(messages, **settings):
                raw = chat(messages, **settings)
                calls.append({'usage': raw.get('usage', {}),
                              'output': json.loads(raw['choices'][0]['message']['content'])})
                return raw
            decision = review_rental_rules(draft, facts, bundle, chat_func=metered)
            repo.save_review(decision)
            stored_approval = repo.get_record('review', draft['analysis_id'])['approved']
            checks = []
            for row in spec['choices']:
                for field in set(row) - {'choice'}:
                    subset = RuleSet(key, bundle.version, [r for r in rules.rules if r.field == field], rules.evidence)
                    for delta, status in [(0, 'satisfied'), (1, 'not_satisfied')]:
                        output = evaluate_rental(Profile({'recent_children': row['choice'],
                                                          '세대.' + field: row[field] + delta}), subset)
                        checks.append({'choice': row['choice'], 'field': field, 'amount_won': row[field] + delta,
                                       'expected': status, 'outcomes': [item.state for item in output],
                                       'passed': len(output) == 1 and output[0].state == status})
            report = {'title': spec['title'], 'format': spec['format'], 'scope': facts['scope'],
                      'source_sha256_matches': doc['sha256'] == spec['pdf_sha256'],
                      'rule_count': len(rules.rules), 'rules_verified': validation.passed,
                      'gold_amounts_match': actual == expected, 'gold_metadata_match': metadata_correct,
                      'stored_review_approved': stored_approval, 'issues': decision['issues'],
                      'full_notice_published': repo.get_published(key) is not None,
                      'checks': checks, 'calls': calls,
                      'passed': validation.passed and actual == expected and metadata_correct and stored_approval
                                and len(rules.rules) == len(expected) and all(check['passed'] for check in checks)}
            reports.append(report)
            print(json.dumps({k: v for k, v in report.items() if k not in ('checks', 'calls')}, ensure_ascii=False), flush=True)
        repo.close()
    result = {'documents': reports, 'passed': all(item['passed'] for item in reports),
              'total_tokens': sum(call['usage'].get('total_tokens', 0) for item in reports for call in item['calls'])}
    (ROOT / 'data/evaluations/rental_asset_scope_expansion_solar.json').write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    return result


if __name__ == '__main__':
    raise SystemExit(0 if run()['passed'] else 1)
