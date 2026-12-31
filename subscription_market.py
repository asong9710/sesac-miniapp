"""공식 실거래 조회와 명시된 비교 범위 필터. 접근 불가를 거래 없음으로 취급하지 않는다."""
from datetime import date
from calendar import monthrange
from concurrent.futures import ThreadPoolExecutor
from statistics import median
import os
import re
import json
from pathlib import Path
from functools import lru_cache
import xml.etree.ElementTree as ET
import requests

from web_retry import send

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
    home_code = target.get('lawd_code')
    def in_dong(row, dong, code):
        # 읍·면 지역은 실거래 응답의 동 이름이 "진위면 갈곶리"처럼 리까지 붙어 옵니다.
        # 다른 시·군·구에 같은 이름의 동이 있을 수 있어 코드가 있으면 코드도 맞춥니다.
        return ((row['district']==dong or str(row['district']).startswith(dong+' '))
                and (not code or not row.get('lawd_code') or row['lawd_code']==code))
    def in_scope(row, scope):
        if scope == '법정동':
            return any(in_dong(row, d, home_code) for d in target['districts'])
        if scope == '인접동':
            return any(in_dong(row, n['district'], n.get('lawd_code')) for n in target.get('neighbors') or [])
        return not home_code or not row.get('lawd_code') or row['lawd_code']==home_code
    def eligible(row, scope):
        try:
            return (not row.get('cancelled') and in_scope(row, scope)
                    and .9 * target['area'] <= row['area'] <= 1.1 * target['area']
                    and abs(row['build_year'] - target['build_year']) <= 5
                    and months_before(as_of,12) <= date.fromisoformat(row['date']) <= as_of)
        except (KeyError,TypeError,ValueError):
            return False
    # 같은 법정동 → 인접 법정동 → 같은 시·군·구 순으로, 모두 최근 12개월에서 3건이 모이는
    # 첫 범위를 씁니다. 같은 동에 비슷한 신축이 없는 단지(청계·장안 소형 등)도 비교가 됩니다.
    months, selected = 12, []
    for scope in ('법정동','인접동','시군구'):
        selected = [r for r in rows if eligible(r, scope)]
        if len(selected) >= 3:
            break
    if len(selected) < 3:
        scope = '법정동'
        selected = [r for r in rows if eligible(r, scope)]
    names = '·'.join(n['district'] for n in target.get('neighbors') or [])
    area_label = {'법정동':'같은 법정동','인접동':f'인접 법정동({names})' if names else '인접 법정동',
                  '시군구':'같은 시·군·구'}[scope]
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
            'scope':scope, 'scope_label':area_label,
            'comparison':target, 'limitations':area_label+'의 신고 거래이며 직선거리·도보권을 뜻하지 않습니다. 분양가는 주택형별 최고가이며 확장비와 옵션의 포함 여부는 공고문을 확인해야 합니다. 거래 시점·연식·층·면적 차이가 있어 차액은 확정 수익이 아닙니다.'}


