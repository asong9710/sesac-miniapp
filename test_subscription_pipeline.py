import importlib.util
from notice_repository import NoticeRepository
from notice_contracts import NoticeBundle, NoticeKey


def test_missing_document_does_not_invoke_analysis(tmp_path, monkeypatch):
    assert importlib.util.find_spec('subscription_pipeline')
    import subscription_pipeline as pipeline
    repo=NoticeRepository(tmp_path/'x.db')
    key=NoticeKey('청약홈','1')
    bundle=NoticeBundle(key,'v',[],status='needs_source',facts={'notice_id':'1','provider':'청약홈'})
    repo.save_bundle(bundle)
    monkeypatch.setattr(pipeline,'draft_analysis',lambda *a,**k: (_ for _ in ()).throw(AssertionError('원문 없는 분석')))
    result=pipeline.prepare_analysis(key,repo)
    assert result['status']=='needs_source'
    assert repo.get_published(key) is None


def test_processing_error_identifies_safe_stage(monkeypatch):
    import pytest
    import subscription_pipeline as pipeline
    monkeypatch.setattr(pipeline, 'resolve_notice_bundle',
                        lambda notice, repo, **kwargs: (_ for _ in ()).throw(ValueError('detail hidden')))

    with pytest.raises(pipeline.SubscriptionProcessingError) as error:
        pipeline.process_notice({'notice_id': 'x'}, object())

    assert error.value.stage == '공식 원문 수집'
    assert error.value.error_type == 'ValueError'
    assert 'detail hidden' not in str(error.value)


def test_observation_date_does_not_reset_evidence_revision_budget():
    import subscription_pipeline as pipeline
    assert hasattr(pipeline,'content_version')
    assert pipeline.content_version({'market':{'checked_at':'2026-12-29','price':100}})==pipeline.content_version({'market':{'checked_at':'2026-12-30','price':100}})


def test_analysis_hold_returns_machine_readable_missing_core_fields(tmp_path, monkeypatch):
    import subscription_pipeline as pipeline
    from notice_contracts import RuleSet, Rule, Evidence
    repo=NoticeRepository(tmp_path/'held.db')
    key=NoticeKey('청약홈','held-1')
    bundle=NoticeBundle(key,'version-1',[],status='fetched',facts={'notice_id':'held-1'})
    repo.save_bundle(bundle)
    evidence=Evidence('doc',1,'분양가 100원')
    rules=RuleSet(key,'version-1',[Rule('price-1','청약홈','일반','전체','price','=','100','원',['e1'])],{'e1':evidence})
    docs=[{'sha256':'doc','pages':[{'pdf_page':1,'text':'분양가 100원'}]}]
    monkeypatch.setattr(pipeline,'verified_documents',lambda *_:(docs,rules))
    monkeypatch.setattr(pipeline,'fetch_house_types',lambda _facts:[])
    outcome=pipeline.prepare_analysis(key,repo)
    assert outcome['status']=='needs_review'
    assert 'payment_amount' in outcome['missing_fields']
    assert 'loan_regulation' not in outcome['missing_fields']


def test_source_hold_preserves_payment_table_extraction_diagnostic(tmp_path, monkeypatch):
    import subscription_pipeline as pipeline
    from notice_contracts import RuleSet, ValidationReport
    repo=NoticeRepository(tmp_path/'diagnostic.db')
    key=NoticeKey('청약홈','diagnostic-1')
    bundle=NoticeBundle(key,'version-1',[],status='fetched',facts={'notice_id':'diagnostic-1'})
    repo.save_bundle(bundle)
    docs=[{'sha256':'doc','pages':[{'pdf_page':1,'text':'공고 본문'}]}]
    rules=RuleSet(key,'version-1',[])
    diagnostic='납부 표 추출 진단: PDF 62쪽, 열 정렬 텍스트 62쪽, 표 구조 8쪽'
    monkeypatch.setattr(pipeline,'verified_documents',lambda *_:(docs,rules))
    monkeypatch.setattr(pipeline,'fetch_house_types',lambda _facts:[])
    monkeypatch.setattr(pipeline,'review_source_corrections',lambda *_:[])
    monkeypatch.setattr(pipeline,'validate_rules',lambda *a,**k:ValidationReport(True,issues=[diagnostic]))
    monkeypatch.setattr(pipeline,'build_subscription_facts',lambda *a,**k:{
        'core_status':'needs_source','missing_fields':['payment_amount','payment_date']})

    outcome=pipeline.prepare_analysis(key,repo)

    assert outcome['status']=='needs_source'
    assert diagnostic in outcome['issues']
    assert 'payment_amount' in outcome['missing_fields']


