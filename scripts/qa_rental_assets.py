"""실제 공고에서 자산 완화 조건 추출·Solar 승인·DB 재조회·경계 판정을 확인한다."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dotenv import load_dotenv
from notice_contracts import FetchedAttachment, NoticeKey, Profile, RuleSet
from notice_repository import NoticeRepository
from rental_conditions import evaluate_rental
from rental_asset_scopes import select_asset_scope_rules
from rental_dispatch import resolve_rental_context
from rental_pipeline import process_rental_notice
import notice_conditions
import solar

ROOT = Path(__file__).resolve().parents[1]


def run():
    load_dotenv(ROOT / '.env', override=False)
    gold = json.loads((ROOT / 'data/goldens/rental_asset_scope_reference.json').read_text())
    pdf = ROOT / 'data/notice_sources' / (gold['pdf_sha256'] + '.pdf')
    notice = {'provider': '공공임대', 'notice_id': 'asset-scope-live-qa', 'title': gold['title']}
    key = NoticeKey(notice['provider'], notice['notice_id'])
    calls = []
    original = solar.chat
    def meter(messages, **settings):
        response = original(messages, **settings)
        calls.append({'usage': response.get('usage', {}),
                      'output': json.loads(response['choices'][0]['message']['content'])})
        print('Solar 호출', len(calls), '토큰', response.get('usage', {}).get('total_tokens'), flush=True)
        return response
    with TemporaryDirectory() as folder:
        repo = NoticeRepository(Path(folder) / 'qa.sqlite')
        attachment = FetchedAttachment(gold['title'] + ' 공고문.pdf', '', 'application/pdf', pdf.read_bytes())
        with patch('solar.chat', meter), patch('notice_conditions.chat', meter):
            outcome = process_rental_notice(notice, repo, supplied_attachments=[attachment])
        snapshot = resolve_rental_context(notice, repo)
        report = {'outcome': outcome, 'source_state': snapshot.state, 'calls': calls,
                  'pdf_sha256': gold['pdf_sha256'], 'passed': False}
        if snapshot.state == 'ready':
            scoped = [rule for rule in snapshot.rules.rules if rule.scope_constraints.get('asset_birth_scope')]
            rules = RuleSet(key, snapshot.bundle_version, scoped, snapshot.rules.evidence)
            checks = []
            for choice in gold['choices']:
                for field in ('assets', 'car_value'):
                    selected = select_asset_scope_rules({'recent_children': choice['choice']}, rules)
                    actual = next(rule.value for rule in selected.rules if rule.field == field)
                    for delta in (0, 1):
                        subset = RuleSet(key, rules.version, [r for r in scoped if r.field == field], rules.evidence)
                        result = evaluate_rental(Profile({'recent_children': choice['choice'],
                            '세대.' + field: choice[field] + delta}), subset)
                        expected = 'satisfied' if delta == 0 else 'not_satisfied'
                        checks.append({'choice': choice['choice'], 'field': field,
                                       'expected_limit': choice[field], 'actual_limit': actual,
                                       'amount_won': choice[field] + delta,
                                       'outcomes': [item.state for item in result],
                                       'passed': actual == choice[field] and len(result) == 1
                                                 and result[0].state == expected})
            unknown = evaluate_rental(Profile({'세대.assets': 360000000, '세대.car_value': 0}), rules)
            report.update({'mapped_rules': len(scoped), 'checks': checks,
                           'unknown_profile_keeps_pending': bool(unknown) and all(r.state == 'unknown' for r in unknown),
                           'cutoff_dates': sorted({r.scope_constraints['asset_birth_scope']['cutoff_date'] for r in scoped})})
            report['passed'] = (len(scoped) == 6 and len(checks) == 12 and all(c['passed'] for c in checks)
                                and report['unknown_profile_keeps_pending']
                                and report['cutoff_dates'] == [gold['cutoff_date']])
        repo.close()
    report['total_tokens'] = sum(call['usage'].get('total_tokens', 0) for call in calls)
    (ROOT / 'data/evaluations/rental_asset_scope_solar.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: v for k, v in report.items() if k not in ('calls', 'checks')}, ensure_ascii=False))
    return report


if __name__ == '__main__':
    raise SystemExit(0 if run()['passed'] else 1)
