"""청약 일반 분석의 기능 중심 목록·상세·처리 상태 화면."""
import re
from datetime import timedelta
from html import escape
from time import perf_counter
import streamlit as st
from notice_contracts import NoticeKey
from notice_repository import open_repository
from subscription_api import configured, fetch_house_types, fetch_subscription_notices, filter_future_application_notices, filter_seoul_gyeonggi_notices
from notice_processing import process_notice
from subscription_experts import unsupported_walkability
from subscription_conditions import exclusive_area
from subscription_supply import route_selection, supply_selection, scope_allowed
from subscription_summary import compare_size_rows, gap_label, overview_table, question_markup, station_label, summary_markup, summary_sentences, with_notice_rules
from subscription_special_analysis import special_result, prepare_special_analysis
from figure_check import correct_figures
from notice_publication import report_has_detailed_unit_counts, report_has_supply_conflict, report_has_merged_numbers, report_has_balcony_conflict, report_has_personal_eligibility, report_has_uninformative_recommendations, report_has_restriction_as_strength, report_has_duplicate_audience, report_has_verbose_recommendations, report_has_neutral_strengths
from search import today, money

GROUPS={'special':'특별공급','rank1':'1순위','rank2':'2순위','residual':'무순위',
        'arbitrary':'임의공급','illegal':'불법행위재공급'}
STATUS={'published':'분석 공개 완료','needs_source':'원문·필수 자료 확인 필요','needs_review':'조건 검증 보류','held':'검토 보류','processing':'분석 진행 중','superseded':'정정 자료 재검토 필요','failed':'처리 실패','not_applicable':'특별공급 없음'}
FIELD_LABELS={'price':'가격','payment_amount':'납부 금액','payment_date':'납부 일정',
              'resale_restriction':'전매 제한','residence_obligation':'거주 의무',
              'rewinning_restriction':'재당첨 제한','loan_regulation':'대출 규제',
              'eligibility':'신청 자격','supply_units':'공급 세대수','mandatory_option':'필수 옵션',
              'price_cap':'분양가상한제','assets':'자산','car_value':'자동차가액','monthly_income':'월평균소득',
              'homeless':'무주택','subscription_account':'청약통장','age':'나이','residence':'거주지','regulation':'규제지역','move_in':'입주 예정'}


def validation_hold_details(outcome):
    if outcome.get('status') not in {'needs_review','needs_source'}:
        return []
    details=[]
    missing=[FIELD_LABELS.get(name,name) for name in outcome.get('missing_fields',[])]
    if missing:
        details.append('필수 정보 확인 필요: '+', '.join(missing))
    for issue in outcome.get('issues',[]):
        if issue.startswith('필수 기준 누락: '):
            continue
        field, separator, reason = issue.partition(': ')
        label=FIELD_LABELS.get(field,field) if separator else FIELD_LABELS.get(issue,issue)
        if not separator and label in missing:
            continue
        details.append(label+separator+reason if separator else label)
    return details or ['원문 근거와 기준값의 대조가 필요합니다.']


def citation_line(evidence):
    if evidence.get('source_type') in {'official_api','market_data','location_data'}:
        return f"{evidence.get('provider','공식 API')} · 확인일 {evidence.get('checked_at','확인 필요')} · {evidence.get('quote','')}"
    return f"{evidence.get('pdf_page','')}쪽 · {evidence.get('quote','')}"


EXPERT_TITLES = {'market': '시세 의견', 'location': '입지 의견'}
EXPERT_FIELDS = [('findings', '분석'), ('suitable_for', '대상과 전제'),
                 ('cautions', '한계'), ('decision_factors', '판단이 달라지는 조건')]
EXPERT_TAGS = {'verified': ('ok', '자료 확인됨'), 'partial': ('part', '일부 자료 부족'),
               'needs_source': ('no', '자료 확인 필요'), 'needs_review': ('no', '보고서 확인 필요')}



def card_calendar(route, as_of):
    """접수 시작일과 남은 날을 달력처럼 보입니다. 이미 접수가 열린 공고는 시작일 대신 마감일을 보입니다.
    hot 은 오늘 마감인 공고뿐입니다."""
    from datetime import date
    def parse(value):
        try:
            return date.fromisoformat(str(value)[:10])
        except (TypeError, ValueError):
            return None
    start, end = parse(route.get('start')), parse(route.get('end'))
    if not start:
        return {'month': '', 'day': '?', 'label': '일정 확인', 'hot': False}
    day, label = start, f'D-{(start - as_of).days}'
    if as_of >= start:
        day = end or start
        label = '접수 중' if not end or end < as_of else '오늘 마감' if end == as_of else f'마감 D-{(end - as_of).days}'
    return {'month': f'{day.month}월', 'day': str(day.day), 'label': label, 'hot': label == '오늘 마감'}


def card_price(items):
    """주택형별 최고 분양가(만원)에서 가장 싼 것과 비싼 것을 범위로 적습니다."""
    prices = [item['price'] for item in items if item.get('price')]
    if not prices:
        return '확인 필요'
    low, high = (money(value * 10000).replace(' 원', '') for value in (min(prices), max(prices)))
    return low if low == high else f'{low}~{high}'


def card_units(route_label, selection):
    """이 공급 유형의 세대수입니다. 전체 세대수는 상세 팝업에 있습니다."""
    return f"{route_label} {selection['total']:,}세대" if selection.get('complete') else f'{route_label} 세대수 확인 필요'


def split_name(name):
    """공고 이름 끝의 '(공공분양)(본청약)' 같은 공급 종류를 떼어 이름표로 씁니다. '(15차)'처럼 이름의 일부인 괄호는 둡니다."""
    tags = []
    while found := re.search(r'\s*\(([^()]*(?:청약|분양|취소|잔여|무순위)[^()]*)\)$', name):
        tags.insert(0, found.group(1))
        name = name[:found.start()]
    return name, ' · '.join(tags)


def card_stars(rating):
    """별 다섯 칸입니다. 다섯 개를 모두 받은 공고는 마지막 별을 크게 그려 한 단계 위로 보이게 합니다."""
    if rating == 5:
        return '★★★★<b class="sub-s5">★</b>'
    return '★' * rating + f'<i>{"★" * (5 - rating)}</i>'


def result_markup(rating, verdict):
    """공통 결과 표시: 노란 별 다섯 칸과 판정 한 마디. 홈·목록 카드·상세 팝업이 모두 이것을 씁니다.
    점수가 없으면 빈 별 대신 "별점 없음"을 둡니다. 빈 별 다섯 개는 0점으로 읽힙니다."""
    if rating:
        return (f'<div class="u-result" aria-label="분석 점수 5점 만점에 {rating}점">'
                f'<span class="u-stars">{card_stars(rating)}</span><small>{escape(verdict or "")}</small></div>')
    return f'<div class="u-result"><span class="u-none">별점 없음</span><small class="mute">{escape(verdict or "")}</small></div>'


def shown_special(repo, analysis, models):
    """특별공급 분석을 읽어 화면에 올릴 사본의 숫자만 바로잡습니다."""
    scoped = special_result(repo, analysis, models)
    return {**scoped, 'analysis': correct_figures(scoped['analysis'])} if scoped and scoped.get('analysis') else scoped