def test_operator_agent_approved_correction_is_preserved_and_applied(tmp_path,monkeypatch):
    import subscription_pipeline as pipeline
    from notice_contracts import Evidence,Rule,RuleSet,NoticeKey
    repo=NoticeRepository(tmp_path/'correction.db')
    candidate={'rule_id':'pay-1','route':'무순위','unit_scope':'39 14~17층',
               'evidence_id':'e1','original_quote':'납부 금액 74,82600원',
               'observed_value_won':7_482_600,'proposed_value_won':74_826_000,
               'total_payment_won':748_260_000,'verified_price_won':748_260_000,
               'proof':'회차 반복 및 총액 일치'}
    rules=RuleSet(NoticeKey('청약','notice'),'v',[
        Rule('pay-1','청약','무순위','전체','payment_amount','=',74_826_000,'원',['e1'],unit_scope='39 14~17층')],
        {'e1':Evidence('doc',3,'납부 금액 74,82600원')})
    monkeypatch.setattr(pipeline,'propose_payment_amount_corrections',lambda *_:[candidate])
    monkeypatch.setattr(pipeline,'review_payment_amount_correction',lambda *_:{'approved':True,'reason':'회차와 총액 대조 승인'})

    reviews=pipeline.review_source_corrections(rules,[{'LTTOT_TOP_AMOUNT':'74826'}],'v',repo)

    assert reviews[0]['status']=='approved'
    assert rules.rules[0].value==74_826_000
    assert rules.rules[0].correction['original_value_won']==74_826_000
    assert rules.rules[0].correction['original_quote']=='납부 금액 74,82600원'
    assert repo.get_record('source_correction_review',pipeline.fingerprint(['v','payment-amount-typo-v1',candidate]))['approved'] is True


def _setup_review_loop(tmp_path, monkeypatch):
    import subscription_pipeline as pipeline
    from notice_contracts import RuleSet, ValidationReport
    repo=NoticeRepository(tmp_path/'loop.db')
    key=NoticeKey('청약홈','loop')
    bundle=NoticeBundle(key,'v1',[],status='fetched',facts={'notice_id':'loop'})
    repo.save_bundle(bundle)
    monkeypatch.setattr(pipeline,'verified_documents',lambda *_:([],RuleSet(key,'v1',[])))
    monkeypatch.setattr(pipeline,'fetch_house_types',lambda *_:[])
    monkeypatch.setattr(pipeline,'review_source_corrections',lambda *_:[])
    monkeypatch.setattr(pipeline,'validate_rules',lambda *a,**k:ValidationReport(True))
    monkeypatch.setattr(pipeline,'build_subscription_facts',lambda *a,**k:{'core_status':'verified','evidence':{},'evidence_ids':[]})
    monkeypatch.setattr(pipeline,'build_cash_scenarios',lambda *_:[])
    monkeypatch.setattr(pipeline,'fetch_market_context',lambda *_:{'status':'needs_source'})
    monkeypatch.setattr(pipeline,'build_location_context',lambda *_:{'status':'needs_source'})
    monkeypatch.setattr(pipeline,'expert_report',lambda *_:{'status':'needs_source'})
    return pipeline,repo,key


