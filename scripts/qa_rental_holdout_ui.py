"""평가 DB에 저장된 실제 새 공고를 실제 app.py 입력 경로에서 비교한다."""
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from streamlit.testing.v1 import AppTest
import solar


def run(folder):
    os.environ['SUPABASE_DB_URL']=''
    os.environ['HOUSING_PIPELINE_DB_PATH']=str(Path(folder)/'holdout.sqlite')
    os.environ['PYTHON_DOTENV_DISABLED']='1'
    os.environ['SALPYEOJIP_WARM_UP']='0'
    records=[]
    for spec in json.loads((ROOT/'data/goldens/rental_holdout_profiles.json').read_text())['documents']:
        calls=[]
        def no_model(*args,**kwargs):
            calls.append(True);raise AssertionError('개인 입력의 모델 호출')
        with patch('solar.chat',no_model):
            app=AppTest.from_file(str(ROOT/'app.py'),default_timeout=30)
            app.query_params.update(rental_provider='LH',rental_notice=spec['notice_id'])
            app.run()
            prefix=f"saved_rental:LH:{spec['notice_id']}:"
            app.text_input(key=prefix+'birth').input('1990-01-01').run()
            family=spec['program']=='신혼Ⅱ'
            choices={'spouse_registration':'국내 거주 내국인' if family else '배우자 없음',
                     'family_home':'모두 무주택'}
            if family:
                choices.update(newborn='아니요',marriage='기혼',marriage_7years='예',children='1명',
                               both_earn='아니요',family_members='3인',recent_children='없음')
            else:choices.update(general_disability='아니요',general_members='3인')
            choices['general_priority']='해당 없음'
            for key,value in choices.items():app.radio(key=prefix+key).set_value(value).run()
            amounts={'household_monthly':str(spec['base_profile']['household_monthly'])}
            if family:amounts['household_assets']='30000'
            if spec['car_value']:amounts['household_car']='1000'
            for key,value in amounts.items():app.text_input(key=prefix+key).input(value).run()
            assert not app.exception
            result=app.session_state[prefix+'result']
            assert result['status']=='신청 가능성 있음' and result['rank']==2,(spec['key'],result['summary'])
            assert all(c['source']['quote'] and c['source']['page'] for c in result['checks'])
            if spec['car_value']:
                app.text_input(key=prefix+'household_car').input('3800').run()
                assert app.session_state[prefix+'result']['status']=='조건 미충족'
                app.radio(key=prefix+'recent_children').set_value('1명').run()
                assert app.session_state[prefix+'result']['status']=='신청 가능성 있음'
                app.text_input(key=prefix+'household_car').input('').run()
                assert app.session_state[prefix+'result']['status']=='추가 입력 필요'
            elif family:
                app.text_input(key=prefix+'household_monthly').input('1200').run()
                assert app.session_state[prefix+'result']['status']=='조건 미충족'
                app.radio(key=prefix+'both_earn').set_value('예').run()
                assert app.session_state[prefix+'result']['status']=='신청 가능성 있음'
            else:
                assert all('household_assets' not in w.key and 'household_car' not in w.key for w in app.text_input)
                app.radio(key=prefix+'general_priority').set_value('차상위계층').run()
                app.text_input(key=prefix+'household_monthly').input('9999').run()
                assert app.session_state[prefix+'result']['rank']==1
            assert not app.exception and not calls
        records.append({'key':spec['key'],'base_rank':2,'required_inputs_available':True,
                        'exact_source_quotes':True,'variant_switch_correct':True,'model_calls':len(calls),'passed':True})
        print(json.dumps(records[-1],ensure_ascii=False),flush=True)
    (ROOT/'data/evaluations/rental_holdout_ui.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--folder',required=True);a=p.parse_args();run(a.folder)
