"""격리된 실제 PostgreSQL에서 독립 연결 경쟁과 실제 Solar 승인·만료 차단을 검사한다."""
import json
import os
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier,Event
from uuid import uuid4
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def run(cache_source):
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env',override=False)
    from notice_repository import NoticeRepository
    from notice_contracts import FetchedAttachment
    import rental_pipeline as pipeline
    import solar
    schema='qa_rental_jobs_'+uuid4().hex[:12]
    class IsolatedRepository(NoticeRepository):
        def _connect_postgres(self):
            connection=super()._connect_postgres()
            # schema는 여기서 만든 영문/숫자 이름이다. 인증값은 SQL이나 출력에 넣지 않는다.
            connection.execute(f'CREATE SCHEMA IF NOT EXISTS {schema}')
            connection.execute(f'SET search_path TO {schema}')
            return connection
    a,b=IsolatedRepository(dsn=os.environ['SUPABASE_DB_URL']),IsolatedRepository(dsn=os.environ['SUPABASE_DB_URL'])
    report={'schema':schema,'actual_postgresql':True}
    try:
        barrier=Barrier(2)
        def acquire(repo):
            barrier.wait(timeout=20)
            return repo.acquire_job('simultaneous',{'kind':'소유권 QA'})
        with ThreadPoolExecutor(max_workers=2) as pool:
            f,g=pool.submit(acquire,a),pool.submit(acquire,b)
            owners=[f.result(timeout=30),g.result(timeout=30)]
        assert sum(x is not None for x in owners)==1
        report['one_atomic_owner']=True
        if cache_source:
            with sqlite3.connect(cache_source) as source:
                rows=source.execute("SELECT kind,id,payload FROM housing_records WHERE kind IN ('document','extracted_rules')").fetchall()
                for kind,identity,payload in rows:a.save_record(kind,identity,json.loads(payload))
            report['source_cache_records']=len(rows)
        spec=json.loads((ROOT/'data/goldens/rental_holdout_profiles.json').read_text())['documents'][0]
        notice={'provider':'LH','notice_id':spec['notice_id'],'title':spec['title'],'source_detail_url':spec['detail_url']}
        files=[FetchedAttachment(spec['title']+' 공고문.pdf',spec['source_url'],'application/pdf',(ROOT/spec['path']).read_bytes())]
        entered,resume=Event(),Event();review=pipeline.review_rental_rules;chat=solar.chat;calls=[]
        def meter(*args,**kwargs):
            raw=chat(*args,**kwargs);calls.append(raw.get('usage',{}));return raw
        def waiting_review(*args,**kwargs):
            entered.set()
            assert resume.wait(timeout=45)
            return review(*args,**kwargs)
        with patch('solar.chat',meter),patch('notice_conditions.chat',meter),patch.object(pipeline,'review_rental_rules',waiting_review):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(pipeline.process_rental_notice,notice,a,supplied_attachments=files)
                try:
                    assert entered.wait(timeout=120),'실제 공고 검증이 검토 단계에 도달하지 못했습니다.'
                    duplicate=pipeline.process_rental_notice(notice,b,supplied_attachments=files)
                    assert duplicate['status']=='in_progress'
                finally:resume.set()
                outcome=future.result(timeout=120)
        assert outcome['status']=='published',outcome
        before=len(calls)
        with patch('solar.chat',side_effect=AssertionError('승인본 재분석')),patch('notice_conditions.chat',side_effect=AssertionError('승인본 재추출')):
            cached=pipeline.process_rental_notice(notice,b,supplied_attachments=files)
        assert cached.get('cache_hit') and len(calls)==before
        key=a.get_current_bundle(__import__('notice_contracts').NoticeKey('LH',spec['notice_id'])).key
        snapshot=a.get_rule_source(key);decision=a.get_record('review',snapshot.approval_id)
        # 동일 PDF 재확보 때에는 기존 검토를 재사용하되 새 작업 소유권으로 복원한다.
        a.mark_status(key,'needs_source',version=snapshot.bundle_version)
        with patch('solar.chat',side_effect=AssertionError('복원 중 모델 호출')),patch('notice_conditions.chat',side_effect=AssertionError('복원 중 재추출')):
            recovered=pipeline.process_rental_notice(notice,b,supplied_attachments=files)
        assert recovered.get('cache_hit') and recovered['status']=='published'
        previous_state=a.current_state(key)
        delayed=a.acquire_job('start-race',{})
        b.mark_status(key,'needs_source',version=snapshot.bundle_version)
        assert not a.mark_status(key,'in_progress',version=snapshot.bundle_version,lease=delayed,
                                 evidence_version=snapshot.evidence_version,expected_current=previous_state)
        with patch('solar.chat',side_effect=AssertionError('재확보 중 모델 호출')),patch('notice_conditions.chat',side_effect=AssertionError('재확보 중 재추출')):
            assert pipeline.process_rental_notice(notice,b,supplied_attachments=files)['status']=='published'
        expired=a.acquire_job('expiry',{},lease_seconds=-1)
        replacement=b.acquire_job('expiry',{})
        assert replacement and not a.publish_rental_rules(decision,snapshot,lease=expired)
        assert not a.mark_status(key,'held',version=snapshot.bundle_version,lease=expired)
        assert not a.finish_owned_job(expired) and not a.renew_job(expired)
        assert b.get_published(key)['analysis_id']==snapshot.approval_id
        assert b.finish_owned_job(replacement)
        report.update(duplicate_status=duplicate['status'],actual_solar_status=outcome['status'],
                      solar_calls=len(calls),tokens=sum(c.get('total_tokens',0) for c in calls),
                      cached_without_model=cached.get('cache_hit'),expired_owner_blocked=True,
                      saved_approval_preserved=True,same_source_recovery_without_model=True,
                      late_source_state_write_blocked=True,passed=True)
        (ROOT/'data/evaluations/rental_job_ownership_pg.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(report,ensure_ascii=False),flush=True)
        return report
    finally:a.close();b.close()


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--cache-source');args=parser.parse_args()
    try:run(args.cache_source)
    except Exception as exc:
        print(json.dumps({'passed':False,'error_type':type(exc).__name__},ensure_ascii=False),flush=True)
        raise SystemExit(1)
