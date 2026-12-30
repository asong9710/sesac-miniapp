"""수동 라벨링한 실제 공고4건의 추출·검토·저장·정정 전환을 평가 DB에서 검증한다."""
import json
import sys
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from notice_contracts import FetchedAttachment,NoticeKey,Profile
from notice_repository import NoticeRepository
from rental_pipeline import process_rental_notice
from rental_dispatch import resolve_rental_context
from rental_conditions import evaluate_rental,profile_values
from rental_result_view import build_rental_result_view
from document_sources import prepare_documents
from notice_conditions import validate_rules
from rental_coverage import build_rental_coverage,RENTAL_POLICY_VERSION

SPECS=ROOT/'data/goldens/rental_holdout_profiles.json'


def check_gold(spec,rules):
    checks=[]
    def check(name,passed):
        checks.append({'name':name,'passed':bool(passed)})
    for percent,amounts in spec['income_rows'].items():
        for size,amount in zip(spec['income_sizes'],amounts):
            matched=[r for r in rules.rules if r.field=='monthly_income'
                     and r.scope_constraints.get('household_size')==size
                     and r.scope_constraints.get('base_percent',r.scope_constraints.get('threshold_percent'))==int(percent)]
            check(f'소득 {percent}% {size}인 원문금액',len(matched)==1 and matched[0].value==amount)
            for delta in [0,1]:
                p={**spec['base_profile'],'household':size,
                   'family_members' if spec['program']=='신혼Ⅱ' else 'general_members':size}
                if spec['program']=='신혼Ⅱ':
                    p['both_earn']='예' if int(percent)==spec['income_dual_percent'] else '아니요'
                    route='2순위'
                else:
                    p['general_disability']='예' if int(percent)==70 else '아니요'
                    route='1순위 장애인' if int(percent)==70 else '2순위 일반'
                values=profile_values(p);values['세대.monthly_income']=amount+delta
                outcomes=[r for r in evaluate_rental(Profile(values),rules) if r.route.split(' · ')[0]==route]
                check(f'소득 {percent}% {size}인 경계+{delta}',len(outcomes)==1 and outcomes[0].state==('satisfied' if delta==0 else 'not_satisfied'))
    for field in ['assets','car_value']:
        amounts=spec[field]
        if not amounts:
            check(field+' 없는 기준 이식 금지',not any(r.field==field for r in rules.rules))
            continue
        for choice,amount in zip(['없음','1명','2명 이상'],amounts):
            matched=[r for r in rules.rules if r.field==field and (r.scope_constraints.get('asset_birth_scope') or {}).get('choice')==choice]
            check(field+choice+' 원문금액',len(matched)==1 and matched[0].value==amount)
            for delta in [0,1]:
                values=profile_values({**spec['base_profile'],'recent_children':choice})
                values['세대.'+field]=amount+delta
                outcome=[r for r in evaluate_rental(Profile(values),rules) if r.route.split(' · ')[0]=='2순위']
                check(field+choice+f' 경계+{delta}',len(outcome)==1 and outcome[0].state==('satisfied' if delta==0 else 'not_satisfied'))
    for name,changes,expected in [
        ('기본 조건',{},'신청 가능성 있음'),
        ('무주택 미입력',{'family_home':None,'home':None},'추가 입력 필요'),
        ('주택보유',{'home':'주택 보유'},'조건 미충족'),
        ('배우자 확인 미입력',{'spouse_registration':None},'추가 입력 필요'),
        ('배우자 미등록',{'spouse_registration':'미등록 외국인·해외 거주 재외국민'},'조건 미충족'),
        ('가족입력 모순',{'children':'없음','newborn':'예'},'추가 입력 필요'),
    ]:
        view=build_rental_result_view({**spec['base_profile'],**changes},rules)
        check(name,view['status']==expected)
    if spec['program']!='신혼Ⅱ':
        view=build_rental_result_view({**spec['base_profile'],'general_priority':'주거·교육급여 수급','household_monthly':9999},rules)
        check('주거교육 수급 우선',view['status']=='신청 가능성 있음' and view['rank']==1)
        check('주민등록 제한 없음',not any(r.field=='registered_district' for r in rules.rules))
    check('인용 전부 연결',all(r.evidence_ids and all(e in rules.evidence and rules.evidence[e].document_sha256==spec['sha256'] for e in r.evidence_ids) for r in rules.rules))
    age=[r for r in rules.rules if (r.scope_constraints.get('source_eligibility') or {}).get('kind')=='notice_age']
    check('연령 기준일',bool(age) and age[0].scope_constraints['source_eligibility']['as_of']==spec['as_of'])
    return checks


