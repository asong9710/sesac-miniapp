"""LH 공공분양 공고문 찾기·납부표 읽기와 예약 처리의 재시도를 확인합니다."""
import document_sources
import lh_sale_notice as lh
import pytest
from notice_conditions import _payment_schedule_rows, _value_matches, validate_rules
from notice_contracts import Evidence, NoticeKey, Rule, RuleSet
from notice_publication import correct_supply_split

HEAD = ['주택형\n(타입)', '세부\n평형', '층별', '구분', '주택가격', '계약금\n(10%)', '1차 중도금\n(15%)', '잔금',
        '융자금\n(주택도시기금)']
BELOW = [None, None, None, None, None, '계약시', '(’28.05.15)', '입주시', None]


def page(number, title, rows, unit='[단위 : 천원]'):
    table = [HEAD, BELOW, *rows]
    return {'pdf_page': number, 'text': unit, 'layout_text': unit, 'supply_tables': [table],
            'supply_row_titles': [[title] * len(table)]}


def row(kind, price, *payments, unit=None, sub=None, floor=None):
    return [unit, sub, floor, kind, price, *payments]


FIRST = row('기본형', '373,230', '37,323', '55,984', '224,923', '55,000', unit='051.0000A', sub='51A', floor='1층')
MINUS = row('마이너스옵션', '345,881', '34,588', '51,882', '204,411', '55,000')
SECOND = row('기본형', '381,260', '38,126', '57,189', '230,945', '55,000', floor='2층')


def test_lh_table_reads_only_basic_rows_in_won_with_loan_at_move_in():
    rows = lh.payment_rows({'pages': [page(6, '■ 사전청약당첨자 외 당첨자 대상 분양가격 납부조건', [FIRST, MINUS, SECOND])]})
    assert [(r['unit_scope'], r['price']) for r in rows] == [('51A 1층', 373_230_000), ('51A 2층', 381_260_000)]
    assert sum(rows[0]['payments']) == rows[0]['price']
    assert rows[0]['reference_dates'] == ['', '2028-05-15', '', '']
    assert rows[0]['periods'][0] == '계약 시' and '융자금' in rows[0]['periods'][-1]
    assert _value_matches(rows[0]['quote'], 373_230_000, '원')


def test_lh_table_skips_pre_subscription_winners_and_unknown_unit():
    skipped = page(5, '■ 사전청약당첨자 대상 분양가격 납부조건', [FIRST])
    assert lh.payment_rows({'pages': [skipped]}) == []
    assert lh.payment_rows({'pages': [page(5, '■ 분양가격 납부조건', [FIRST], unit='')]}) == []


def test_lh_table_continues_only_from_the_page_right_before():
    first = page(4, '■ 분양가격 납부조건', [FIRST])
    later = page(5, '', [SECOND], unit='')
    assert [r['unit_scope'] for r in lh.payment_rows({'pages': [first, later]})] == ['51A 1층', '51A 2층']
    assert len(lh.payment_rows({'pages': [first, {**later, 'pdf_page': 6}]})) == 1


def test_equity_installment_table_is_not_read_as_a_normal_sale():
    head = [*HEAD[:5], '지분 취득 대금', None, None, '임대차계약']
    assert lh._columns([head, BELOW, FIRST]) is None


def test_restrictions_come_from_the_table_and_missing_duty_is_not_invented():
    text = ('구분 기준일(~로부터) 기간 관련 법령\n재당첨제한 당첨자 발표일 10년 「공공주택 특별법」\n'
            '전매제한 당첨자 발표일 3년 「주택법」\n■ 다음 항목')
    found = {r['field']: r['value'] for r in lh.restriction_rows({'pages': [{'pdf_page': 2, 'text': text}]})}
    assert found == {'rewinning_restriction': '10년', 'resale_restriction': '3년'}


@pytest.mark.parametrize('quote,passed', [('공고일 현재 수도권에 거주해야 합니다.', False),
                                          ('거주의무 거주의무 개시일 3년 수도권', True)])
