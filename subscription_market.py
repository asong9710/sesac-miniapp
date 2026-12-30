"""공식 실거래 조회와 명시된 비교 범위 필터. 접근 불가를 거래 없음으로 취급하지 않는다."""
from datetime import date
from calendar import monthrange
from statistics import median
import os
import json
from pathlib import Path
from functools import lru_cache
import xml.etree.ElementTree as ET
import requests

SOURCE = 'https://www.data.go.kr/data/15126468/openapi.do'
ENDPOINT = 'https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev'


def months_before(day, months):
    total = day.year * 12 + day.month - 1 - months
    year, month = divmod(total, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def compare_transactions(rows, facts, as_of):
    target = facts.get('comparison') or {}
    if not all(target.get(k) for k in ('area','build_year','districts')):
        return {'status':'needs_source','reason':'비교 면적·준공연도·생활권 확인 필요','transactions':[]}
    def eligible(row, months):
        try:
            # 읍·면 지역은 실거래 응답의 동 이름이 "진위면 갈곶리"처럼 리까지 붙어 옵니다.
            # 이름이 정확히 같아야만 받으면 진위역 서희스타힐스처럼 읍·면 단지는 거래가 0건이 됩니다.
            return (not row.get('cancelled')
                    and any(row['district']==d or str(row['district']).startswith(d+' ') for d in target['districts'])
                    and .9 * target['area'] <= row['area'] <= 1.1 * target['area']
                    and abs(row['build_year'] - target['build_year']) <= 5
                    and months_before(as_of,months) <= date.fromisoformat(row['date']) <= as_of)
        except (KeyError,TypeError,ValueError):
            return False
    selected = [r for r in rows if eligible(r,12)]
    months = 12
    if len(selected) < 3:
        selected = [r for r in rows if eligible(r,24)]
        months = 24
    latest_by_building={}
    for row in selected:
        name=str(row.get('name') or '').strip()
        if not name:
            continue
        identity=(name,row['district'],row['build_year'])
        if identity not in latest_by_building or row['date'] > latest_by_building[identity]['date']:
            latest_by_building[identity]=row
    nearby=[{key:row.get(key) for key in ('name','district','area','build_year','date','price_won','floor','source_url')}
            for row in sorted(latest_by_building.values(),key=lambda row:row['date'],reverse=True)[:8]]
    price=target.get('price_won')
    median_price=int(median(r['price_won'] for r in selected)) if len(selected)>=3 else None
    return {'status':'verified' if len(selected) >= 3 else 'needs_source', 'transactions':selected,
            'median_price_won':median_price, 'nearby_apartments':nearby,
            'supply_price_won':price if type(price) is int else None,
            'difference_won':price-median_price if type(price) is int and median_price is not None else None,
            'period_months':months,'checked_at':as_of.isoformat(),'source_url':SOURCE,
            'reason':'' if len(selected)>=3 else '비교 가능한 실거래 3건 미만',
            'comparison':target, 'limitations':'같은 법정동의 신고 거래이며 직선거리·도보권을 뜻하지 않습니다. 분양가는 주택형별 최고가이며 확장비와 옵션의 포함 여부는 공고문을 확인해야 합니다. 거래 시점·연식·층·면적 차이가 있어 차액은 확정 수익이 아닙니다.'}


def fetch_month(code, month, key):
    rows, page = [], 1
    while True:
        response = requests.get(ENDPOINT, params={'serviceKey':key,'LAWD_CD':code,'DEAL_YMD':month,'numOfRows':1000,'pageNo':page}, timeout=20)
        response.raise_for_status()
        root = ET.fromstring(response.content)
        if root.findtext('.//resultCode') not in ('000','00'):
            raise ValueError('실거래 API 접근 권한 또는 응답 확인 필요')
        items = root.findall('.//item')
        for item in items:
            raw = {c.tag:(c.text or '').strip() for c in item}
            try:
                rows.append({'name':raw.get('aptNm'), 'district':raw['umdNm'], 'area':float(raw['excluUseAr']),
                             'build_year':int(raw['buildYear']), 'date':date(int(raw['dealYear']),int(raw['dealMonth']),int(raw['dealDay'])).isoformat(),
                             'price_won':int(raw['dealAmount'].replace(',',''))*10000,
                             'floor':raw.get('floor') or '',
                             'cancelled':bool(raw.get('cdealDay') or raw.get('cdealType')), 'source_url':SOURCE})
            except (KeyError,ValueError):
                continue
        if page*1000 >= int(root.findtext('.//totalCount') or len(items)):
            return rows
        page += 1


@lru_cache(maxsize=1)
def _legal_dong_reference():
    try:
        return json.loads((Path(__file__).parent/'data/legal_dong_seoul_gyeonggi.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return {'rows':[]}


def _resolve_from_official_codes(address):
    tokens=str(address or '').split()
    if not tokens:
        return None
    province={'서울':'서울특별시','서울특별시':'서울특별시','경기':'경기도','경기도':'경기도'}.get(tokens[0])
    ref=_legal_dong_reference()
    matches={(code,dong) for sido,county,dong,code in ref.get('rows',[])
             if sido==province and all(part in tokens for part in county.split()) and dong in tokens}
    if len(matches)!=1:
        return None
    code,dong=next(iter(matches))
    return {'lawd_code':code,'district':dong,'source_url':ref.get('source',''),
            'code_reference_date':ref.get('source_date','')}


def resolve_market_address(address):
    from surroundings import kakao_key
    key = kakao_key()
    if not key:
        return _resolve_from_official_codes(address)
    try:
        response = requests.get('https://dapi.kakao.com/v2/local/search/address.json',
            params={'query': address, 'analyze_type': 'exact'},
            headers={'Authorization':'KakaoAK '+key},timeout=15)
        response.raise_for_status()
        records = response.json().get('documents', [])
    except (requests.RequestException, ValueError):
        return _resolve_from_official_codes(address)
    if len(records) != 1:
        return _resolve_from_official_codes(address)
    info = records[0].get('address') or {}
    code = info.get('b_code') or ''
    if len(code) != 10 or not info.get('region_3depth_name'):
        return _resolve_from_official_codes(address)
    return {'lawd_code':code[:5], 'district':info['region_3depth_name'],
            'source_url':'https://developers.kakao.com/docs/latest/ko/local/dev-guide#address-coord'}


def comparison_targets(facts, address):
    try:
        year = int(str(facts.get('move_in') or '')[:4])
    except ValueError:
        return []
    return [{'area':model['area'],'build_year':year,'year_basis':'입주예정연도',
             'districts':[address['district']], 'lawd_code':address['lawd_code'],
             'unit_scope':model.get('type'),'price_won':model.get('price_won'),
             'address_source':address.get('source_url')}
            for model in facts.get('housing_types',[]) if model.get('area')]


def fetch_market_context(facts, as_of):
    # 공공데이터포털에서 실거래 API 사용 승인을 받은 계정의 공통 키도 사용할 수 있다.
    key = (os.getenv('MOLIT_API_KEY') or os.getenv('MYHOME_API_KEY') or '').strip()
    if not key:
        return {'status':'needs_source', 'reason':'공공데이터포털 실거래 API 활용 신청 및 인증 설정 필요', 'source_url':SOURCE}
    try:
        address=resolve_market_address(facts.get('address') or '')
        targets=comparison_targets(facts,address) if address else []
        if not targets:
            return {'status':'needs_source','reason':'공식 주소의 법정동 코드·면적·입주연도 확인 필요','source_url':SOURCE}
        rows=[]
        for offset in range(24):
            rows.extend(fetch_month(targets[0]['lawd_code'],months_before(as_of.replace(day=1),offset).strftime('%Y%m'),key))
        comparisons=[compare_transactions(rows,{'comparison':target},as_of) for target in targets]
        status=('verified' if all(c['status']=='verified' for c in comparisons) else
                'partial' if any(c['status']=='verified' for c in comparisons) else 'needs_source')
        return {'status':status,
                'unit_comparisons':comparisons,'source_url':SOURCE,'checked_at':as_of.isoformat(),
                'reason':'' if all(c['status']=='verified' for c in comparisons) else '일부 주택형의 비교 거래가 부족합니다.'}
    except (requests.RequestException,ET.ParseError,ValueError):
        return {'status':'needs_source','reason':'실거래 API 활용 승인 여부, 인증 및 응답 확인 필요','source_url':SOURCE}
