"""공공임대 새 원문 규칙을 검증·검토해 개인 비교에 제공한다."""
from dataclasses import asdict
from uuid import uuid4
from document_sources import resolve_notice_bundle
from document_sources import prepare_documents
from notice_conditions import validate_rules, get_or_extract_rules
from notice_contracts import RuleSourceSnapshot, NoticeKey, RuleSet, Rule, Evidence
from rental_conditions import build_rental_rules, required_rental_fields
from rental_asset_scopes import add_asset_scope_rules
from rental_eligibility_scopes import add_eligibility_rules
from rental_coverage import build_rental_coverage, RENTAL_POLICY_VERSION, rental_policy_version
from notice_repository import fingerprint, plain
from rental_dispatch import review_rental_rules
from document_condition_candidates import (add_income_candidate_rules,
                                           income_candidate_review_context,
                                           income_candidates,
                                           resolve_unmapped_income_scopes)

class RentalOwnershipLost(RuntimeError):
    """현재 원문·정책 버전 또는 작업 소유권이 바뀐 작업."""


def rental_job_id(key, version, policy=None):
    return 'rental:'+fingerprint([asdict(key),version,policy or RENTAL_POLICY_VERSION])


def _previous_approval(bundle,repo,evidence_version,policy=RENTAL_POLICY_VERSION):
    for value in repo.rule_source_history(bundle.key):
        if (value['bundle_version']!=bundle.version or value['evidence_version']!=evidence_version
                or value['evaluator_version']!=policy or value['approval_kind']!='agent_review'):
            continue
        value['key']=NoticeKey(**value['key'])
        if value.get('rules'):
            raw=value['rules']
            value['rules']=RuleSet(NoticeKey(**raw['notice_key']),raw['version'],[Rule(**r) for r in raw['rules']],
                                  {k:Evidence(**v) for k,v in raw['evidence'].items()})
        return RuleSourceSnapshot(**value)
    return None


def _approved_cache(bundle,repo,evidence_version,policy=RENTAL_POLICY_VERSION):
    prior=repo.get_published(bundle.key)
    if prior and prior.get('evidence_version')==evidence_version:
        source=repo.get_rule_source(bundle.key,expected_version=bundle.version)
        if (source.state=='ready' and source.evidence_version==evidence_version
                and source.evaluator_version==policy):
            return {'status':'published','cache_hit':True}
    return None


