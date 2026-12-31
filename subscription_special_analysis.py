"""승인된 공고에서 특별공급의 주택형만으로 새 분석과 독립 검토를 수행합니다."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict
from time import perf_counter
from uuid import uuid4
import re

from figure_check import correct_figures
from notice_contracts import Rule
from notice_repository import fingerprint, plain
from notice_publication import review_draft, report_has_uninformative_recommendations
from subscription_analysis import draft_analysis, POLICY_VERSION
from subscription_cash import build_cash_scenarios
from subscription_experts import expert_report, context_evidence, EXPERT_VERSION
from subscription_supply import supply_selection, scope_allowed, _type_key

SPECIAL_ANALYSIS_VERSION = '11'
MAX_ATTEMPTS = 3


def special_identity(base, selection, models=None):
    fields=('INSTT_RECOMEND_HSHLDCO','MNYCH_HSHLDCO','NWWDS_HSHLDCO',
            'OLD_PARNTS_SUPORT_HSHLDCO','LFE_FRST_HSHLDCO','NWBB_HSHLDCO')
    subtype_rows=sorted([{'type':str(row.get('HOUSE_TY') or row.get('TP') or '').strip(),
                          'counts':{field:row.get(field) for field in fields}}
                         for row in (models or []) if scope_allowed(row.get('HOUSE_TY') or row.get('TP'),selection,models)],
                        key=lambda row:row['type'])
    return fingerprint([SPECIAL_ANALYSIS_VERSION, POLICY_VERSION, EXPERT_VERSION,
                        base['analysis_id'], base['bundle_version'], selection, subtype_rows])


def scoped_inputs(base, models, selection):
    """특별공급에 없는 주택형과 해당 가격·현금·거래 근거를 제외한다."""
    facts=deepcopy(base['facts'])
    allow=lambda scope: scope_allowed(scope,selection,models)
    facts['housing_types']=[{**r,'supply_units':r.get('special_units')} for r in facts.get('housing_types',[]) if allow(r.get('type'))]
    # 원본 supply_units는 일반공급 물량이므로 특별공급 분석에 그대로 전달하지 않는다.
    facts['total_units']=None
    facts['supply_totals']={k:v for k,v in (facts.get('supply_totals') or {}).items() if k in {'special','evidence_id'}}
    facts['unit_plans']=[r for r in facts.get('unit_plans',[]) if allow(r.get('unit_scope'))]
    facts['verified_rules']=[r for r in facts.get('verified_rules',[]) if r.get('field')!='supply_units' and
        ((r.get('field') not in {'price','payment_amount','mandatory_option'} and
         (not r.get('unit_scope') or allow(r.get('unit_scope')))) or
        (r.get('field') in {'price','payment_amount','mandatory_option'} and allow(r.get('unit_scope'))))]
    # 세대수는 유형별 API 응답으로 확인했으므로 전체 공고의 공급 물량 추출 경고를 재사용하지 않는다.
    facts['verification_warnings']=[warning for warning in facts.get('verification_warnings',[])
        if not re.search(r'공급\s*(?:세대|물량|규모)|세대수|supply_units',str(warning),re.I)]
    facts['routes']=[route for route in facts.get('routes',[]) if route.get('kind')=='special']
    category_fields={'기관추천':'INSTT_RECOMEND_HSHLDCO','다자녀가구':'MNYCH_HSHLDCO',
        '신혼부부':'NWWDS_HSHLDCO','노부모부양':'OLD_PARNTS_SUPORT_HSHLDCO',
        '생애최초':'LFE_FRST_HSHLDCO','신생아':'NWBB_HSHLDCO'}
    selected_models=[row for row in models if allow(row.get('HOUSE_TY') or row.get('TP'))]
    categories={}
    for label,field in category_fields.items():
        values=[row.get(field) for row in selected_models]
        if values and all(str(v).strip().isdigit() for v in values):
            categories[label]=sum(int(v) for v in values)
    if len(categories)!=len(category_fields) or sum(categories.values())!=selection['total']:
        categories={}
    facts['analysis_scope']={'kind':'special','label':'특별공급', 'units':selection['total'],
                             'types':[item['type'].strip() for item in selection['items']], 'categories':categories,
                             'note':'선택된 주택형의 공고 전체 층별 가격이며 특별공급 당첨 세대의 층 배정은 미확인'}
    # 전체 공고의 전문가 의견과 거래 목록은 선택된 유형의 근거가 아니다.
    facts.pop('expert_reports',None)
    base_contexts=base.get('contexts') or {}
    market=deepcopy(base_contexts.get('market') or {'status':'needs_source'})
    market['unit_comparisons']=[r for r in market.get('unit_comparisons',[]) if allow((r.get('comparison') or {}).get('unit_scope'))]
    comparisons=market['unit_comparisons']
    if comparisons:
        market['status']='verified' if all(r.get('status')=='verified' for r in comparisons) else ('partial' if any(r.get('status')=='verified' for r in comparisons) else 'needs_source')
        market['reason']='' if market['status']=='verified' else '일부 특별공급 주택형의 비교 거래가 부족합니다.'
    else:
        market['status']='needs_source'
        market['reason']='특별공급 주택형의 비교 거래를 확인하지 못했습니다.'
    location=deepcopy(base_contexts.get('location') or {'status':'needs_source'})
    keep={eid for r in facts['verified_rules'] for eid in r.get('evidence_ids',[])}
    keep.update(r.get('price_evidence_id') for r in facts['housing_types'] if r.get('price_evidence_id'))
    keep.add((facts.get('regulation') or {}).get('evidence_id'))
    keep.add((facts.get('supply_totals') or {}).get('evidence_id'))
    facts['evidence']={eid:row for eid,row in facts.get('evidence',{}).items() if eid in keep}
    scope_eid=fingerprint(['special-supply',base['bundle_version'],selection])[:24]
    facts['analysis_scope']['evidence_id']=scope_eid
    source=(facts['evidence'].get((facts.get('regulation') or {}).get('evidence_id')) or {}).get('source_url','')
    detail=', '.join(f"{item['type'].strip()} {item['count']}세대" for item in selection['items'])
    if categories:
        detail += ' · 세부 유형: ' + ', '.join(f'{name} {count}세대' for name,count in categories.items())
    facts['evidence'][scope_eid]={'source_type':'official_api','provider':'청약홈 주택형별 분양정보 API',
        'field':'supply_units','quote':f"특별공급 총 {selection['total']}세대 · {detail}",'source_url':source}
    facts['evidence_ids']=list(facts['evidence'])
    facts['verified_rules']=[Rule(**r) for r in facts['verified_rules']]
    scenarios=build_cash_scenarios(facts)
    cash={'status':'calculated' if scenarios else 'needs_source','scenarios':scenarios}
    return facts,cash,market,location


def _category_marked_unconfirmed(draft):
    """'물량'과 '미확인'이 같은 절에 있을 때만 잡습니다. "물량은 확인되나 층 배정은 미확인"처럼
    이어진 다른 절의 미확인까지 물량에 붙여 읽지 않도록, 되나·지만·으나·고·쉼표에서 절을 나눕니다."""
    for field in ('summary','recommended_for','caution_for','strengths','risks','life','investment','branches'):
        value=draft.get(field) or []
        for text in value if isinstance(value,list) else [value]:
            for clause in re.split(r'(?<!\d)\.(?!\d)|[!?。;,]|되나|되지만|지만|으나|이나|이고|하고|되고',str(text)):
                if (re.search(r'유형별\s*물량',clause) and re.search(r'미확인|확인되지\s*않|확인하지\s*못',clause)
                        and not re.search(r'물량[^()]*?\(\s*[가-힣]+\s*\d',clause)):
                    return clause.strip()
    return None


def _category_count_mismatches(draft, categories):
    """초안에 적힌 세부 유형별 세대수 가운데 청약홈 확인 값과 다른 것을 돌려줍니다."""
    wrong=[]
    texts=[]
    for field in ('summary','recommended_for','caution_for','strengths','risks','life','investment','branches'):
        value=draft.get(field) or []
        texts.extend(str(text) for text in (value if isinstance(value,list) else [value]))
    joined='\n'.join(texts)
    for name,count in categories.items():
        stem=re.sub(r'(가구|특별공급|우선공급)$','',name)[:4]
        for match in re.finditer(rf'{re.escape(stem)}[가-힣]*\s*(?:특별공급)?\s*(\d+)\s*(?:세대|호|,|·|\)|$)',joined):
            written=int(match.group(1))
            if written!=int(count):
                wrong.append(f'{name} {written}세대(확인 값 {count}세대)')
                break
    return wrong


def scope_issues(draft, models, selection):
    """미선택 주택형을 특별공급 대상으로 잘못 표현했는지 보수적으로 확인한다."""
    categories=((draft.get('facts') or {}).get('analysis_scope') or {}).get('categories') or {}
    # 세부 유형별 물량은 문장 꼴이 아니라 숫자로 대조합니다. "미확인" 같은 낱말로 판단하던
    # 예전 검사는 "물량은 확인되나 층 배정은 미확인"처럼 맞는 문장까지 막아, 문장 꼴이 바뀔
    # 때마다 같은 보류가 되풀이됐습니다(디에이치 반포124, 진위역, 장안 솔렌시아).
    wrong=_category_count_mismatches(draft, categories)
    unconfirmed=_category_marked_unconfirmed(draft) if categories else None
    if unconfirmed:
        counts=', '.join(f'{name} {count}세대' for name,count in categories.items())
        return [f'확인된 특별공급 세부 유형별 물량을 미확인으로 표시했습니다: {unconfirmed[:140]} '
                f'→ 세부 유형별 물량은 청약홈에서 확인됐습니다({counts}). 이 숫자를 그대로 '
                f'적고, 미확인은 층 배정처럼 실제로 확인하지 못한 것에만 붙이세요.']
    if wrong:
        counts=', '.join(f'{name} {count}세대' for name,count in categories.items())
        return [f'특별공급 세부 유형별 물량이 청약홈과 다릅니다: {", ".join(wrong)} '
                f'→ 청약홈 확인 값({counts})을 그대로 쓰세요.']
    allowed={_type_key(item['type']) for item in selection['items']}
    excluded={_type_key(row.get('HOUSE_TY') or row.get('TP')) for row in models} - allowed - {None}
    if any(re.search(r'(?<!\d)\d+(?:\s*[~,·]\s*\d+)?\s*층',str(item)) for item in (draft.get('recommended_for') or [])):
        return ['특별공급 층 배정이 미확인인데 추천 대상에 특정 층이 포함됐습니다.']
    fields=('summary','recommended_for','caution_for','strengths','risks','life','investment','branches')
    for field in fields:
        value=draft.get(field) or []
        for text in value if isinstance(value,list) else [value]:
            for part in re.split(r'(?<!\d)\.(?!\d)|[!?。;]',str(text)):
                if re.search(r'비교|실거래|신고거래|인근|시세',part):
                    continue
                for number,suffix in excluded:
                    marker=(rf'(?<![\d.])0*{number}{re.escape(suffix)}(?![A-Za-z0-9])' if suffix
                            else rf'(?<![\d.])0*{number}(?:\.\d+)?\s*(?:㎡(?:형|대)?|형|타입)')
                    if re.search(marker,part,re.I):
                        return [f'특별공급에 없는 주택형 {number}{suffix}이 {field}에 포함됐습니다: {part[:140]}']
    return []


def special_result(repo, base, models):
    selection=supply_selection(models,'special')
    if not selection['complete'] or not selection['items']:
        return None
    result=repo.get_record('special_analysis_outcome',special_identity(base,selection,models))
    if not result:
        return None
    if result.get('status')=='published':
        draft=result.get('analysis') or {}
        review=result.get('review') or {}
        if not review.get('approved') or review.get('issues') or review.get('analysis_id')!=draft.get('analysis_id'):
            return None
    return result


def prepare_special_analysis(repo, key, base, models):
    """현재 승인된 공고와 동일한 버전일 때만 특별공급 분석을 저장한다."""
    from subscription_pipeline import user_hold_reasons
    started=perf_counter()
    selection=supply_selection(models,'special')
    # 세대수를 다 읽었는데 특별공급이 0세대면, 확인 못 한 것이 아니라 없는 것입니다.
    # 둘을 같은 말로 적으면 없는 물량을 못 찾은 것처럼 읽힙니다.
    if selection['complete'] and not selection['items']:
        return {'status':'not_applicable','issues':['이 공고에는 특별공급 물량이 없습니다.']}
    if not selection['complete']:
        return {'status':'needs_source','issues':['특별공급 주택형과 세대수를 확인해야 합니다.']}
    cached=special_result(repo,base,models)
    if cached:
        return {**cached,'cache_hit':True}
    identity=special_identity(base,selection,models)
    lease=repo.acquire_job('special-analysis:'+identity,{'key':asdict(key),'base_analysis_id':base['analysis_id']})
    if not lease:
        return {'status':'processing','issues':['특별공급 분석이 진행 중입니다.']}
    pending=False
    try:
        current=repo.get_published(key)
        bundle=repo.get_current_bundle(key)
        if not current or current['analysis_id']!=base['analysis_id'] or not bundle or bundle.version!=base['bundle_version']:
            repo.finish_owned_job(lease,'공고 분석 변경')
            return {'status':'superseded','issues':['공고 분석이 변경돼 특별공급 분석을 다시 확인해야 합니다.']}
        facts,cash,market,location=scoped_inputs(base,models,selection)
        if not facts['housing_types'] or not facts['unit_plans']:
            repo.finish_owned_job(lease)
            return {'status':'needs_source','issues':['특별공급 주택형과 공고문 납부표를 연결하지 못했습니다.']}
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
        # 전문가 보고서 호출이 실패하면 status 가 needs_review 로 돌아옵니다. 자료는
        # 멀쩡한데 보고서만 비는 경우인데, 그걸로 초안을 쓰면 근거 없는 서술이 되어
        # 검토에서 떨어집니다. 그 보류는 기록에 그대로 굳어, 다음에 보고서가 멀쩡히
        # 나와도 영영 풀리지 않습니다. 그러니 초안을 쓰지 말고 검토 횟수도 쓰지 않은
        # 채 물러나, 다음에 보고서부터 다시 받습니다.
        stalled=[kind for kind,context in (('market',market),('location',location))
                 if context.get('status') in {'verified','partial'}
                 and reports[kind]['status']=='needs_review']
        # 아무것도 이루지 못하고 물러나는 자리에서는 작업을 done 으로 닫지 않습니다.
        # done 인 작업은 다시 잡을 수 없어, 다음에 불러도 "진행 중"이라고만 답합니다.
        if stalled:
            repo.finish_owned_job(lease,'전문가 보고서 비어 있음')
            return {'status':'needs_review','issues':['전문가 의견을 다시 받아야 합니다.']}
        checkpoint=next((record for n in range(MAX_ATTEMPTS,0,-1)
                         if (record:=repo.get_record('special_analysis_checkpoint',f'{identity}:{n}'))),{})
        feedback=checkpoint.get('feedback') or []
        previous=repo.get_record('special_analysis_draft',checkpoint['analysis_id']) if checkpoint.get('analysis_id') else None
        attempts=int(checkpoint.get('attempts') or 0)
        while repo.reserve_attempt(key,bundle.version,identity):
            pending=True
            draft=draft_analysis(facts,cash,market,location,feedback=feedback,previous_draft=previous)
            last=attempts==MAX_ATTEMPTS-1
            draft['editorial_exception']=last and report_has_uninformative_recommendations(draft)
            draft.update(analysis_id=uuid4().hex,key=asdict(key),bundle_version=bundle.version,
                         evidence_version=identity,policy_version=POLICY_VERSION,facts=plain(facts),
                         analysis_scope='special',base_analysis_id=base['analysis_id'])
            draft=correct_figures(draft)
            repo.save_record('special_analysis_draft',draft['analysis_id'],draft)
            invalid_scope=scope_issues(draft,models,selection)
            decision=review_draft(draft,bundle,allow_editorial_issues=last) if not invalid_scope else {
                **{k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')},
                'approved':False,'issues':invalid_scope}
            repo.save_record('special_analysis_review',draft['analysis_id'],decision)
            pending=False
            attempts+=1
            if decision.get('approved'):
                result={'status':'published','analysis':draft,'review':decision,'review_attempts':attempts}
                break
            feedback=decision.get('issues') or ['검토 결과를 확인하지 못했습니다.']
            previous=draft
            repo.save_record('special_analysis_checkpoint',f'{identity}:{attempts}',
                             {'analysis_id':draft['analysis_id'],'feedback':feedback,'attempts':attempts})
        else:
            result={'status':'held','issues':user_hold_reasons(feedback),'review_attempts':attempts}
        current=repo.get_published(key)
        if not current or current['analysis_id']!=base['analysis_id']:
            repo.finish_owned_job(lease,'공고 분석 변경')
            return {'status':'superseded','issues':['공고 분석이 변경돼 특별공급 분석을 다시 확인해야 합니다.']}
        result['seconds']=perf_counter()-started
        result['base_analysis_id']=base['analysis_id']
        if not repo.finish_owned_job(lease):
            return {'status':'superseded','issues':['처리 소유권이 만료돼 다시 확인해야 합니다.']}
        repo.save_record('special_analysis_outcome',identity,result)
        return result
    except Exception as exc:
        if pending:
            repo.release_failed_attempt(key,bundle.version,identity,lease)
        repo.finish_owned_job(lease,type(exc).__name__)
        raise
