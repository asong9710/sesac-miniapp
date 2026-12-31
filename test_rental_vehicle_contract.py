from rental_vehicle_contract import validate_vehicle_scope


def source(text):
    return [{'sha256': 's', 'pages': [{'pdf_page': 8, 'text': text}]}]


def contract(label, reason=''):
    return {
        'questions': [{'id': 'car', 'kind': 'number', 'label': label, 'reason': reason}],
        'calculations': [{'id': 'car_value', 'op': 'input', 'question': 'car', 'unit': '원'}],
        'conditions': [{'id': 'car_limit', 'question': 'car'}],
    }


def test_separate_vehicle_cap_must_not_sum_multiple_cars():
    docs = source('자동차가액 기준 별도 적용. 해당 세대가 2대 이상의 자동차를 소유한 경우 각각의 자동차가액 중 높은 차량가액을 기준으로 함.')
    issues = validate_vehicle_scope(contract('세대구성원 자동차가액 합계(원)'), docs)
    assert issues and '합계' in issues[0]


def test_max_vehicle_value_with_original_unit_and_scope_passes():
    docs = source('자동차가액 기준 별도 적용. 해당 세대가 2대 이상의 자동차를 소유한 경우 각각의 자동차가액 중 높은 차량가액을 기준으로 함.')
    assert not validate_vehicle_scope(contract('세대 내 가장 높은 자동차가액(원)', '차량이 여러 대면 그중 최고액을 입력합니다.'), docs)


def test_no_inference_without_explicit_source_max_rule():
    docs = source('해당 세대가 보유한 모든 자동차의 가액을 합하여 총자산가액에 포함합니다.')
    assert not validate_vehicle_scope(contract('세대 자동차가액 합계(원)'), docs)