def process_rental_notice(notice,repo,*,supplied_attachments=None):
    canonical=repo.canonical_notice_key(NoticeKey(str(notice.get('provider') or '공공임대'),str(notice['notice_id'])))
    if canonical.source_id!=notice['notice_id'] or canonical.provider!=notice.get('provider'):
        notice={**notice,'upstream_notice_id':notice['notice_id'],'provider':canonical.provider,'notice_id':canonical.source_id}
    try:
        bundle=resolve_notice_bundle(notice,repo,cache_ttl_seconds=900,supplied_attachments=supplied_attachments)
    except Exception as exc:
        return {'status':'failed','stage':'공식 원문 수집','error_type':type(exc).__name__,
                'issues':['공식 원문 수집 중 실행 오류가 발생했습니다.']}
    if bundle.status!='fetched':
        return {'status':bundle.status,'issues':['공식 본문 확인 필요']}
    policy=rental_policy_version(bundle)
    evidence_version=fingerprint([bundle.version,policy])
    cached=_approved_cache(bundle,repo,evidence_version,policy)
    if cached:return cached
    current=repo.get_current_bundle(bundle.key)
    if not current or current.version!=bundle.version or repo.get_rule_source(bundle.key).state=='cancelled':
        return {'status':'superseded','issues':['현재 원문 버전 또는 취소 상태가 바뀌었습니다.']}
    starting_state=repo.current_state(bundle.key)
    job_id=rental_job_id(bundle.key,bundle.version,policy)
    previous=repo.get_record('job_result',job_id)
    if previous:
        if previous['status']!='published':return {**previous,'cache_hit':True}
        if (starting_state['status']!='fetched' or starting_state['evidence_version'] not in (None,evidence_version)):
            return {'status':'superseded','issues':['현재 원문·정책 기준이 달라 재확인이 필요합니다.']}
    lease=repo.acquire_job(job_id,{'key':asdict(bundle.key),'bundle_version':bundle.version,
                                 'policy_version':policy,'evidence_version':evidence_version},
                           **({'reopen':True} if previous else {}))
    if not lease:
        return _approved_cache(bundle,repo,evidence_version,policy) or {'status':'in_progress','issues':['동일 원문·정책 버전을 처리 중입니다.']}
    stage='처리 시작';attempt_pending=False
    def checkpoint():
        current=repo.get_current_bundle(bundle.key)
        if not repo.renew_job(lease) or not current or current.version!=bundle.version:
            raise RentalOwnershipLost()
    def run(label,callback):
        nonlocal stage
        stage=label;checkpoint();value=callback();checkpoint();return value
    def save(draft):
        if not repo.save_analysis(draft,lease=lease):raise RentalOwnershipLost()
    def mark(status):
        if not repo.mark_status(bundle.key,status,version=bundle.version,lease=lease,evidence_version=evidence_version,
                                **({'expected_current':starting_state} if status=='in_progress' else {})):
            raise RentalOwnershipLost()
    try:
        mark('in_progress')
        if previous and previous['status']=='published':
            restored=_previous_approval(bundle,repo,evidence_version,policy)
            decision=repo.get_record('review',restored.approval_id) if restored else None
            if decision and repo.publish_rental_rules(decision,restored,lease=lease):
                result={'status':'published','cache_hit':True,'issues':[]}
                if not repo.finish_owned_job(lease,result=result):raise RentalOwnershipLost()
                return result
        initial_coverage=build_rental_coverage(bundle,[],RuleSet(bundle.key,bundle.version,[]))
        if initial_coverage.get('program')=='지원 범위 밖':
            from rental_auto_builder import process_auto_contract
            documents=run('원문 파싱',lambda:prepare_documents(bundle,repo))
            result=process_auto_contract(bundle,documents,repo,lease=lease,evidence_version=evidence_version,
                run=run,save=save,mark=mark,checkpoint=checkpoint)
            error='현재 원문·정책 변경' if result['status']=='superseded' else None
            if not repo.finish_owned_job(lease,error,result=result if not error else None):raise RentalOwnershipLost()
            return result
        documents=run('원문 파싱',lambda:prepare_documents(bundle,repo))
        history=[h for h in repo.analysis_history(bundle.key) if h['bundle_version']==bundle.version
                 and h['evidence_version']==evidence_version and h.get('review')]
        feedback=history[-1]['review'].get('issues',[]) if history else []
        def extract():
            rules=(get_or_extract_rules(bundle,documents,repo,feedback=feedback) if feedback
                   else get_or_extract_rules(bundle,documents,repo))
            return rules
        rules=run('규칙 추출',extract)
        income_items=run('소득 표 추출',lambda:{str(d.get('sha256') or ''):income_candidates(d) for d in documents})
        income_items=run('소득 대상 연결',lambda:resolve_unmapped_income_scopes(documents,income_items,repo=repo))
        while True:
            rules=add_income_candidate_rules(bundle,documents,rules,candidates_by_document=income_items)
            rules=add_asset_scope_rules(bundle,documents,rules)
            rules=add_eligibility_rules(bundle,documents,rules)
            report=run('원문 조건 검증',lambda:validate_rules(rules,documents,required_fields=required_rental_fields(notice.get('title',''),rules)))
            crosscheck=income_candidate_review_context(documents,rules,candidates_by_document=income_items)
            rules=build_rental_rules(bundle,rules)
            coverage=build_rental_coverage(bundle,documents,rules)
            facts={'core_status':'verified' if report.passed else 'needs_review',
                   'verified_rules':rules.rules,'evidence':rules.evidence,'evidence_ids':list(rules.evidence),
                   'income_candidate_crosscheck':crosscheck,'rental_coverage':coverage,
                   'validation_issues':report.issues,
                   'income_scope_review':{'pending_count':sum(bool((i.get('scope') or {}).get('scope_review_required')) for i in crosscheck['candidates']),
                                         'instruction':'대상·순위 연결 미확인 소득 기준은 개인 판정에 적용하지 마세요.'},
                   'scope':'개인이 아닌 원문 규칙·합산 대상·각주·예외의 일치를 검토하세요.'}
            issues=report.issues+sorted({d for r in rules.rules for d in r.missing_dependencies})
            issues += [i['reason'] for i in coverage['source_unresolved']]
            valid=report.passed and not any(r.missing_dependencies for r in rules.rules) and coverage['publishable']
            draft={'analysis_id':uuid4().hex,'key':asdict(bundle.key),'bundle_version':bundle.version,
                   'evidence_version':evidence_version,'policy_version':policy,
                   'citations':list(rules.evidence),'publishable':valid,'rental_rules':plain(rules),
                   'facts':plain(facts),'summary':'공공임대 원문 자격 기준'}
            if not valid:
                save(draft)
                status='held' if feedback else 'needs_review'
                mark(status);result={'status':status,'issues':list(dict.fromkeys(issues))};break
            checkpoint()
            if not repo.reserve_attempt(bundle.key,bundle.version,evidence_version):
                mark('held');result={'status':'held','issues':feedback or ['같은 근거 버전의 자동 수정 한도에 도달했습니다.']};break
            attempt_pending=True
            save(draft)
            decision={**{k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')},
                      **run('검토 에이전트',lambda:review_rental_rules(draft,facts,bundle))}
            repo.save_review(decision);attempt_pending=False
            if decision['approved']:
                source=RuleSourceSnapshot(bundle.key,bundle.version,'normalized','ready',evidence_version,
                    policy,rules=rules,approval_id=draft['analysis_id'],approval_kind='agent_review')
                published=repo.publish_rental_rules(decision,source,lease=lease)
                result={'status':'published' if published else 'superseded','analysis_id':draft['analysis_id'],'issues':decision['issues']};break
            feedback=decision['issues']
            if not repo.reserve_revision(bundle.key,bundle.version,evidence_version):
                mark('held');result={'status':'held','issues':feedback};break
            rules=run('규칙 재추출',extract)
        error='현재 원문·정책 변경' if result['status']=='superseded' else None
        if not repo.finish_owned_job(lease,error,result=result if not error else None):raise RentalOwnershipLost()
        return result
    except RentalOwnershipLost:
        repo.finish_owned_job(lease,'작업 소유권 또는 원문 버전 변경')
        return {'status':'superseded','issues':['작업 소유권 또는 원문 버전이 바뀌어 결과를 반영하지 않았습니다.']}
    except Exception as exc:
        if attempt_pending:repo.release_failed_attempt(bundle.key,bundle.version,evidence_version,lease)
        repo.mark_status(bundle.key,'failed',version=bundle.version,lease=lease,evidence_version=evidence_version)
        repo.finish_owned_job(lease,type(exc).__name__)
        return {'status':'failed','stage':stage,'error_type':type(exc).__name__,
                'issues':['공고 처리 중 실행 오류가 발생했습니다. 잠시 후 재시도할 수 있습니다.']}
