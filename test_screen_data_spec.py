from datetime import date

from eligibility import NOT_TARGET, result_for_row
from search import money, options, matches, UNKNOWN


def test_money_values_are_integer_won_with_korean_units():
    assert money(126190) == '12만 6,190원'
    assert money(33651000) == '3,365만 1,000원'
    assert money(724000000) == '7억 2,400만 원'
    assert money(None) == UNKNOWN


def test_single_unmarried_without_children_is_marked_not_target():
    review={'status':'자동 판단 불가','summary':'확인 필요','checks':[],
            'profile':{'marriage':'미혼','wedding':'아니요','children':'없음','age':29}}
    result=result_for_row({'title':'신혼·신생아 매입임대','supply_target':'신혼·신생아','missing':[]},review)
    assert result['status']==NOT_TARGET
    assert result['qualification_status']==NOT_TARGET
    assert result['checks']==[]


def test_unavailable_household_values_carry_reason_and_do_not_get_filled():
    notice={'title':'행복주택','rows':[{'address':'서울 강서구','local_government':'서울 강서구',
        'exclusive_area':'','api_deposit':'','api_monthly_rent':'','start_date':'20270101',
        'end_date':'20270131','housing_name':'단지','supply_type':'행복주택'}]}
    row=matches(notice,{'regions':['서울'],'districts':[],'states':['접수 예정']},date(2026,12,1),'추천순')[0]
    assert row['deposit'] is None
    assert row['rent'] is None
    assert row['deposit_unknown_reason']
    assert row['monthly_rent_unknown_reason']
