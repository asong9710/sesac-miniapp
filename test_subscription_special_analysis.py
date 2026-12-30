from notice_contracts import NoticeKey
from notice_repository import NoticeRepository
from subscription_special_analysis import scoped_inputs, scope_issues, special_identity, special_result
from subscription_supply import supply_selection


def sample():
    models=[{'HOUSE_TY':'054.0800','SUPLY_HSHLDCO':1,'SPSPLY_HSHLDCO':0},
            {'HOUSE_TY':'058.9300A','SUPLY_HSHLDCO':3,'SPSPLY_HSHLDCO':9}]
    rules=[{'rule_id':str(n),'program':'청약','route':'전체','target_group':'전체','field':'price',
            'operator':'=','value':n,'unit':'원','evidence_ids':[f'e{n}'],'state':'verified','unit_scope':scope}
           for n,scope in [(1,'54 14층'),(2,'58A 2층')]]
    base={'analysis_id':'base','bundle_version':'v1', 'facts':{'housing_types':[{'type':'054.0800','price_evidence_id':'e1','supply_units':1,'special_units':0},
         {'type':'058.9300A','price_evidence_id':'e2','supply_units':3,'special_units':9}], 'unit_plans':[{'unit_scope':'54 14층'},{'unit_scope':'58A 2층'}],
         'verified_rules':rules,'evidence':{'e1':{'field':'price'},'e2':{'field':'price'}},'evidence_ids':['e1','e2'],
         'routes':[{'kind':'special'},{'kind':'general'}]},'contexts':{'market':{'status':'verified','unit_comparisons':[
         {'comparison':{'unit_scope':'054.0800'},'status':'verified'}, {'comparison':{'unit_scope':'058.9300A'},'status':'verified'}]},'location':{}}}
    return base,models,supply_selection(models,'special')


def test_scoped_facts_and_market_exclude_general_only_types():
    base,models,selection=sample()
    facts,cash,market,location=scoped_inputs(base,models,selection)
    assert [x['type'] for x in facts['housing_types']]==['058.9300A']
    assert facts['housing_types'][0]['supply_units']==9
    assert [x['unit_scope'] for x in facts['unit_plans']]==['58A 2층']
    assert [x.unit_scope for x in facts['verified_rules']]==['58A 2층']
    assert 'e1' not in facts['evidence'] and 'e2' in facts['evidence']
    assert facts['analysis_scope']['evidence_id'] in facts['evidence']
    assert [x['comparison']['unit_scope'] for x in market['unit_comparisons']]==['058.9300A']
    assert facts['analysis_scope']['units']==9
    assert scope_issues({'recommended_for':['54㎡형을 찾는 사람']},models,selection)
    assert scope_issues({'recommended_for':['58A 2층 자금을 마련할 사람']},models,selection)
    assert not scope_issues({'recommended_for':['58A 주택형을 찾는 사람']},models,selection)
    assert not scope_issues({'risks':['장안동 신고 거래 60.9~62.54㎡는 비교자료입니다.']},models,selection)
    assert not scope_issues({'summary':'특별공급 주택형은 58.93㎡입니다.'},models,selection)


def test_cached_special_result_is_bound_to_approved_base_and_current_selection(tmp_path):
    base,models,selection=sample()
    repo=NoticeRepository(tmp_path/'scope.db')
    ident=special_identity(base,selection,models)
    repo.save_record('special_analysis_outcome',ident,{'status':'published','analysis':{'analysis_id':'a'},'review':{'analysis_id':'a','approved':True,'issues':[]}})
    assert special_result(repo,base,models)['status']=='published'
    assert special_result(repo,{**base,'analysis_id':'new-base'},models) is None
    changed=[{**row,'SPSPLY_HSHLDCO':4} if row['HOUSE_TY']=='054.0800' else row for row in models]
    assert special_result(repo,base,changed) is None
    changed_types=[{**row,'NWBB_HSHLDCO':2} if row['HOUSE_TY']=='058.9300A' else row for row in models]
    assert special_result(repo,base,changed_types) is None


