"""공공임대 새 원문 규칙을 검증·검토해 개인 비교에 제공한다."""
from dataclasses import asdict
from uuid import uuid4
from document_sources import resolve_notice_bundle
from document_sources import prepare_documents
from notice_conditions import validate_rules, get_or_extract_rules
from notice_contracts import RuleSourceSnapshot, NoticeKey
from rental_conditions import build_rental_rules, required_rental_fields
from rental_asset_scopes import add_asset_scope_rules
from rental_eligibility_scopes import add_eligibility_rules
from rental_coverage import build_rental_coverage, RENTAL_POLICY_VERSION
from notice_repository import fingerprint, plain
from rental_dispatch import review_rental_rules
from document_condition_candidates import (add_income_candidate_rules,
                                           income_candidate_review_context,
                                           income_candidates,
                                           resolve_unmapped_income_scopes)

def process_rental_notice(notice,repo,*,supplied_attachments=None):
    canonical=repo.canonical_notice_key(NoticeKey(str(notice.get('provider') or '공공임대'),str(notice['notice_id'])))
    if canonical.source_id!=notice['notice_id'] or canonical.provider!=notice.get('provider'):
        notice={**notice,'upstream_notice_id':notice['notice_id'],'provider':canonical.provider,'notice_id':canonical.source_id}
    bundle=resolve_notice_bundle(notice,repo,cache_ttl_seconds=900,supplied_attachments=supplied_attachments)
    if bundle.status!='fetched':
        return {'status':bundle.status,'issues':['공식 본문 확인 필요']}
    evidence_version=fingerprint([bundle.version,RENTAL_POLICY_VERSION])
    prior=repo.get_published(bundle.key)
    if prior and prior.get('evidence_version')==evidence_version:
        source=repo.get_rule_source(bundle.key,expected_version=bundle.version)
        if source.state=='ready' and source.evidence_version==evidence_version:
            return {'status':'published','cache_hit':True}
    documents=prepare_documents(bundle,repo)
    rules=get_or_extract_rules(bundle,documents,repo)
    income_items={str(document.get('sha256') or ''):income_candidates(document) for document in documents}
    income_items=resolve_unmapped_income_scopes(documents,income_items,repo=repo)
    rules=add_income_candidate_rules(bundle,documents,rules,candidates_by_document=income_items)
    rules=add_asset_scope_rules(bundle,documents,rules)
    rules=add_eligibility_rules(bundle,documents,rules)
    required=required_rental_fields(notice.get('title',''),rules)
    report=validate_rules(rules,documents,required_fields=required)
    income_crosscheck=income_candidate_review_context(documents,rules,candidates_by_document=income_items)
    rules=build_rental_rules(bundle,rules)
    coverage=build_rental_coverage(bundle,documents,rules)
    if not report.passed or any(r.missing_dependencies for r in rules.rules) or not coverage['publishable']:
        draft={'analysis_id':uuid4().hex,'key':asdict(bundle.key),'bundle_version':bundle.version,
               'evidence_version':evidence_version,'policy_version':RENTAL_POLICY_VERSION,
               'citations':list(rules.evidence),'publishable':False,'rental_rules':plain(rules),
               'facts':plain({'core_status':'verified' if report.passed else 'needs_review',
                              'verified_rules':rules.rules,'evidence':rules.evidence,
                              'rental_coverage':coverage,'validation_issues':report.issues}),
               'summary':'공공임대 원문 조건 커버리지 확인 필요'}
        repo.save_analysis(draft)
        repo.mark_status(bundle.key,'needs_review',version=bundle.version)
        issues=report.issues+sorted({d for r in rules.rules for d in r.missing_dependencies})
        issues += [item['reason'] for item in coverage['source_unresolved']]
        return {'status':'needs_review','issues':list(dict.fromkeys(issues))}
    feedback=[]
    while repo.reserve_attempt(bundle.key,bundle.version,evidence_version):
        if feedback:
            rules=get_or_extract_rules(bundle,documents,repo,feedback=feedback)
            rules=add_income_candidate_rules(bundle,documents,rules,candidates_by_document=income_items)
            rules=add_asset_scope_rules(bundle,documents,rules)
            rules=add_eligibility_rules(bundle,documents,rules)
            report=validate_rules(rules,documents,required_fields=required)
            income_crosscheck=income_candidate_review_context(documents,rules,candidates_by_document=income_items)
            rules=build_rental_rules(bundle,rules)
            coverage=build_rental_coverage(bundle,documents,rules)
            if not report.passed or any(r.missing_dependencies for r in rules.rules) or not coverage['publishable']:
                repo.mark_status(bundle.key,'held',version=bundle.version)
                issues=report.issues+sorted({d for r in rules.rules for d in r.missing_dependencies})
                issues += [item['reason'] for item in coverage['source_unresolved']]
                return {'status':'held','issues':issues or ['규칙 적용 범위 확인 필요']}
        pending_scope=[item for item in income_crosscheck['candidates']
                       if (item.get('scope') or {}).get('scope_review_required')]
        facts={'core_status':'verified','verified_rules':rules.rules,'evidence':rules.evidence,'evidence_ids':list(rules.evidence),
               'income_candidate_crosscheck':income_crosscheck,
               'rental_coverage':coverage,
               'income_scope_review':{'pending_count':len(pending_scope),
                                      'instruction':'대상·순위 연결 확인이 끝나지 않은 소득 기준은 개인 판정에 적용하지 말고 원문 연결을 검토하세요.'},
               'scope':'공공임대 자격 기준. 개인 판정이 아니라 규칙·합산 대상·각주·예외의 원문 일치를 검토하세요.'}
        draft={'analysis_id':uuid4().hex,'key':asdict(bundle.key),'bundle_version':bundle.version,
               'evidence_version':evidence_version,'policy_version':RENTAL_POLICY_VERSION,'citations':list(rules.evidence),
               'publishable':coverage['publishable'],'rental_rules':plain(rules),'facts':plain(facts),'summary':'공공임대 원문 자격 기준'}
        repo.save_analysis(draft)
        decision={**{k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')},**review_rental_rules(draft,facts,bundle)}
        repo.save_review(decision)
        if decision['approved']:
            source=RuleSourceSnapshot(bundle.key,bundle.version,'normalized','ready',evidence_version,
                                      RENTAL_POLICY_VERSION,rules=rules,approval_id=draft['analysis_id'],
                                      approval_kind='agent_review')
            published=repo.publish_rental_rules(decision,source)
            return {'status':'published' if published else 'superseded','issues':decision['issues']}
        feedback=decision['issues']
        if not repo.reserve_revision(bundle.key,bundle.version,evidence_version):
            break
    repo.mark_status(bundle.key,'held',version=bundle.version)
    return {'status':'held','issues':feedback or ['같은 근거 버전의 자동 수정 한도에 도달했습니다.']}
