"""실제 승인 계약을 원문에서 정한 개인 조건 정답과 비교한다. 판정 중 모델 호출을 금지한다."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def run(work,golden,output):
    from notice_repository import NoticeRepository
    from notice_contracts import NoticeKey
    from document_sources import prepare_documents
    from rental_dispatch import resolve_rental_context
    from rental_auto_contracts import POLICY_VERSION,get_contract,contract_view,contract_question_key,validate_contract
    specs=json.loads(golden.read_text());rows=[]
    with patch('solar.chat',side_effect=AssertionError('입력 판정 중 모델 호출')),patch('notice_conditions.chat',side_effect=AssertionError('입력 판정 중 재추출')):
        for identity,spec in specs['notices'].items():
            repo=NoticeRepository(work/(identity.replace(':','_')+'.sqlite'))
            try:
                key=NoticeKey('LH',identity);notice={'provider':'LH','notice_id':identity}
                source=resolve_rental_context(notice,repo)
                assert source.state=='ready' and source.evaluator_version==POLICY_VERSION,(identity,source.state)
                draft=repo.get_published(key);assert draft['analysis_id']==source.approval_id
                binding=get_contract(source.rules);contract=binding['contract'];bundle=repo.get_current_bundle(key)
                documents=prepare_documents(bundle,repo)
                assert spec['source_sha256'] in {d['sha256'] for d in documents}
                assert not validate_contract(contract,bundle,documents)
                qs={q['id']:q for q in contract['questions']};cases=[]
                for case in spec['cases']:
                    answers={**spec['base'],**case.get('changes',{})}
                    for field in case.get('unset',[]):answers.pop(field,None)
                    assert set(answers).issubset(qs),(identity,'입력 ID가 달라 정답 연결 검토 필요')
                    for field,value in answers.items():
                        if qs[field]['kind']=='choice':assert value in qs[field]['options']
                    profile={contract_question_key(source.rules,k):v for k,v in answers.items()}
                    result=contract_view(profile,source.rules)
                    assert result['status']==case['expected'],(identity,case['name'],result['status'],case['expected'])
                    assert result['checks'] and all(c['source']['quote'] and c['source']['page'] for c in result['checks'])
                    for label,state in case.get('routes',{}).items():
                        assert next(r['state'] for r in result['routes'] if r['label']==label)==state
                    cases.append({'name':case['name'],'status':result['status'],'source_quotes_present':True,'passed':True})
                tampered=deepcopy(contract)
                first=next(iter(tampered['evidence']));tampered['evidence'][first]['quote']+=' 원문에 없는 문구'
                assert validate_contract(tampered,bundle,documents)
                rows.append({'notice_id':identity,'actual_approval':True,'cases':cases,'tampered_quote_rejected':True,'model_calls':0,'passed':True})
            finally:repo.close()
    report={'policy':POLICY_VERSION,'cases':sum(len(r['cases']) for r in rows),'rows':rows,'passed':all(r['passed'] for r in rows)}
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'notices':len(rows),'cases':report['cases'],'passed':report['passed']},ensure_ascii=False))
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--work',type=Path,default=Path('/tmp/rental-auto-contracts-qa-v4'))
    p.add_argument('--golden',type=Path,default=ROOT/'data/goldens/rental_admission_profiles.json')
    p.add_argument('--output',type=Path,default=ROOT/'data/evaluations/rental_admission_profiles.json')
    args=p.parse_args();run(args.work,args.golden,args.output)
