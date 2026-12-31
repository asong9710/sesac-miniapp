"""분양 상세 요약 탭: 결론 문장과 한눈에 보기 표가 저장된 자료만으로 맞게 나오는지 검사합니다."""
from datetime import date

from subscription_summary import compare_groups, gap_label, overview_table, question_markup, station_label, summary_markup, summary_sentences, with_notice_rules

TODAY = date(2026, 12, 30)


def pair(scope, price, median, deals, label='같은 법정동'):
    return {'comparison': {'unit_scope': scope, 'districts': ['홍은동']}, 'supply_price_won': price,
            'median_price_won': median, 'transactions': [{}] * deals, 'scope_label': label}


def sample():
    facts = {'address': '서울특별시 서대문구 홍은동 322-1 일원', 'move_in': '202905',
             'supply_totals': {'special': 42, 'general': 35},
             'regulation': {'overheated': 'Y', 'adjustment': 'Y', 'price_cap_sources': {
                 'api': {'value': False}, 'document': {'value': False}, 'conflict': False}},
             'housing_types': [{'type': '059.9569A', 'special_units': 16, 'price_won': 996000000},
                               {'type': '073.0879C', 'special_units': 1, 'price_won': 1156000000},
                               {'type': '084.9768E', 'special_units': 12, 'price_won': 1297000000}],
             'unit_plans': [{'amount_status': 'verified', 'price_won': 967000000, 'payments': [
                 {'amount_won': 20000000, 'days_after_contract': 0}, {'amount_won': 76700000, 'days_after_contract': 30},
                 {'amount_won': 870300000}]}]}
    contexts = {'market': {'unit_comparisons': [
        pair('059.9569A', 996000000, 1355000000, 24, '인접 법정동(응암동)'),
        pair('073.0879C', 1156000000, None, 1), pair('084.9768E', 1297000000, 710000000, 3)]},
        'location': {'places': {'공원': ['소공원', 258], '버스정류장': ['백련사', 161], '전철역': ['먼 역', 1500]}}}
    return facts, contexts


def test_sentences_split_sizes_by_market_and_name_the_basis():
    facts, contexts = sample()
    found = summary_sentences(facts, contexts, today=TODAY)
    html = question_markup(facts, contexts)
    for text in ('<b>주택형마다 달라요</b>',
                 '<b>59㎡</b>는 분양가가 이웃 동네 비슷한 집의 최근 거래 중간값(13억 5,500만 원)보다 3억 5,900만 원 낮아요.',
                 '반대로 <b>84㎡</b>는 분양가가 홍은동 비슷한 집 거래 3건의 중간값(7억 1,000만 원)보다 5억 8,700만 원 높아요.',
                 '73㎡는 비교할 자료가 부족해요.', '<b>계약할 때 2,000만 원, 나머지는 30일 안에</b>', '계약금은 분양가의 10%예요.'):
        assert text in html, text
    assert '16세대로 가장 많은 59A를' in found['fit'][1] and '전철역' not in ' '.join(found['fit'])
    assert '홍은동의 기존 아파트' in found['other'][0] and '73㎡는 비교할 거래가 3건도' in found['other'][1]


def test_missing_data_is_said_and_never_guessed():
    found = summary_sentences({}, {}, today=TODAY)
    assert found == {'fit': [], 'other': []} and summary_markup(found) == ''
    html = question_markup({}, {})
    assert '아직 알 수 없어요' in html and '계약금은 공고문에서 확인' in html
    assert '아직 확인하지 못했어요' in html and '제한은 공고문에서 확인' in html
    assert gap_label({}) == ('unk', '시세 자료 없음') and station_label({}) == '위치 자료 없음'
    table = overview_table({})
    assert table.count('<th') == 8 and table.count('공고문에서 확인') == 8


def test_card_gap_names_direction_size_and_missing_data():
    low = pair('059.98A', 2457800000, 4800000000, 7)
    assert gap_label({'unit_comparisons': [low]}) == ('lo', '23억 4,220만 낮음')
    assert gap_label({'unit_comparisons': [low, pair('084.9A', 1, None, 1)]}) == ('lo', '59㎡만 23억 4,220만 낮음')
    assert gap_label({'unit_comparisons': [low, pair('059.97B', 1, None, 1)]}) == ('lo', '일부 23억 4,220만 낮음')
    high = pair('084.9A', 900000000, 600000000, 5)
    assert gap_label({'unit_comparisons': [low, high]}) == ('', '주택형마다 다름')
    # 이 공급 유형에 물량이 없는 주택형의 비교는 섞지 않습니다.
    assert gap_label({'unit_comparisons': [low, high]}, {'items': [{'type': '084.9A'}]}) == ('hi', '3억 높음')
    assert gap_label({'unit_comparisons': [pair('084.9A', 1, None, 2)]}) == ('unk', '비교할 거래 부족')


