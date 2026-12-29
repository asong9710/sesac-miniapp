import importlib.util
from dataclasses import asdict
from notice_contracts import NoticeBundle, NoticeKey
from notice_repository import NoticeRepository


def test_revision_during_review_never_publishes_old_draft(tmp_path):
    assert importlib.util.find_spec('notice_publication')
    from notice_publication import publish_if_current
    repo=NoticeRepository(tmp_path/'x.db')
    key=NoticeKey('청약홈','1')
    repo.save_bundle(NoticeBundle(key,'v1',[]))
    draft={'analysis_id':'a','key':asdict(key),'bundle_version':'v1','evidence_version':'e','policy_version':'1'}
    repo.save_analysis(draft)
    decision={**draft,'approved':True,'issues':[]}
    repo.save_review(decision)
    repo.save_bundle(NoticeBundle(key,'v2',[]))
    assert not publish_if_current(decision,repo)


def test_conflicting_balcony_claims_and_generic_recommendations_are_detected():
    from notice_publication import report_has_balcony_conflict, report_has_uninformative_recommendations
    report = {'strengths': ['분양가에 발코니 확장이 포함됩니다.'],
              'risks': ['확장비·옵션 등은 별도입니다.'],
              'recommended_for': ['분양최고가 확인 수요자']}
    assert report_has_balcony_conflict(report)
    assert report_has_uninformative_recommendations(report)
    report['risks'] = ['옵션 포함 여부는 공고문을 확인해야 합니다.']
    assert not report_has_balcony_conflict(report)


def test_income_eligibility_warning_is_not_general_report_content():
    from notice_publication import report_has_personal_eligibility
    assert report_has_personal_eligibility({'summary': '월소득 인용 값이 일치하지 않습니다.'})


def test_merged_price_and_area_ranges_are_held():
    from notice_publication import report_has_merged_numbers
    assert report_has_merged_numbers({'summary': '5460㎡대는 7억8,700만8억7,200만원입니다.'})
    assert not report_has_merged_numbers({'summary': '54~60㎡대는 7억8,700만~8억7,200만원입니다.'})


def test_special_supply_subtype_is_not_mistaken_for_total():
    from notice_publication import report_has_supply_conflict
    facts={'housing_types':[{'special_units':400},{'special_units':530}]}
    assert report_has_supply_conflict({'facts':facts,'strengths':['특별공급 166세대입니다.']})
    assert not report_has_supply_conflict({'facts':facts,'strengths':['신생아 특별공급 166세대입니다.']})
    assert not report_has_supply_conflict({'facts':facts,'strengths':['특별공급 930세대입니다.']})
    assert not report_has_supply_conflict({'facts':{'housing_types':[{'special_units':None}]},'strengths':['특별공급 166세대입니다.']})


def test_editorial_exception_still_requires_independent_review_and_correct_supply(monkeypatch):
    from notice_contracts import NoticeBundle, NoticeKey
    import notice_publication as publication
    calls=[]
    monkeypatch.setattr(publication,'review_analysis',lambda *args:(calls.append(args) or {'approved':True,'issues':[]}))
    key=NoticeKey('청약홈','review')
    bundle=NoticeBundle(key,'v',[],status='fetched')
    draft={'analysis_id':'a','key':{'provider':'청약홈','source_id':'review'},'bundle_version':'v',
           'evidence_version':'e','policy_version':'28','summary':'검토 요약','citations':['e'],
           'facts':{'core_status':'verified','evidence':{'e':{}},'housing_types':[{'special_units':930}]},
           'recommended_for':['가격을 확인하려는 사람'], 'contexts':{}}
    assert publication.review_draft(draft,bundle)['approved'] is False
    assert not calls
    assert publication.review_draft(draft,bundle,allow_editorial_issues=True)['approved'] is True
    assert len(calls)==1
    draft['recommended_for']=['가'*101]
    assert publication.review_draft(draft,bundle,allow_editorial_issues=True)['approved'] is False
    draft['recommended_for']=['가격을 확인하려는 사람']
    draft['strengths']=['특별공급 166세대입니다.']
    assert publication.review_draft(draft,bundle,allow_editorial_issues=True)['approved'] is False
    assert len(calls)==1


def test_recommendation_limit_is_100_characters():
    from notice_publication import report_has_verbose_recommendations
    assert not report_has_verbose_recommendations({'recommended_for':['가'*100]})
    assert report_has_verbose_recommendations({'recommended_for':['가'*101]})


def test_recommendation_with_meaningful_conditions_can_include_confirmation():
    from notice_publication import report_has_uninformative_recommendations
    assert not report_has_uninformative_recommendations({'recommended_for':['반포동이 생활권이고 자금 계획을 마련해 교통을 확인하려는 사람']})
    assert report_has_uninformative_recommendations({'recommended_for':['가격을 확인하려는 사람']})


def test_recommendations_do_not_list_household_counts():
    from notice_publication import report_has_detailed_unit_counts
    assert report_has_detailed_unit_counts({'recommended_for':['대형(71·8·26·4세대)을 검토하려는 사람']})
    assert not report_has_detailed_unit_counts({'recommended_for':['84㎡ 주택형의 납부 계획을 세울 수 있는 사람']})