def run(folder):
    from dotenv import load_dotenv
    import solar
    load_dotenv(ROOT/'.env',override=False)
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    repo=NoticeRepository(folder/'holdout.sqlite')
    documents=json.loads(SPECS.read_text())['documents']
    reports=[];original=solar.chat;previous=None
    try:
        for spec in documents:
            notice={'provider':'LH','notice_id':spec['notice_id'],'title':spec['title'],'source_detail_url':spec['detail_url']}
            if spec['original_notice_id']:
                repo.register_notice_alias(NoticeKey('LH',spec['notice_id']),NoticeKey('LH',spec['original_notice_id']),
                                           evidence={'source_url':spec['detail_url'],'original_notice_id':spec['original_notice_id']})
            files=[FetchedAttachment(spec['title']+' 공고문.pdf',spec['source_url'],'application/pdf',(ROOT/spec['path']).read_bytes())]
            calls=[]
            def meter(*args,**kwargs):
                raw=original(*args,**kwargs);calls.append(raw.get('usage',{}))
                print(spec['key'],'Solar',len(calls),flush=True);return raw
            start=perf_counter()
            with patch('solar.chat',meter),patch('notice_conditions.chat',meter):
                outcome=process_rental_notice(notice,repo,supplied_attachments=files)
            source=resolve_rental_context(notice,repo)
            result={'key':spec['key'],'outcome':outcome,'source_state':source.state,
                    'policy':RENTAL_POLICY_VERSION,'calls':len(calls),'tokens':sum(x.get('total_tokens',0) for x in calls),
                    'seconds':round(perf_counter()-start,2)}
            if source.state=='ready':
                bundle=repo.get_current_bundle(source.key)
                validation=validate_rules(source.rules,prepare_documents(bundle,repo))
                gold=check_gold(spec,source.rules)
                result.update(rule_count=len(source.rules.rules),validation_passed=validation.passed,
                              validation_issues=validation.issues,gold_checks=gold)
                publication=repo.get_published(source.key);decision=repo.get_record('review',source.approval_id)
                result['approval_matches']=bool(publication and publication['analysis_id']==source.approval_id and decision['approved'])
                with patch('solar.chat',side_effect=AssertionError('승인 캐시 미사용')):
                    result['repeat']=process_rental_notice(notice,repo,supplied_attachments=files)
                if spec['key']=='ii24-original':previous=(source.key,source.bundle_version,source.approval_id)
                if spec['key']=='ii24-corrected' and previous:
                    result['correction_replaced_original']=(source.approval_id!=previous[2] and source.bundle_version!=previous[1]
                        and repo.get_rule_source(previous[0],expected_version=previous[1]).state=='superseded')
                result['passed']=validation.passed and result['approval_matches'] and all(x['passed'] for x in gold) and result['repeat'].get('cache_hit') is True and result.get('correction_replaced_original',True)
            else:result['passed']=False
            reports.append(result)
            (ROOT/'data/evaluations/rental_holdout.json').write_text(json.dumps({'documents':reports,'passed':len(reports)==4 and all(r['passed'] for r in reports)},ensure_ascii=False,indent=2)+'\n')
            print(json.dumps({k:v for k,v in result.items() if k!='gold_checks'},ensure_ascii=False),flush=True)
            for failure in [x for x in result.get('gold_checks',[]) if not x['passed']]:print('불일치',failure['name'],flush=True)
    finally:repo.close()
    return reports


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--folder',required=True);a=p.parse_args()
    reports=run(a.folder)
    raise SystemExit(0 if len(reports)==4 and all(r['passed'] for r in reports) else 1)
