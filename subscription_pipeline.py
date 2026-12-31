"""수집된 버전의 문서·조건·일반 분석·독립 검토를 영속 작업으로 실행한다."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date, timedelta
from hashlib import sha256
from time import perf_counter, sleep
from uuid import uuid4

from notice_contracts import NoticeKey, RuleSet, Rule, Evidence
from notice_repository import fingerprint, plain, open_repository
from document_sources import resolve_notice_bundle, prepare_documents, DOCUMENT_PROCESSOR_VERSION
from document_condition_candidates import hydrate_continuation_payment_tables
from lh_sale_notice import repair_tables
from notice_conditions import get_or_extract_rules, validate_rules, SYSTEM
from subscription_conditions import build_subscription_facts
from subscription_cash import build_cash_scenarios
from subscription_analysis import draft_analysis, POLICY_VERSION
from subscription_location import build_location_context
from subscription_market import fetch_market_context
from subscription_experts import expert_report, context_evidence, EXPERT_VERSION
from figure_check import correct_figures
from notice_publication import (review_draft, publish_if_current, report_has_duplicate_audience,
                                report_has_verbose_recommendations, report_has_uninformative_recommendations)
from subscription_api import fetch_house_types, fetch_subscription_notices, filter_future_application_notices, filter_seoul_gyeonggi_notices
from notice_corrections import propose_payment_amount_corrections, review_payment_amount_correction

PROCESSOR_VERSION = DOCUMENT_PROCESSOR_VERSION
ANALYSIS_EXECUTION_VERSION = 9
MAX_REVIEW_ATTEMPTS = 3
CORE_FIELDS = {'payment_amount','resale_restriction','residence_obligation','rewinning_restriction'}


class SubscriptionProcessingError(RuntimeError):
    """공개 가능한 처리 단계와 예외 종류만 담는 안전한 파이프라인 오류."""
    def __init__(self, stage, error_type):
        self.stage = stage
        self.error_type = error_type
        super().__init__(f'{stage} 단계 처리 실패 ({error_type})')


def _at_stage(stage, callback):
    try:
        return callback()
    except SubscriptionProcessingError:
        raise
    except Exception as exc:
        raise SubscriptionProcessingError(stage, type(exc).__name__) from None


def content_version(value):
    def clean(item):
        if isinstance(item, dict):
            return {k: clean(v) for k,v in item.items() if k not in {"checked_at", "fetched_at", "seconds"}}
        if isinstance(item, list):
            return [clean(v) for v in item]
        return item
    return fingerprint(clean(value))


def restore_rules(value):
    return RuleSet(NoticeKey(**value['notice_key']), value['version'], [Rule(**r) for r in value['rules']], {k:Evidence(**v) for k,v in value['evidence'].items()})


def verified_documents(bundle, repo):
    """공통 문서 준비기를 사용하고 공고 조건 추출 결과만 청약 버전으로 캐시한다."""
    documents = prepare_documents(bundle, repo)
    # 후보 평가에서 확인한 연속 공급금액 표를 실제 청약 규칙 추출에도 전달한다.
    # 가격·회차 변환과 공개 승인 판단은 기존 notice_conditions 검증기가 계속 맡는다.
    hydrated = []
    for document in documents:
        source_pdf = repo.read_bytes(document.get('sha256', ''))
        parsed, _ = hydrate_continuation_payment_tables(document, source_pdf)
        parsed = repair_tables(parsed, source_pdf)
        hydrated.append(parsed)
    documents = hydrated
    rules = get_or_extract_rules(bundle, documents, repo)
    return documents, rules


def review_source_corrections(rules, models, bundle_version, repo, documents=None):
    prices=[int(str(row.get('LTTOT_TOP_AMOUNT') or row.get('SUPLY_AMOUNT')).replace(',',''))*10000
            for row in models if str(row.get('LTTOT_TOP_AMOUNT') or row.get('SUPLY_AMOUNT') or '').strip()]
    candidates=propose_payment_amount_corrections(rules.rules,rules.evidence,prices,documents)
    results=[]
    for candidate in candidates:
        identity=fingerprint([bundle_version,'payment-amount-typo-v1',candidate])
        decision=repo.get_record('source_correction_review',identity)
        if decision is None:
            try:
                decision=review_payment_amount_correction(candidate)
                repo.save_record('source_correction_review',identity,{**candidate,**decision})
            except Exception as exc:
                results.append({**candidate,'status':'needs_review','reason':'검토 에이전트 응답을 확인하지 못했습니다: '+type(exc).__name__})
                continue
        status='approved' if decision.get('approved') is True else 'rejected'
        results.append({**candidate,'status':status,'reason':decision.get('reason','검토 근거 없음')})
        if status=='approved':
            target=next((rule for rule in rules.rules if rule.rule_id==candidate['rule_id']),None)
            if target:
                original_value=target.value
                target.value=candidate['proposed_value_won']
                target.correction={'status':'approved','original_value_won':original_value,
                                   'approved_value_won':candidate['proposed_value_won'],
                                   'original_quote':candidate['original_quote'],
                                   'evidence_id':candidate['evidence_id'],
                                   'reason':decision.get('reason','')}
    return results


def user_hold_reasons(issues):
    """검토 기록은 보존하고 화면에는 독자가 이해할 수 있는 보류 사유를 전달한다."""
    import json
    import re
    reasons=[]
    for issue in issues or []:
        text=issue if isinstance(issue,str) else json.dumps(issue,ensure_ascii=False,default=str)
        if re.search(r'세부 유형별 물량이 청약홈과 다릅니다',text):
            reason='특별공급 세부 유형별 세대수가 청약홈과 맞지 않았습니다.'
        elif re.search(r'특별공급.*층.*미확인|특별공급.*없는 주택형',text):
            reason='특별공급 주택형 또는 층 배정의 확인 범위를 정확히 표시하지 못했습니다.'
        elif re.search(r'추천|대상|100자|중복',text):
            reason='추천 대상과 조건을 명확하게 정리하지 못했습니다.'
        elif re.search(r'발코니|확장|옵션|선택품목',text):
            reason='발코니 확장비 또는 선택품목의 포함 여부를 일치시키지 못했습니다.'
        elif re.search(r'납부|계약금|중도금|잔금|현금|금액|가격|분양가|면적',text):
            reason='가격이나 납부 계획을 원문 근거와 일치시키지 못했습니다.'
        elif re.search(r'입지|도보|거리|위치|교통',text):
            reason='입지 설명을 확인된 자료와 일치시키지 못했습니다.'
        elif re.search(r'시세|실거래|수익',text):
            reason='주변 시세 비교와 그 한계를 충분히 확인하지 못했습니다.'
        elif re.search(r'전매|규제|재당첨|거주',text):
            reason='규제 또는 거주 조건을 원문과 일치시키지 못했습니다.'
        elif re.search(r'인용|근거|출처|원문',text):
            reason='분석 내용과 공식 원문의 근거를 연결하지 못했습니다.'
        else:
            reason='분석 내용이 검토 기준을 충족하지 못했습니다.'
        if reason not in reasons:
            reasons.append(reason)
    return reasons or ['검토 결과를 확인하지 못했습니다.']


def lost_lookups(standing, bundle_version, contexts):
    """공개 중인 분석에는 있는데 이번에는 조회 자체가 안 된 자료의 이름입니다.

    조회를 마친 자료에는 확인일(checked_at)이 있습니다. 거래가 정말 부족한 것과 서비스가 막힌 것을
    이것으로 가릅니다. 원문이 바뀐 공고는 예전 분석을 붙들지 않습니다."""
    if not standing or standing.get('bundle_version') != bundle_version:
        return []
    before = standing.get('contexts') or {}
    return [label for kind, label in (('market', '시세'), ('location', '입지'))
            if (before.get(kind) or {}).get('status') in {'verified', 'partial'}
            and contexts[kind].get('status') == 'needs_source' and not contexts[kind].get('checked_at')]


def prepare_analysis(key: NoticeKey, repo):
    started=perf_counter()
    bundle=repo.get_current_bundle(key)
    if bundle is None or bundle.status != 'fetched':
        return {'status':'needs_source','issues':['공식 본문 식별 또는 원문 확보 필요']}
    documents,rules=_at_stage('문서 파싱·OCR 및 규칙 추출', lambda: verified_documents(bundle,repo))
    models=_at_stage('청약 주택형 조회', lambda: fetch_house_types(bundle.facts))
    correction_reviews=_at_stage('납부금 오기 검토', lambda: review_source_corrections(rules,models,bundle.version,repo,documents))
    report=_at_stage('원문 조건 검증', lambda: validate_rules(rules,documents,required_fields=CORE_FIELDS,
                          excluded_fields=set()))
    if not report.passed:
        repo.mark_status(key,'needs_review',version=bundle.version)
        return {'status':'needs_review','issues':report.issues,'missing_fields':report.missing_fields,
                'correction_reviews':correction_reviews,
                'rules':plain(rules),'seconds':perf_counter()-started}
    facts=_at_stage('공고 사실 구성', lambda: build_subscription_facts(bundle.facts,models,rules))
    facts['verification_warnings']=list(report.issues)
    if facts['core_status'] != 'verified':
        repo.mark_status(key,'needs_source',version=bundle.version)
        # Preserve parser diagnostics (for example, whether a payment table was
        # found and how many pages had layout data) so the UI can show the
        # actual cause instead of repeating only the missing field labels.
        issues=list(dict.fromkeys([*report.issues,*facts['missing_fields']]))
        return {'status':'needs_source','issues':issues,
                'missing_fields':facts['missing_fields'],'correction_reviews':correction_reviews,
                'rules':plain(rules),'seconds':perf_counter()-started}
    from search import today
    as_of=today()
    cash_scenarios=_at_stage('현금 납부 계산', lambda: build_cash_scenarios(facts))
    cash={'status':'calculated' if cash_scenarios else 'needs_source','scenarios':cash_scenarios}
    with ThreadPoolExecutor(max_workers=2) as executor:
        market_job=executor.submit(_at_stage,'시세 문맥 조회',lambda: fetch_market_context(facts,as_of))
        location_job=executor.submit(_at_stage,'입지 문맥 조회',lambda: build_location_context(facts,as_of))
        market,location=market_job.result(),location_job.result()
    contexts={'cash_plan':cash,'market':market,'location':location}
    standing=repo.get_published(key)
    lost=lost_lookups(standing,bundle.version,contexts)
    if lost:
        # 조회 서비스가 막힌 실행이 멀쩡한 분석을 "판단 근거 부족"으로 덮은 일이 있었습니다(12월 31일 예약 실행).
        return {'status':'published','analysis_id':standing['analysis_id'],'cache_hit':True,
                'issues':[f"{' · '.join(lost)} 자료를 조회하지 못해 이전에 승인한 분석을 유지했습니다."],
                'seconds':perf_counter()-started}
    # 공고 사실(검증된 규칙·분양가상한제 출처)도 키에 넣습니다. 빠져 있으면 규칙 읽기를 고쳐도
    # 예전 결과를 그대로 다시 써서, 판 번호를 손으로 올리기 전까지 같은 문제가 되풀이됩니다(진위역 상한제).
    facts_version=content_version([plain(facts.get('verified_rules')),
                                   plain((facts.get('regulation') or {}).get('price_cap_sources'))])
    evidence_version=content_version([bundle.version,contexts,facts_version,PROCESSOR_VERSION,POLICY_VERSION,EXPERT_VERSION,ANALYSIS_EXECUTION_VERSION,sha256(SYSTEM.encode()).hexdigest()])
    outcome_id=fingerprint([asdict(key),bundle.version,evidence_version,POLICY_VERSION])
    previous=repo.get_record('outcome',outcome_id)
    # 밀린 결과(superseded)는 결론이 아니라 그때 자료가 움직였다는 사정입니다. 그대로
    # 두고 쓰면 다시 돌려도 영영 같은 말만 나옵니다. 디에이치 반포124가 그랬습니다.
    if previous and previous.get('status')=='superseded':
        previous=None
    if previous:
        if previous.get('status') == 'published':
            decision = repo.get_record('review',previous['analysis_id'])
            # 그사이 다른 자료로 만든 분석이 공개됐으면 현재 버전이 이 승인본을 가리키지 않습니다.
            # 자료가 돌아온 것이므로 저장해 둔 승인본을 다시 현재로 세웁니다.
            stored=repo.get_record('analysis',previous['analysis_id'])
            if decision and stored:
                repo.save_analysis(stored)
            if not decision or not publish_if_current(decision,repo):
                return {'status':'superseded','issues':['승인본의 현재 버전을 다시 확인해야 합니다.']}
        return {**previous,'cache_hit':True,'seconds':perf_counter()-started}
    job_id='analysis:'+outcome_id
    lease = repo.acquire_job(job_id,{'key':asdict(key),'version':bundle.version})
    if not lease:
        return {'status':'processing','issues':['동일 버전의 분석이 처리 중입니다.']}
    attempt_pending = False
    try:
        expert_ids={}
        for kind,context in [('market',market),('location',location)]:
            if context.get('status') in {'verified','partial'}:
                eid,source=context_evidence(kind,context)
                facts['evidence'][eid]=source
                facts['evidence_ids'].append(eid)
                expert_ids[kind]=eid
        with ThreadPoolExecutor(max_workers=2) as executor:
            jobs={kind:executor.submit(expert_report,kind,facts,context,expert_ids.get(kind,''))
                  for kind,context in [('market',market),('location',location)]}
            reports={kind:job.result() for kind,job in jobs.items()}
        facts['expert_reports']=reports
        contexts['expert_reports']=reports
        # 자료는 있는데 전문가 보고서만 비었으면 일시적인 응답 실패입니다. 이대로 초안을 쓰면
        # "판단 근거 부족"으로 굳습니다(장안 솔렌시아 입지). 작업을 재시도 가능하게 닫고 물러납니다.
        stalled=[kind for kind,context in (('market',market),('location',location))
                 if context.get('status') in {'verified','partial'}
                 and reports[kind]['status']=='needs_review']
        if stalled:
            repo.finish_owned_job(lease,'전문가 보고서 비어 있음')
            return {'status':'needs_review','issues':[EXPERT_RETRY_ISSUE]}
        checkpoint=next((record for n in range(MAX_REVIEW_ATTEMPTS,0,-1)
                         if (record:=repo.get_record('analysis_checkpoint',f'{outcome_id}:{n}'))), {})
        feedback=checkpoint.get('feedback') or []
        previous_draft=repo.get_record('analysis',checkpoint['analysis_id']) if checkpoint.get('analysis_id') else None
        attempts=int(checkpoint.get('attempts') or 0)
        while True:
            if not repo.reserve_attempt(key,bundle.version,evidence_version):
                result={'status':'held','issues':user_hold_reasons(feedback),
                        'review_attempts':attempts,'max_review_attempts':MAX_REVIEW_ATTEMPTS}
                if checkpoint.get('analysis_id'):
                    result['analysis_id']=checkpoint['analysis_id']
                break
            attempt_pending = True
            draft=_at_stage('분석 초안 생성', lambda: draft_analysis(
                facts,cash,market,location,feedback=feedback,previous_draft=previous_draft))
            last_attempt = attempts == MAX_REVIEW_ATTEMPTS - 1
            draft['editorial_exception'] = last_attempt and report_has_uninformative_recommendations(draft)
            draft.update(analysis_id=uuid4().hex,key=asdict(key),bundle_version=bundle.version,
                         evidence_version=evidence_version,policy_version=POLICY_VERSION,facts=plain(facts))
            draft=correct_figures(draft)
            repo.save_analysis(draft)
            decision=_at_stage('검토 에이전트 확인', lambda: review_draft(draft,bundle, allow_editorial_issues=True) if last_attempt else review_draft(draft,bundle))
            repo.save_review(decision)
            attempt_pending = False
            attempts += 1
            if decision['approved']:
                published=publish_if_current(decision,repo,lease=lease)
                result={'status':'published' if published else 'superseded','analysis_id':draft['analysis_id'],
                        'review_attempts':attempts,'max_review_attempts':MAX_REVIEW_ATTEMPTS,
                        'issues':[] if published else ['검토 중 자료 버전 변경']}
                break
            feedback=decision.get('issues') or ['검토 결과의 구체적인 사유를 확인하지 못했습니다.']
            previous_draft=draft
            checkpoint={'analysis_id':draft['analysis_id'],'feedback':feedback,'attempts':attempts}
            repo.save_record('analysis_checkpoint',f'{outcome_id}:{attempts}',checkpoint)
        result['seconds']=perf_counter()-started
        # 밀린 결과로 끝났으면 작업을 done 으로 닫지 않습니다. done 인 작업은 다시 잡을 수
        # 없어, 자료가 한 번 움직였다는 이유만으로 그 버전은 영영 분석되지 않습니다.
        if not repo.finish_owned_job(lease, '자료 버전 변경' if result['status']=='superseded' else None):
            return {'status':'superseded','issues':['작업 소유권이 만료되어 결과를 저장하지 않았습니다.']}
        if result['status'] == 'held':
            repo.mark_status(key,'held',version=bundle.version)
        # 밀린 결과는 남기지 않습니다. 남기면 다음에도 그대로 돌려주게 됩니다. 묵은
        # 기록이 이미 있으면 덮어쓸 수 없으므로, 없을 때만 적습니다.
        if result['status']!='superseded' and not repo.get_record('outcome',outcome_id):
            repo.save_record('outcome',outcome_id,result)
        return result
    except Exception as exc:
        if attempt_pending:
            repo.release_failed_attempt(key,bundle.version,evidence_version,lease)
        repo.finish_owned_job(lease,type(exc).__name__)
        raise


def process_notice(notice,repo):
    start=perf_counter()
    stage='공식 원문 수집'
    try:
        bundle=resolve_notice_bundle(notice,repo,cache_ttl_seconds=900)
        if bundle.status != 'fetched':
            return {'status':bundle.status,'issues':['공식 원문 확인 필요'], 'total_seconds':perf_counter()-start}
        stage='문서·조건 검증·분석·검토'
        result=prepare_analysis(bundle.key,repo)
        result['total_seconds']=perf_counter()-start
        return result
    except Exception as exc:
        if isinstance(exc, SubscriptionProcessingError):
            raise
        raise SubscriptionProcessingError(stage, type(exc).__name__) from None


# 다시 하면 풀리는 결과입니다. 처리 중 자료가 바뀌었거나 전문가 응답만 비었을 때이며,
# 검토 보류(held)나 원문 부족(needs_source)은 다시 해도 같으므로 되풀이하지 않습니다.
EXPERT_RETRY_ISSUE = '전문가 의견을 다시 받아야 합니다.'
MAX_TRANSIENT_RETRIES = 2


def is_transient(result):
    return (result.get('status') == 'superseded'
            or (result.get('status') == 'needs_review' and EXPERT_RETRY_ISSUE in (result.get('issues') or [])))


def with_retries(callback, wait=5):
    """일시 실패만 정해진 횟수만큼 다시 시도한다. 마지막 시도의 오류는 그대로 올린다."""
    for attempt in range(MAX_TRANSIENT_RETRIES + 1):
        last = attempt == MAX_TRANSIENT_RETRIES
        try:
            result = callback()
            if last or not is_transient(result):
                return result
        except Exception:
            if last:
                raise
        sleep(wait * (attempt + 1))


def sync_special_analysis(notice, key, base, repo):
    """공고 분석이 공개된 뒤 특별공급 분석까지 이어서 만들고 저장됐는지 확인한다."""
    from subscription_special_analysis import prepare_special_analysis, special_result
    models=fetch_house_types(notice)
    special=prepare_special_analysis(repo,key,base,models)
    detail={'status':special.get('status'),'issues':special.get('issues',[])}
    if special.get('status')=='published':
        saved=special_result(repo,base,models)
        if not saved or saved.get('status')!='published':
            return {'status':'failed','issues':['특별공급 승인 분석 저장 확인 실패']}
        detail['database_verified']=True
    return detail


def sync_notice(notice, repo):
    """공고 하나를 수집부터 공개, 특별공급 분석까지 처리한다. 실패해도 예외를 올리지 않는다."""
    try:
        result=with_retries(lambda: process_notice(notice,repo))
        if result.get('status')!='published':
            return result
        key=NoticeKey(notice['provider'],notice['notice_id'])
        base=repo.get_published(key)
        review=repo.get_record('review',base['analysis_id']) if base else None
        if not base or not review or review.get('approved') is not True or review.get('issues'):
            return {'status':'failed','issues':['승인된 분석과 검토 결과의 저장 확인 실패']}
        result['database_verified']=True
        if any(route.get('kind')=='special' for route in notice.get('routes',[])):
            try:
                result['special_analysis']=with_retries(lambda: sync_special_analysis(notice,key,base,repo))
            except Exception as exc:
                result['special_analysis']={'status':'failed','issues':[type(exc).__name__]}
        return result
    except Exception as exc:
        return {'status':'failed','issues':[type(exc).__name__]}


def sync_subscription_notices(repo,as_of=None):
    from search import today
    as_of=as_of or today()
    notices=filter_seoul_gyeonggi_notices(filter_future_application_notices(fetch_subscription_notices(as_of-timedelta(days=365),as_of),as_of))
    # 실행 시간이 모자라도 접수가 가까운 공고부터 끝나 있도록 합니다.
    notices.sort(key=lambda notice: min((str(route.get('start') or '9999') for route in notice.get('routes',[])),default='9999'))
    results=[{'notice_id':notice['notice_id'],**sync_notice(notice,repo)} for notice in notices]
    # 목록에서 사라졌다는 이유만으로 취소하지 않는다.
    return {'count':len(notices),'results':results}


if __name__ == '__main__':
    import argparse,json
    parser=argparse.ArgumentParser(description='공식 청약 공고 수집·분석·검토')
    parser.add_argument('--sync',action='store_true')
    args=parser.parse_args()
    if args.sync:
        repo=open_repository()
        try:
            print(json.dumps(sync_subscription_notices(repo),ensure_ascii=False))
        finally:
            repo.close()
