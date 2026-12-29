import importlib.util
from notice_contracts import NoticeKey, Rule, RuleSet, Profile, NoticeBundle


def test_unknown_subject_never_compares_personal_income():
    assert importlib.util.find_spec('rental_conditions')
    from rental_conditions import evaluate_rental
    rule = Rule('r','청년매입','일반','전체','monthly_income','<=',300,'원', ['e'], state='verified', subject='부모')
    result = evaluate_rental(Profile({'monthly_income':100}), RuleSet(NoticeKey('LH','a'),'v',[rule]))
    assert result[0].state == 'unknown'


def test_personal_home_does_not_prove_household_home():
    from rental_conditions import profile_values
    values = profile_values({'home': '무주택'})
    assert values['homeless'] is True
    assert '세대.homeless' not in values


def test_rules_with_unresolved_exceptions_are_not_eligible():
    assert importlib.util.find_spec('rental_conditions')
    from rental_conditions import evaluate_rental
    rule = Rule('r','청년매입','일반','전체','age','<=',39,'세',['e'],state='verified', exceptions=['특정 경우 제외'])
    assert evaluate_rental(Profile({'age':29}), RuleSet(NoticeKey('LH','a'),'v',[rule]))[0].state == 'unknown'


def test_unregistered_bundle_does_not_override_legacy_fixed_conditions(tmp_path, monkeypatch):
    import rental_conditions
    assert hasattr(rental_conditions,'stored_rental_result')
    from notice_repository import NoticeRepository
    from dataclasses import asdict
    repo=NoticeRepository(tmp_path/'x.db')
    key=NoticeKey('LH','a');repo.save_bundle(NoticeBundle(key,'v',[]))
    monkeypatch.setattr(rental_conditions,'repository_factory',lambda:repo)
    result=rental_conditions.stored_rental_result({'provider':'LH','notice_id':'a'}, {'age':29})
    assert result is None