def fetch_month(code, month, key):
    rows, page = [], 1
    while True:
        response = send(requests.get, ENDPOINT, params={'serviceKey':key,'LAWD_CD':code,'DEAL_YMD':month,'numOfRows':1000,'pageNo':page},
                        tries=6, timeout=(5, 20))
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
    # "거모동, 군자동 일원"처럼 쉼표로 여러 동을 적은 주소는 맨 앞 동을 씁니다. 쉼표가 붙은 채로
    # 견주면 앞 동은 빠지고 뒤에 적힌 옆 동의 시세를 가져옵니다.
    tokens=re.sub(r'([가-힣]+동\d*가?)\s*,\s*(?:[가-힣]+동\d*가?\s*,\s*)*[가-힣]+동\d*가?(?=\s|$)',r'\1',str(address or '')).split()
    if not tokens:
        return None
    province={'서울':'서울특별시','서울특별시':'서울특별시','경기':'경기도','경기도':'경기도'}.get(tokens[0])
    ref=_legal_dong_reference()
    matches={(code,dong) for sido,county,dong,code in ref.get('rows',[])
             # 기준 자료는 "안산시단원구"처럼 붙여 적어, 주소의 시·구도 이어 붙여 견줍니다.
             if sido==province and ''.join(tokens[1:3]).startswith(''.join(county.split())) and dong in tokens}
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
        response = send(requests.get, 'https://dapi.kakao.com/v2/local/search/address.json',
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


def _legal_dong_at(lat, lng, key):
    response = send(requests.get, 'https://dapi.kakao.com/v2/local/geo/coord2regioncode.json',
                            params={'x': lng, 'y': lat}, headers={'Authorization': 'KakaoAK ' + key}, timeout=10)
    response.raise_for_status()
    found = next((d for d in response.json().get('documents', []) if d.get('region_type') == 'B'), None)
    if not found or len(found.get('code') or '') != 10:
        return None
    return found['code'][:5], found['region_3depth_name']


@lru_cache(maxsize=64)
def adjacent_dongs(lat, lng, directions=16, step_km=0.12, limit_km=4.0):
    """단지에서 16방향으로 조금씩 나아가며 법정동이 처음 바뀌는 곳의 동을 모읍니다.
    경계를 처음 넘은 곳이므로 단지 동과 경계를 맞댄 인접 법정동입니다. 실거래 자료에는
    인접 정보가 없어 카카오 좌표→법정동 변환으로 찾습니다. 아주 짧게만 맞닿은 동은 빠질 수 있습니다."""
    import math
    from surroundings import kakao_key
    key = kakao_key()
    if not key:
        return ()
    home = _legal_dong_at(lat, lng, key)
    def walk(index):
        angle = math.radians(index * 360 / directions)
        for i in range(1, int(limit_km / step_km) + 1):
            d = i * step_km
            point = (lat + d / 111 * math.cos(angle),
                     lng + d / (111 * math.cos(math.radians(lat))) * math.sin(angle))
            found = _legal_dong_at(*point, key)
            if found and found != home:
                return found
        return None
    with ThreadPoolExecutor(max_workers=directions) as executor:
        found = {item for item in executor.map(walk, range(directions)) if item}
    return tuple(sorted(found))


def _complex_point(facts):
    from surroundings import address_candidates
    from subscription_location import _named_candidates
    address = facts.get('address') or ''
    candidates = address_candidates(address)
    if len(candidates) != 1:
        candidates = _named_candidates(facts.get('name'), address) or candidates
    return candidates[0]['point'] if len(candidates) == 1 else None


def _dong_of_complex(facts):
    """"구리시 구리갈매역세권 공공주택지구"처럼 동 이름이 없는 주소는, 하나로 찾은 단지 위치의 법정동을 씁니다."""
    from surroundings import kakao_key
    try:
        point=_complex_point(facts)
        found=_legal_dong_at(*point,kakao_key()) if point and kakao_key() else None
    except (requests.RequestException,ValueError,KeyError,IndexError):
        return None
    return ({'lawd_code':found[0],'district':found[1],
             'source_url':'https://developers.kakao.com/docs/latest/ko/local/dev-guide#coord-to-district'} if found else None)


def fetch_market_context(facts, as_of):
    # 공공데이터포털에서 실거래 API 사용 승인을 받은 계정의 공통 키도 사용할 수 있다.
    key = (os.getenv('MOLIT_API_KEY') or os.getenv('MYHOME_API_KEY') or '').strip()
    if not key:
        return {'status':'needs_source', 'reason':'공공데이터포털 실거래 API 활용 신청 및 인증 설정 필요', 'source_url':SOURCE}
    try:
        address=resolve_market_address(facts.get('address') or '') or _dong_of_complex(facts)
        targets=comparison_targets(facts,address) if address else []
        if not targets:
            return {'status':'needs_source','reason':'공식 주소의 법정동 코드·면적·입주연도 확인 필요','source_url':SOURCE}
        home_code=targets[0]['lawd_code']
        try:
            point=_complex_point(facts)
            neighbors=[{'lawd_code':code,'district':dong} for code,dong in adjacent_dongs(*point)] if point else []
        except (requests.RequestException,ValueError,KeyError,IndexError):
            neighbors=[]
        for target in targets:
            target['neighbors']=neighbors
        # 최근 12개월만 봅니다. 인접 동이 다른 시·군·구에 있으면 그 시·군·구도 조회합니다.
        wanted=[(code,months_before(as_of.replace(day=1),offset).strftime('%Y%m'))
                for code in dict.fromkeys([home_code]+[n['lawd_code'] for n in neighbors]) for offset in range(13)]
        # 끊긴 요청은 10초쯤 붙잡고 있어, 차례로 물으면 재시도까지 몇 분이 걸립니다. 넷씩 함께 묻습니다.
        executor=ThreadPoolExecutor(max_workers=4)
        try:
            months=list(executor.map(lambda pair: fetch_month(*pair,key),wanted))
        finally:
            executor.shutdown(cancel_futures=True)  # 하나가 끝내 실패하면 남은 달은 묻지 않습니다.
        rows=[{**row,'lawd_code':code} for (code,_),month in zip(wanted,months) for row in month]
        comparisons=[compare_transactions(rows,{'comparison':target},as_of) for target in targets]
        status=('verified' if all(c['status']=='verified' for c in comparisons) else
                'partial' if any(c['status']=='verified' for c in comparisons) else 'needs_source')
        return {'status':status,
                'unit_comparisons':comparisons,'source_url':SOURCE,'checked_at':as_of.isoformat(),
                'reason':'' if all(c['status']=='verified' for c in comparisons) else '일부 주택형의 비교 거래가 부족합니다.'}
    except (requests.RequestException,ET.ParseError,ValueError):
        return {'status':'needs_source','reason':'실거래 API 활용 승인 여부, 인증 및 응답 확인 필요','source_url':SOURCE}
