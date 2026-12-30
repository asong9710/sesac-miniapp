"""현재 서비스 DB를 읽는 실제 app.py 입력·판정·인용을 계측한다."""
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ['SALPYEOJIP_WARM_UP']='0'
from streamlit.testing.v1 import AppTest
import solar
import notice_conditions


def run():
    records=[]
    for provider,identity,family in [('공공임대','de631baf924f',False),('LH','LH:19832',True)]:
        count=[]
        def forbidden(*args,**kwargs):
            count.append(True)
            raise AssertionError('개인 조건 변경 중 모델 호출')
        with patch('solar.chat',forbidden),patch('notice_conditions.chat',forbidden):
            app=AppTest.from_file(str(ROOT/'app.py'),default_timeout=40)
            app.query_params['rental_provider']=provider
            app.query_params['rental_notice']=identity
            app.run()
            prefix=f'saved_rental:{provider}:{identity}:'
            app.text_input(key=prefix+'birth').input('1990-01-01').run()
            choices={'family_home':'모두 무주택','spouse_registration':'국내 거주 내국인' if family else '배우자 없음'}
            if family:
                choices.update(newborn='아니요',marriage='기혼',marriage_7years='예',children='1명',
                               family_members='3인',both_earn='아니요',recent_children='없음',general_priority='해당 없음')
            else:
                choices.update(registered_district='성북구',application_district='주민등록 지역 기준',
                               general_prior_resident='아니요',general_disability='아니요',
                               general_members='3인',recent_children='없음',general_priority='해당 없음')
            for key,value in choices.items():
                app.radio(key=prefix+key).set_value(value).run()
            for key,value in {'household_monthly':'1000' if family else '400',
                              'household_assets':'35000' if family else '20000',
                              **({} if family else {'household_car':'1000'})}.items():
                app.text_input(key=prefix+key).input(value).run()
            assert not app.exception
            result=app.session_state[prefix+'result']
            assert result['status']=='신청 가능성 있음' and result['rank']==2, (identity,result['status'],result['summary'])
            assert all(c['source']['page'] and c['source']['quote'] for c in result['checks'])
            app.text_input(key=prefix+'household_monthly').input('1200' if family else '500').run()
            assert app.session_state[prefix+'result']['status']=='조건 미충족'
            if family:
                app.radio(key=prefix+'both_earn').set_value('예').run()
                result=app.session_state[prefix+'result']
                assert result['status']=='신청 가능성 있음'
                assert any(c['field']=='monthly_income' and c['limit_value']==16336858 for c in result['checks'])
            else:
                app.text_input(key=prefix+'household_monthly').input('400').run()
                app.text_input(key=prefix+'household_assets').input('26000').run()
                assert app.session_state[prefix+'result']['status']=='조건 미충족'
                app.radio(key=prefix+'recent_children').set_value('1명').run()
                assert app.session_state[prefix+'result']['status']=='신청 가능성 있음'
            app.text_input(key=prefix+'household_monthly').input('').run()
            assert app.session_state[prefix+'result']['status']=='추가 입력 필요'
            assert not app.exception and not count
        records.append({'provider':provider,'notice_id':identity,'source':'실제 서비스 저장소',
                        'base_rank':2,'income_excess_rejected':True,'exception_switch_verified':True,
                        'blank_income_unknown':True,'source_quotes_present':True,'model_calls':len(count),
                        'passed':True})
        print(json.dumps(records[-1],ensure_ascii=False),flush=True)
    (ROOT/'data/evaluations/rental_current_service_ui.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    run()
