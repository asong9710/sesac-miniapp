"""분양 청약 목록 카드(E4)의 달력 칩·분양가·세대수·별점 표시를 확인합니다."""
from datetime import date
from subscription_view import card_calendar, card_price, card_units, card_stars, notice_card


def test_calendar_counts_days_before_start_and_marks_open_application():
    assert card_calendar({'start': '2027-01-05', 'end': '2027-01-06'}, date(2026, 12, 30)) == \
        {'month': '1월', 'day': '5', 'label': 'D-6', 'live': False}
    open_now = card_calendar({'start': '2026-12-21', 'end': '2027-01-04'}, date(2026, 12, 30))
    assert open_now['label'] == '접수 중' and open_now['live']
    assert card_calendar({'start': '2026-12-21', 'end': '2026-12-30'}, date(2026, 12, 30))['label'] == '오늘 마감'
    assert card_calendar({'start': None}, date(2026, 12, 30))['label'] == '일정 확인'


def test_price_range_uses_lowest_and_highest_top_price():
    items = [{'price': 244760}, {'price': 480780}, {'price': None}]
    assert card_price(items) == '24억 4,760만 ~ 48억 780만'
    assert card_price([{'price': None}]) == '확인 필요'


def test_units_show_route_count_and_whole_notice():
    models = [{'SUPLY_HSHLDCO': '10', 'SPSPLY_HSHLDCO': '5'}, {'SUPLY_HSHLDCO': '8', 'SPSPLY_HSHLDCO': '16'}]
    assert card_units('1순위', {'complete': True, 'total': 18}, models) == '1순위 18 · 전체 39세대'
    assert card_units('1순위', {'complete': False}, []) == '1순위 확인 필요'
    assert card_units('1순위', {'complete': True, 'total': 4}, []) == '1순위 4세대'


def test_fifth_star_is_drawn_larger_only_for_full_score():
    assert 'sub-s5' in card_stars(5)
    assert 'sub-s5' not in card_stars(4) and card_stars(4).startswith('★★★★<i>★')


def test_card_without_rating_shows_no_stars():
    html = notice_card('공고', '서울', {'month': '1월', 'day': '5', 'label': 'D-6', 'live': False},
                       '분석 준비 중', None, '확인 필요', '1순위 확인 필요', '분석 준비 중', 'grey', '')
    assert '별점 없음' in html and '★' not in html


def test_report_helpers_shorten_unit_names_and_draw_bars():
    from subscription_view import unit_label, price_bars, place_bars, payment_rows
    assert unit_label('059.9800A') == '59A' and unit_label('114.9200A') == '114A' and unit_label('84A') == '84A'
    bars = price_bars([{'comparison': {'unit_scope': '059.9800A'}, 'supply_price_won': 2447600000, 'median_price_won': 4800000000},
                       {'comparison': {'unit_scope': '084.9800A'}, 'supply_price_won': 3467900000, 'median_price_won': None}])
    assert '59A' in bars and bars.count('class="md"') == 1 and '24억 4,760만' in bars
    assert '203m' in place_bars({'편의점': ['GS25', 203], '학교': ['초등학교', 317]})
    rows = payment_rows({'payments': [{'amount_won': 1, 'due_from': '2027-01-30', 'due_to': '2027-02-13'},
                                      {'amount_won': 1, 'date': '2027-05-11'}, {'amount_won': 1, 'due_description': '입주 지정일'}]})
    assert [r['회차'] for r in rows] == ['계약금', '중도금 1회', '잔금'] and rows[0]['언제'] == '2027. 1. 30. ~ 2027. 2. 13.'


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
    html = notice_card('디에이치 반포124', '서울 · 접수 1월 4일', {'month': '1월', 'day': '4', 'label': 'D-5', 'live': False},
                       '고민해볼 만함', 4, '24억', '특별공급 930', '분석 공개', 'ok', '', '특별공급 · 10개 주택형')
    assert html.index('특별공급 · 10개 주택형') < html.index('디에이치 반포124') and 'u-result' in html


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
