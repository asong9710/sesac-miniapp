"""실제 공고의 표를 행/열/단위와 함께 고정해 수치에 연결한다."""
import json
from pathlib import Path
import pytest
from rental_source_tables import income_tables, table_amount


def cached(name):
    p=Path('/tmp/rental-support-documents')/(name+'.json')
    if not p.exists():pytest.skip('실제 공고 캐시 없음')
    return [json.loads(p.read_text())]


def test_actual_integrated_median_income_table_preserves_column_and_unit():
    tables=income_tables(cached('LH_21722'))
    t=next(t for t in tables.values() if t['pdf_page']==17)
    assert t['unit']=='원/월'
    assert table_amount(t,3,100)==5359036
    assert table_amount(t,3,150)==8038554
    assert table_amount(t,1,170)==4359205
    assert table_amount(t,None,150) is None
    assert table_amount(t,3.5,150) is None


def test_actual_happy_bonus_table_uses_published_values():
    tables=income_tables(cached('LH_21692'))
    t=next(t for t in tables.values() if t['pdf_page']==6)
    assert table_amount(t,3,110)==8985272
    assert table_amount(t,2,100) is None
    assert table_amount(t,2,130)==7626151
    assert table_amount(t,7,100)==10485541


def test_actual_lease_transposed_table_has_household_columns():
    tables=income_tables(cached('LH_19833'))
    t=next(t for t in tables.values() if t['pdf_page']==2)
    assert table_amount(t,3,70)==5717900
    assert table_amount(t,3,90)==7351586
    assert table_amount(t,2,70)==4693016
    assert t['extension']['step']==579278
    assert table_amount(t,8,90)==9958337
    assert t['extension']['basis']=='rate_scaled'
    # 원문에 적힌 6인 이상 산식과 6~8인 표 셀이 모두 맞을 때 9인 이상을 계산한다.
    assert table_amount(t,9,70)==8150868
    assert table_amount(t,9,90)==10479687
    assert table_amount(t,9,100) is None


def test_mixed_units_or_unequal_headers_do_not_create_a_numeric_table():
    d=[{'sha256':'x','pages':[{'pdf_page':1,'text':'단위:원/㎡\n100% 110%\n1인 1,000 2,000\n2인 3,000'}]}]
    assert not income_tables(d)


def test_income_table_expression_validates_source_identity_and_uses_saved_cells():
    from rental_contract_math import validate_calculations, calculate
    documents=cached('LH_21722');tables=income_tables(documents)
    table=next(t for t in tables.values() if t['pdf_page']==17)
    from rental_contract_sources import source_catalog
    evidence=source_catalog(documents)
    qs=[{'id':'household','kind':'number','unit':'명'}]
    nodes=[{'id':'rate','op':'constant','value':150,'unit':'%','evidence_ids':table['evidence_ids']},
           {'id':'limit','op':'income_table','table_id':table['id'],'question':'household','unit':table['unit'],
            'args':['rate'],'evidence_ids':table['evidence_ids']}]
    assert validate_calculations(nodes,qs,evidence,tables=tables)==[]
    assert calculate('limit',nodes,{'household':3},tables=tables)==8038554
    assert calculate('limit',nodes,{'household':None},tables=tables) is None
    assert calculate('limit',nodes,{'household':2.5},tables=tables) is None
    bad=[dict(n) for n in nodes];bad[1]['unit']='만원'
    assert validate_calculations(bad,qs,evidence,tables=tables)
    assert validate_calculations(nodes,qs,evidence,tables={})


def test_two_page_landscape_merged_text_preserves_transposed_child_income_row():
    tables=income_tables(cached('LH_19834'))
    t=next(t for t in tables.values() if t['pdf_page']==1)
    assert table_amount(t,3,70)==5717900
    assert table_amount(t,8,70)==7745373


def test_income_caption_with_parenthesized_unit_is_a_monthly_money_header():
    tables=income_tables(cached('LH_21709'))
    t=next(t for t in tables.values() if t['pdf_page']==6)
    assert t['unit']=='원/월'
    assert table_amount(t,3,60)==4901057
    assert table_amount(t,1,70)==2669354


def test_monthly_income_caption_binds_won_header_to_monthly_amount_without_conversion():
    from rental_contract_math import validate_calculations
    from rental_contract_sources import source_catalog
    ds=cached('LH_19833');tables=income_tables(ds);t=next(iter(tables.values()))
    nodes=[{'id':'rate','op':'constant','value':70,'unit':'%','evidence_ids':t['evidence_ids']},
           {'id':'income','op':'income_table','table_id':t['id'],'question':'members','unit':'원/월',
            'args':['rate'],'evidence_ids':t['evidence_ids']}]
    assert validate_calculations(nodes,[{'id':'members','kind':'number','unit':'명'}],source_catalog(ds),tables=tables)==[]


def test_actual_asset_table_links_bare_won_columns_to_explicit_manwon_anchors():
    from rental_source_tables import asset_table_facts
    facts=asset_table_facts(cached('LH_21709'))
    assert {245000000,270000000,294000000,45420000,49960000,54510000}.issubset({f['value'] for f in facts.values()})
    assert all(f['unit']=='원' and f['unit_links'] and f['evidence_ids'] for f in facts.values())
    d=cached('LH_21709')[0]
    import copy
    bad=copy.deepcopy(d)
    for p in bad['pages']:
        p['text']=p['text'].replace('24,500','24,501')
    assert not asset_table_facts([bad])
