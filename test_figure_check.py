from figure_check import correct_figures, figure_issues, fix_price_digits, price_outside_official

FACTS = {'supply_totals': {'general': 412, 'special': 322},
         'housing_types': [{'price_won': 804_000_000}, {'price_won': 795_000_000}]}


def test_total_minus_relocation_units_is_not_shown_as_general_supply():
    wrong = '734세대 중 일반분양 703세대, 특별공급 322세대·일반공급 412세대 규모입니다.'
    assert figure_issues({'facts': FACTS, 'summary': wrong})
    fixed = correct_figures({'facts': FACTS, 'summary': wrong})
    assert fixed['summary'] == '734세대 중 특별공급 322세대·일반공급 412세대 규모입니다.'
    assert not figure_issues(fixed)


def test_right_and_partial_counts_are_kept():
    for text in ('일반분양 734세대(특별공급 322세대 포함)', '84㎡ 일반공급 120세대', '일반공급 412세대'):
        report = {'facts': FACTS, 'summary': text}
        assert correct_figures(report)['summary'] == text and not figure_issues(report)


def test_price_with_shifted_digits_is_corrected_everywhere_without_touching_the_record():
    text = '84A는 분양최고금액 8억 4,000만원, 84C는 7억 9,500만원으로 제시됨'
    report = {'facts': FACTS, 'strengths': [text],
              'contexts': {'expert_reports': {'market': {'findings': [{'text': text, 'evidence_ids': ['e']}]}}}}
    fixed = correct_figures(report)
    right = text.replace('8억 4,000만원', '8억 400만원')
    assert fixed['strengths'] == [right]
    assert fixed['contexts']['expert_reports']['market']['findings'][0] == {'text': right, 'evidence_ids': ['e']}
    assert report['strengths'] == [text]


def test_market_amounts_are_not_mistaken_for_the_supply_price():
    prices = [795_000_000, 804_000_000]
    deal = '인근 실거래는 8억 4,000만원입니다.'
    assert fix_price_digits(deal, prices) == deal
    assert price_outside_official('분양가는 9억 1,000만원입니다', prices)
    for text in ('분양가보다 5억 2,000만원 높은 거래입니다', '분양가 7.95억~8.04억원', '분양가는 7억원대입니다'):
        assert price_outside_official(text, prices) is None


def test_expert_report_drops_a_price_that_stays_wrong(monkeypatch):
    import json
    import subscription_experts as experts
    answer = {'findings': ['분양가는 9억 9,000만원입니다', '비교 거래가 3건입니다'], 'suitable_for': [],
              'cautions': ['표본이 적습니다'], 'decision_factors': []}
    calls = []

    def chat(messages, **_):
        calls.append(messages)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(answer, ensure_ascii=False)}}]}
    monkeypatch.setattr(experts, 'chat', chat)
    facts = {'housing_types': [{'price_won': 804_000_000, 'price_evidence_id': 'p'}]}
    report = experts.expert_report('market', facts, {'status': 'verified'}, 'e')
    assert [row['text'] for row in report['findings']] == ['비교 거래가 3건입니다']
    assert len(calls) == 3 and '8억 400만원' in calls[0][1]['content']