def showable(analysis):
    """공개된 분석이라도 지금 글 기준에 어긋나면 화면에 올리지 않습니다. 목록과 홈이 같은 기준을 씁니다."""
    prior=analysis.get('contexts') or {}
    return not (report_has_detailed_unit_counts(analysis) or report_has_supply_conflict(analysis) or report_has_merged_numbers(analysis) or report_has_balcony_conflict(analysis) or report_has_personal_eligibility(analysis) or ((not analysis.get('editorial_exception')) and report_has_uninformative_recommendations(analysis)) or report_has_duplicate_audience(analysis) or report_has_verbose_recommendations(analysis) or report_has_restriction_as_strength(analysis) or report_has_neutral_strengths(analysis) or unsupported_walkability((prior.get('expert_reports') or {}).get('location'),prior.get('location')))


def card_period(period):
    """카드의 접수 기간입니다. '1월 4일' 또는 '1월 4일 ~ 6일'처럼 적고, 읽지 못한 값은 그대로 둡니다."""
    from datetime import date
    try:
        days = [date.fromisoformat(part.strip()) for part in str(period or '').split('~')]
    except ValueError:
        return str(period or '')
    first, last = days[0], days[-1]
    head = f'{first.month}월 {first.day}일'
    if first == last:
        return head
    return f'{head} ~ ' + (f'{last.day}일' if (first.year, first.month) == (last.year, last.month) else f'{last.month}월 {last.day}일')


def calendar_chip(calendar):
    """카드 왼쪽 날짜: 날짜를 크게, 상태를 그 아래 알약에 적습니다. 공공임대와 분양 청약이 같이 씁니다.
    오늘 마감은 빨강, 접수 중은 초록, 접수 전은 갈색, 일정 모름과 마감은 회색입니다."""
    label = calendar['label']
    tone = ('hot' if calendar['hot'] else 'open' if label == '접수 중' or label.startswith('마감 D-')
            else '' if label.startswith('D-') else 'off')
    day = f"{calendar['month']} {calendar['day']}일" if calendar['month'] else '날짜 없음'
    text = f'시작 {label}' if label.startswith('D-') else label
    return f'<div class="sub-cal{" " + tone if tone else ""}"><b>{escape(day)}</b><em>{escape(text)}</em></div>'


def notice_card(name, kicker, line, calendar, verdict, rating, price, gap):
    """C1 카드: 왼쪽 달력으로 언제 접수하는지, 오른쪽 위 별로 점수를, 아래 두 칸으로 분양가와 시세 차이를 봅니다.
    '시세 확인됨' 같은 자료 상태 대신 결과를 바로 적습니다. gap 은 gap_label 의 (색, 글)입니다.

    별점은 분석이 공개돼 점수가 매겨진 공고에만 답니다. 점수가 없는데 빈 별을
    다섯 개 그리면 0점으로 읽혀, 아직 안 본 공고가 나쁜 공고처럼 보입니다."""
    title, tag = split_name(name)
    return (f'<div class="sub-card">{result_markup(rating, verdict)}<div class="sub-row">'
            f'{calendar_chip(calendar)}<div class="sub-nm"><p class="u-kick">{escape(kicker)}</p><p class="sub-t">{escape(title)}</p>'
            + f'<p class="sub-m">{escape(line)}' + (f'<span class="sub-kind">{escape(tag)}</span>' if tag else '') + '</p></div></div>'
            + '<div class="sub-foot">' + card_cells([('분양가', price), ('비슷한 집 시세보다', gap[1], gap[0])])
            + '<span class="m-go">자세히 ›</span></div></div>')


def card_cells(cells):
    """카드의 값 칸입니다. 공공임대와 분양 청약이 같은 자리에 같은 모양으로 씁니다.
    칸은 (이름, 값) 또는 (이름, 값, 색 이름)입니다."""
    out = ''
    for label, value, *tone in cells:
        kind = 'unk' if not value else tone[0] if tone else ''
        out += (f'<div><dt>{escape(label)}</dt><dd{f" class={kind!r}" if kind else ""}>'
                f'{escape(str(value or "공고문 확인"))}</dd></div>')
    return f'<dl class="c-cells">{out}</dl>'


def expert_sheet(kind, report, evidence):
    """확정된 1안: 전문가 한 사람을 소견서 한 장으로 그립니다.
    네 묶음을 늘 같은 차례로 적어 두 장을 같은 줄에서 견줄 수 있게 하고,
    무엇을 보고 썼는지는 맨 아래 서명 자리에 한 번만 답니다."""
    tone, label = EXPERT_TAGS.get(report.get('status'), ('no', '확인 필요'))
    rows = ''
    for field, title in EXPERT_FIELDS:
        items = [item for item in report.get(field, []) if item.get('text')]
        if not items:
            continue
        rows += f'<dt>{escape(title)}</dt>' + ''.join(
            f'<dd{" class=\'warn\'" if field == "cautions" else ""}>{escape(str(item["text"]))}</dd>'
            for item in items)
    if not rows:
        # 자료가 없어 의견을 내지 못한 전문가입니다. 빈 장을 두지 않고 그 사실을 적습니다.
        rows = '<dt>의견</dt><dd>자료를 확인하지 못해 의견을 내지 않았습니다.</dd>'
    # 출처는 문장마다 같은 뭉치로 달려 오므로, 장마다 한 번만 모아서 답니다.
    seen, marks = set(), []
    for field, _ in EXPERT_FIELDS:
        for item in report.get(field, []):
            for eid in item.get('evidence_ids', []):
                if eid in seen:
                    continue
                seen.add(eid)
                source = evidence.get(eid, {})
                line = escape(citation_line(source))
                url = source.get('source_url')
                marks.append(f'<a href="{escape(str(url))}" target="_blank" rel="noopener">{line} ↗</a>'
                             if url else line)
    foot = f'<footer class="src">{" · ".join(marks)}</footer>' if marks else ''
    return (f'<article><header><h3>{escape(EXPERT_TITLES.get(kind, kind))}</h3>'
            f'<span class="tag {tone}">{escape(label)}</span></header>'
            f'<div class="body"><dl>{rows}</dl></div>{foot}</article>')


# 지금 신청할 수 있는 공고만 세웁니다. 더 먼 공고는 접수 시작이 가까워지면 들어옵니다.
APPLICATION_WINDOW_DAYS=21
# 모집공고일 기준으로 한 해치를 불러옵니다. 접수는 공고가 난 지 한참 뒤일 수 있습니다.
LOOKBACK_DAYS=365

@st.cache_data(ttl=3600, show_spinner=False)
def cached_subscription_notices(start, end):
    """청약홈 공고를 한 시간 동안 받아 둡니다.

    화면을 다시 그릴 때마다 한 해치를 새로 받으면 느리고, 청약홈에도 부담입니다."""
    return fetch_subscription_notices(start, end)


@st.cache_data(ttl=300, show_spinner=False)
def home_rows(as_of, limit=3):
    """홈의 분양 청약 카드입니다. 3주 안에 접수가 있는 공고 수와, 접수가 가까운 공고 몇 건을 돌려줍니다.

    청약홈을 읽지 못하면 예외를 그대로 냅니다. 별점은 공개된 분석이 있을 때만 붙입니다."""
    from datetime import date, timedelta
    def soon(card):
        # 접수 전이면 시작일, 접수 중이면 마감일이 가까운 순서입니다.
        start,end=(date.fromisoformat(str(v)[:10]) if v else as_of
                   for v in (card['route'].get('start'),card['route'].get('end')))
        return start if start>as_of else end
    found={}
    for card in sorted(visible_cards(cached_subscription_notices(as_of-timedelta(days=LOOKBACK_DAYS),as_of),as_of),key=soon):
        found.setdefault(card['notice']['notice_id'],card)
    ratings={}
    try:
        repo=open_repository()
        try:
            for card in list(found.values())[:limit]:
                notice=card['notice']
                analysis=correct_figures(repo.get_published(NoticeKey(notice['provider'],notice['notice_id'])))
                if analysis and showable(analysis):
                    ratings[notice['notice_id']]=analysis.get('rating')
        finally:
            repo.close()
    except Exception:
        ratings={}
    return len(found),[{'name':card['notice']['name'],'meta':f"{card['region']} · 접수 {card_period(card['period'])}",
                        'when':card_calendar(card['route'],as_of),'rating':ratings.get(key)}
                       for key,card in list(found.items())[:limit]]


