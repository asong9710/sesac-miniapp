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