def _published_base(repo):
    from notice_contracts import NoticeBundle
    base,models,selection=sample()
    key=NoticeKey('청약홈','notice')
    base.update(key={'provider':'청약홈','source_id':'notice'},evidence_version='e',policy_version='32')
    base['facts'].update(core_status='verified',condition_status='verified')
    repo.save_bundle(NoticeBundle(key,'v1',[],status='fetched'))
    repo.save_analysis(base)
    decision={k:base[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')}
    decision.update(approved=True,issues=[])
    repo.save_review(decision)
    assert repo.publish_if_current(decision)
    return base,models,key


def test_special_publication_is_independent_and_reuses_only_selected_facts(tmp_path,monkeypatch):
    import subscription_special_analysis as special
    repo=NoticeRepository(tmp_path/'special.db')
    base,models,key=_published_base(repo)
    monkeypatch.setattr(special,'expert_report',lambda *a,**k:{'status':'needs_source'})
    observed=[]
    def draft(facts,*args,**kwargs):
        observed.append([x['type'] for x in facts['housing_types']])
        return {'status':'draft','summary':'특별공급 분석','verdict':'판단 근거 부족','rating':None,
                'citations':['e2'],'contexts':{},'publishable':True}
    def review(draft,bundle,**kwargs):
        return {**{k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')},'approved':True,'issues':[]}
    monkeypatch.setattr(special,'draft_analysis',draft)
    monkeypatch.setattr(special,'review_draft',review)
    result=special.prepare_special_analysis(repo,key,base,models)
    assert result['status']=='published' and observed==[['058.9300A']]
    assert repo.get_published(key)['analysis_id']==base['analysis_id']
    assert special.special_result(repo,base,models)['analysis']['analysis_scope']=='special'
    assert special.prepare_special_analysis(repo,key,base,models)['cache_hit']


def test_changed_base_during_special_review_never_publishes(tmp_path,monkeypatch):
    import subscription_special_analysis as special
    from notice_contracts import NoticeBundle
    repo=NoticeRepository(tmp_path/'superseded.db')
    base,models,key=_published_base(repo)
    monkeypatch.setattr(special,'expert_report',lambda *a,**k:{'status':'needs_source'})
    monkeypatch.setattr(special,'draft_analysis',lambda *a,**k:{'status':'draft','summary':'특별공급 분석',
                        'verdict':'판단 근거 부족','rating':None,'citations':['e2'],'contexts':{},'publishable':True})
    def review(draft,bundle,**kwargs):
        repo.save_bundle(NoticeBundle(key,'v2',[],status='fetched'))
        return {**{k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')},'approved':True,'issues':[]}
    monkeypatch.setattr(special,'review_draft',review)
    assert special.prepare_special_analysis(repo,key,base,models)['status']=='superseded'
    assert special.special_result(repo,base,models) is None


def test_special_type_counts_are_evidenced_and_not_marked_missing():
    base,models,selection=sample()
    models[1].update(INSTT_RECOMEND_HSHLDCO=2,MNYCH_HSHLDCO=1,NWWDS_HSHLDCO=2,
                     OLD_PARNTS_SUPORT_HSHLDCO=1,LFE_FRST_HSHLDCO=1,NWBB_HSHLDCO=2)
    selection=supply_selection(models,'special')
    facts,_,_,_=scoped_inputs(base,models,selection)
    assert facts['analysis_scope']['categories']['신생아']==2
    assert '신생아 2세대' in facts['evidence'][facts['analysis_scope']['evidence_id']]['quote']
    draft={'facts':facts,'summary':'특별공급 세부 유형별 물량과 층별 배정이 미확인입니다.'}
    assert scope_issues(draft,models,selection)
    draft['summary']='특별공급의 세부 유형별 물량은 확인되나 당첨 세대의 층 배정은 미확인입니다.'
    assert not scope_issues(draft,models,selection)


def test_scheduled_subscription_sync_prepares_special_analysis(monkeypatch):
    from datetime import date
    import subscription_pipeline as pipeline
    import subscription_special_analysis as special
    notice={'notice_id':'n','provider':'청약홈','region':'서울','routes':[{'kind':'special','start':'2027-01-01'}]}
    calls=[]
    class Repo:
        def get_published(self,key):
            return {'analysis_id':'base'}
        def get_record(self,kind,identity):
            return {'approved':True,'issues':[]}
    monkeypatch.setattr(pipeline,'fetch_subscription_notices',lambda *_:[notice])
    monkeypatch.setattr(pipeline,'process_notice',lambda *_:{'status':'published'})
    monkeypatch.setattr(pipeline,'fetch_house_types',lambda *_:[{'HOUSE_TY':'58A'}])
    monkeypatch.setattr(special,'prepare_special_analysis',lambda repo,key,base,models:(calls.append((key,models)) or {'status':'published'}))
    monkeypatch.setattr(special,'special_result',lambda *args:{'status':'published'})
    result=pipeline.sync_subscription_notices(Repo(),date(2026,12,29))
    assert result['results'][0]['special_analysis']['status']=='published'
    assert result['results'][0]['database_verified'] is True
    assert result['results'][0]['special_analysis']['database_verified'] is True
    assert calls[0][0].source_id=='n'


def test_scheduled_sync_fails_if_published_record_cannot_be_read(monkeypatch):
    from datetime import date
    import subscription_pipeline as pipeline
    notice={'notice_id':'n','provider':'청약홈','region':'서울','routes':[{'kind':'general','start':'2027-01-01'}]}
    class Repo:
        def get_published(self,key): return None
    monkeypatch.setattr(pipeline,'fetch_subscription_notices',lambda *_:[notice])
    monkeypatch.setattr(pipeline,'process_notice',lambda *_:{'status':'published'})
    result=pipeline.sync_subscription_notices(Repo(),date(2026,12,29))
    assert result['results'][0]['status']=='failed'
    assert '저장 확인 실패' in result['results'][0]['issues'][0]


def test_category_check_compares_numbers_not_wording():
    # 세부 유형별 물량은 숫자로 대조합니다. "확인되나 … 미확인"처럼 맞는 문장은 꼴과 상관없이 통과합니다.
    facts={'facts':{'analysis_scope':{'categories':{'다자녀가구':4,'신혼부부':7}}}}
    # 물량과 미확인이 다른 절에 있으면 통과합니다(장안 솔렌시아가 이 문장으로 세 번 보류됐습니다).
    for text in ('특별공급 세부 유형별 물량과 조건은 확인되나 당첨 세대의 층 배정은 미확인',
                 '세부 유형별 물량(다자녀 4, 신혼부부 7)은 공고대로이고 층 배정은 미확인',
                 '세부 유형별 물량은 공고대로이지만 층 배정은 확인되지 않음'):
        assert not scope_issues({**facts,'summary':text},[],{'items':[]}), text
    # 물량 자체를 미확인이라 하면 잡고, 확인된 숫자를 함께 돌려줍니다.
    vague=scope_issues({**facts,'summary':'세부 유형별 물량과 층 배정 미확인 사항을 확인해야 함'},[],{'items':[]})
    assert vague and '다자녀가구 4세대' in vague[0]
    issue=scope_issues({**facts,'summary':'다자녀가구 4세대, 신혼부부 8세대'},[],{'items':[]})
    assert issue and '신혼부부 8세대(확인 값 7세대)' in issue[0] and '다자녀가구 4세대' in issue[0]
