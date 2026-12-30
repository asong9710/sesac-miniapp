import importlib.util
from datetime import date


def test_cards_reapply_today_filter_and_share_region_date_labels():
    assert importlib.util.find_spec('subscription_view')
    from subscription_view import visible_cards
    # 접수 기간이 오늘과 겹치면 남깁니다. 어제 시작해 내일 끝나는 접수도 오늘 할 수
    # 있으므로, 시작일만 보고 거르면 지금 신청 가능한 공고가 빠집니다.
    notice={'notice_id':'1','name':'단지','region':'서울','routes':[
        {'kind':'special','label':'특별공급','start':'2026-12-28','end':'2026-12-30'},
        {'kind':'general','label':'일반공급','start':'2026-12-29','end':'2026-12-30'},
        {'kind':'general','label':'지난 접수','start':'2026-12-20','end':'2026-12-28'}]}
    cards=visible_cards([notice],date(2026,12,29))
    assert [card['route']['label'] for card in cards]==['특별공급','일반공급']
    assert cards[0]['region']=='서울'
    assert cards[0]['period']=='2026-12-28 ~ 2026-12-30'
    assert cards[1]['period']=='2026-12-29 ~ 2026-12-30'


def test_validation_hold_details_name_missing_fields_and_evidence_issues():
    assert importlib.util.find_spec('subscription_view')
    from subscription_view import validation_hold_details
    outcome={
        'status':'needs_review',
        'missing_fields':['payment_amount','loan_regulation'],
        'issues':['price: 원문 근거 또는 기준값을 확인할 수 없습니다.'],
    }
    details=validation_hold_details(outcome)
    assert details == [
        '필수 정보 확인 필요: 납부 금액, 대출 규제',
        '가격: 원문 근거 또는 기준값을 확인할 수 없습니다.',
    ]


def test_source_hold_details_translate_machine_field_names():
    from subscription_view import validation_hold_details
    outcome={'status':'needs_source','missing_fields':['residence_obligation'],
             'issues':['residence_obligation']}
    assert validation_hold_details(outcome)==['필수 정보 확인 필요: 거주 의무']


def test_official_api_citation_shows_source_and_checked_date_without_pdf_page():
    from subscription_view import citation_line
    evidence={'source_type':'official_api','provider':'청약홈 분양정보 API',
              'checked_at':'2026-12-29','quote':'투기과열지구: 비해당'}
    assert citation_line(evidence)=='청약홈 분양정보 API · 확인일 2026-12-29 · 투기과열지구: 비해당'