def test_rejection_is_sent_to_judgment_agent_then_published(tmp_path,monkeypatch):
    pipeline,repo,key=_setup_review_loop(tmp_path,monkeypatch)
    calls=[]
    def draft(*args,feedback=None,previous_draft=None,**kwargs):
        calls.append((feedback,previous_draft))
        return {'summary':f'초안 {len(calls)}','publishable':True}
    def review(draft,bundle,**kwargs):
        identity={k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')}
        return {**identity,'approved':len(calls)==2,'issues':[] if len(calls)==2 else ['추천 대상의 조건을 구체화하세요.']}
    monkeypatch.setattr(pipeline,'draft_analysis',draft)
    monkeypatch.setattr(pipeline,'review_draft',review)
    outcome=pipeline.prepare_analysis(key,repo)
    assert outcome['status']=='published' and outcome['review_attempts']==2
    assert calls[0] == ([],None)
    assert calls[1][0]==['추천 대상의 조건을 구체화하세요.']
    assert calls[1][1]['summary']=='초안 1'
    assert repo.get_published(key)['summary']=='초안 2'
    assert len(repo.analysis_history(key))==2


def test_three_rejections_hold_and_persist_reader_facing_reason(tmp_path,monkeypatch):
    pipeline,repo,key=_setup_review_loop(tmp_path,monkeypatch)
    feedbacks=[]
    def draft(*args,feedback=None,previous_draft=None,**kwargs):
        feedbacks.append(feedback)
        return {'summary':'초안','publishable':True}
    def review(draft,bundle,**kwargs):
        identity={k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')}
        return {**identity,'approved':False,'issues':['추천 대상의 조건을 구체화하세요.']}
    monkeypatch.setattr(pipeline,'draft_analysis',draft)
    monkeypatch.setattr(pipeline,'review_draft',review)
    outcome=pipeline.prepare_analysis(key,repo)
    assert outcome['status']=='held' and outcome['review_attempts']==3
    assert len(feedbacks)==3 and feedbacks[1]==feedbacks[2]==['추천 대상의 조건을 구체화하세요.']
    assert outcome['issues']==['추천 대상과 조건을 명확하게 정리하지 못했습니다.']
    assert repo.get_published(key) is None
    assert repo.current_list()[0]['status']=='held'
    assert pipeline.prepare_analysis(key,repo)['cache_hit'] is True
    assert len(feedbacks)==3


def test_interrupted_redraft_resumes_with_previous_review(tmp_path,monkeypatch):
    import pytest
    pipeline,repo,key=_setup_review_loop(tmp_path,monkeypatch)
    calls=[]
    def draft(*args,feedback=None,previous_draft=None,**kwargs):
        calls.append((feedback,previous_draft))
        if len(calls)==2:
            raise ConnectionError('일시 오류')
        return {'summary':f'초안 {len(calls)}','publishable':True}
    def review(draft,bundle,**kwargs):
        identity={k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')}
        return {**identity,'approved':len(calls)>2,'issues':[] if len(calls)>2 else ['시세 근거 보완']}
    monkeypatch.setattr(pipeline,'draft_analysis',draft)
    monkeypatch.setattr(pipeline,'review_draft',review)
    with pytest.raises(pipeline.SubscriptionProcessingError):
        pipeline.prepare_analysis(key,repo)
    outcome=pipeline.prepare_analysis(key,repo)
    assert outcome['status']=='published' and outcome['review_attempts']==2
    assert calls[2][0]==['시세 근거 보완']
    assert calls[2][1]['summary']=='초안 1'


def _approve_everything(pipeline, monkeypatch):
    drafts=[]
    def draft(*args,**kwargs):
        drafts.append(1)
        return {'summary':f'초안 {len(drafts)}','publishable':True,
                'contexts':{'market':args[2],'location':args[3]}}
    def review(draft,bundle,**kwargs):
        return {**{k:draft[k] for k in ('analysis_id','key','bundle_version','evidence_version','policy_version')},
                'approved':True,'issues':[]}
    monkeypatch.setattr(pipeline,'draft_analysis',draft)
    monkeypatch.setattr(pipeline,'review_draft',review)
    return drafts


def test_blocked_lookup_does_not_replace_a_good_analysis(tmp_path,monkeypatch):
    pipeline,repo,key=_setup_review_loop(tmp_path,monkeypatch)
    drafts=_approve_everything(pipeline,monkeypatch)
    monkeypatch.setattr(pipeline,'build_location_context',lambda *_:{'status':'verified','checked_at':'2026-12-31'})
    assert pipeline.prepare_analysis(key,repo)['status']=='published'
    good=repo.get_published(key)['analysis_id']
    monkeypatch.setattr(pipeline,'build_location_context',lambda *_:{'status':'needs_source','reason':'입지 서비스 연결 실패'})
    kept=pipeline.prepare_analysis(key,repo)
    assert kept['status']=='published' and kept['analysis_id']==good and '입지' in kept['issues'][0]
    assert repo.get_published(key)['analysis_id']==good and len(drafts)==1


def test_approved_analysis_comes_back_when_its_material_returns(tmp_path,monkeypatch):
    pipeline,repo,key=_setup_review_loop(tmp_path,monkeypatch)
    drafts=_approve_everything(pipeline,monkeypatch)
    good={'status':'verified','checked_at':'2026-12-31'}
    monkeypatch.setattr(pipeline,'build_location_context',lambda *_:good)
    first=pipeline.prepare_analysis(key,repo)['analysis_id']
    # 조회는 됐지만 내용이 달라 다른 분석이 공개된 뒤, 처음 자료가 돌아온 경우입니다.
    monkeypatch.setattr(pipeline,'build_location_context',lambda *_:{**good,'places':{'학교':1}})
    second=pipeline.prepare_analysis(key,repo)['analysis_id']
    assert second!=first and repo.get_published(key)['analysis_id']==second
    monkeypatch.setattr(pipeline,'build_location_context',lambda *_:good)
    assert pipeline.prepare_analysis(key,repo)['status']=='published'
    assert repo.get_published(key)['analysis_id']==first and len(drafts)==2