def has_special_supply(notice):
    """특별공급 물량이 있는 공고인지 봅니다.

    세대수를 못 읽었으면 참으로 둡니다. 확인 못 한 공고까지 목록에서 빼면 없는 것과
    아직 모르는 것을 함께 숨기게 되어, 읽는 사람이 빠진 줄도 모릅니다."""
    try:
        models=cached_house_types(notice['house_manage_no'],notice['pblanc_no'],False)
    except Exception:
        return True
    selection=supply_selection(models,'special')
    return not selection['complete'] or bool(selection['items'])


def visible_cards(notices, as_of, within_days=APPLICATION_WINDOW_DAYS):
    cards=[]
    for notice in filter_seoul_gyeonggi_notices(
            filter_future_application_notices(notices,as_of,within_days=within_days)):
        for route in notice['routes']:
            cards.append({'notice':notice,'route':route,'region':notice['region'],'period':f"{route['start']} ~ {route.get('end') or '확인 필요'}"})
    return cards


@st.cache_data(ttl=3600, show_spinner=False)
def cached_house_types(house_manage_no, pblanc_no, residual):
    notice={'house_manage_no':house_manage_no,'pblanc_no':pblanc_no,
            'routes':[{'kind':'residual' if residual else 'general'}]}
    return fetch_house_types(notice)


def representative_price(notice, residual):
    """공식 청약홈 주택형 응답의 첫 주택형만 표시합니다. 가격을 추정하거나 평균내지 않습니다."""
    try:
        rows=cached_house_types(notice['house_manage_no'],notice['pblanc_no'],residual)
    except Exception:
        return None,None,None
    if not rows:
        return None,None,None
    row=rows[0]
    raw=row.get('LTTOT_TOP_AMOUNT') or row.get('SUPLY_AMOUNT')
    try:
        price=int(str(raw).replace(',',''))*10000 if raw not in (None,'') else None
        area=exclusive_area(row.get('HOUSE_TY') or row.get('TP'))
        units=int(str(row.get('SUPLY_HSHLDCO') or '').replace(',','')) if row.get('SUPLY_HSHLDCO') not in (None,'') else None
    except ValueError:
        return None,None,None
    return price,area,units


def _plain_report_text(value):
    """범위 기호가 마크다운 취소선으로 해석되지 않게 합니다."""
    return str(value or "").replace("~", "\\~")


def safety_margin(comparison):
    """분양가와 주변 중위 실거래가의 차이를 한 줄로 읽어 줍니다.

    차이만 보여 주고 뜻을 안 달면 어느 쪽이 좋은 것인지 사람마다 달리 읽습니다.
    비교 거래가 모자라면 셈하지 않습니다. 적은 거래로 낸 차액은 믿을 수 없습니다."""
    price, median = comparison.get('supply_price_won'), comparison.get('median_price_won')
    deals = len(comparison.get('transactions') or [])
    if type(price) is not int or type(median) is not int or deals < 3:
        return None, f'비교 거래가 {deals}건뿐이라 안전마진을 셈하지 않았습니다.'
    margin = median - price
    if margin > 0:
        return margin, f'주변 중위 실거래가가 분양가보다 {money(margin)} 높습니다.'
    if margin < 0:
        return margin, f'분양가가 주변 중위 실거래가보다 {money(-margin)} 높습니다.'
    return 0, '분양가와 주변 중위 실거래가가 같습니다.'


REPORT_TABS = ['요약', '시세', '입지', '납부 일정', '원문']


def unit_label(scope):
    """청약홈 주택형 표기(059.9800A)를 59A처럼 짧게 줄입니다. 다른 표기는 그대로 둡니다."""
    found = re.fullmatch(r'0*(\d+)\.\d+([A-Z]*)', str(scope or '').strip())
    return f'{found.group(1)}{found.group(2)}' if found else str(scope or '확인 필요')


def _short_money(value):
    return money(value).replace(' 원', '')


def price_table(comparisons):
    """시세 탭의 표입니다. 같은 크기의 타입을 한 줄로 묶어 분양가 · 거래 중간값 · 차이를 나란히 적습니다."""
    rows = compare_size_rows(comparisons)
    if not rows:
        return ''
    body, tones = '', set()
    for row in rows:
        gap = row['gap']
        tone = 'unk' if gap is None else 'lo' if gap < 0 else 'hi' if gap else ''
        tones.add(tone)
        word = '비교할 자료 부족' if gap is None else f"{_short_money(abs(gap))} {'낮음' if gap < 0 else '높음'}" if gap else '같음'
        median = f"{_short_money(row['median'])}<small>{row['deals']}건</small>" if gap is not None else f"—<small>{row['deals']}건</small>"
        kinds = f"<small>{escape('·'.join(row['kinds']))}</small>" if row['kinds'] else ''
        price = _short_money(row['price']) if row['price'] is not None else '확인 필요'
        body += (f"<tr><th scope=\"row\">{escape(row['size'])}㎡{kinds}</th><td>{price}</td><td>{median}</td>"
                 f'<td class="{tone}">{word}</td></tr>')
    head = {frozenset({'lo'}): '모든 면적이 비슷한 집의 거래 중간값보다 낮아요',
            frozenset({'hi'}): '모든 면적이 비슷한 집의 거래 중간값보다 높아요',
            frozenset({'lo', 'unk'}): '비교할 수 있는 면적은 모두 거래 중간값보다 낮아요',
            frozenset({'hi', 'unk'}): '비교할 수 있는 면적은 모두 거래 중간값보다 높아요',
            frozenset({'unk'}): '비교할 거래가 부족해 시세를 견주지 못했어요'}.get(frozenset(tones), '면적마다 시세와의 차이가 달라요')
    thin = [f"{row['size']}㎡" for row in rows if row['gap'] is not None and row['deals'] < 5]
    note = '같은 면적의 여러 타입은 가장 비싼 분양가로 견줬습니다.' + (
        f" {'·'.join(dict.fromkeys(thin))}는 거래가 5건도 안 돼 참고만 하세요." if thin else '')
    return (f'<p class="x-lead">{head}</p><table class="x-mk"><thead><tr><th>전용면적</th><th>분양가 (최고가)</th><th>거래 중간값</th>'
            f'<th>차이</th></tr></thead><tbody>{body}</tbody></table><p class="x-note">{note}</p>')


