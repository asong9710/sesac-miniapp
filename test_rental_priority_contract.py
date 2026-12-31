"""표의 3순위 소득·자산 조건을 복지자격 1·2순위에 옮기지 않는다."""
from rental_priority_contract import validate_priority_scopes


def fixture():
    rows=[['1순위','신생아가구','최근 2년 이내 출산한 자녀가 있는 수급자 또는 차상위계층, 지원대상 한부모가족'],
          ['2순위','수급자 가구','생계·의료·주거·교육급여 수급자 가구'],
          [None,'차상위계층','법정 차상위계층'],
          ['3순위','일반','소득 70% 이하이며 국민임대 자산기준을 충족']]
    docs=[{'sha256':'s','pages':[{'pdf_page':1,'text':'다자녀 전세임대 신청자격'}],
           'chunks':[{'pdf_page':1,'tables':[{'rows':rows,'text':str(rows)}]}]}]
    c={'questions':[{'id':'income','kind':'number','label':'월평균소득'},{'id':'assets','kind':'number','label':'총자산'},
                    {'id':'car','kind':'number','label':'자동차가액'}],
       'conditions':[{'id':'income','question':'income'},{'id':'assets','question':'assets'},{'id':'car','question':'car'}],
       'routes':[{'id':f'r{i}','label':f'{i}순위','when':{'all':['income','assets','car']}} for i in (1,2,3)]}
    return c,docs


def test_rank_three_money_limits_are_not_a_common_welfare_requirement():
    c,d=fixture();assert validate_priority_scopes(c,d)


def test_welfare_routes_without_added_money_criteria_preserve_rank_three_limits():
    c,d=fixture()
    for r in c['routes'][:2]:r['when']={'all':['benefit']}
    assert not validate_priority_scopes(c,d)


def test_no_template_is_applied_to_other_programs():
    c,d=fixture();d[0]['pages'][0]['text']='행복주택 선정순위'
    assert not validate_priority_scopes(c,d)


def test_cross_reference_to_another_program_does_not_activate_its_contract():
    c,d=fixture();d[0]['pages'][0]['text']='신혼 신생아 전세임대 모집공고\n신청자격\n안내\n\n\n\n\n\n다자녀 전세임대 공고도 참고하세요.'
    assert not validate_priority_scopes(c,d)


def test_same_rank_newborn_income_category_keeps_its_own_numeric_limits():
    c,d=fixture()
    for r in c['routes'][:2]:r['when']={'all':['benefit']}
    c['routes'][1]['label']='2순위 수급자 가구'
    d[0]['chunks'][0]['tables'][0]['rows'].insert(-1,[None,'신생아가구','최근 2년 출산가구 소득 70% 이하이며 총자산·자동차 기준 충족'])
    c['routes'].append({'id':'newborn_2','label':'2순위 신생아가구','when':{'all':['income','assets','car']}})
    assert not validate_priority_scopes(c,d)
