"""격리 DB에서 실제 미지원 공고의 자동 계약 편입과 승인 재사용을 검사한다."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
import json
from pathlib import Path
import sys
from threading import Lock, local
from time import perf_counter
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def source_bytes(spec,fetch=False):
    from hashlib import sha256
    from urllib.parse import urlparse
    path=Path(spec['path'])
    if not path.is_absolute():path=ROOT/path
    if path.exists():data=path.read_bytes()
    elif fetch:
        import requests
        url=spec['source_url']
        if urlparse(url).scheme!='https' or urlparse(url).hostname!='apply.lh.or.kr':
            raise ValueError('QA 원문의 공식 출처를 확인해야 합니다.')
        response=requests.get(url,timeout=(5,30));response.raise_for_status();data=response.content
        if sha256(data).hexdigest()!=spec['sha256']:raise ValueError('QA 원문이 바뀌었습니다.')
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    else:raise FileNotFoundError('QA 원문이 없습니다. --fetch-sources로 공식 원문을 확보해 주세요.')
    if sha256(data).hexdigest()!=spec['sha256']:raise ValueError('QA 원문 해시 불일치')
    return data


def current_analysis_history(repo,key,bundle_version,policy):
    result=[]
    for entry in repo.analysis_history(key):
        if entry['bundle_version']!=bundle_version:continue
        draft=repo.get_record('analysis',entry['analysis_id'])
        if draft and draft.get('policy_version')==policy:
            result.append({**draft,'review':entry.get('review')})
    return result


def run(corpus,output,work,ids=None,fetch_sources=False):
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env',override=False)
    from notice_contracts import FetchedAttachment
    from notice_repository import NoticeRepository
    from rental_pipeline import process_rental_notice
    from rental_dispatch import resolve_rental_context
    from rental_auto_contracts import POLICY_VERSION,contract_view,get_contract
    import solar
    manifest=corpus/'manifest.json' if corpus else ROOT/'data/goldens/rental_auto_contract_notices.json'
    raw_specs=json.loads(manifest.read_text())
    specs=raw_specs['documents'] if isinstance(raw_specs,dict) else raw_specs
    if ids:
        specs=[s for s in specs if s['notice_id'] in ids]
        specs.sort(key=lambda s:ids.index(s['notice_id']))
    work.mkdir(parents=True,exist_ok=True)
    rows=[];guard=Lock();context=local();original=solar.chat
    def meter(*a,**kw):
        raw=original(*a,**kw)
        context.calls.append(raw.get('usage',{}))
        print(json.dumps({'notice_id':context.identity,'event':'모델 호출 완료','calls':len(context.calls),'finish_reason':raw['choices'][0].get('finish_reason'),'completion_tokens':raw.get('usage',{}).get('completion_tokens')},ensure_ascii=False),flush=True)
        return raw
    def one(spec):
        context.calls=[];context.identity=spec['notice_id'];start=perf_counter()
        path=work/(spec['notice_id'].replace(':','_')+'.sqlite')
        repo=NoticeRepository(path)
        try:
            notice={'provider':'LH','notice_id':spec['notice_id'],'title':spec['title']}
            file=FetchedAttachment(spec['title']+' 공고문.pdf',spec['source_url'],'application/pdf',source_bytes(spec,fetch_sources))
            outcome=process_rental_notice(notice,repo,supplied_attachments=[file])
            snapshot=resolve_rental_context(notice,repo)
            history=current_analysis_history(repo,snapshot.key,snapshot.bundle_version,POLICY_VERSION)
            counts=len(context.calls)
            repeat=process_rental_notice(notice,repo,supplied_attachments=[file])
            row={'notice_id':spec['notice_id'],'title':spec['title'],'source_sha256':spec['sha256'],
                 'policy':POLICY_VERSION,'outcome':outcome,'state':snapshot.state,
                 'calls':counts,'tokens':sum(c.get('total_tokens',0) for c in context.calls),
                 'seconds':round(perf_counter()-start,2),'attempts':len([h for h in history if h.get('review')]),
                 'repeat_without_model':len(context.calls)==counts and repeat.get('cache_hit') is True,
                 'repeat_status':repeat['status']}
            if history:
                latest=repo.get_published(snapshot.key) or max(history,key=lambda h:h.get('review_round',0))
                candidate=latest.get('auto_contract_candidate') or {}
                row['contract_counts']={name:len(candidate.get(name,[])) for name in ('questions','conditions','routes','pages','unresolved')}
                row['review_history']=[{'kind':h.get('review',{}).get('review_kind'),'approved':h.get('review',{}).get('approved'),
                                        'issues':h.get('review',{}).get('issues',[])} for h in history]
            if snapshot.state=='ready':
                repo.save_record('rental_notice','LH:'+spec['notice_id'],notice)
                fresh=NoticeRepository(path)
                try:
                    loaded=resolve_rental_context(notice,fresh)
                    row['approval_reloaded']=loaded.approval_id==snapshot.approval_id and bool(fresh.get_published(loaded.key))
                    view=contract_view({},loaded.rules)
                    row['empty_inputs_unknown']=view['status']=='추가 입력 필요'
                    row['source_in_checks']=bool(view['checks']) and all(x['source']['quote'] and x['source']['page'] for x in view['checks'])
                finally:fresh.close()
            row['automation_checks_passed']=(outcome['status'] in ('published','held')
                and row['repeat_without_model'] and row['attempts']<=3
                and (outcome['status']!='published' or all(row.get(k) for k in
                     ('approval_reloaded','empty_inputs_unknown','source_in_checks'))))
            row['published_checks_passed']=outcome['status']=='published' and row['automation_checks_passed']
            return row
        except Exception as exc:
            return {'notice_id':spec['notice_id'],'passed':False,'error_type':type(exc).__name__}
        finally:repo.close()
    with patch('solar.chat',meter):
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures=[pool.submit(one,s) for s in specs]
            for future in as_completed(futures):
                row=future.result();rows.append(row)
                report={'policy':POLICY_VERSION,'isolated_database':True,
                        'scope':'자동 계약 생성·원문 검증·승인 관문·캐시 흐름 QA. 공고별 자격 정답 정확도 평가와 구분합니다.',
                        'rows':sorted(rows,key=lambda r:r['notice_id'])}
                output.parent.mkdir(parents=True,exist_ok=True)
                output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
                print(json.dumps({k:row[k] for k in ('notice_id','outcome','calls','seconds') if k in row},ensure_ascii=False),flush=True)
    return rows


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--corpus',type=Path)
    p.add_argument('--output',type=Path,default=ROOT/'data/evaluations/rental_auto_contracts_live.json')
    p.add_argument('--work',type=Path,default=Path('/tmp/rental-auto-contracts-qa'))
    p.add_argument('--ids',nargs='*')
    p.add_argument('--fetch-sources',action='store_true')
    args=p.parse_args()
    rows=run(args.corpus,args.output,args.work,args.ids,args.fetch_sources)
    raise SystemExit(0 if rows and all(r.get('automation_checks_passed') for r in rows) else 1)