def place_bars(places, limit=400):
    """가장 가까운 생활시설을 이름 · 얇은 막대 · 거리 세 칸으로 나눠 그립니다. 짧을수록 가깝다고 함께 적습니다."""
    rows = sorted(((kind, value[0], value[1]) for kind, value in (places or {}).items()
                   if isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[1], (int, float))),
                  key=lambda row: row[2])
    if not rows:
        return ''
    scale = max(limit, max(row[2] for row in rows))
    out = ''.join(f'<div class="pb"><span><small>{escape(kind)}</small>{escape(str(name))}</span>'
                  f'<p><i style="width:{meters / scale * 100:.0f}%"></i></p><b>{int(meters):,}m</b></div>' for kind, name, meters in rows)
    return f'<div class="rb-box"><p class="rb-h">생활시설까지 직선거리<small>막대가 짧을수록 가까워요</small></p>{out}</div>'


def expert_brief(kind, report, evidence):
    """입지 그래프 아래에 두는 핵심 세 줄입니다. 분석 두 줄과 한계 한 줄만 먼저 보이고, 나머지는 '의견 전체 보기'에 둡니다."""
    texts = {field: [str(item['text']) for item in report.get(field) or [] if item.get('text')] for field, _ in EXPERT_FIELDS}
    lines = [('', text) for text in texts['findings'][:2]] + [(' class="lim"', text) for text in texts['cautions'][:1]]
    if lines:
        st.html('<div class="x-brief">' + ''.join(f'<p{tone}>{escape(text)}</p>' for tone, text in lines) + '</div>')
    expert_more(kind, report, evidence, not lines)


def expert_more(kind, report, evidence, expanded=False):
    with st.expander(EXPERT_TITLES[kind] + ' 전체 보기', expanded=expanded):
        st.html('<div class="op one">' + expert_sheet(kind, report, evidence) + '</div>')


def source_tables(entries):
    """공고문 표에서 옮긴 줄은 '|'로 이어져 있어, 같은 쪽·같은 항목끼리 모아 표로 그립니다.
    원문에 열 이름이 함께 오지 않으므로 지어내지 않고 값만 놓습니다."""
    groups = {}
    for (quote, page), entry in entries:
        cells = [cell.strip() for cell in quote.split('|')]
        groups.setdefault((page, ' · '.join(sorted(entry['fields'])), len(cells)), []).append((entry['scopes'], cells))
    for (page, fields, _), rows in groups.items():
        st.markdown(f"**PDF {page or '?'}쪽** · {fields} · 표 {len(rows)}줄")
        body = ''
        for scopes, cells in rows:
            where = ', '.join(scopes[:2]) + (f' 외 {len(scopes) - 2}곳' if len(scopes) > 2 else '')
            body += f'<tr><th>{escape(where)}</th>' + ''.join(
                f'<td{" class=\'n\'" if re.fullmatch(r"[0-9,.]+", cell) else ""}>{escape(cell)}</td>' for cell in cells) + '</tr>'
        st.html(f'<div class="x-scroll"><table class="x-src"><tbody>{body}</tbody></table></div>')


def order_payments(unit):
    """회차를 내는 날 순서로 놓고 이름을 붙입니다: [(이름, 회차)].

    공고문 표에서 잔금이 먼저 읽히는 공고가 있어, 놓인 순서로 이름을 짐작하지 않습니다.
    계약 당일 회차와 입주 때 내는 회차를 먼저 가리고, 그런 표시가 없을 때만 처음과 끝으로 봅니다."""
    payments = list(unit.get('payments') or [])
    moving = lambda p: p.get('due_kind') == 'move_in_month' or '입주' in str(p.get('due_description') or '')
    marked = any(p.get('days_after_contract') == 0 for p in payments)
    if marked:
        # 날짜를 모르는 회차가 섞이면 원래 순서를 지키고, 계약 당일과 입주 회차만 처음과 끝으로 보냅니다.
        dated = all(p.get('date') or p.get('due_from') for p in payments)
        payments.sort(key=lambda p: (0 if p.get('days_after_contract') == 0 else 2 if moving(p) else 1,
                                     str(p.get('date') or p.get('due_to') or p.get('due_from')) if dated else ''))
    price, paid = unit.get('price_won'), 0
    out, middle = [], 0
    for index, payment in enumerate(payments):
        amount = payment.get('amount_won')
        first = payment.get('days_after_contract') == 0 if marked else index == 0
        last = index == len(payments) - 1 and index > 0
        if first:
            name = '계약금'
            paid += amount if type(amount) is int else 0
        elif last and (moving(payment) or not marked or payment.get('date')):
            name = '잔금'
        elif (index == 1 and payment.get('days_after_contract') and type(price) is int and type(amount) is int
              and (paid + amount) * 10 in (price, price * 2)):
            # 계약 때 일부만 내고 며칠 뒤 나머지를 채워 분양가의 10%나 20%가 되는 회차입니다.
            name = '계약금 나머지'
        else:
            middle += 1
            name = f'중도금 {middle}회'
        out.append((name, payment))
    return out


def payment_rows(unit):
    """한 주택형·층의 회차를 표로 만듭니다."""
    rows = []
    for name, payment in order_payments(unit):
        when = payment.get('date') or (f"{payment.get('due_from')} ~ {payment.get('due_to')}" if payment.get('due_from')
                                       else payment.get('due_description') or '날짜 확인 못 함')
        # 2027-01-30 은 다른 화면과 같은 꼴(2027. 1. 30.)로 적습니다.
        when = re.sub(r'(\d{4})-(\d{2})-(\d{2})', lambda d: f'{d[1]}. {int(d[2])}. {int(d[3])}.', str(when))
        rows.append({'회차': name, '금액': money(payment.get('amount_won')), '언제': when})
    return rows


def payment_table(unit, rows):
    """회차 표를 직접 그립니다. 금액은 오른쪽에 맞추고, 금액을 모두 아는 때만 합계 줄을 붙입니다."""
    amounts = [payment.get('amount_won') for _, payment in order_payments(unit)]
    body = ''.join(f"<tr><td>{escape(row['회차'])}</td><td>{escape(str(row['언제']))}</td>"
                   f"<td class=\"n\">{escape(_short_money(amount) if type(amount) is int else row['금액'])}</td></tr>"
                   for row, amount in zip(rows, amounts))
    total = (f'<tr class="sum"><td>합계</td><td>{len(rows)}회</td><td class="n">{escape(_short_money(sum(amounts)))}</td></tr>'
             if amounts and all(type(amount) is int for amount in amounts) else '')
    return f'<table class="u-tb"><tr><th>회차</th><th>언제</th><th class="n">금액</th></tr>{body}{total}</table>'


