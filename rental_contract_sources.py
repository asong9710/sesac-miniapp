"""서버가 만든 원문 구간을 식별자로 연결한다. 인용문을 생성·수정하지 않는다."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import re

SOURCE_CATALOG_VERSION='source-spans-2'
UNIT_ALIASES={'명':('명','인'),'인':('명','인'),'%':('퍼센트','%'),'%p':('퍼센트포인트','%p'), '㎡':('㎡','제곱미터')}
UNITS={'원','만원','천원','억원','백만원','원/월','명','인','세','년','개월','일','점','㎡','%','%p','회','호','순위'}
PRIVATE_LINE=re.compile(r'(?:\b1[568]\d{2}-\d{4}\b)|(?:\b\d{2,4}[-)]\s*\d{3,4}[- ]\d{4}\b|[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,})')


def source_catalog(documents):
    result={}
    for index,d in enumerate(documents):
        for page in d.get('pages',[]):
            text=page.get('text','');parts=[];start=0;offset=0
            for line in text.splitlines(keepends=True):
                end=offset+len(line)
                if PRIVATE_LINE.search(line):
                    if offset>start:parts.append(text[start:offset])
                    start=end
                elif end-start>1600 and offset>start:
                    parts.append(text[start:offset]);start=offset
                offset=end
            if offset>start:parts.append(text[start:offset])
            for n,part in enumerate(parts):
                if not part.strip():continue
                identity=f's{index}p{page["pdf_page"]}n{n}'
                result[identity]={'id':identity,'document_index':index,'document_sha256':d['sha256'],
                                  'pdf_page':page['pdf_page'],'quote':part}
    return result


def _decimal(value):
    if isinstance(value,bool) or value is None:return None
    token=str(value).strip()
    if ',' in token and not re.fullmatch(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?',token):return None
    try:
        if not re.fullmatch(r'\d[\d,]*(?:\.\d+)?',token):return None
        result=Decimal(token.replace(',',''))
        return result if result.is_finite() else None
    except InvalidOperation:return None


COUNT_UNITS={'명','인','세','회','호','순위'}


def normalize_quantity(value,unit):
    number=_decimal(value)
    if number is None or number>Decimal('1e16'):return None
    if unit in COUNT_UNITS and number!=number.to_integral_value():return None
    return number


SOURCE_UNITS=sorted(set(UNITS)|{'원/㎡','만원/㎡','원/제곱미터','원/년','세대','인가구','제곱미터','퍼센트포인트','퍼센트'},key=len,reverse=True)
UNIT_PATTERN='|'.join(re.escape(unit) for unit in SOURCE_UNITS)
NUMBER_PATTERN=re.compile(r'(?<![\d.,])\d[\d,]*(?:\.\d+)?')


def numeric_supported(value,unit,quote):
    wanted=_decimal(value)
    if wanted is None or unit not in UNITS:return False
    aliases=set(UNIT_ALIASES.get(unit,(unit,)))
    if unit in ('명','인'):aliases.add('인가구')
    if unit=='원/월' and '월' in quote:aliases.add('원')
    headers=list(re.finditer(r'단위\s*[:：]\s*('+UNIT_PATTERN+r')',quote))
    for match in NUMBER_PATTERN.finditer(quote):
        if _decimal(match[0])!=wanted:continue
        tail=quote[match.end():].split('\n',1)[0].lstrip()
        explicit=re.match('('+UNIT_PATTERN+')',tail)
        if explicit:
            actual=explicit[1]
            # 긴 단위부터 읽어 세대/세, 원/㎡/원을 구분한다.
            remainder=tail[explicit.end():]
            if remainder.startswith('/') or actual not in aliases:continue
            if remainder and remainder[0].isalpha() and not re.match(r'(?:이하|이상|미만|초과|가구|당|씩|의|을|를|은|는|이|가|에|로|으로|까지|부터|후|전|경과|납입)',remainder):continue
            return True
        # 명시 단위가 없는 실제 표 값에만 가장 가까운 앞 단위 표제를 적용한다.
        if tail and re.match(r'[가-힣A-Za-z/]',tail) and not re.match(r'(?:이하|이상|미만|초과)',tail):continue
        before=[header for header in headers if header.end()<=match.start()]
        if not before or before[-1][1] not in aliases:continue
        line=quote[quote.rfind('\n',0,match.start())+1:quote.find('\n',match.end()) if '\n' in quote[match.end():] else len(quote)]
        if unit in ('원','만원','천원','억원','백만원','원/월'):
            remaining=NUMBER_PATTERN.sub('',line)
            if ',' not in match[0] and re.search(r'[가-힣]',remaining) and not re.search(r'소득|자산|금액|가액|보증금|임대료|한도',remaining):continue
        return True
    # 표가 ``24,500만원``처럼 만원 단위로만 제시한 금액을 계산 입력에서
    # 원으로 정규화할 때, 정확한 정수 환산만 허용한다. 원문 인용 안에
    # 금액과 단위가 붙어 있어야 하며 면적당 단위는 위 단계에서 제외된다.
    if unit=='원':
        factors={'만원':Decimal(10000),'천원':Decimal(1000),'억원':Decimal(100000000),'백만원':Decimal(1000000)}
        for match in re.finditer(r'(?<![\d.,])(\d[\d,]*(?:\.\d+)?)[\s)]*(만원|천원|억원|백만원)(?!\s*/)',quote):
            original=_decimal(match[1])
            if original is not None and original*factors[match[2]]==wanted:return True
    return False


def count_condition_supported(question,operator,value,quote):
    if question.get('unit') not in ('명','인') or '자녀' not in question.get('label',''):return False
    text=re.sub(r'\([^)]*\)','',re.sub(r'\s+','',quote))
    if (operator=='>=' and value==1 or operator=='>' and value==0):
        return bool(re.search(r'자녀(?:가|를)?(?:있는|있음|있을|둔|양육)',text))
    if operator in ('=','<=') and value==0:return bool(re.search(r'자녀(?:가)?(?:없는|없음|없거나)',text))
    return False


def numeric_facts(documents,catalog=None):
    catalog=catalog or source_catalog(documents);facts={}
    for source in catalog.values():
        for n,m in enumerate(re.finditer(r'(?<![\d.,])(\d{1,3}(?:,\d{3})+(?:\.\d+)?)\s*(만원|천원|억원|원)',source['quote'])):
            value=_decimal(m[1])
            if value is None:continue
            tail=source['quote'][m.end():]
            if tail.startswith('/') and not tail.startswith('/월'):continue
            actual_unit=m[2]+'/월' if tail.startswith('/월') else m[2]
            identity=f'f_{source["id"]}_{n}'
            facts[identity]={'id':identity,'value':int(value) if value==int(value) else float(value),
                            'unit':actual_unit,'evidence_ids':[source['id']]}
    # 기존 소득/자산 표 파서가 반환하는 열·가구수 맥락은 생성·검토용 보조 자료다.
    # 실제 값의 승인 근거는 위 원문 구간과 아래 원문 검증을 거친다.
    from rental_source_tables import asset_table_facts
    facts.update(asset_table_facts(documents))
    return facts


def bind_source_contract(contract,documents):
    result=deepcopy(contract);catalog=source_catalog(documents);used=set()
    conditions={c['id']:c for c in result.get('conditions',[])}
    for item in result.get('questions',[])+result.get('conditions',[])+result.get('calculations',[]):
        refs=item.get('evidence_ids') or []
        if not refs or any(identity not in catalog for identity in refs):raise ValueError('원문 구간 식별자 누락 또는 불일치')
        used.update(refs)
    for c in conditions.values():c.setdefault('value_evidence_ids',list(c['evidence_ids']))
    for page in result.get('pages',[]):
        support=[s['id'] for s in catalog.values() if s['document_sha256']==page['document_sha256'] and s['pdf_page']==page['pdf_page']]
        if page.get('role')=='eligibility' and not support:raise ValueError('자격 페이지 원문 구간 누락')
        for cid in page.get('condition_ids',[]):
            if cid not in conditions:raise ValueError('페이지 조건 참조 누락')
            # 반복 요약 페이지의 원문도 보존한다. 이 구간은 수치값 검증에는 사용하지 않는다.
            conditions[cid]['evidence_ids']=list(dict.fromkeys(conditions[cid]['evidence_ids']+support))
            used.update(support)
    result['source_catalog_version']=SOURCE_CATALOG_VERSION
    result['evidence']={identity:{k:catalog[identity][k] for k in ('document_sha256','pdf_page','quote')} for identity in sorted(used)}
    return result