def test_application_residency_is_not_a_residence_obligation(quote, passed):
    rule = Rule('r', program='청약홈', route='전체', target_group='전체', field='residence_obligation',
                operator='=', value='수도권', unit='', evidence_ids=['e'], state='candidate')
    rules = RuleSet(NoticeKey('청약홈', 'n'), 'v', [rule], {'e': Evidence('d', 1, quote, '')})
    validate_rules(rules, [{'sha256': 'd', 'pages': [{'pdf_page': 1, 'text': quote}]}])
    assert (rules.rules[0].state == 'verified') is passed


def test_balance_column_does_not_inherit_the_last_installment_date():
    head = [['약식표기', '층별구분', '공급금액', '계약금(10%)', '중도금(60%)', '잔금(30%)'],
            [None, None, '계', '계약 시', '1차', '입주 시'], [None, None, None, None, '2027.06.10.', None]]
    table = [*head, ['84A', '1층', '100,000,000', '10,000,000', '60,000,000', '30,000,000']]
    rows, _ = _payment_schedule_rows({'pages': [{'pdf_page': 8, 'supply_tables': [table]}]})
    assert rows[0]['reference_dates'] == ['', '2027-06-10', '']
    assert rows[0]['periods'][-1] == '입주 지정일'


def test_empty_table_does_not_loop_forever(monkeypatch):
    import pdfplumber
    from document_condition_candidates import hydrate_continuation_payment_tables

    class Table:
        def extract(self):
            return [[None], [None]]

    class Pdf:
        pages = [type('Page', (), {'find_tables': lambda self, *_: [Table()]})()]
        def __enter__(self): return self
        def __exit__(self, *_): return False
    monkeypatch.setattr(pdfplumber, 'open', lambda *_: Pdf())
    _, pages = hydrate_continuation_payment_tables(
        {'pages': [{'layout_text': '주택형 공급금액'}]}, b'%PDF-')
    assert pages == set()


def test_supply_split_is_fixed_only_when_it_covers_the_whole_notice():
    facts = {'supply_totals': {'general': 412, 'special': 322}}
    fixed = correct_supply_split({'facts': facts, 'summary': '총 734세대 중 일반분양 703세대·특별공급 31세대 규모'})
    assert '일반분양 412세대·특별공급 322세대' in fixed['summary']
    partial = '84㎡ 일반공급 44세대·특별공급 123세대'
    assert correct_supply_split({'facts': facts, 'summary': partial})['summary'] == partial


class Response:
    def __init__(self, text):
        self.text = text
        self.url = 'https://apply.lh.or.kr/'

    def raise_for_status(self):
        pass


def link(number, title):
    return (f'<a href="javascript:" data-id1="{number}" data-id2="02" data-id3="05" data-id4="05" '
            f'class="wrtancInfoBtn"><!-- 새글 --><span>{title} <em class="day">1일전</em></span></a>')


def test_lh_notice_is_found_by_exact_name_and_latest_correction(monkeypatch):
    listing = (link('0000000001', '시흥거모 A-10블록 공공분양주택 입주자모집공고')
               + link('0000000002', '[정정공고]시흥거모 A-10블록 공공분양주택 입주자모집공고')
               + link('0000000003', '시흥거모 A-11블록 공공분양주택 입주자모집공고'))
    detail = ''.join(f"<a href=\"javascript:fileDownLoad('{n}');\">{label}</a>" for n, label in
                     (('11', '입주자모집공고문.hwpx'), ('12', '입주자모집공고문(정정).pdf'), ('13', '팸플릿.pdf')))
    asked = {}
    monkeypatch.setattr(document_sources.requests, 'post', lambda *_a, **k: Response(listing))
    monkeypatch.setattr(document_sources.requests, 'get',
                        lambda *_a, **k: asked.update(k['params']) or Response(detail))
    notice = {'homepage': 'https://apply.lh.or.kr', 'name': '시흥거모지구 A-10블록 공공분양주택(본청약)'}
    assert document_sources._lh_attachment_candidates(notice) == [
        ('입주자모집공고문(정정).pdf', document_sources.LH_FILE_URL + '12')]
    assert asked['panId'] == '0000000002'
    assert document_sources._lh_attachment_candidates({**notice, 'name': '시흥거모지구 A-12블록 공공분양주택'}) == []
    assert document_sources._lh_attachment_candidates({**notice, 'homepage': 'https://builder.example'}) == []