def render_analysis(analysis, selection=None, all_rows=None, source_footer=None, route_label='특별공급', models=None, base_facts=None, supply_box=None):
    """상세 보고서를 요약 · 시세 · 입지 · 납부 일정 · 원문 다섯 탭으로 나눕니다.

    한 장에 모두 쌓으면 회차별 현금 부담만 수십 개, 같은 주의 문장이 주택형마다 되풀이돼
    결론까지 닿기 어렵습니다. 요약 탭은 짧게 두고, 근거는 그 근거를 쓴 전문가 탭에 둡니다.
    supply_box 는 공급 위치와 주택형별 세대수를 그리는 함수로, 한눈에 보기 표 바로 아래에 둡니다."""
    import copy
    analysis = copy.deepcopy(analysis)
    partial = bool(selection is not None and (selection.get("unknown") or len(selection["items"]) != len(all_rows or [])))
    allowed = lambda scope: scope_allowed(scope, selection, all_rows or []) if selection is not None else True
    if partial:
        facts = analysis.get("facts") or {}
        facts["verified_rules"] = [r for r in facts.get("verified_rules", []) if r.get("field") not in {"price", "payment_amount"} or allowed(r.get("unit_scope"))]
        facts["unit_plans"] = [u for u in facts.get("unit_plans", []) if allowed(u.get("unit_scope"))]
        contexts = analysis.get("contexts") or {}
        cash = contexts.get("cash_plan") or {}
        cash["scenarios"] = [u for u in cash.get("scenarios", []) if allowed(u.get("unit_scope"))]
        market = contexts.get("market") or {}
        market["unit_comparisons"] = [c for c in market.get("unit_comparisons", []) if allowed((c.get("comparison") or {}).get("unit_scope"))]
        contexts["expert_reports"] = {}
        analysis["citations"] = []
    # 판정과 별점은 팝업 머리에 있습니다. 여기서는 탭만 그립니다.
    if analysis.get('editorial_exception'):
        st.caption('추천 대상의 표현은 추가로 다듬을 필요가 있습니다. 수치와 근거는 별도로 검토했습니다.')
    contexts = analysis.get('contexts', {})
    facts = analysis.get('facts') or {}
    verified = facts.get('verified_rules') or []
    evidence = facts.get('evidence') or {}
    reports = contexts.get('expert_reports') or {}
    key = analysis.get('analysis_id', '')
    summary_tab, market_tab, location_tab, money_tab, source_tab = st.tabs(REPORT_TABS)

    with summary_tab:
        # 특별공급 분석에는 일반공급 물량이 빠져 있어, 공고 전체 물량은 카드와 같은 청약홈 자료로 채웁니다.
        whole = {kind: supply_selection(models or [], kind)['total'] for kind in ('special', 'general')}
        facts['supply_totals'] = {**(facts.get('supply_totals') or {}), **{kind: n for kind, n in whole.items() if n is not None}}
        # 네 가지 질문과 답 → 추천·비추천 → 한눈에 보기 → 접어 둔 세부. 문장은 저장된 자료로만 만듭니다.
        ruled = with_notice_rules(facts, base_facts)
        st.html(question_markup(ruled, contexts, selection)
                + summary_markup(summary_sentences(facts, contexts, selection, route_label, today()))
                + overview_table(ruled, selection, route_label))
        if supply_box:
            supply_box()
        if partial:
            st.caption('위험과 분석 원문은 공고 전체 기준이라 이 공급 유형에서는 표시하지 않습니다.')
        else:
            risks = [item for item in analysis.get('risks') or [] if item]
            if risks:
                with st.expander(f'확인할 위험 {len(risks)}개'):
                    for item in risks:
                        st.write('• ' + _plain_report_text(item))
            with st.expander('분석 원문 전체 보기'):
                st.write(_plain_report_text(analysis.get('summary', '')))
                for heading, field in [('이런 분에게 추천', 'recommended_for'), ('이런 경우 신중하게', 'caution_for'), ('장점', 'strengths'),
                                       ('생활 관점', 'life'), ('투자 관점', 'investment'), ('판단이 달라지는 조건', 'branches')]:
                    items = analysis.get(field) or []
                    items = [item for item in (items if isinstance(items, list) else [items]) if item]
                    if items:
                        st.write(f'**{heading}**')
                        for item in items:
                            st.write('• ' + _plain_report_text(item))
            if facts.get('verification_warnings'):
                st.caption('공고문에서 끝까지 확인하지 못한 기준은 결론에서 빼거나 “공고문에서 확인”으로 적었습니다.')

    with market_tab:
        comparisons = (contexts.get('market') or {}).get('unit_comparisons') or []
        if comparisons:
            st.html(price_table(comparisons))
        else:
            st.caption('비교할 실거래 자료가 없습니다.')
        if comparisons:
            with st.expander('비교한 거래 보기'):
                for comparison in comparisons:
                    target = comparison.get('comparison') or {}
                    price, median = comparison.get('supply_price_won'), comparison.get('median_price_won')
                    line = (f"**{unit_label(target.get('unit_scope'))}** · 전용 {target.get('area', '확인 필요')}㎡ · "
                            f"{comparison.get('scope_label') or '같은 법정동'} · 최근 {comparison.get('period_months', '?')}개월")
                    if type(price) is int:
                        line += ' · 최고 분양가 ' + money(price)
                    if type(median) is int:
                        line += f" · 거래 {len(comparison.get('transactions', []))}건 중위 {money(median)}"
                    st.markdown(line)
                    st.caption(safety_margin(comparison)[1] if type(median) is int
                               else '비교 가능한 거래가 부족해 중위금액과 차이를 계산하지 않았습니다.')
                    rows = comparison.get('nearby_apartments') or []
                    if rows:
                        st.dataframe([{'단지': r.get('name'), '법정동': r.get('district'), '전용면적(㎡)': r.get('area'),
                                       '준공연도': r.get('build_year'), '거래일': r.get('date'),
                                       '층': r.get('floor') or '확인 못 함',
                                       '거래금액': money(r['price_won']) if type(r.get('price_won')) is int else '확인 못 함'}
                                      for r in rows], hide_index=True)
                # 같은 주의 문장이 주택형마다 붙어 오므로 한 번만 적습니다.
                st.caption('최근 12개월 동안 취소되지 않은 실거래 중 전용면적과 준공연도가 비슷한 거래를 비교합니다. 같은 법정동에서 '
                           '3건이 안 되면 경계를 맞댄 인접 법정동, 그래도 안 되면 같은 시·군·구로 넓힙니다. 직선거리 기준 주변 단지 목록은 아닙니다.')
                for note in dict.fromkeys(c.get('limitations', '') for c in comparisons if c.get('limitations')):
                    st.caption(note)
                source = (contexts.get('market') or {}).get('source_url')
                if source:
                    st.link_button('국토교통부 실거래 자료 출처', source)
        if reports.get('market'):
            expert_more('market', reports['market'], evidence)
        else:
            st.caption('시세 의견이 아직 없습니다.')

    with location_tab:
        location = contexts.get('location') or {}
        bars = place_bars(location.get('places'))
        if bars:
            st.html(bars)
        else:
            st.caption(location.get('reason') or '생활시설 자료를 확인하지 못했습니다.')
        if reports.get('location'):
            expert_brief('location', reports['location'], evidence)
        else:
            st.caption('입지 의견이 아직 없습니다.')
        if bars:
            limits = [str(note) for note in location.get('limitations') or []]
            if limits:
                st.caption(' · '.join(limits))

    with money_tab:
        notes = []
        units = facts.get('unit_plans', [])
        scenarios = {s.get('unit_scope'): s for s in (contexts.get('cash_plan') or {}).get('scenarios', [])}
        if units:
            # 주택형·층마다 펼침을 하나씩 두지 않고, 하나를 골라 그 회차만 봅니다.
            scopes = [unit.get('unit_scope') or '주택형 확인 필요' for unit in units]
            picked = st.selectbox('주택형 · 층', range(len(units)), format_func=lambda i: scopes[i], key='unit_' + key)
            unit = units[picked]
            rows = payment_rows(unit)
            if rows:
                st.html(payment_table(unit, rows))
            else:
                st.write('확인 못 함 · 공고문 납부표의 금액 또는 일정 확인이 필요합니다.')
            if unit.get('cost_scope'):
                notes.append(str(unit['cost_scope']))
            scenario = scenarios.get(unit.get('unit_scope'))
            if scenario and scenario.get('status') == 'range':
                notes.append('날짜가 기간으로 적힌 회차가 있어 하루에 필요한 최대 현금은 계산하지 않았습니다')
            elif scenario and scenario.get('max_cash_need_won') is not None:
                st.write(f"최대 필요 현금 {money(scenario['max_cash_need_won'])} · {scenario['scope']}")
                st.dataframe(scenario['schedule'], hide_index=True)
        else:
            st.caption('공고문 납부표를 확인하지 못했습니다.')
        for heading, fields in [('중도금 대출', {'loan_regulation'}),
                                ('전매 제한과 거주 의무', {'resale_restriction', 'residence_obligation', 'rewinning_restriction'})]:
            # 값이 비어 있는 규칙은 "대출 규제 ·"처럼 빈 줄만 남으므로 뺍니다.
            selected = [rule for rule in verified if rule.get('field') in fields and str(rule.get('value') or '').strip()]
            if selected:
                st.html(f'<div class="rp-rules"><p>{escape(heading)}</p><dl>' + ''.join(
                    f"<dt>{escape(str(FIELD_LABELS.get(rule.get('field'), rule.get('field'))))}</dt>"
                    f"<dd>{escape((str(rule.get('value') or '') + ' ' + str(rule.get('unit') or '')).strip())}</dd>"
                    for rule in selected) + '</dl></div>')
        regulation = facts.get('regulation') or {}
        if regulation:
            if regulation.get('status') != 'verified':
                notes.append('이 지역의 규제는 공고별 공식 자료에서 확인해야 합니다')
            notes.append('실제 대출 가능액은 금융기관 심사로 정해집니다')
        if notes:
            st.caption('. '.join(notes) + '.')
        with st.expander('내 현금과 비교하기 · 선택'):
            budget = st.number_input('마련 가능한 현금(만원)', min_value=0, value=0, key='cash_' + key)
            if st.button('현금 차이 확인', key='compare_' + key):
                for scenario in scenarios.values():
                    if scenario.get('max_cash_need_won') is None:
                        st.write(f"{scenario['unit_scope']} · 납부 가능 구간 때문에 일별 최대 현금은 계산할 수 없습니다.")
                        continue
                    difference = scenario['max_cash_need_won'] - budget * 10000
                    st.write(f"{scenario['unit_scope']} · " + (f'{difference:,}원 추가 마련 필요' if difference > 0 else '입력 현금이 해당 시나리오의 최대 필요 현금 이상입니다.'))
                st.caption('개인 대출 실행 가능 여부와 신청 자격은 별도 확인이 필요합니다.')

    with source_tab:
        # 같은 원문 한 줄을 쓰는 규칙이 수십 개라, 원문 한 줄마다 한 번만 적고 쓰인 곳을 모읍니다.
        quotes = {}
        for rule in verified:
            for evidence_id in rule.get('evidence_ids', []):
                source = evidence.get(evidence_id) or {}
                if source.get('source_type') in {'official_api', 'market_data', 'location_data'}:
                    continue
                entry = quotes.setdefault((source.get('quote', ''), source.get('pdf_page')),
                                          {'source': source, 'fields': set(), 'scopes': []})
                entry['fields'].add(FIELD_LABELS.get(rule.get('field'), rule.get('field')))
                scope = rule.get('unit_scope') or rule.get('route')
                if scope and scope not in entry['scopes']:
                    entry['scopes'].append(scope)
        if quotes:
            st.write(f'공고문에서 확인한 원문 {len(quotes)}곳')
            ordered = sorted(quotes.items(), key=lambda item: (item[0][1] or 0, item[0][0]))
            source_tables([item for item in ordered if '|' in item[0][0]])
            for (quote, page), entry in ordered:
                if '|' in quote:
                    continue
                scopes = entry['scopes']
                where = (', '.join(scopes[:4]) + (f' 외 {len(scopes) - 4}곳' if len(scopes) > 4 else '')) if scopes else ''
                st.markdown(f"**PDF {page or '?'}쪽** · {' · '.join(sorted(entry['fields']))}" + (f' · {where}' if where else ''))
                st.caption(quote)
        caps = (facts.get('regulation') or {}).get('price_cap_sources') or {}
        if caps:
            st.write('분양가상한제 출처별 확인')
            st.write('• 청약홈 API: ' + caps.get('api', {}).get('label', '미확인'))
            doc = caps.get('document', {})
            st.write('• 모집공고문: ' + doc.get('label', '미확인'))
            for eid in doc.get('evidence_ids', []):
                source = evidence.get(eid, {})
                st.caption(citation_line(source))
            if caps.get('conflict'):
                st.warning('API와 공고문 표시가 달라 원문과 최신 기준을 다시 확인해야 합니다.')
        for rule in verified:
            correction = rule.get('correction')
            if correction and correction.get('status') == 'approved':
                st.write(f"정정 검토 에이전트 승인: 원문 `{correction.get('original_quote', '')}` → {correction.get('approved_value_won', 0):,}원 · {correction.get('reason', '')}")
        cited = [evidence.get(eid, {}) for eid in analysis.get('citations', [])]
        if cited:
            with st.expander('판단에 쓴 공공 자료'):
                for line in dict.fromkeys(citation_line(source) for source in cited):
                    st.caption(line)
        st.caption('분석 기준 버전 ' + analysis['policy_version'])
        if source_footer:
            source_footer()


