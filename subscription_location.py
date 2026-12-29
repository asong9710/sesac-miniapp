"""기존 입지 조회 결과를 출처·확인일과 함께 분석 입력으로 변환한다."""

def build_location_context(facts, as_of):
    from surroundings import address_candidates, analyze
    try:
        address = facts.get('address') or ''
        candidates = address_candidates(address)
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
