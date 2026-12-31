"""분양 청약 목록 카드(E4)의 달력 칩·분양가·세대수·별점 표시를 확인합니다."""
from datetime import date
from subscription_view import calendar_chip, card_calendar, card_price, card_units, card_stars, notice_card, split_name


def test_calendar_counts_days_before_start_and_marks_open_application():
    assert card_calendar({'start': '2027-01-05', 'end': '2027-01-06'}, date(2026, 12, 30)) == \
        {'month': '1월', 'day': '5', 'label': 'D-6', 'hot': False}
    open_now = card_calendar({'start': '2026-12-21', 'end': '2027-01-04'}, date(2026, 12, 30))
    # 이미 열린 접수는 시작일이 아니라 마감일을 보여 줍니다.
    assert open_now == {'month': '1월', 'day': '4', 'label': '마감 D-5', 'hot': False}
    assert card_calendar({'start': '2026-12-21'}, date(2026, 12, 30))['label'] == '접수 중'
    last = card_calendar({'start': '2026-12-21', 'end': '2026-12-30'}, date(2026, 12, 30))
    assert last['label'] == '오늘 마감' and last['hot']
    assert card_calendar({'start': None}, date(2026, 12, 30))['label'] == '일정 확인'


def test_price_range_uses_lowest_and_highest_top_price():
    items = [{'price': 244760}, {'price': 480780}, {'price': None}]
    assert card_price(items) == '24억 4,760만~48억 780만'
    assert card_price([{'price': None}]) == '확인 필요'


def test_units_show_route_count():
    assert card_units('1순위', {'complete': True, 'total': 1801}) == '1순위 1,801세대'
    assert card_units('1순위', {'complete': False}) == '1순위 세대수 확인 필요'


def test_supply_kind_leaves_the_name_but_numbering_stays():
    assert split_name('안산신길2 A-1블록 신혼희망타운(공공분양)(본청약)') == ('안산신길2 A-1블록 신혼희망타운', '공공분양 · 본청약')
    assert split_name('진위역 서희스타힐스 더 파크뷰(조합원 취소분)') == ('진위역 서희스타힐스 더 파크뷰', '조합원 취소분')
    assert split_name('청계 노르웨이숲(15차)') == ('청계 노르웨이숲(15차)', '')


def test_fifth_star_is_drawn_larger_only_for_full_score():
    assert 'sub-s5' in card_stars(5)
    assert 'sub-s5' not in card_stars(4) and card_stars(4).startswith('★★★★<i>★')


def test_card_without_rating_shows_no_stars():
    html = notice_card('공고', '서울 · 1순위 4세대', '위치 자료 없음', {'month': '1월', 'day': '5', 'label': 'D-6', 'hot': False},
                       '분석 준비 중', None, '확인 필요', ('unk', '시세 자료 없음'))
    assert '별점 없음' in html and '★' not in html and "class='unk'>시세 자료 없음" in html


def test_report_helpers_shorten_unit_names_and_group_sizes():
    from subscription_view import unit_label, price_table, place_bars, payment_rows
    assert unit_label('059.9800A') == '59A' and unit_label('114.9200A') == '114A' and unit_label('84A') == '84A'
    row = lambda scope, price, median, deals: {'comparison': {'unit_scope': scope}, 'supply_price_won': price,
                                               'median_price_won': median, 'transactions': [{}] * deals}
    table = price_table([row('059.9800A', 2447600000, 4800000000, 7), row('059.9900B', 2457800000, 4800000000, 7),
                         row('084.9800A', 3467900000, None, 1)])
    # 같은 크기는 한 줄로 묶어 비싼 쪽으로 견주고, 거래가 모자란 크기는 차이를 적지 않습니다.
    assert table.count('<tr>') == 3 and '<small>A·B</small>' in table and '23억 4,220만 낮음' in table
    assert '24억 5,780만' in table and '24억 4,760만' not in table and '비교할 자료 부족' in table
    assert '비교할 수 있는 면적은 모두 거래 중간값보다 낮아요' in table
    assert '3건' in price_table([row('114.9700B', 1, 2, 3)]) and '참고만' in price_table([row('114.9700B', 1, 2, 3)])
    assert '203m' in place_bars({'편의점': ['GS25', 203], '학교': ['초등학교', 317]})
    rows = payment_rows({'payments': [{'amount_won': 1, 'due_from': '2027-01-30', 'due_to': '2027-02-13'},
                                      {'amount_won': 1, 'date': '2027-05-11'}, {'amount_won': 1, 'due_description': '입주 지정일'}]})
    assert [r['회차'] for r in rows] == ['계약금', '중도금 1회', '잔금'] and rows[0]['언제'] == '2027. 1. 30. ~ 2027. 2. 13.'