@st.dialog('공고 상세', width='large')
def notice_detail(item, group):
    """카드 아래로 펼치지 않고 큰 대화창에 상세 보고서를 띄웁니다. 목록은 그대로 두고 한 공고만 깊게 봅니다.
    대화창 안의 고르기·탭은 대화창만 다시 그리므로, 저장소도 여기서 따로 엽니다.

    머리에는 결론(공고명 · 별점)을 먼저 둡니다. 운영자가 쓰는 수집·분석 단추와 처리 기록은
    사용자가 읽을 것이 아니므로 원문 탭 맨 아래로 내립니다."""
    notice,route,key,analysis,current,models,selection,scoped=(item[name] for name in
        ('notice','route','key','analysis','current','models','selection','scoped'))
    pipeline_flag=f"pipeline_run_{notice['notice_id']}"
    link=''
    if notice.get('house_manage_no'):
        endpoint='selectAPTRemndrLttotPblancDetailView.do' if route['kind']=='residual' else 'selectAPTLttotPblancDetailView.do'
        url=f"https://www.applyhome.co.kr/ai/aia/{endpoint}?houseManageNo={notice['house_manage_no']}&pblancNo={notice['pblanc_no']}"
        link=f' · <a href="{escape(url)}" target="_blank" rel="noopener noreferrer">공식 공고 ↗</a>'
    st.html(f'<div class="u-dh s-dh"><div><p class="u-kick">{escape(item.get("kicker",""))} · {escape(item.get("meta",""))}{link}</p>'
            f'<p class="u-dtitle">{escape(notice["name"])}</p></div>'
            f'{result_markup(item.get("rating"), item.get("verdict"))}</div>')
    try:
        repo=open_repository()
    except Exception:
        st.error('분석 저장소에 연결하지 못했습니다.')
        return
    try:
        def supply_box():
            with st.expander(route['label']+' 주택형별 공급 세대'):
                st.write('공급 위치: '+notice['address'])
                if selection['items']:
                    st.caption('층별 분양가·납부금은 해당 주택형의 공고문 전체 가격표이며, 각 층이 이 공급 유형에 배정됐다는 뜻은 아닙니다.')
                    st.dataframe([{'주택형': item['type'], '공급 세대수': item['count'], '최고 분양가': money(item['price']*10000) if item['price'] is not None else '확인 필요'} for item in selection['items']], hide_index=True)
                if not selection['complete']:
                    st.caption('공급 유형별 물량을 확인하지 못한 주택형은 표시하지 않습니다. 청약홈 원문을 확인해 주세요.')
        # 단추는 원문 탭 맨 아래에 있고, 눌리면 표시만 남깁니다. 대화창이 다시 그려질 때 여기서 실행합니다.
        base_requested = st.session_state.pop(pipeline_flag, False)
        if base_requested:
            started=perf_counter()
            with st.spinner('공식 원문과 근거를 확인하고 있습니다.'):
                try:
                    outcome=process_notice(notice,repo,product="subscription")
                    st.session_state.setdefault('subscription_outcomes',{})[notice['notice_id']]=outcome
                except Exception as exc:
                    message=str(exc) if getattr(exc,'stage',None) else '처리 연결 또는 응답 확인 필요: '+type(exc).__name__
                    outcome={'status':'failed','issues':[message], 'total_seconds':perf_counter()-started}
                    st.session_state.setdefault('subscription_outcomes',{})[notice['notice_id']]=outcome
            # 저장된 기록은 그대로 두고, 보여 줄 때 공식 값과 어긋난 숫자만 바로잡습니다.
            analysis=correct_figures(repo.get_published(key))
            if analysis:
                if not showable(analysis):
                    analysis=None
        scope_notes=[]
        if analysis and route['kind']=='special':
            scoped = shown_special(repo,analysis,models)
            if not scoped and selection['complete'] and selection['items']:
                special_requested = base_requested or st.button('특별공급 분석·검토',key=f"special_analysis_{notice['notice_id']}")
                if special_requested:
                    with st.spinner('특별공급 주택형에 맞춰 분석하고 독립 검토하고 있습니다.'):
                        try:
                            scoped=prepare_special_analysis(repo,key,analysis,models)
                            if scoped.get('status') in {'published','held'}:
                                st.rerun()
                        except Exception:
                            scoped={'status':'failed','issues':['특별공급 분석 연결 또는 응답을 확인해 주세요.']}
            if scoped and scoped.get('status')!='published':
                scope_notes=[STATUS.get(scoped.get('status'),scoped.get('status','확인 필요'))]+['• '+str(issue) for issue in scoped.get('issues',[])]
        outcome=st.session_state.get('subscription_outcomes',{}).get(notice['notice_id'])
        if not outcome and current.get('status')=='held' and current.get('evidence_version'):
            from dataclasses import asdict
            from notice_repository import fingerprint
            from subscription_analysis import POLICY_VERSION
            outcome_id=fingerprint([asdict(key),current['version'],current['evidence_version'],POLICY_VERSION])
            outcome=repo.get_record('outcome',outcome_id)

        def operator_tools():
            """처리 기록과 수집·분석 단추. 사용자 결론 뒤, 원문 탭 맨 아래에 둡니다."""
            with st.container(key=f"sub_ops_{notice['notice_id']}"):
                st.html('<p class="u-ops-h">처리 기록</p>')
                if route['kind']=='special' and scoped and scoped.get('status')=='published':
                    st.caption('특별공급 주택형을 기준으로 독립 검토한 분석입니다.')
                for line in scope_notes:
                    st.write(line)
                if outcome:
                    st.write(STATUS.get(outcome['status'],outcome['status']))
                    for correction in outcome.get('correction_reviews',[]):
                        label='승인' if correction.get('status')=='approved' else '보류'
                        st.write(f"정정 검토 에이전트 {label}: 원문 `{correction.get('original_quote','')}` → {correction.get('proposed_value_won',0):,}원 · {correction.get('reason','')}")
                    if outcome.get('issues'):
                        if outcome['status'] in {'needs_review','needs_source'}:
                            for detail in validation_hold_details(outcome):
                                st.write(detail)
                        elif outcome['status']=='held':
                            st.write('자동 검토를 마친 뒤에도 다음 사항을 확인하지 못했습니다.')
                            for issue in outcome['issues']:
                                st.write('• '+str(issue))
                        else:
                            st.write(outcome['issues'])
                    if outcome.get('review_attempts') is not None:
                        st.caption(f"분석·검토 {outcome['review_attempts']}회 / 최대 {outcome.get('max_review_attempts',3)}회")
                    st.caption(f"처리 시간 {outcome.get('total_seconds',outcome.get('seconds',0)):.1f}초")
                st.button('공식 공고 수집·분석·검토',key=f"pipeline_{notice['notice_id']}_{group}",
                          on_click=st.session_state.update,kwargs={pipeline_flag:True})

        if analysis and route['kind']=='special' and scoped and scoped.get('status')=='published':
            render_analysis(scoped['analysis'],source_footer=operator_tools,models=models,base_facts=analysis.get('facts'),supply_box=supply_box)
        elif analysis and route['kind']!='special':
            render_analysis(analysis,selection,models,source_footer=operator_tools,route_label=route['label'],models=models,supply_box=supply_box)
        else:
            st.info('특별공급에 해당하는 주택형으로 분석·검토가 완료되면 추천과 결론이 표시됩니다.' if analysis
                    else '원문 검증과 검토가 끝난 분석에만 결론과 별점이 표시됩니다.')
            supply_box()
            operator_tools()
    finally:
        repo.close()


