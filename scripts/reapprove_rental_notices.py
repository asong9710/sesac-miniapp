"""검증한 두 임대 공고를 현재 정책으로 재검토하고 서비스 저장소에서 재조회한다."""
import json
import sys
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from dotenv import load_dotenv
from notice_contracts import FetchedAttachment, NoticeKey
from notice_pg import PgStore
from notice_repository import open_repository
from rental_dispatch import resolve_rental_context
from rental_pipeline import process_rental_notice
from rental_coverage import RENTAL_POLICY_VERSION
from rental_result_view import build_rental_result_view
import solar


def run():
    load_dotenv(ROOT / '.env', override=False)
    listings = PgStore().load_listings()
    specs = json.loads((ROOT/'data/goldens/rental_asset_scope_expansion.json').read_text())['documents']
    profiles = json.loads((ROOT/'data/goldens/rental_full_profiles.json').read_text())
    report=[]
    original = solar.chat
    for spec in specs:
        digest=spec['pdf_sha256']
        notice=next((n for n in listings if n.get('pdf_sha256')==digest),None)
        if notice is None:
            notice={'provider':'공공임대','notice_id':digest[:12],'title':spec['title'],
                    'source':'보관된 실제 공고문','source_kind':'archived_local_document'}
        repo=open_repository()
        key=NoticeKey(notice['provider'],notice['notice_id'])
        bundle=repo.get_current_bundle(key)
        if bundle and bundle.metadata.get('main_sha256')==digest:
            notice=bundle.facts
            files=[FetchedAttachment(a.title,a.source_url,a.media_type,repo.read_bytes(a.sha256))
                   for a in bundle.attachments]
        else:
            files=[FetchedAttachment(spec['title']+' 공고문.pdf','', 'application/pdf',
                                      (ROOT/'data/notice_sources'/f'{digest}.pdf').read_bytes())]
        calls=[]
        def meter(*args,**kwargs):
            raw=original(*args,**kwargs)
            calls.append(raw.get('usage',{}))
            print(key.source_id,'모델 호출',len(calls),flush=True)
            return raw
        start=perf_counter()
        try:
            with patch('solar.chat',meter),patch('notice_conditions.chat',meter):
                outcome=process_rental_notice(notice,repo,supplied_attachments=files)
            snapshot=resolve_rental_context(notice,repo)
            publication=repo.get_published(key)
            decision=repo.get_record('review',snapshot.approval_id) if snapshot.approval_id else None
            result={'title':spec['title'],'key':{'provider':key.provider,'source_id':key.source_id},
                    'outcome':outcome,'state':snapshot.state,'policy':snapshot.evaluator_version,
                    'approval_id':snapshot.approval_id,'rule_count':len(snapshot.rules.rules) if snapshot.rules else 0,
                    'calls':len(calls),'tokens':sum(c.get('total_tokens',0) for c in calls),
                    'seconds':round(perf_counter()-start,2)}
            if snapshot.state=='ready':
                profile=profiles[digest[:12]]['base']
                view=build_rental_result_view(profile,snapshot.rules)
                result['base_profile']={'status':view['status'],'rank':view['rank']}
                result['approval_matches']=bool(publication and publication['analysis_id']==snapshot.approval_id
                    and decision and decision.get('approved') is True and snapshot.evaluator_version==RENTAL_POLICY_VERSION)
                # 공고 정보는 새 원문·정책 승인과 별개로 보존한다.
                repo.save_record('rental_notice',f'{key.provider}:{key.source_id}',notice)
                with patch('solar.chat',side_effect=AssertionError('승인 재조회 모델 호출')):
                    result['repeat']=process_rental_notice(notice,repo,supplied_attachments=files)
            report.append(result)
            print(json.dumps(result,ensure_ascii=False),flush=True)
        finally:
            repo.close()
        (ROOT/'data/evaluations/rental_current_policy.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    return report


if __name__=='__main__':
    result=run()
    raise SystemExit(0 if len(result)==2 and all(r.get('approval_matches') for r in result) else 1)
