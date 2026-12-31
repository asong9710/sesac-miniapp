"""격리 프로세스에서 실제 app.py의 자동 계약 질문·판정·인용을 확인한다."""
import argparse
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def run(database,provider,notice_id,cases,output):
    os.environ['SALPYEOJIP_WARM_UP']='0'
    from streamlit.testing.v1 import AppTest
    from notice_repository import NoticeRepository
    from notice_contracts import NoticeKey
    from rental_auto_contracts import contract_question_key,get_contract
    import notice_conditions
    repo=NoticeRepository(database)
    try:rules=repo.get_rule_source(NoticeKey(provider,notice_id)).rules
    finally:repo.close()
    questions={q['id']:q for q in get_contract(rules)['contract']['questions']}
    calls=[]
    def forbidden(*a,**kw):
        calls.append(True);raise AssertionError('사용자 입력 중 모델 호출')
    prefix=f'saved_rental:{provider}:{notice_id}:'
    with patch('notice_repository.open_repository',lambda:NoticeRepository(database)),patch('solar.chat',forbidden),patch('notice_conditions.chat',forbidden):
        app=AppTest.from_file(str(ROOT/'app.py'),default_timeout=40)
        app.query_params['rental_provider']=provider;app.query_params['rental_notice']=notice_id
        app.run();assert not app.exception
        results=[]
        for case in cases:
            for qid,value in case['answers'].items():
                key=prefix+contract_question_key(rules,qid)
                if questions[qid]['kind']=='number':app.text_input(key=key).input(str(value)).run()
                else:app.radio(key=key).set_value(value).run()
            assert not app.exception
            result=app.session_state[prefix+'result']
            assert result['status']==case['expected'],(case['expected'],result['status'])
            assert result['checks'] and all(row['source']['page'] and row['source']['quote'] for row in result['checks'])
            results.append({'status':result['status'],'source_quotes_present':True})
        assert not calls
    report={'passed':True,'cases':results,'model_calls':len(calls)}
    Path(output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--database',required=True);p.add_argument('--provider',default='LH')
    p.add_argument('--notice-id',required=True);p.add_argument('--cases',type=Path,required=True);p.add_argument('--output',required=True)
    a=p.parse_args();run(a.database,a.provider,a.notice_id,json.loads(a.cases.read_text()),a.output)