def render_subscription_page():
    if not configured():
        st.title('분양 청약')
        st.warning('공공데이터 서비스 인증 설정을 확인해 주세요.')
        return
    today_value=today()
    # 들어오면 바로 보여 줍니다. 누를 버튼을 하나 두면, 화면이 비어 있는 것이 자료가 없어서인지
    # 아직 안 눌러서인지 알 수 없습니다. 한 시간 동안은 받아 둔 것을 씁니다.
    if 'subscription_notices' not in st.session_state:
        with st.spinner('청약홈에서 공고를 불러오고 있습니다.'):
            try:
                st.session_state.subscription_notices=cached_subscription_notices(
                    today_value-timedelta(days=LOOKBACK_DAYS), today_value)
                st.session_state.subscription_notice_error=''
            except Exception:
                st.session_state.subscription_notices=[]
                st.session_state.subscription_notice_error='청약홈 조회 연결을 확인한 뒤 다시 시도해 주세요.'
    if st.session_state.get('subscription_notice_error'):
        st.error(st.session_state.subscription_notice_error)
    cards=visible_cards(st.session_state.get('subscription_notices',[]),today_value)
    cards.sort(key=lambda c: str(c['route'].get('start') or '9999-99-99'))
    def in_group(card, name):
        # 특별공급 물량이 없는 공고는 특별공급 칩에서 뺍니다. 볼 것이 없는데 자리만 찹니다.
        return (card['route'].get('group',card['route']['kind'])==name
                and (name!='special' or has_special_supply(card['notice'])))
    counts={name:sum(in_group(c,name) for c in cards) for name in GROUPS}
    # 볼 공고가 없는 유형은 탭에서 뺍니다. 모두 비었을 때만 특별공급 하나를 남깁니다.
    tabs=[name for name in GROUPS if counts[name]] or ['special']
    if st.session_state.get('subscription_group') not in tabs:
        st.session_state.pop('subscription_group',None)
    group=st.session_state.get('subscription_group') or tabs[0]
    filtered=[c for c in cards if in_group(c,group)]
    # 공통 머리 H3: 제목 한 줄과 오른쪽 끝 정렬, 아래에 건수가 붙은 밑줄 탭입니다.
    with st.container(horizontal=True, vertical_alignment='bottom', key='u_head_sub'):
        # 제목은 공급 유형과 상관없는 합계입니다. 한 공고가 여러 유형에 걸리므로 공고 수로 셉니다.
        total=len({c['notice']['notice_id'] for c in cards if any(in_group(c,name) for name in GROUPS)})
        st.html(f'<h2 class="u-h3">분양 청약 {total}건</h2>')
        order=st.selectbox('공고 정렬',['별점순','마감 임박순'],key='subscription_sort',label_visibility='collapsed',width=190)
    group=st.segmented_control('공급 유형',tabs,format_func=lambda g: f'{GROUPS[g]} {counts[g]}',
                               default=tabs[0],required=True,key='subscription_group',label_visibility='collapsed')
    if not filtered:
        st.info('앞으로 3주 안에 접수가 있는 이 유형의 공고가 없습니다.')
        return
    try:
        repo=open_repository()
    except Exception:
        st.error('분석 저장소에 연결하지 못했습니다.')
        return
    try:
        current_status={(row['provider'],row['source_id']):row for row in repo.current_list()}
        prepared=[]
        for card in filtered:
            notice,route=card['notice'],card['route']
            key=NoticeKey(notice['provider'],notice['notice_id'])
            # 저장된 기록은 그대로 두고, 보여 줄 때 공식 값과 어긋난 숫자만 바로잡습니다.
            analysis=correct_figures(repo.get_published(key))
            current=current_status.get((key.provider,key.source_id)) or {}
            processing={'status':current.get('status','discovered')}
            if analysis:
                prior=analysis.get('contexts') or {}
                if report_has_detailed_unit_counts(analysis) or report_has_supply_conflict(analysis) or report_has_merged_numbers(analysis) or report_has_balcony_conflict(analysis) or report_has_personal_eligibility(analysis) or ((not analysis.get('editorial_exception')) and report_has_uninformative_recommendations(analysis)) or report_has_duplicate_audience(analysis) or report_has_verbose_recommendations(analysis) or report_has_restriction_as_strength(analysis) or report_has_neutral_strengths(analysis) or unsupported_walkability((prior.get('expert_reports') or {}).get('location'),prior.get('location')):
                    analysis=None
                    processing={'status':'needs_review'}
            try:
                models=cached_house_types(notice['house_manage_no'],notice['pblanc_no'],route['kind']=='residual')
            except Exception:
                models=[]
            # 지난 일정은 routes 에서 빠지므로, 특별공급 접수가 있었는지는 원자료로 봅니다.
            special_dates=[{'kind':'special'}] if (notice.get('raw') or {}).get('SPSPLY_RCEPT_BGNDE') else []
            selection=route_selection(models,route,notice['routes']+special_dates)
            scoped = shown_special(repo,analysis,models) if analysis and route['kind']=='special' else None
            scoped_analysis = scoped.get('analysis') if scoped and scoped.get('status') == 'published' else None

            fallback=STATUS.get(processing['status'],'분석 준비 중') if processing['status'] != 'discovered' else '분석 준비 중'
            card_analysis = scoped_analysis if route['kind']=='special' else analysis
            scope_fallback = STATUS.get(scoped.get('status'), '특별공급 분석 준비 중') if scoped else '특별공급 분석 준비 중'
            # 결론 한 줄입니다. 별점은 공개된 분석에만 답니다.
            verdict_text = (card_analysis['verdict'] if card_analysis
                            else (scope_fallback if analysis and route['kind']=='special' else fallback))
            places = (card_analysis or {}).get('contexts') or {}
            prepared.append({'notice':notice,'route':route,'key':key,'analysis':analysis,'current':current,
                             'models':models,'selection':selection,'scoped':scoped,
                             'rating':(card_analysis or {}).get('rating'),'verdict':verdict_text,
                             'gap':gap_label(places.get('market'),selection),
                             'station':station_label(places.get('location')),
                             'kicker':f"{card['region']} · {card_units(route['label'],selection)}",
                             'meta':f"접수 {card_period(card['period'])}"})
        # 별점이 높은 공고부터 봅니다. 마감이 급하면 접수일 순으로 바꿉니다.
        if order=='별점순':
            prepared.sort(key=lambda item: (-(item['rating'] or 0), str(item['route'].get('start') or '9999-99-99')))
        for index,item in enumerate(prepared):
            # 두 장씩 한 줄에 놓습니다. 좁은 화면에서는 스트림릿이 한 줄에 한 장으로 접습니다.
            if index%2==0:
                columns=st.columns(2,gap='small')
            with columns[index%2], st.container(key=f"subcard_{item['notice']['notice_id']}_{group}"):
                notice,route,key,analysis,current,models,selection,scoped=(item[name] for name in
                    ('notice','route','key','analysis','current','models','selection','scoped'))
                # 하루만 받는 접수는 달력에 다 있으므로, 여러 날일 때만 기간을 함께 적습니다.
                line=item['station']+(' · '+item['meta'] if '~' in item['meta'] else '')
                st.html(notice_card(notice['name'],item['kicker'],line,card_calendar(route,today_value),item['verdict'],
                                    item['rating'],card_price(selection['items']),item['gap']))
                # 공공임대 카드처럼 카드 전체를 덮는 보이지 않는 단추입니다. 화면 읽기 프로그램은 이 이름을 읽습니다.
                if st.button(f"상세 · {notice['name']}",key=f"sub_open_{notice['notice_id']}_{group}",width='stretch'):
                    notice_detail(item,group)
        st.caption('서울·경기에서 앞으로 3주 안에 접수가 있는 공고입니다. 역까지는 직선거리이고, 시세는 비슷한 집의 최근 거래 중간값입니다.')
    finally:
        repo.close()