def test_balance_read_first_is_not_shown_as_the_deposit():
    from subscription_view import payment_rows, payment_table
    unit = {'price_won': 466000000, 'payments': [
        {'amount_won': 139800000, 'due_description': '입주예정월 기준', 'due_from': '2027-02-01', 'due_to': '2027-02-28'},
        {'amount_won': 10000000, 'days_after_contract': 0, 'due_from': '2027-02-04', 'due_to': '2027-02-06'},
        {'amount_won': 36600000, 'days_after_contract': 30, 'due_from': '2027-02-04', 'due_to': '2027-03-08'},
        {'amount_won': 279600000, 'date': '2027-02-27'}]}
    rows = payment_rows(unit)
    assert [(r['회차'], r['금액']) for r in rows] == [('계약금', '1,000만 원'), ('중도금 1회', '2억 7,960만 원'),
                                                 ('중도금 2회', '3,660만 원'), ('잔금', '1억 3,980만 원')]
    assert payment_table(unit, rows).index('1,000만') < payment_table(unit, rows).index('1억 3,980만')
    unit['payments'].pop()
    assert [r['회차'] for r in payment_rows(unit)] == ['계약금', '계약금 나머지', '잔금']


def test_common_result_period_and_payment_table():
    from subscription_view import result_markup, card_period, payment_table, payment_rows
    assert 'u-stars' in result_markup(4, '고민해볼 만함') and '고민해볼 만함' in result_markup(4, '고민해볼 만함')
    assert '별점 없음' in result_markup(None, '분석 준비 중')
    assert card_period('2027-01-04 ~ 2027-01-04') == '1월 4일'
    assert card_period('2027-01-04 ~ 2027-01-06') == '1월 4일 ~ 6일'
    assert card_period('2027-01-30 ~ 2027-02-02') == '1월 30일 ~ 2월 2일'
    assert card_period('일정 확인 필요') == '일정 확인 필요'
    unit = {'payments': [{'amount_won': 460000000, 'date': '2027-05-11'}, {'amount_won': 460000000, 'date': '2027-12-01'}]}
    table = payment_table(unit, payment_rows(unit))
    assert 'class="sum"' in table and '9억 2,000만' in table
    unknown = {'payments': [{'amount_won': None, 'date': '2027-05-11'}, {'amount_won': 1, 'date': '2027-12-01'}]}
    assert 'class="sum"' not in payment_table(unknown, payment_rows(unknown))


def test_card_puts_kicker_above_name():
    html = notice_card('디에이치 반포124', '서울 · 특별공급 930세대', '구반포역 205m', {'month': '1월', 'day': '4', 'label': 'D-5', 'hot': False},
                       '고민해볼 만함', 4, '24억', ('lo', '22억 낮음'))
    assert html.index('특별공급 930세대') < html.index('디에이치 반포124') < html.index('구반포역 205m') and 'u-result' in html
    assert "<dd class='lo'>22억 낮음</dd>" in html and '✓' not in html


def test_card_cells_keep_a_place_for_unknown_values():
    from subscription_view import card_cells
    html = card_cells([('보증금', None), ('월세', '12만 원')])
    assert "<dd class='unk'>공고문 확인</dd>" in html and '<dd>12만 원</dd>' in html


def test_place_bars_keep_name_bar_and_distance_apart():
    from subscription_view import place_bars
    html = place_bars({'학교': ['초등학교', 317], '편의점': ['GS25', 203]})
    assert html.index('GS25') < html.index('초등학교') and '짧을수록 가까워요' in html
    assert '</span><p><i' in html and '</p><b>203m</b>' in html


def test_source_quotes_with_bars_become_one_table():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_string("""
from subscription_view import source_tables
source_tables([(('2층 | 1,000 | 200', 8), {'fields': {'가격'}, 'scopes': ['59A 2층']}),
               (('3층 | 1,100 | 210', 8), {'fields': {'가격'}, 'scopes': ['59A 3층', '59B 3층', '80A 3층']})])
""").run()
    assert not app.exception and app.markdown[0].value.endswith('표 2줄')
    html = ' '.join(str(element.proto.body) for element in app.get('html'))
    assert html.count('<table') == 1 and '|' not in html and '59A 3층, 59B 3층 외 1곳' in html


def test_calendar_chip_names_the_date_and_state():
    def chip(label, month='1월', day='4', hot=False):
        return calendar_chip(dict(month=month, day=day, label=label, hot=hot))
    assert chip('D-4') == '<div class="sub-cal"><b>1월 4일</b><em>시작 D-4</em></div>'
    assert chip('마감 D-90').startswith('<div class="sub-cal open">')
    assert chip('오늘 마감', hot=True).startswith('<div class="sub-cal hot">')
    assert chip('마감됨').startswith('<div class="sub-cal off">')
    assert chip('일정 확인', month='', day='?') == '<div class="sub-cal off"><b>날짜 없음</b><em>일정 확인</em></div>'