def test_answers_round_large_gaps_and_list_places_and_rules():
    facts, contexts = sample()
    contexts['market']['unit_comparisons'] = [pair('059.98A', 2457800000, 4800000000, 7), pair('130.96A', 4807800000, 9600000000, 25)]
    contexts['location']['places'] = {'전철역': ['구반포역', 205], '학교': ['서울반포초등학교', 317], '편의점': ['GS25', 203]}
    facts['verified_rules'] = [{'field': 'resale_restriction', 'value': '3년'}]
    html = question_markup(facts, contexts)
    for text in ('<b class=lo>비슷한 집 시세보다 약 23억~48억 원 낮아요</b>', '7건뿐인 주택형', '<b>구반포역 205m, 서울반포초등학교 317m</b>',
                 '편의점 203m', '<b>전매 제한 3년</b>', '재당첨 제한 · 거주 의무: 공고문에서 확인'):
        assert text in html, text
    assert station_label(contexts['location']) == '구반포역 205m'
    assert station_label({'places': {'학교': ['초등학교', 100]}}) == '역 1km 안에 없음'


def test_most_units_are_not_recommended_when_priced_above_market():
    facts, contexts = sample()
    facts['housing_types'][2]['special_units'] = 90
    assert not any('가장 많은' in line for line in summary_sentences(facts, contexts, today=TODAY)['fit'])


def test_unknown_price_is_not_called_too_few_deals():
    groups = compare_groups({'unit_comparisons': [pair('059.1A', None, 710000000, 5)]})
    assert groups['unknown'] == [{'label': '59A', 'few': False}]


def test_table_has_eight_cells_with_deposit_and_regulation():
    facts, _ = sample()
    table = overview_table(facts)
    for text in ('이번 분양 <b>77세대</b>', '특별공급 <b>42세대</b> · 일반공급 35세대', '2029년 5월', '전용 59·73·84㎡', '특별공급 3개 타입',
                 '9억 9,600만 ~ 12억 9,700만 원', '분양가의 10%', '계약 때 2,000만 원, 나머지는 30일 안에',
                 '투기과열지구 · 조정대상지역', '분양가상한제 미적용', '전매 제한 · 재당첨 제한 · 거주 의무'):
        assert text in table, text
    assert table.count('<tr>') == 4 and table.count('<th') == 8


def test_balance_listed_first_is_never_called_the_deposit():
    plan = lambda *payments: {'unit_plans': [{'amount_status': 'verified', 'price_won': 825000000, 'payments': list(payments)}]}
    balance, deposit = {'amount_won': 742500000, 'due_kind': 'move_in_month'}, {'amount_won': 82500000, 'days_after_contract': 0}
    table = overview_table(plan(balance, deposit))
    assert '분양가의 10%' in table and '계약 때 8,250만 원' in table
    assert '%' not in overview_table(plan(balance, {'amount_won': 82500000}))
    assert '%' not in overview_table(plan({**balance, 'days_after_contract': 0}, {'amount_won': 82500000}))


def test_table_shows_read_restrictions_and_hides_conflicts():
    facts, _ = sample()
    facts['verified_rules'] = [{'field': 'resale_restriction', 'value': '3년'},
                               {'field': 'residence_obligation', 'value': '없음'}, {'field': 'residence_obligation', 'value': '2년'},
                               {'field': 'rewinning_restriction', 'value': '최초 당첨자 발표일(2027.01.13)로부터 10년'}]
    facts['regulation']['price_cap_sources']['conflict'] = True
    table = overview_table(facts)
    assert '전매 제한 3년 · 재당첨 제한 당첨 발표일부터 10년' in table
    assert '<small>분양가상한제 · 거주 의무</small>' in table


def test_special_table_borrows_only_notice_wide_rules():
    base = {'verified_rules': [{'field': 'resale_restriction', 'value': '3년', 'unit_scope': '전체'},
                               {'field': 'residence_obligation', 'value': '없음', 'unit_scope': '084.9768E'},
                               {'field': 'rewinning_restriction', 'value': '10년', 'unit_scope': ''}]}
    own = {'verified_rules': [{'field': 'rewinning_restriction', 'value': '7년'}]}
    table = overview_table(with_notice_rules(own, base))
    assert '전매 제한 3년 · 재당첨 제한 7년' in table and '거주 의무</small>' in table and '10년' not in table


def test_leftover_units_are_not_called_general_supply():
    table = overview_table({'supply_totals': {'general': 10}}, {'items': []}, '무순위')
    assert '무순위 <b>10세대</b>' in table and '일반공급' not in table


def test_selection_limits_types_to_the_chosen_supply_route():
    facts, contexts = sample()
    chosen = {'items': [{'type': '084.9768E', 'count': 4, 'price': 129700}], 'unknown': []}
    table = overview_table(facts, chosen, '1순위')
    assert '전용 84㎡' in table and '1순위 1개 타입' in table and '<b>12억 9,700만 원</b>' in table


def test_notice_text_is_escaped():
    facts, contexts = sample()
    facts['address'] = '<img src=x>'
    contexts['market']['unit_comparisons'][0]['comparison']['districts'] = ['<script>']
    assert '<img' not in overview_table(facts)
    contexts['location']['places']['학교'] = ['<script>', 10]
    assert '<script' not in summary_markup(summary_sentences(facts, contexts, today=TODAY)) + question_markup(facts, contexts)
