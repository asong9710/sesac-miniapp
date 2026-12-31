"""실제 Solar 승인 기록을 실제 PostgreSQL 격리 스키마에 저장하고 독립 연결로 조회한다."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def run(work,output):
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env',override=False)
    from notice_repository import NoticeRepository
    from notice_contracts import NoticeKey,FetchedAttachment
    from document_sources import resolve_notice_bundle,prepare_documents
    from rental_auto_contracts import POLICY_VERSION,validate_contract
    from rental_pipeline import rental_job_id,process_rental_notice
    from rental_dispatch import resolve_rental_context
    schema='qa_rental_admission_'+uuid4().hex[:12]
    class IsolatedRepository(NoticeRepository):
        def _connect_postgres(self):
            connection=super()._connect_postgres()
            connection.execute(f'CREATE SCHEMA IF NOT EXISTS {schema}')
            connection.execute(f'SET search_path TO {schema}')
            return connection
    dsn=os.environ.get('SUPABASE_DB_URL')
    if not dsn:raise RuntimeError('QA 데이터베이스 연결 설정이 필요합니다.')
    a=IsolatedRepository(dsn=dsn);rows=[]
    try:
        specs=json.loads((ROOT/'data/goldens/rental_auto_contract_notices.json').read_text())
        if isinstance(specs,dict):specs=specs['documents']
        for spec in specs:
            key=NoticeKey('LH',spec['notice_id']);source=NoticeRepository(work/(spec['notice_id'].replace(':','_')+'.sqlite'))
            try:
                draft=source.get_published(key)
                if not draft or draft.get('policy_version')!=POLICY_VERSION:continue
                snapshot=source.get_rule_source(key);decision=source.get_record('review',snapshot.approval_id)
                assert decision['approved'] is True and decision['issues']==[]
                notice={'provider':'LH','notice_id':spec['notice_id'],'title':spec['title']}
                files=[FetchedAttachment(spec['title']+' 공고문.pdf',spec['source_url'],'application/pdf',(ROOT/spec['path']).read_bytes())]
                for row in source.execute("SELECT kind,id,payload FROM housing_records WHERE kind='document'").fetchall():
                    a.save_record(row['kind'],row['id'],json.loads(row['payload']))
                bundle=resolve_notice_bundle(notice,a,supplied_attachments=files)
                documents=prepare_documents(bundle,a)
                assert bundle.version==snapshot.bundle_version
                assert not validate_contract(draft['auto_contract_candidate'],bundle,documents)
                starting=a.current_state(key)
                lease=a.acquire_job(rental_job_id(key,bundle.version,POLICY_VERSION),{'kind':'실제 승인 저장 QA'})
                assert lease
                assert a.mark_status(key,'in_progress',version=bundle.version,lease=lease,
                                     evidence_version=snapshot.evidence_version,expected_current=starting)
                assert a.save_analysis(deepcopy(draft),lease=lease)
                a.save_review(deepcopy(decision))
                assert a.publish_rental_rules(decision,deepcopy(snapshot),lease=lease)
                assert a.finish_owned_job(lease,result={'status':'published','analysis_id':draft['analysis_id'],'issues':[]})
                a.save_record('rental_notice','LH:'+spec['notice_id'],notice)
                b=IsolatedRepository(dsn=dsn)
                try:
                    loaded=resolve_rental_context(notice,b)
                    assert loaded.state=='ready' and loaded.approval_id==snapshot.approval_id
                    assert b.get_published(key)['analysis_id']==draft['analysis_id']
                    assert b.get_record('review',loaded.approval_id)==decision
                    with patch('solar.chat',side_effect=AssertionError('승인 캐시에서 모델 호출')),patch('notice_conditions.chat',side_effect=AssertionError('승인 캐시 재추출')):
                        cached=process_rental_notice(notice,b,supplied_attachments=files)
                    assert cached.get('cache_hit') and cached['status']=='published'
                finally:b.close()
                rows.append({'notice_id':spec['notice_id'],'passed':True,'actual_solar_approval':True,
                             'source_revalidated':True,'independent_connection':True,'cache_without_model':True})
            finally:source.close()
        assert rows,'최신 정책의 실제 승인본이 없습니다.'
        report={'policy':POLICY_VERSION,'actual_postgresql':True,'isolated_schema':schema,
                'scope':'실제 검토 에이전트 승인 기록만 이동. 원문·현재 정책 재검증 후 정상 공개 트랜잭션과 별도 연결 조회.',
                'rows':rows,'passed':all(r['passed'] for r in rows)}
        output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps({'actual_postgresql':True,'approved_notices':len(rows),'passed':report['passed']},ensure_ascii=False))
        return report
    finally:a.close()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--work',type=Path,default=Path('/tmp/rental-auto-contracts-qa-v4'))
    p.add_argument('--output',type=Path,default=ROOT/'data/evaluations/rental_admission_storage.json')
    args=p.parse_args();run(args.work,args.output)
