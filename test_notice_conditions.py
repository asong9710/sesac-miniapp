import json
from threading import Barrier

from notice_contracts import NoticeBundle, NoticeKey
import notice_conditions


def test_extract_rules_keeps_only_exact_quotes_as_candidates(monkeypatch):
    bundle = NoticeBundle(NoticeKey("sample", "a"), "v1", [])
    document = {"sha256": "v1", "source_url": "https://example.org/a.pdf",
                "pages": [{"pdf_page": 17, "printed_page": 15, "text": "월평균 소득은 300만원 이하"}],
                "chunks": [{"kind": "paragraph", "text": "월평균 소득은 300만원 이하", "sources": [{"pdf_page": 17}]}]}
    payload = {"rules": [{"field": "monthly_income", "operator": "<=", "value": 3000000,
                          "unit": "원/월", "route": "일반", "target_group": "1인",
                          "quote": "월평균 소득은 300만원 이하", "pdf_page": 17},
                         {"field": "assets", "operator": "<=", "value": 1,
                          "unit": "원", "route": "일반", "target_group": "1인",
                          "quote": "이 문구는 원문에 없음", "pdf_page": 17}]}

    def chat(_messages, **_kwargs):
        return {"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]}

    monkeypatch.setattr(notice_conditions, "chat", chat)

    rules = notice_conditions.extract_rules(bundle, [document])

    assert len(rules.rules) == 1
    assert rules.rules[0].state == "candidate"
    assert rules.rules[0].evidence_ids[0] in rules.evidence
    assert rules.evidence[rules.rules[0].evidence_ids[0]].pdf_page == 17


def test_failed_model_batch_returns_review_issue_instead_of_crashing(monkeypatch):
    bundle = NoticeBundle(NoticeKey('청약홈', 'invalid-json'), 'v1', [])
    quote = '분양가 8억원 이하'
    document = {'sha256': 'v1', 'source_url': 'https://example.org/a.pdf',
                'pages': [{'pdf_page': 1, 'text': quote}],
                'chunks': [{'kind': 'paragraph', 'text': quote, 'sources': [{'pdf_page': 1}]}]}
    monkeypatch.setattr(notice_conditions, 'chat', lambda *_a, **_k: {'choices': [{'message': {'content': '응답 형식 오류'}}]})

    rules = notice_conditions.extract_rules(bundle, [document])
    report = notice_conditions.validate_rules(rules, [document])

    assert rules.issues and 'ValueError' in rules.issues[0]
    assert '응답에서 JSON 객체를 찾지 못했습니다' in rules.issues[0]
    assert report.passed is False
    assert report.issues == rules.issues


def test_model_response_missing_rules_retries_with_explicit_empty_rules_contract(monkeypatch):
    bundle = NoticeBundle(NoticeKey('청약홈', 'missing-rules-key'), 'missing-rules-v1', [])
    quote = '신청자격 확인'
    document = {'sha256':'missing-rules-v1','pages':[{'pdf_page':2,'text':quote}],
                'chunks':[{'kind':'paragraph','text':quote,'sources':[{'pdf_page':2}]}]}
    calls=[]
    def chat(messages, **_kwargs):
        calls.append(messages[0]['content'])
        if len(calls)==1:
            return {'choices':[{'message':{'content':'{"message":"없음"}'}}]}
        return {'choices':[{'message':{'content':'{"rules":[]}'}}]}
    monkeypatch.setattr(notice_conditions,'chat',chat)

    rules=notice_conditions.extract_rules(bundle,[document])

    assert rules.issues == []
    assert len(calls)==2
    assert '규칙이 없더라도' in calls[1]


def test_standard_applyhome_restriction_summary_replaces_conflicting_llm_rule(monkeypatch):
    bundle=NoticeBundle(NoticeKey('청약홈','summary-overrides-llm'),'summary-override-v1',[])
    page1=('재당첨제한 전매제한 거주의무기간 분양가상한제\n'
           '10년 3년 없음 미적용')
    page5='당첨자로 선정 시 재당첨 제한 10년이 적용됩니다.'
    document={'sha256':'summary-override-v1','pages':[
        {'pdf_page':1,'text':page1},{'pdf_page':5,'text':page5}],
        'chunks':[{'kind':'table','text':page1,'sources':[{'pdf_page':1}]},
                  {'kind':'paragraph','text':page5,'sources':[{'pdf_page':5}]}]}
    monkeypatch.setattr(notice_conditions,'chat',lambda *_a,**_k:{'choices':[{'message':{'content':json.dumps({'rules':[
        {'field':'rewinning_restriction','operator':'=','value':'10년','unit':'년',
         'quote':page5,'pdf_page':5}]})}}]})

    rules=notice_conditions.extract_rules(bundle,[document])
    selected=[rule for rule in rules.rules if rule.field=='rewinning_restriction']

    assert len(selected)==1
    assert rules.evidence[selected[0].evidence_ids[0]].pdf_page==1


def test_applyhome_region_priority_summary_verifies_general_eligibility(monkeypatch):
    bundle=NoticeBundle(NoticeKey('청약홈','region-summary'),'region-summary-v1',[])
    page=('주택유형 해당지역 기타지역 규제지역여부 민영 '
          '서울특별시 2년 이상 계속 거주자 (2024.12.24. 이전부터 계속 거주) '
          '서울특별시 2년 미만 거주자 및 경기도 및 인천광역시 거주자 투기과열지구/청약과열지역')
    doc={'sha256':'region-summary-v1','pages':[{'pdf_page':1,'text':page}],
         'chunks':[{'kind':'table','text':page,'sources':[{'pdf_page':1}]}]}
    monkeypatch.setattr(notice_conditions,'chat',lambda *_a,**_k:{'choices':[{'message':{'content':'{"rules":[]}'}}]})

    rules=notice_conditions.extract_rules(bundle,[doc])
    report=notice_conditions.validate_rules(rules,[doc],required_fields={'eligibility'})

    eligible=next(rule for rule in rules.rules if rule.field=='eligibility')
    assert eligible.state=='verified'
    assert '서울특별시 2년 이상 계속 거주자' in eligible.value
    assert report.passed


def test_llm_quote_cannot_cross_reference_a_page_from_another_batch(monkeypatch):
    bundle=NoticeBundle(NoticeKey('청약홈','batch-page-scope'),'batch-page-scope-v1',[])
    first='신청 자격은 해당 지역 거주자입니다.'
    second='무주택 세대구성원 기준입니다.'
    document={'sha256':'batch-page-scope-v1','pages':[
        {'pdf_page':1,'text':first},{'pdf_page':2,'text':second}],
        'chunks':[{'kind':'paragraph','text':first,'sources':[{'pdf_page':1}]},
                  {'kind':'paragraph','text':second,'sources':[{'pdf_page':2}]}]}
    monkeypatch.setattr(notice_conditions,'BATCH_PAGE_LIMIT',1)
    def chat(messages,**_kwargs):
        pages=json.loads(messages[1]['content'])
        if list(pages)==['1']:
            return {'choices':[{'message':{'content':json.dumps({'rules':[{
                'field':'eligibility','operator':'=','value':'무주택','unit':'',
                'quote':second,'pdf_page':2}]})}}]}
        return {'choices':[{'message':{'content':'{"rules":[]}'}}]}
    monkeypatch.setattr(notice_conditions,'chat',chat)

    rules=notice_conditions.extract_rules(bundle,[document])

    assert rules.rules==[]


def test_required_fields_can_pass_with_unverified_optional_conditions_reported_as_warnings():
    from notice_contracts import Rule,RuleSet,Evidence
    doc={'sha256':'core-v','pages':[{'pdf_page':1,'text':'청약 자격은 서울 거주자입니다.'}]}
    rules=RuleSet(NoticeKey('청약홈','core-warning'),'core-v',[
        Rule('core','청약홈','일반','전체','eligibility','=','서울 거주자','',['e1']),
        Rule('optional','청약홈','일반','전체','loan_regulation','=','해당없음','',['e2'])],
        {'e1':Evidence('core-v',1,'청약 자격은 서울 거주자입니다.'),
         'e2':Evidence('core-v',1,'청약 자격은 서울 거주자입니다.')},
        ['원문 조건 응답 4번 묶음 확인 필요 (ValueError)'])

    report=notice_conditions.validate_rules(rules,[doc],required_fields={'eligibility'})

    assert report.passed is True
    assert report.missing_fields==[]
    assert any('대출 규제' in issue for issue in report.issues)
    assert any('4번 묶음' in issue for issue in report.issues)


def test_verified_authoritative_required_field_can_override_bad_duplicate_candidate():
    from notice_contracts import Rule,Evidence,RuleSet
    text='지역 우선순위: 서울 2년 이상 거주자'
    doc={'sha256':'authoritative-v','pages':[{'pdf_page':1,'text':text}]}
    rules=RuleSet(NoticeKey('청약홈','authoritative'),'authoritative-v',[
        Rule('verified','청약홈','공통','지역 우선순위','eligibility','=',text,'',['e1']),
        Rule('bad','청약홈','일반','전체','eligibility','=','전국 누구나','',['e2'])],
        {'e1':Evidence('authoritative-v',1,text),'e2':Evidence('authoritative-v',1,text)})

    report=notice_conditions.validate_rules(rules,[doc],required_fields={'eligibility'})

    assert report.passed
    assert any('신청 자격' in issue for issue in report.issues)


def test_generic_unit_scope_does_not_need_to_appear_in_quote():
    from notice_contracts import Rule,Evidence,RuleSet
    quote='입주자모집공고일 현재 서울특별시에 거주하는 신청자'
    doc={'sha256':'generic-scope-v','pages':[{'pdf_page':1,'text':quote}]}
    rule=Rule('general-eligibility','청약홈','일반','전체','eligibility','=','서울특별시에 거주하는 신청자','',
              ['e1'],unit_scope='전체')
    rules=RuleSet(NoticeKey('청약홈','generic-scope'),'generic-scope-v',[rule],
                  {'e1':Evidence('generic-scope-v',1,quote)})

    report=notice_conditions.validate_rules(rules,[doc],required_fields={'eligibility'})

    assert report.passed
    assert rule.state=='verified'


def test_successful_rule_batches_are_reused_after_partial_failure(monkeypatch):
    from collections import Counter
    bundle = NoticeBundle(NoticeKey('청약홈', 'partial-batch'), 'unique-v1', [])
    docs_text = {1: '공급금액 표 계약금 중도금 1쪽', 2: '공급금액 표 계약금 중도금 2쪽'}
    document = {'sha256': 'partial-v1', 'source_url': 'https://example.org/a.pdf',
                'pages': [{'pdf_page': page, 'text': text} for page, text in docs_text.items()],
                'chunks': [{'kind': 'table', 'text': text, 'sources': [{'pdf_page': page}]}
                           for page, text in docs_text.items()]}
    calls = Counter()
    def chat(messages, **kwargs):
        source = json.loads(messages[-1]['content'])
        page = int(next(iter(source)))
        calls[page] += 1
        if page == 2 and calls[page] <= 2:
            return {'choices': [{'message': {'content': '잘못된 응답'}}]}
        return {'choices': [{'message': {'content': '{"rules": []}'}}]}
    monkeypatch.setattr(notice_conditions, 'chat', chat)

    first = notice_conditions.extract_rules(bundle, [document])
    second = notice_conditions.extract_rules(bundle, [document])

    assert first.issues
    assert second.issues == []
    assert calls[1] == 1
    assert calls[2] == 3


def test_extract_rules_deterministically_reads_first_page_restriction_summary(monkeypatch):
    bundle = NoticeBundle(NoticeKey("applyhome", "summary"), "v1", [])
    page = ("※ 본 주택은 비규제지역 기준으로 공급합니다. (단, 전매제한은 투기과열지구 기준 적용)\n"
            "재당첨제한 전매제한 거주의무기간 분양가상한제\n"
            "없음 최초당첨자발표일(2025.05.12.)로부터 3년 없음 미적용")
    document = {"sha256": "v1", "source_url": "https://example.org/a.pdf",
                "pages": [{"pdf_page": 1, "text": page}],
                "chunks": [{"kind": "table", "text": page, "sources": [{"pdf_page": 1}]}]}
    monkeypatch.setattr(notice_conditions, "chat", lambda *_a, **_k: {
        "choices": [{"message": {"content": '{"rules": []}'}}]})

    rules = notice_conditions.extract_rules(bundle, [document])
    report = notice_conditions.validate_rules(rules, [document], required_fields={
        "resale_restriction", "residence_obligation", "rewinning_restriction"})

    assert report.passed
    by_field = {rule.field: rule for rule in rules.rules}
    assert by_field["resale_restriction"].effective_period == "최초당첨자발표일(2025.05.12.)로부터 3년"
    assert by_field["resale_restriction"].value == "최초당첨자발표일(2025.05.12.)로부터 3년"
    assert all(rules.evidence[rule.evidence_ids[0]].pdf_page == 1 for rule in rules.rules)


def test_validate_rules_rejects_missing_or_unverified_evidence():
    bundle = NoticeBundle(NoticeKey("sample", "a"), "v1", [])
    document = {"sha256": "v1", "pages": [{"pdf_page": 4, "text": "보증금 0원"}], "chunks": []}

    report = notice_conditions.validate_rules(notice_conditions.RuleSet(bundle.key, "v1", []), [document])

    assert report.passed is False
    assert "검증할 규칙이 없습니다." in report.issues


def test_validate_rules_does_not_approve_a_number_absent_from_quote():
    from notice_contracts import Evidence, Rule, RuleSet
    bundle = NoticeBundle(NoticeKey("sample", "a"), "v1", [])
    rule = Rule("r1", "sample", "일반", "1인", "monthly_income", "<=", 4_000_000,
                "원/월", evidence_ids=["e1"])
    evidence = Evidence("v1", 17, "월평균 소득은 300만원 이하")
    document = {"sha256": "v1", "pages": [{"pdf_page": 17, "text": evidence.quote}], "chunks": []}

    report = notice_conditions.validate_rules(RuleSet(bundle.key, "v1", [rule], {"e1": evidence}), [document])

    assert report.passed is False
    assert rule.state == "conflict"


def test_extract_rules_accepts_json_surrounded_by_markdown_fence_and_explanation(monkeypatch):
    bundle = NoticeBundle(NoticeKey("sample", "a"), "v1", [])
    quote = "신청자는 무주택 세대구성원이어야 합니다."
    document = {"sha256": "v1", "source_url": "", "pages": [{"pdf_page": 2, "text": quote}],
                "chunks": [{"kind": "paragraph", "text": quote,
                            "sources": [{"pdf_page": 2}]}]}
    payload = {"rules": [{"field": "homeless", "operator": "required", "value": None,
                          "unit": "", "route": "일반", "target_group": "신청자", "quote": quote,
                          "pdf_page": 2}]}

    monkeypatch.setattr(notice_conditions, "chat", lambda *_a, **_k: {
        "choices": [{"message": {"content": "아래 JSON입니다.\n```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"}}]
    })

    rules = notice_conditions.extract_rules(bundle, [document])

    assert len(rules.rules) == 1


def test_candidate_selection_keeps_later_pages_when_early_pages_have_many_chunks():
    document = {"sha256": "v1", "source_url": "", "chunks": []}
    for page in range(1, 67):
        count = 90 if page == 1 else 1
        for number in range(count):
            document["chunks"].append({"text": f"페이지 {page} 자격 소득 기준 {number}",
                                       "sources": [{"pdf_page": page}]})

    candidates = notice_conditions._candidates([document])

    assert len(candidates) == 155
    assert any(candidate["pdf_page"] == 66 for candidate in candidates)


def test_extract_rules_sends_long_documents_in_page_batches(monkeypatch):
    bundle = NoticeBundle(NoticeKey("sample", "batch-a"), "batch-v1", [])
    document = {"sha256": "batch-v1", "source_url": "", "pages": [], "chunks": [
        {"text": f"페이지 {page} 자격 기준", "sources": [{"pdf_page": page}]}
        for page in range(1, 21)
    ]}
    calls = []

    def chat(messages, **_kwargs):
        calls.append(json.loads(messages[1]["content"]))
        return {"choices": [{"message": {"content": '{"rules": []}'}}]}

    monkeypatch.setattr(notice_conditions, "chat", chat)

    rules = notice_conditions.extract_rules(bundle, [document])

    assert rules.rules == []
    assert [len(batch) for batch in calls] == [18, 2]


def test_extract_rules_sends_full_relevant_page_context_for_split_table_cells(monkeypatch):
    bundle=NoticeBundle(NoticeKey('sample','split-table'),'split-v1',[])
    document={'sha256':'split-v1','source_url':'https://example.org/notice.pdf',
              'pages':[{'pdf_page':8,'text':'전매 제한 없음\n세부 납부액 500만원'}],
              'chunks':[{'kind':'paragraph','text':'전매 제한 없음','sources':[{'pdf_page':8}]},
                        {'kind':'paragraph','text':'세부 납부액 500만원','sources':[{'pdf_page':8}]}]}
    seen=[]
    monkeypatch.setattr(notice_conditions,'chat',lambda messages,**kwargs:(seen.append(messages[1]['content']) or {'choices':[{'message':{'content':'{"rules":[]}'}}]}))
    notice_conditions.extract_rules(bundle,[document])
    assert '세부 납부액 500만원' in seen[0]


def test_extract_rules_runs_batches_concurrently_and_keeps_all_results(monkeypatch):
    bundle = NoticeBundle(NoticeKey("sample", "parallel-a"), "parallel-v1", [])
    document = {"sha256": "parallel-v1", "source_url": "", "pages": [], "chunks": [
        {"text": f"페이지 {page} 자격 기준", "sources": [{"pdf_page": page}]}
        for page in range(1, 38)
    ]}
    barrier = Barrier(3, timeout=2)
    received_pages = []

    def chat(messages, **_kwargs):
        batch = json.loads(messages[1]["content"])
        received_pages.extend(map(int, batch))
        barrier.wait()
        return {"choices": [{"message": {"content": '{"rules": []}'}}]}

    monkeypatch.setattr(notice_conditions, "chat", chat)

    rules = notice_conditions.extract_rules(bundle, [document])

    assert rules.rules == []
    assert sorted(received_pages) == list(range(1, 38))


def test_extract_rules_reuses_cached_result_for_same_notice_version(monkeypatch):
    bundle = NoticeBundle(NoticeKey("sample", "cache-a"), "cache-v1", [])
    quote = "신청자는 무주택 세대구성원이어야 합니다."
    document = {"sha256": "cache-v1", "source_url": "", "pages": [{"pdf_page": 2, "text": quote}],
                "chunks": [{"text": quote, "sources": [{"pdf_page": 2}]}]}
    calls = []
    payload = {"rules": [{"field": "homeless", "operator": "required", "value": None,
                          "unit": "", "route": "일반", "target_group": "신청자",
                          "quote": quote, "pdf_page": 2}]}

    def chat(_messages, **_kwargs):
        calls.append(1)
        return {"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]}

    monkeypatch.setattr(notice_conditions, "chat", chat)

    first = notice_conditions.extract_rules(bundle, [document])
    second = notice_conditions.extract_rules(bundle, [document])

    assert len(first.rules) == len(second.rules) == 1
    assert len(calls) == 1


def test_extract_rules_cache_key_changes_when_schema_version_changes(monkeypatch):
    bundle=NoticeBundle(NoticeKey('sample','schema-cache'),'schema-v1',[])
    quote='신청자는 무주택 세대구성원이어야 합니다.'
    document={'sha256':'schema-v1','source_url':'','pages':[{'pdf_page':1,'text':quote}],
              'chunks':[{'text':quote,'sources':[{'pdf_page':1}]}]}
    calls=[]
    monkeypatch.setattr(notice_conditions,'chat',lambda *_a,**_k:(calls.append(1) or {'choices':[{'message':{'content':'{"rules":[]}'}}]}))
    notice_conditions.SCHEMA_VERSION='schema-a'
    notice_conditions.extract_rules(bundle,[document])
    notice_conditions.SCHEMA_VERSION='schema-b'
    notice_conditions.extract_rules(bundle,[document])
    assert len(calls)==2


def test_validate_rules_understands_korean_amount_lists_and_required_rules():
    from notice_contracts import Evidence, Rule, RuleSet

    bundle = NoticeBundle(NoticeKey("sample", "a"), "v1", [])
    rules = [
        Rule("amount", "sample", "특별", "신청자", "real_estate_value", "<=", 331_000_000,
             "원", evidence_ids=["e1"]),
        Rule("area", "sample", "일반", "신청자", "supply_area", "in", ["천안시", "충청남도"],
             "", evidence_ids=["e2"]),
        Rule("required", "sample", "일반", "세대", "household_status", "required", None,
             "", evidence_ids=["e3"]),
    ]
    quotes = ["부동산가액 3억 3,100만원 이하인 분", "천안시에 거주하거나 충청남도에 거주하는 분",
              "무주택 세대구성원이어야 합니다."]
    evidence = {f"e{index}": Evidence("v1", index, quote)
                for index, quote in enumerate(quotes, start=1)}
    document = {"sha256": "v1", "pages": [{"pdf_page": index, "text": quote}
                                          for index, quote in enumerate(quotes, start=1)]}

    report = notice_conditions.validate_rules(RuleSet(bundle.key, "v1", rules, evidence), [document])

    assert report.passed is True
    assert all(rule.state == "verified" for rule in rules)


def test_required_field_coverage_blocks_partial_verification():
    from notice_contracts import RuleSet, Rule, Evidence, NoticeKey
    rules = RuleSet(NoticeKey('청약홈','coverage'), 'v', [Rule('r','청약홈','일반','전체','price','=',100,'원',['e'])], {'e': Evidence('v',1,'가격 100원')})
    report = notice_conditions.validate_rules(rules, [{'sha256':'v','pages':[{'pdf_page':1,'text':'가격 100원'}]}], required_fields=['price','resale_restriction'])
    assert not report.passed
    assert report.missing_fields == ['resale_restriction']


def test_official_api_backed_field_can_be_excluded_from_pdf_rule_validation():
    from notice_contracts import RuleSet, Rule, Evidence
    key=NoticeKey('청약','api-price')
    rules=RuleSet(key,'v',[
        Rule('price','청약','일반','84A','price','=','미확인','',['p'],state='candidate'),
        Rule('eligibility','청약','일반','전체','eligibility','required',None,'',['e'])],
        {'p':Evidence('v',1,'84A 가격은 청약홈 주택형 자료 확인'),'e':Evidence('v',2,'신청 자격은 공고문 확인')})
    docs=[{'sha256':'v','pages':[{'pdf_page':1,'text':'84A 가격은 청약홈 주택형 자료 확인'},
                                  {'pdf_page':2,'text':'신청 자격은 공고문 확인'}]}]
    report=notice_conditions.validate_rules(rules,docs,excluded_fields={'price'})
    assert report.passed
    assert rules.rules[0].state=='candidate'


def test_validation_issue_identifies_field_and_failure_reason():
    from notice_contracts import RuleSet, Rule, Evidence
    rule=Rule('opaque-id','청약','일반','전체','payment_amount','=',100,'원',['e'],reference_date='2099-01-01')
    rs=RuleSet(NoticeKey('청약','a'),'v',[rule],{'e':Evidence('v',1,'계약금 100원')})
    report=notice_conditions.validate_rules(rs,[{'sha256':'v','pages':[{'pdf_page':1,'text':'계약금 100원'}]}])
    assert any(issue.startswith('납부 금액: 납부일 인용 불일치') for issue in report.issues)
    assert any('2099-01-01' in issue and '계약금 100원' in issue for issue in report.issues)


def test_candidates_do_not_drop_after_eightieth_page():
    doc = {'sha256':'long','chunks':[{'text':f'소득 {i}', 'sources':[{'pdf_page':i}]} for i in range(1,101)]}
    assert len(notice_conditions._candidates([doc])) == 100


def test_whitespace_only_quote_difference_retains_exact_source_span(monkeypatch):
    bundle=NoticeBundle(NoticeKey('한국부동산원 청약홈','spaces'),'space-v',[])
    doc={'sha256':'space-v','source_url':'','pages':[{'pdf_page':1,'text':'가격 500,000,000원\n계약금'}], 'chunks':[{'text':'가격 500,000,000원\n계약금','sources':[{'pdf_page':1}]}]}
    monkeypatch.setattr(notice_conditions,'chat',lambda *a,**k:{'choices':[{'message':{'content':json.dumps({'rules':[{'field':'price','operator':'=','value':500000000,'unit':'원','quote':'가격500,000,000원','pdf_page':1,'unit_scope':'84A'}]})}}]})
    rules=notice_conditions.extract_rules(bundle,[doc])
    assert len(rules.rules)==1
    assert list(rules.evidence.values())[0].quote=='가격 500,000,000원'


def test_layout_payment_table_is_extracted_without_llm_and_verified(monkeypatch):
    bundle=NoticeBundle(NoticeKey('청약홈','applyhome-payment-layout'),'layout-v1',[])
    header=('■ 공급 금액 및 납부일정\n'
            '약식 표기 동(라인) 층 해당세대수 대지비 건축비 공급금액 계약시 계약 후 30일이내 '
            '1회(10%) 2회(10%) 3회(10%) 4회(10%) 5회(10%) 6회(10%) 입주지정일\n'
            '36G 104동 3호 1층 1 236,243,700 302,756,300 539,000,000 20,000,000 33,900,000 '
            '53,900,000 53,900,000 53,900,000 53,900,000 53,900,000 53,900,000 161,700,000\n'
            '59A 104동 4호 2층 2 411,125,400 526,874,600 938,000,000 20,000,000 73,800,000 '
            '93,800,000 93,800,000 93,800,000 93,800,000 93,800,000 93,800,000 281,400,000')
    layout=('■ 공급 금액 및 납부일정\n'
            '약식       동(라인)       층       해당세대수       대지비       건축비       공급금액       계약시       계약 후 30일이내       1회(10%)       2회(10%)       3회(10%)       4회(10%)       5회(10%)       6회(10%)       입주지정일\n'
            '표기       2027.06.25.       2027.10.25.       2028.02.25.       2028.06.26.       2028.10.25.       2029.02.26.\n'
            '36G  104동 3호  1층  1  236,243,700  302,756,300  539,000,000  20,000,000  33,900,000  53,900,000  53,900,000  53,900,000  53,900,000  53,900,000  53,900,000  161,700,000\n'
            '59A  104동 4호  2층  2  411,125,400  526,874,600  938,000,000  20,000,000  73,800,000  93,800,000  93,800,000  93,800,000  93,800,000  93,800,000  93,800,000  281,400,000')
    table=[
        ['약식 표기 (타입)','동(라인)','층','해당세대수','대지비','건축비','공급금액','계약시','계약 후 30일이내',
         '1회(10%)','2회(10%)','3회(10%)','4회(10%)','5회(10%)','6회(10%)','입주지정일',''],
        [None,None,None,None,None,None,None,None,None,'2027.06.25.','2027.10.25.','2028.02.25.',
         '2028.06.26.','2028.10.25.','2029.02.26.',None],
        ['36G','104동','3호','1층','1','236,243,700','302,756,300','539,000,000','20,000,000',
         '33,900,000','53,900,000','53,900,000','53,900,000','53,900,000','53,900,000','53,900,000','161,700,000'],
        ['59A','104동','4호','2층','2','411,125,400','526,874,600','938,000,000','20,000,000',
         '73,800,000','93,800,000','93,800,000','93,800,000','93,800,000','93,800,000','93,800,000','281,400,000'],
    ]
    page={'pdf_page':8,'text':header,'layout_text':layout,'layout_tables':[table]}
    other_page='계약금 납부 일정과 보증서 번호 보증금액 99,000원'
    doc={'sha256':'layout-v1','source_url':'https://example.org/notice.pdf#page=8','pages':[page,
         {'pdf_page':9,'text':other_page}],
         'chunks':[{'kind':'table','text':header,'sources':[{'pdf_page':8}]},
                   {'kind':'paragraph','text':other_page,'sources':[{'pdf_page':9}]}]}
    monkeypatch.setattr(notice_conditions,'chat',lambda *_a,**_k:{'choices':[{'message':{'content':json.dumps({'rules':[
        {'field':'payment_amount','operator':'=','value':99000,'unit':'원','quote':other_page,'pdf_page':9},
        {'field':'payment_date','operator':'=','value':'보증기간','unit':'','quote':other_page,'pdf_page':9}]})}}]})

    rules=notice_conditions.extract_rules(bundle,[doc])
    report=notice_conditions.validate_rules(rules,[doc],required_fields={'payment_amount'})
    by_scope={}
    for rule in rules.rules:
        by_scope.setdefault(rule.unit_scope,[]).append(rule)

    assert report.passed
    assert set(by_scope)=={'36G 1층','59A 2층'}
    assert len(rules.rules)==20
    assert not any(rule.field in {'payment_amount','payment_date'} and rules.evidence[rule.evidence_ids[0]].pdf_page==9
                   for rule in rules.rules)
    for scope,items in by_scope.items():
        total=next(rule.value for rule in items if rule.field=='price')
        payments=[rule.value for rule in items if rule.field=='payment_amount']
        assert len(payments)==9
        assert sum(payments)==total
        assert all(rules.evidence[rule.evidence_ids[0]].pdf_page==8 for rule in items)


def test_payment_date_not_in_quote_cannot_be_verified():
    from notice_contracts import RuleSet,Rule,Evidence
    rule=Rule('r','청약','일반','전체','payment_amount','=',100,'원',['e'],reference_date='2099-01-01')
    rs=RuleSet(NoticeKey('청약','a'),'v',[rule],{'e':Evidence('v',1,'계약금 100원')})
    report=notice_conditions.validate_rules(rs,[{'sha256':'v','pages':[{'pdf_page':1,'text':'계약금 100원'}]}])
    assert not report.passed


def test_missing_payment_value_has_actionable_reason():
    from notice_contracts import RuleSet,Rule,Evidence
    rule=Rule('r','청약','일반','전체','payment_amount','=',None,'원',['e'])
    rs=RuleSet(NoticeKey('청약','a'),'v',[rule],{'e':Evidence('v',1,'306호 31.290 46.035')})
    report=notice_conditions.validate_rules(rs,[{'sha256':'v','pages':[{'pdf_page':1,'text':'306호 31.290 46.035'}]}])
    assert any('납부표에서 원 단위 금액을 확인하지 못함' in issue for issue in report.issues)


def test_review_approved_correction_can_pass_while_original_quote_is_preserved():
    from notice_contracts import RuleSet,Rule,Evidence
    quote='39 14~17층 중도금 74,82600원'
    rule=Rule('r','청약','무순위','전체','payment_amount','=',74_826_000,'원',['e'],unit_scope='39 14~17층',
              correction={'status':'approved','approved_value_won':74_826_000,'original_quote':quote,'evidence_id':'e'})
    rs=RuleSet(NoticeKey('청약','a'),'v',[rule],{'e':Evidence('doc',3,quote)})

    report=notice_conditions.validate_rules(rs,[{'sha256':'doc','pages':[{'pdf_page':3,'text':quote}]}])

    assert report.passed
    assert rule.state=='verified'
    assert rs.evidence['e'].quote==quote


def test_cash_only_payment_table_uses_merged_type_cells_and_checks_amounts():
    from notice_contracts import RuleSet
    bundle=NoticeBundle(NoticeKey('청약홈','cash-only'),'v',[])
    header=[['약식 표기 (타입)','동구분 (라인)','층 구분','해당 세대수','공급금액',None,None,'계약금(10%)',None,'잔금(90%)'],
            [None,None,None,None,'대지비','건축비','계','계약시','계약일로부터 30일이내','입주지정일']]
    rows=[['54','101동 2호','14층','1','330,870,000','476,130,000','807,000,000','10,000,000','70,700,000','726,300,000'],
          ['58A','101동 1호','2층','1','342,350,000','492,650,000','835,000,000','10,000,000','73,500,000','751,500,000'],
          [None,'101동 1호','3층','1','344,810,000','496,190,000','841,000,000','10,000,000','74,100,000','756,900,000'],
          ['', '101동 1호','4층','1','346,860,000','499,140,000','846,000,000','10,000,000','74,600,000','761,400,000']]
    doc={'sha256':'cash','pages':[{'pdf_page':7,'text':'공급금액 표','layout_text':'공급금액 표 계약금 잔금', 'cash_only_tables':[header+rows]}]}
    rules,evidence,parsed,issues=notice_conditions._payment_schedule_rules(bundle,doc)
    report=notice_conditions.validate_rules(RuleSet(bundle.key,'v',rules,evidence,issues),[doc],required_fields={'payment_amount'})
    assert report.passed and len(parsed)==3 and len(rules)==12
    assert {row['unit_scope'] for row in parsed}=={'54 14층','58A 2층','58A 3층'}
    assert all(sum(row['payments'])==row['price'] for row in parsed)
    assert [r.effective_period for r in rules if r.unit_scope=='54 14층' and r.field=='payment_amount']==['계약 시','계약일로부터 30일 이내','입주 지정일']


def test_three_installment_rows_preserve_previous_page_type_and_dates():
    from notice_contracts import RuleSet
    bundle=NoticeBundle(NoticeKey('청약홈','three-installments'),'v',[])
    row={'page':9,'line':4,'table_id':'applyhome-payment-schedule:geometry:0',
         'quote':'6~10층 | 1,970,694,000 | 450,306,000 | 2,421,000,000 | 484,200,000 | 484,200,000 | 484,200,000 | 484,200,000 | 484,200,000',
         'unit_scope':'59B 6~10층','price':2421000000,'payments':[484200000]*5,
         'dates':['2027-05-11','2027-07-13','2027-10-13'],
         'periods':['계약 시','','','','입주 지정일'],
         'reference_dates':[None,'2027-05-11','2027-07-13','2027-10-13',None],
         'scope_page':8,'scope_quote':'59B','scope_bbox':[1,2,3,4],'bbox':[1,2,3,4]}
    doc={'sha256':'geometry','pages':[{'pdf_page':8,'text':'주택형 59B'},
         {'pdf_page':9,'text':'납부금 원문','layout_text':'계약금 중도금 잔금','three_installment_rows':[row]}]}
    rules,evidence,_,issues=notice_conditions._payment_schedule_rules(bundle,doc)
    report=notice_conditions.validate_rules(RuleSet(bundle.key,'v',rules,evidence,issues),[doc],required_fields={'payment_amount'})
    assert report.passed and len(rules)==6
    assert [r.reference_date for r in rules if r.field=='payment_amount']==[None,'2027-05-11','2027-07-13','2027-10-13',None]
    assert next(iter(evidence.values())).scope_page==8
    doc['pages'][0]['text']='다른 주택형'
    report=notice_conditions.validate_rules(RuleSet(bundle.key,'v',rules,evidence,issues),[doc],required_fields={'payment_amount'})
    assert not report.passed


def test_payment_column_period_reads_unspaced_timing():
    # 열 이름에 띄어쓰기 없이 적힌 납부 시기도 읽습니다(동작 보라매역, 청계 노르웨이숲).
    from notice_conditions import _column_period
    assert _column_period('잔금(90%) 계약일로부터30일이내') == '계약일로부터 30일 이내'
    assert _column_period('계약금(10%) 1차 계약시') == '계약 시'
    assert _column_period('계약금(10%) 계약체결시') == '계약 시'
    assert _column_period('잔금(90%) 입주시') == '입주 지정일'
    assert _column_period('잔금(90%) 계') == ''


def test_balance_due_is_taken_from_notice_sentence_when_column_has_none():
    # 열 이름에 시기가 없으면 공고문 문장에서 잔금 기한을 찾습니다(영등포자이 디그니티).
    from notice_conditions import _balance_due_from_text
    move_in = {'pages': [{'text': '계약금 10%, 잔금 90%로 나누어 납부하며, 잔금 90%는 실입주일 또는 키불출일 중 빠른 날짜에 입금하시기 바랍니다.'}]}
    assert _balance_due_from_text(move_in)[0] == '입주 지정일'
    days = {'pages': [{'text': '준공이 완료된 단지로 중도금은 없으며, 계약일로부터 30일 이내 잔금을 모두 납부하여야 합니다.'}]}
    assert _balance_due_from_text(days)[0] == '계약일로부터 30일 이내'
    assert _balance_due_from_text({'pages': [{'text': '잔금 납부계좌는 별도 안내합니다.'}]}) == (None, None)


def test_summary_box_reads_price_cap_too():
    # 단지 주요정보 상자의 분양가상한제도 표로 읽습니다(진위역 서희스타힐스: 미적용).
    from notice_conditions import _summary_box_rows
    table = [['재당첨제한', '전매제한', '거주의무기간', '분양가상한제', '택지유형'],
             ['없음', '6개월', '없음', '미적용', '민간택지']]
    page = {'pdf_page': 1, 'summary_tables': [table],
            'text': '재당첨제한 전매제한 거주의무기간 분양가상한제 택지유형\n없음 6개월 없음 미적용 민간택지'}
    found = {row['field']: row['value'] for row in _summary_box_rows({'pages': [page]})}
    assert found['price_cap'] == '미적용' and found['resale_restriction'] == '6개월'