def render_operations():
    st.subheader('공공임대·청약 처리 기록')
    try:
        repo=open_repository()
        try:
            jobs=repo.jobs()
            st.dataframe([{'작업':j['id'],'상태':j['state'],'실패 이유':j['error'] or ''} for j in jobs],hide_index=True)
            current=repo.current_list()
            if current:
                selected=st.selectbox('처리 공고',range(len(current)),format_func=lambda i: current[i]['provider']+' · '+current[i]['source_id'],key='pipeline_operator_notice')
                row=current[selected]
                key=NoticeKey(row['provider'],row['source_id'])
                bundle=repo.get_current_bundle(key)
                st.write('현재 상태',row['status'])
                st.write('원문 버전',row['version'])
                history=repo.analysis_history(key)
                st.write('작성·검토 횟수',len(history))
                for entry in history:
                    with st.expander('분석 '+entry['analysis_id']):
                        st.write(entry)
                if row['status'] != 'cancelled' and st.button('공식 원문 다시 확인하고 처리',key='pipeline_operator_retry'):
                    try:
                        if '청약' in key.provider:
                            result=process_notice(bundle.facts,repo,product='subscription')
                        else:
                            result=process_notice(bundle.facts,repo,product='rental')
                        st.write(result['status'],result.get('issues',[]))
                    except Exception as exc:
                        st.warning('재처리 실패: '+type(exc).__name__)
                with st.expander('원문 변경 이력'):
                    st.write([{'버전':b['version'],'첨부 수':len(b['attachments'])} for b in repo.history(key)])
        finally:
            repo.close()
    except Exception:
        st.warning('공고 분석 저장소 연결을 확인해 주세요.')
