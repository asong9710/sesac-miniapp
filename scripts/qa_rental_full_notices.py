"""두 실제 공고의 전체 파이프라인을 임시 DB에서 실행하고 결과를 보존한다."""
import json
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

from dotenv import load_dotenv
from notice_contracts import FetchedAttachment, NoticeKey, Profile
from notice_repository import NoticeRepository
from rental_dispatch import resolve_rental_context
from rental_pipeline import process_rental_notice
from rental_conditions import evaluate_rental, profile_values
from document_sources import prepare_documents
from notice_conditions import validate_rules
import solar

ROOT = Path(__file__).resolve().parents[1]


def run(folder=None):
    load_dotenv(ROOT / '.env', override=False)
    folder = Path(folder or mkdtemp(prefix='rental-full-qa-'))
    folder.mkdir(parents=True, exist_ok=True)
    specs = json.loads((ROOT / 'data/goldens/rental_asset_scope_expansion.json').read_text())['documents']
    reports = []
    original = solar.chat
    for spec in specs:
        key = NoticeKey('공공임대', spec['pdf_sha256'][:12])
        notice = {'provider': key.provider, 'notice_id': key.source_id, 'title': spec['title']}
        pdf = ROOT / 'data/notice_sources' / (spec['pdf_sha256'] + '.pdf')
        attachment = FetchedAttachment(spec['title'] + ' 공고문.pdf', '', 'application/pdf', pdf.read_bytes())
        repo = NoticeRepository(folder / (key.source_id + '.sqlite'))
        calls = []
        def meter(messages, **settings):
            raw = original(messages, **settings)
            calls.append({'usage': raw.get('usage', {}), 'output': raw['choices'][0]['message']['content']})
            print(key.source_id, 'Solar 호출', len(calls), '토큰', raw.get('usage', {}).get('total_tokens'), flush=True)
            return raw
        with patch('solar.chat', meter), patch('notice_conditions.chat', meter):
            outcome = process_rental_notice(notice, repo, supplied_attachments=[attachment])
        snapshot = resolve_rental_context(notice, repo)
        result = {'title': spec['title'], 'outcome': outcome, 'source_state': snapshot.state,
                  'rule_count': len(snapshot.rules.rules) if snapshot.rules else 0, 'calls': calls}
        if snapshot.state == 'ready':
            bundle = repo.get_current_bundle(key)
            validation = validate_rules(snapshot.rules, prepare_documents(bundle, repo))
            profiles = json.loads((ROOT / 'data/goldens/rental_full_profiles.json').read_text())[key.source_id]
            checks = []
            for case in profiles['cases']:
                values = profile_values({**profiles['base'], **case['changes']})
                outcomes = evaluate_rental(Profile(values), snapshot.rules)
                matched = [item for item in outcomes if item.route.split(' · ')[0] == case['route']]
                checks.append({'name': case['name'], 'expected_route': case['route'], 'expected': case['expected'],
                               'actual': [item.state for item in matched],
                               'missing_inputs': [item.missing_inputs for item in matched],
                               'passed': len(matched) == 1 and matched[0].state == case['expected']})
            published = repo.get_published(key)
            approval = repo.get_record('review', published['analysis_id'])
            with patch('rental_pipeline.prepare_documents', side_effect=AssertionError('승인 캐시 미사용')):
                repeated = process_rental_notice(notice, repo, supplied_attachments=[attachment])
            result.update({'rules_verified': validation.passed, 'validation_issues': validation.issues,
                           'verified_rule_count': len(validation.verified_rule_ids),
                           'approval_stored': approval.get('approved') is True,
                           'stored_approval': approval,
                           'approval_usage': approval.get('usage', {}),
                           'snapshot_matches_publication': snapshot.approval_id == published['analysis_id'],
                           'repeat_cache_hit': repeated.get('cache_hit') is True, 'profile_checks': checks,
                           'passed': validation.passed and approval.get('approved') is True
                                     and snapshot.approval_id == published['analysis_id']
                                     and repeated.get('cache_hit') is True and all(c['passed'] for c in checks)})
        else:
            result['passed'] = False
        reports.append(result)
        (folder / (key.source_id + '-run.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({k: v for k, v in result.items() if k not in ('calls', 'profile_checks')}, ensure_ascii=False), flush=True)
        for case in result.get('profile_checks', []):
            if not case['passed']:
                print('조합 실패:', json.dumps(case, ensure_ascii=False), flush=True)
        repo.close()
    (folder / 'results.json').write_text(json.dumps(reports, ensure_ascii=False, indent=2) + '\n')
    (ROOT / 'data/evaluations/rental_full_notices_solar.json').write_text(
        json.dumps({'documents': reports, 'passed': all(item['passed'] for item in reports)},
                   ensure_ascii=False, indent=2) + '\n')
    print('임시 QA 결과 위치:', folder, flush=True)
    return reports


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--folder')
    args = parser.parse_args()
    raise SystemExit(0 if all(item['passed'] for item in run(args.folder)) else 1)
