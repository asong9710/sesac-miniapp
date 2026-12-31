"""기존 입지 조회 결과를 출처·확인일과 함께 분석 입력으로 변환한다."""

def _named_candidates(name, address):
    """공고 지번이 지도에서 안 찾아지면(재개발로 바뀐 지번 등) 단지 이름으로 찾습니다.
    같은 시·군·구에 있고 이름이 들어간 결과가 한 주소로 모일 때만 씁니다(영등포자이 디그니티)."""
    import re
    from surroundings import kakao_candidates
    core = re.sub(r'\([^)]*\)', '', str(name or '')).strip()
    tokens = str(address or '').split()
    if not core or len(tokens) < 2:
        return []
    county = tokens[1]
    # 택지지구 공고는 "시흥거모지구 A-10블록 공공분양주택"처럼 블록으로 부르고, 지도에는
    # "시흥거모A-10블록아파트"나 블록을 뺀 단지 이름으로 올라옵니다. 지구와 블록이 모두 맞거나
    # 블록을 뺀 이름 전체가 맞는 곳만 받습니다. 지구 이름만 맞는 곳은 단지 위치가 아닙니다.
    searches = [(core, core)]
    block = re.match(r'(\S+?)(?:지구)?\s+([A-Z]{1,2}-?\d+)\s*블록\s*(.*)$', core)
    if block:
        area, lot, rest = block.groups()
        searches.append((f'{area} {lot}블록', f'{area}{lot}블록'))
        if rest and not re.search(r'공공분양|분양주택|신혼희망타운', rest):
            brand = re.sub(r'\s+', '', rest)
            searches.append((f'{area} {brand}', f'{area}{brand}'))
    for query, must in searches:
        compact = re.sub(r'\s+', '', must)
        found = [c for c in kakao_candidates(query)
                 if county in c['address'] and compact in re.sub(r'\s+', '', c['address'])]
        roads = {c['address'].split(' (')[0] for c in found}
        if len(roads) == 1:
            return [next((c for c in found if '아파트' in c['address']), found[0])]
    return []


def build_location_context(facts, as_of):
    from surroundings import address_candidates, analyze
    try:
        address = facts.get('address') or ''
        candidates = address_candidates(address)
        if len(candidates) != 1:
            candidates = _named_candidates(facts.get('name'), address) or candidates
        if len(candidates) != 1:
            return {'status':'needs_source','reason':'단지 주소를 하나의 위치로 확인할 수 없습니다.'}
        result = analyze(address, point=candidates[0]['point'])
        if result.get('error') or result.get('demo') or result.get('facilities_failed'):
            return {'status':'needs_source','reason':'실제 생활시설 자료 확인 필요'}
        return {'status':'verified','address':address,'point':result.get('point'),
                'places':result.get('places',{}),'nearby':result.get('nearby',{}),
                'distance_kind':'직선거리','planned_transport':[],
                'limitations':['통근시간 미확인','계획 교통은 공식 자료 확보 전까지 판단에 사용하지 않음'],
                'source_url':'https://map.kakao.com/' if result.get('source')=='kakao' else 'https://www.openstreetmap.org/',
                'checked_at':as_of.isoformat()}
    except Exception:
        return {'status':'needs_source','reason':'입지 서비스 연결 실패'}