def test_block_name_finds_the_complex_but_not_the_district(monkeypatch):
    import surroundings
    from subscription_location import _named_candidates
    places = {'시흥거모 A-10블록': [{'address': '경기 시흥시 거모동 (시흥거모A-10블록아파트)', 'point': (1, 2)}],
              '안산신길2 A-1블록': [{'address': '경기 안산시 단원구 신길동 181-3 (안산신길2 공공주택지구)', 'point': (3, 4)}]}
    monkeypatch.setattr(surroundings, 'kakao_candidates', lambda text: places.get(text, []))
    assert _named_candidates('시흥거모지구 A-10블록 공공분양주택(본청약)', '경기도 시흥시 거모동 일원')[0]['point'] == (1, 2)
    assert _named_candidates('안산신길2 A-1블록 신혼희망타운(공공분양)', '경기도 안산시 단원구 신길동 일원') == []


def test_market_address_uses_first_listed_dong_and_joined_city_name():
    from subscription_market import _resolve_from_official_codes as resolve
    assert resolve('경기도 시흥시 거모동, 군자동 일원 A-10블록')['district'] == '거모동'
    assert resolve('경기도 안산시 단원구 신길동 일원')['lawd_code'] == '41273'


def test_transient_results_are_retried_but_holds_are_not(monkeypatch):
    import subscription_pipeline as pipeline
    monkeypatch.setattr(pipeline, 'sleep', lambda *_: None)

    def run(*outcomes):
        left = list(outcomes)
        def step():
            value = left.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        return pipeline.with_retries(step), len(outcomes) - len(left)
    empty = {'status': 'needs_review', 'issues': [pipeline.EXPERT_RETRY_ISSUE]}
    assert run({'status': 'superseded'}, empty, {'status': 'published'}) == ({'status': 'published'}, 3)
    assert run(TimeoutError(), {'status': 'published'})[1] == 2
    assert run({'status': 'held'}, {'status': 'published'}) == ({'status': 'held'}, 1)
    with pytest.raises(TimeoutError):
        run(TimeoutError(), TimeoutError(), TimeoutError())


@pytest.mark.parametrize('error,kept', [(document_sources.requests.ReadTimeout(), True),
                                        (document_sources.requests.ConnectionError(), True),
                                        (None, False)])
def test_site_outage_keeps_published_notice_but_missing_document_does_not(tmp_path, monkeypatch, error, kept):
    from notice_contracts import NoticeBundle
    from notice_repository import NoticeRepository
    import subscription_pipeline as pipeline
    monkeypatch.setattr(pipeline, 'sleep', lambda *_: None)
    repo = NoticeRepository(tmp_path / 'housing.sqlite')
    key = NoticeKey('한국부동산원 청약홈', 'n1')
    repo.save_bundle(NoticeBundle(key, 'v1', [], status='fetched', facts={'name': '안산신길2 A-1블록'}))
    repo.execute("UPDATE housing_current SET status='published',published='a1'")

    def post(*_args, **_kwargs):
        if error:
            raise error
        return Response('검색 결과 없음')
    monkeypatch.setattr(document_sources.requests, 'post', post)
    monkeypatch.setattr(document_sources.requests, 'get', lambda *_a, **_k: Response(''))
    monkeypatch.setattr(document_sources, '_applyhome_attachment_candidates', lambda _notice: [])
    result = pipeline.sync_notice({'provider': key.provider, 'notice_id': 'n1', 'house_manage_no': '1',
                                   'name': '안산신길2 A-1블록', 'homepage': 'https://apply.lh.or.kr'}, repo)
    state = repo.current_state(key)
    assert (state['status'], state['published']) == (('published', 'a1') if kept else ('needs_source', None))
    assert result['status'] == ('failed' if kept else 'needs_source')
    repo.close()
