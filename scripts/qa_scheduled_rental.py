"""기존 예약 진입점을 실제 API·서비스 DB로 실행하고 안전한 운영 지표만 기록한다."""
import json
import sys
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def run():
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env',override=False)
    import housing,solar,document_sources,requests
    import notice_sync,subscription_pipeline,notice_conditions,notice_processing
    from notice_pg import PgStore
    from notice_repository import open_repository
    store=PgStore();store.ensure_schema();repo=open_repository()
    calls=[];downloads=Counter();supplied=set();duplicates=[];reuse=[];rental_calls=[]
    dispatch=notice_processing.process_notice
    chat=solar.chat;fetch=housing._fetch_notice_pdf;official=document_sources.official_attachments;get=requests.get
    def meter_chat(*args,**kwargs):
        usage={};calls.append(usage)
        raw=chat(*args,**kwargs);usage.update(raw.get('usage',{}));return raw
    def meter_dispatch(*args,**kwargs):
        before=len(calls)
        try:
            outcome=dispatch(*args,**kwargs)
            if kwargs.get('product')=='rental':
                print('임대 처리:',args[0].get('notice_id'),'·',outcome.get('status'),flush=True)
            return outcome
        finally:
            if kwargs.get('product')=='rental':rental_calls.append(len(calls)-before)
    def meter_fetch(notice):
        downloads[(notice.get('provider',''),notice['notice_id'])]+=1
        value=fetch(notice)
        print('임대 원문 확인:',notice['notice_id'],'·','확보' if value[0] else '미확보',flush=True)
        return value
    def meter_get(url,*args,**kwargs):
        if url in supplied:duplicates.append(True)
        return get(url,*args,**kwargs)
    def meter_official(notice,*,supplied_attachments=None):
        urls={f.source_url for f in supplied_attachments or [] if f.source_url}
        supplied.update(urls)
        try:
            if supplied_attachments:reuse.append(True)
            return official(notice,supplied_attachments=supplied_attachments) if supplied_attachments else official(notice)
        finally:supplied.difference_update(urls)
    started=perf_counter()
    try:
        with ExitStack() as stack:
            # 이미 가져온 동일 chat 함수 참조를 함께 계측한다. 응답/승인 값은 바꾸지 않는다.
            for module in list(sys.modules.values()):
                if module and vars(module).get('chat') is chat:stack.enter_context(patch.object(module,'chat',meter_chat))
            stack.enter_context(patch.object(housing,'_fetch_notice_pdf',meter_fetch))
            stack.enter_context(patch.object(document_sources,'official_attachments',meter_official))
            stack.enter_context(patch.object(requests,'get',meter_get))
            stack.enter_context(patch.object(notice_processing,'process_notice',meter_dispatch))
            result=notice_sync.run_scheduled_sync(store,repo)
            from notice_contracts import NoticeKey,FetchedAttachment
            from rental_result_view import build_rental_result_view
            profiles=json.loads((ROOT/'data/goldens/rental_full_profiles.json').read_text())
            cached_checks=[]
            for key,profile_key in [(NoticeKey('공공임대','de631baf924f'),'de631baf924f'),
                                    (NoticeKey('LH','LH:19832'),'a4c7c51976ed')]:
                check={'provider':key.provider,'notice_id':key.source_id};before=len(calls)
                try:
                    bundle=repo.get_current_bundle(key)
                    files=[FetchedAttachment(a.title,a.source_url,a.media_type,repo.read_bytes(a.sha256)) for a in bundle.attachments]
                    with patch('solar.chat',side_effect=AssertionError('승인 캐시 미사용')),patch('notice_conditions.chat',side_effect=AssertionError('승인 규칙 재추출')):
                        outcome=dispatch(bundle.facts,repo,product='rental',supplied_attachments=files)
                        source=repo.get_rule_source(key)
                        profile=build_rental_result_view(profiles[profile_key]['base'],source.rules)
                    check.update(cache_hit=outcome.get('cache_hit',False),rank=profile['rank'],status=profile['status'],
                                 model_calls=len(calls)-before,passed=bool(outcome.get('cache_hit') and profile['rank']==2))
                except Exception as exc:check.update(passed=False,error_type=type(exc).__name__)
                cached_checks.append(check)
        report={'seconds':round(perf_counter()-started,2),'result':notice_sync._sync_log_summary(result),
                'solar_calls':len(calls),'tokens':sum(c.get('total_tokens',0) for c in calls),
                'rental_solar_calls':sum(rental_calls),'approved_notice_rechecks':cached_checks,
                'rental_main_downloads':sum(downloads.values()),
                'duplicate_main_downloads':len(duplicates)+sum(max(0,n-1) for n in downloads.values()),
                'reused_downloads':len(reuse),
                'repeated_download_ids':sum(v>1 for v in downloads.values())}
        report['passed']=(report['result']['ok'] and not report['duplicate_main_downloads']
                          and all(c['passed'] for c in cached_checks))
        (ROOT/'data/evaluations/rental_scheduled_live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(report,ensure_ascii=False),flush=True)
        return report
    finally:repo.close()


if __name__=='__main__':
    try:
        report=run()
        raise SystemExit(0 if report['passed'] else 1)
    except Exception as exc:
        print(json.dumps({'status':'failed','error_type':type(exc).__name__},ensure_ascii=False),flush=True)
        raise SystemExit(1)
