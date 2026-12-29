import importlib.util
from notice_contracts import NoticeKey, Rule, RuleSet, Profile


def test_and_failure_dominates_unknown_and_or_route_survives():
    assert importlib.util.find_spec('rental_conditions')
    from rental_conditions import evaluate_rental
    rules = [Rule('a','임대','청년','전체','age','<=',39,'세',['e'],state='verified'),
             Rule('b','임대','청년','전체','assets','<=',100,'원',['e'],state='verified'),
             Rule('c','임대','고령','전체','age','>=',65,'세',['e'],state='verified')]
    result = evaluate_rental(Profile({'age':70}), RuleSet(NoticeKey('LH','a'),'v',rules))
    assert [r.state for r in result] == ['not_satisfied','satisfied']


def test_common_failure_cannot_be_bypassed_by_target_group():
    from rental_conditions import evaluate_rental
    rules=[Rule('a','임대','일반','전체','homeless','required',None,'',['e'],state='verified'),
           Rule('b','임대','일반','청년','age','<=',39,'세',['e'],state='verified')]
    result=evaluate_rental(Profile({'homeless':False,'age':29,'target_group':'청년'}),RuleSet(NoticeKey('LH','a'),'v',rules))
    assert all(r.state=='not_satisfied' for r in result)


def test_income_interval_input_adapter_does_not_repeat_tuple():
    import rental_conditions
    assert hasattr(rental_conditions,'profile_values')
    values=rental_conditions.profile_values({'monthly':(100,200),'household_monthly':(200,300),'family_monthly':(250,350),'assets':1000})
    assert values['monthly_income']==(1000000,2000000)
    assert values['세대.monthly_income']==(2000000,3000000)
    assert values['본인+부모.monthly_income']==(2500000,3500000)
    assert values['assets']==10000000


def test_income_interval_still_applies_all_of_dependencies():
    from rental_conditions import evaluate_rental
    rules=[Rule('income','임대','청년','전체','monthly_income','<=',300,'만원',['e'],state='verified',all_of=['assets']),
           Rule('assets','임대','청년','전체','assets','<=',1000,'만원',['e'],state='verified')]
    result=evaluate_rental(Profile({'monthly_income':(1000000,2000000),'assets':15000000}),RuleSet(NoticeKey('LH','a'),'v',rules))
    assert result[0].state=='not_satisfied'


def test_all_common_route_rules_do_not_crash():
    from rental_conditions import evaluate_rental
    rules=[Rule('income','임대','전체','전체','monthly_income','<=',3000000,'원',['e'],state='verified')]
    assert evaluate_rental(Profile({'monthly_income':1000000}),RuleSet(NoticeKey('LH','a'),'v',rules))[0].state=='satisfied'


def test_common_route_includes_target_specific_rules():
    from rental_conditions import evaluate_rental
    rules=[Rule('assets','임대','공통','전체','assets','<=',1000,'만원',['e'],state='verified'),
           Rule('income','임대','공통','청년','monthly_income','<=',300,'만원',['e'],state='verified')]
    result=evaluate_rental(Profile({'assets':5000000,'monthly_income':4000000,'target_group':'청년'}),RuleSet(NoticeKey('LH','a'),'v',rules))
    assert len(result)==1
    assert result[0].state=='not_satisfied'


def test_common_rule_cannot_be_a_separate_passing_application_path():
    from rental_conditions import evaluate_rental
    rules=[Rule('homeless','임대','공통','전체','homeless','required',None,'',['e'],state='verified'),
           Rule('income','임대','일반','전체','monthly_income','<=',300,'만원',['e'],state='verified')]
    result=evaluate_rental(Profile({'homeless':True,'monthly_income':4000000}),RuleSet(NoticeKey('LH','a'),'v',rules))
    assert len(result)==1
    assert result[0].state=='not_satisfied'


def test_common_rule_is_attached_to_scoped_unit_candidate():
    from rental_conditions import evaluate_rental
    rules=[Rule('homeless','임대','공통','전체','homeless','required',None,'',['e'],state='verified'),
           Rule('income','임대','일반','전체','monthly_income','<=',300,'만원',['e'],state='verified',unit_scope='84A')]
    result=evaluate_rental(Profile({'homeless':True,'monthly_income':4000000}),RuleSet(NoticeKey('LH','a'),'v',rules))
    assert len(result)==1
    assert result[0].route.endswith('84A')
    assert result[0].state=='not_satisfied'


def test_monetary_rule_units_are_normalized_before_comparison():
    from rental_conditions import evaluate_rental
    rules=[Rule('income','임대','청년','전체','monthly_income','<=',300,'만원',['e'],state='verified')]
    result=evaluate_rental(Profile({'monthly_income':2000000}),RuleSet(NoticeKey('LH','a'),'v',rules))
    assert result[0].state=='satisfied'


def test_unknown_monetary_rule_unit_is_not_compared():
    from rental_conditions import evaluate_rental
    rules=[Rule('income','임대','청년','전체','monthly_income','<=',300,'기준표 참조',['e'],state='verified')]
    result=evaluate_rental(Profile({'monthly_income':2000000}),RuleSet(NoticeKey('LH','a'),'v',rules))
    assert result[0].state=='unknown'
