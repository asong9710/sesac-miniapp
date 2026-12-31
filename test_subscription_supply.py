from subscription_supply import route_selection, supply_selection, scope_allowed


def models():
    return [
        {'HOUSE_TY': '054.0800 ', 'SUPLY_HSHLDCO': 1, 'SPSPLY_HSHLDCO': 0},
        {'HOUSE_TY': '058.9300A', 'SUPLY_HSHLDCO': 3, 'SPSPLY_HSHLDCO': 9},
        {'HOUSE_TY': '059.6200B', 'SUPLY_HSHLDCO': 4, 'SPSPLY_HSHLDCO': 7},
        {'HOUSE_TY': '059.1600C', 'SUPLY_HSHLDCO': 6, 'SPSPLY_HSHLDCO': 5},
    ]


def test_special_and_general_counts_are_distinct():
    rows = models()
    special = supply_selection(rows, 'special')
    general = supply_selection(rows, 'general')
    assert special['total'] == 21 and len(special['items']) == 3
    assert general['total'] == 14 and len(general['items']) == 4
    assert scope_allowed('58A 2층', special, rows)
    assert not scope_allowed('54 14층', special, rows)
    assert scope_allowed('054.0800', general, rows)


def test_newlywed_town_shows_its_units_on_the_rank_schedule():
    rows = [{'HOUSE_TY': '055.0000A', 'SUPLY_HSHLDCO': 0, 'SPSPLY_HSHLDCO': 215}]
    general, special = {'kind': 'general'}, {'kind': 'special'}
    assert route_selection(rows, general, [general])['total'] == 215
    # 특별공급 일정이 따로 있거나 일반공급이 있으면 섞지 않습니다.
    assert route_selection(rows, general, [special, general])['items'] == []
    assert route_selection([{**rows[0], 'SUPLY_HSHLDCO': 3}], general, [general])['total'] == 3


def test_unknown_or_ambiguous_type_never_invents_eligibility():
    rows = [{'HOUSE_TY': '058.9300A', 'SPSPLY_HSHLDCO': None, 'SUPLY_HSHLDCO': 1},
            {'HOUSE_TY': '058.9200A', 'SPSPLY_HSHLDCO': 1, 'SUPLY_HSHLDCO': 2}]
    selection = supply_selection(rows, 'special')
    assert selection['total'] is None and not selection['complete']
    assert not scope_allowed('58A 2층', selection, rows)


def test_residual_uses_official_supply_and_zero_is_not_unknown():
    selection = supply_selection([{'HOUSE_TY': '59', 'SUPLY_HSHLDCO': 0}], 'residual')
    assert selection['complete'] and selection['total'] == 0 and selection['items'] == []


def test_real_notice_supply_totals_match_published_table():
    rows = [
        {'HOUSE_TY': '054.0800', 'SUPLY_HSHLDCO': 1, 'SPSPLY_HSHLDCO': 0},
        {'HOUSE_TY': '055.1600', 'SUPLY_HSHLDCO': 1, 'SPSPLY_HSHLDCO': 0},
        {'HOUSE_TY': '058.9300A', 'SUPLY_HSHLDCO': 3, 'SPSPLY_HSHLDCO': 9},
        {'HOUSE_TY': '058.8300B', 'SUPLY_HSHLDCO': 1, 'SPSPLY_HSHLDCO': 0},
        {'HOUSE_TY': '058.5000C', 'SUPLY_HSHLDCO': 1, 'SPSPLY_HSHLDCO': 0},
        {'HOUSE_TY': '059.6300A', 'SUPLY_HSHLDCO': 1, 'SPSPLY_HSHLDCO': 0},
        {'HOUSE_TY': '059.6200B', 'SUPLY_HSHLDCO': 4, 'SPSPLY_HSHLDCO': 7},
        {'HOUSE_TY': '059.1600C', 'SUPLY_HSHLDCO': 6, 'SPSPLY_HSHLDCO': 5},
    ]
    special, general = supply_selection(rows, 'special'), supply_selection(rows, 'general')
    assert (special['total'], len(special['items'])) == (21, 3)
    assert (general['total'], len(general['items'])) == (18, 8)
    assert not scope_allowed('54 14층', special, rows)
    assert scope_allowed('54 14층', general, rows)
