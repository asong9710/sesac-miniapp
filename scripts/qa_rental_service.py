"""실제 Solar와 임시 DB로 임대 공고의 승인·조회·조건 비교를 점검한다."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dotenv import load_dotenv
from notice_contracts import FetchedAttachment, NoticeKey, NoticeBundle, Profile, RuleSet
from notice_repository import NoticeRepository
from rental_conditions import evaluate_rental, profile_values
from rental_dispatch import resolve_rental_context
import rental_pipeline
import notice_conditions
import solar

ROOT = Path(__file__).resolve().parents[1]


def run(repo=None):
    load_dotenv(ROOT / '.env', override=False)
    pdf = next((ROOT / 'data/notice_sources').glob('8a*.pdf'))
    notice = {'provider': '공공임대', 'notice_id': 'rental-service-qa',
              'title': '2026년 다자녀 전세임대 입주자 수시모집'}
    key = NoticeKey(notice['provider'], notice['notice_id'])
    attachment = FetchedAttachment(notice['title'] + ' 공고문.pdf', '', 'application/pdf', pdf.read_bytes())
    calls = []
    original_chat = solar.chat
    original_candidates = rental_pipeline.income_candidates
    def meter(messages, **settings):
        result = original_chat(messages, **settings)
        calls.append({'usage': result.get('usage', {}),
                      'output': json.loads(result['choices'][0]['message']['content'])})
        return result
    def unresolved(document):
        items = original_candidates(document)
        for item in items:
            item['scope'].pop('target_links', None)
            item['scope']['scope_review_required'] = True
        return items
    with TemporaryDirectory() as folder:
        owned = repo is None
        repo = repo or NoticeRepository(Path(folder) / 'qa.sqlite')
        with patch('solar.chat', meter), patch('notice_conditions.chat', meter), \
                patch('rental_pipeline.income_candidates', unresolved):
            outcome = rental_pipeline.process_rental_notice(notice, repo, supplied_attachments=[attachment])
        snapshot = resolve_rental_context(notice, repo)
        report = {'outcome': outcome, 'source_state': snapshot.state, 'calls': calls,
                  'policy_version': rental_pipeline.RENTAL_POLICY_VERSION}
        if snapshot.state != 'ready':
            report['passed'] = False
        else:
            rules = snapshot.rules
            linked = [rule for rule in rules.rules
                      if rule.scope_constraints.get('scope_resolution_source') == 'llm_judgment_review']
            gold = json.loads((ROOT / 'data/goldens/income_scope_expansion.json').read_text())
            spec = next(item for item in gold['documents'] if item['category'] == '다자녀 전세임대')
            expected = {link['route']: link['profile_requirements']
                        for link in spec['expected_links_by_threshold']['70']}
            correct_links = len(linked) == 12 and all(
                rule.scope_constraints['target_link']['profile_requirements'] == expected[rule.route]
                for rule in linked)
            income = RuleSet(rules.notice_key, rules.version, linked, rules.evidence)
            profiles = {}
            for name, monthly in [('below_income', 400), ('above_income', 800)]:
                values = profile_values({'household': 3, 'household_known': True,
                                          'household_monthly': monthly, 'newborn': '예',
                                          'family_benefit': '해당 없음', 'home': '무주택'})
                profiles[name] = [result.state for result in evaluate_rental(Profile(values), income)]
            report.update({'stored_rule_count': len(rules.rules), 'mapped_rule_count': len(linked),
                           'mapping_matches_gold': correct_links, 'income_profiles': profiles})
            with patch('rental_pipeline.prepare_documents', side_effect=AssertionError('승인 캐시 미사용')):
                report['repeat'] = rental_pipeline.process_rental_notice(notice, repo, supplied_attachments=[attachment])
            # 같은 PDF라도 자료 묶음 버전이 바뀌면 이전 공개 승인을 사용하지 않는다.
            repo.save_bundle(NoticeBundle(key, snapshot.bundle_version + '-correction', [], status='fetched'))
            report['correction_hides_previous'] = (repo.get_published(key) is None
                                                   and resolve_rental_context(notice, repo).state != 'ready')
            report['passed'] = (correct_links and profiles['below_income'] == ['satisfied'] * 2
                                 and profiles['above_income'] == ['not_satisfied'] * 2
                                 and report['repeat'].get('cache_hit') is True
                                 and report['correction_hides_previous'])
        if owned:
            repo.close()
    report['total_tokens'] = sum(call['usage'].get('total_tokens', 0) for call in calls)
    (ROOT / 'data/evaluations/rental_service_solar.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: v for k, v in report.items() if k != 'calls'}, ensure_ascii=False))
    return report


if __name__ == '__main__':
    raise SystemExit(0 if run()['passed'] else 1)
