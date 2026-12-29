import json

from notice_contracts import Evidence, Rule
from notice_corrections import propose_payment_amount_corrections, review_payment_amount_correction


def _rules_with_one_missing_zero():
    rules=[]
    evidence={}
    amounts=[20_000_000,54_826_000,74_826_000,74_826_000,74_826_000,
             74_826_000,74_826_000,74_826_000,224_478_000]
    for index,amount in enumerate(amounts):
        quote=f"39 14~17층 납부 금액 {amount:,}원"
        if index==7:
            quote="39 14~17층 납부 금액 74,82600원"
        eid=f"e{index}"
        evidence[eid]=Evidence("doc",3,quote)
        rules.append(Rule(f"p{index}","청약","무순위","전체","payment_amount","=",amount,"원",[eid],unit_scope="39 14~17층"))
    rules.append(Rule("price","청약","무순위","전체","price","=",748_260_000,"원",["price-e"],unit_scope="39 14~17층"))
    evidence["price-e"]=Evidence("doc",3,"39 14~17층 총 분양가 748,260,000원")
    return rules,evidence


def test_proposes_single_zero_omission_only_when_repeated_amounts_and_total_match():
    rules,evidence=_rules_with_one_missing_zero()

    candidates=propose_payment_amount_corrections(rules,evidence,official_prices=[748_260_000])

    assert len(candidates)==1
    assert candidates[0]["rule_id"]=="p7"
    assert candidates[0]["observed_value_won"]==7_482_600
    assert candidates[0]["proposed_value_won"]==74_826_000
    assert candidates[0]["total_payment_won"]==748_260_000
    assert evidence["e7"].quote.endswith("74,82600원")


def test_does_not_propose_if_the_amount_sum_does_not_match_price():
    rules,evidence=_rules_with_one_missing_zero()
    rules[-1].value=748_260_001

    assert propose_payment_amount_corrections(rules,evidence,official_prices=[])==[]


def test_table_row_can_verify_typo_when_llm_returned_only_one_payment_rule():
    quote='납부 금액 74,82600원'
    rule=Rule('only','청약','무순위','전체','payment_amount','=',74_826_000,'원',['e'],unit_scope='39 14~17층')
    evidence={'e':Evidence('doc',3,quote)}
    row=('39 10 101동, 104동 14~17층 4 192,029,587 556,230,413 748,260,000 '
         '20,000,000 54,826,000 74,826,000 74,826,000 74,826,000 74,826,000 '
         '74,826,000 74,82600 224,478,000')
    documents=[{'sha256':'doc','pages':[{'pdf_page':3,'text':row}]}]

    candidates=propose_payment_amount_corrections([rule],evidence,[748_260_000],documents)

    assert len(candidates)==1
    assert candidates[0]['observed_value_won']==7_482_600
    assert candidates[0]['total_payment_won']==748_260_000


def test_does_not_attach_row_typo_to_a_correct_amount_quote():
    quote='중도금 74,826,000원'
    rule=Rule('correct','청약','무순위','전체','payment_amount','=',74_826_000,'원',['e'],unit_scope='39 14~17층')
    evidence={'e':Evidence('doc',3,quote)}
    row=('39 10 101동, 104동 14~17층 4 192,029,587 556,230,413 748,260,000 '
         '20,000,000 54,826,000 74,826,000 74,826,000 74,826,000 74,826,000 '
         '74,826,000 74,82600 224,478,000')

    assert propose_payment_amount_corrections([rule],evidence,[748_260_000],[{'sha256':'doc','pages':[{'pdf_page':3,'text':row}]}])==[]


def test_correction_reviewer_requires_explicit_approval_and_matching_totals(monkeypatch):
    import notice_corrections
    candidate={"total_payment_won":748_260_000,"verified_price_won":748_260_000}
    monkeypatch.setattr(notice_corrections,"chat",lambda *a,**k:{"choices":[{"message":{"content":json.dumps({"approved":True,"reason":"합계 일치"})}}]})

    assert review_payment_amount_correction(candidate)=={"approved":True,"reason":"합계 일치"}
    candidate["verified_price_won"]=748_260_001
    assert review_payment_amount_correction(candidate)["approved"] is False
