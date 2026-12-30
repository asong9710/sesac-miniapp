"""막힌 공고를 아는 유형으로 가르는지 확인합니다. 저장소나 청약홈은 부르지 않습니다."""
from diagnose_subscriptions import classify, render


def report(**changes):
    base = {'name': '단지', 'receipt': '1', 'status': 'needs_source', 'pages': 10,
            'payment_rows': 5, 'summary_tables': 1, 'summary_rows': 3, 'issues': [],
            'missing': [], 'plans': {}, 'bad_plans': [], 'regulations': {},
            'empty_regulations': [], 'special_status': None, 'error': None}
    return {**base, **changes}


def labels(item):
    return [label for label, _ in classify(item)]


def test_published_notice_is_not_blocked():
    assert classify(report(status='published')) == []
    # 특별공급 분석을 아직 안 돌린 것은 막힌 것이 아닙니다.
    assert classify(report(status='published', special_status='not_run')) == []


def test_known_types_are_named():
    assert labels(report(status='superseded')) == ['자료 버전 경합']
    assert labels(report(payment_rows=0, missing=['payment_amount'])) == ['납부표를 못 찾음']
    assert labels(report(bad_plans=[('전체', ['가격·납부금 합계 대조'])])) == ['주택형 가격과 회차 합이 다름']
    assert labels(report(empty_regulations=['resale_restriction'])) == ['규제 값이 비어 있음']
    assert labels(report(issues=['전매 제한: 원문 인용 확인 실패'])) == ['원문 인용이 안 맞음']
    assert labels(report(status='published', special_status='held')) == ['특별공급 검토 보류']


def test_several_types_are_all_listed():
    found = labels(report(payment_rows=0, missing=['payment_amount'],
                          empty_regulations=['residence_obligation']))
    assert found == ['납부표를 못 찾음', '규제 값이 비어 있음']


def test_unknown_block_is_called_a_new_type():
    assert labels(report(missing=['eligibility'])) == ['새 유형']


def test_render_names_the_apartment_and_the_hint():
    text = render(report(name='진위역 서희스타힐스', status='superseded'), detail=False)
    assert '진위역 서희스타힐스' in text
    assert '자료 버전 경합' in text
    assert '다시 돌리면' in text
