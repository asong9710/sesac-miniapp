"""Solar 구조화 출력용 유한 스키마. 논리식은 재귀 JSON 대신 평면 노드로 받는다."""

def obj(**properties):
    return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}


def array(items,maximum=150):
    return {'type':'array','items':items,'maxItems':maximum}


TEXT={'type':'string','maxLength':240}
ID={'type':'string','maxLength':64}
IDS=array(ID,120)
EVIDENCE=obj(id=ID,document_index={'type':'integer','minimum':0},pdf_page={'type':'integer'},
             quote={'type':'string','maxLength':220})
QUESTION=obj(id=ID,label=TEXT,kind={'type':'string','enum':['number','choice']},unit=TEXT,
             options=array(TEXT,30),evidence_ids=IDS,reason={'type':'string','maxLength':180})
CONDITION=obj(id=ID,question=ID,op={'type':'string','enum':['=','!=','<','<=','>','>=','in']},
              value={'anyOf':[{'type':'number'},{'type':'string'},array(TEXT,30)]},evidence_ids=IDS)
GROUP=obj(id=ID,op={'type':'string','enum':['all','any','not']},children=IDS)
ROUTE=obj(id=ID,label=TEXT,when=ID)
PAGE=obj(document_index={'type':'integer','minimum':0},pdf_page={'type':'integer'},
         role={'type':'string','enum':['eligibility','other']},reason=TEXT,condition_ids=IDS)
CONTRACT_SCHEMA=obj(schema_version={'type':'string','enum':['rental-auto-1']},program=TEXT,
    questions=array(QUESTION,40),conditions=array(CONDITION,100),groups=array(GROUP,100),
    routes=array(ROUTE,25),pages=array(PAGE),unresolved=array(TEXT,30),evidence=array(EVIDENCE,60))
REVIEW_SCHEMA=obj(approved={'type':'boolean'},issues=array({'type':'string','maxLength':180},30))


def output_format(name,schema):
    return {'type':'json_schema','json_schema':{'name':name,'strict':True,'schema':schema}}


def normalize_wire(wire,documents=None):
    """중복·순환·연결 누락을 막고 기존의 닫힌 조건식으로 변환한다."""
    if not isinstance(wire,dict):raise ValueError('계약 객체 누락')
    # 내부 생성 시험·기록의 정규 계약은 변환할 필요가 없다.
    if isinstance(wire.get('evidence'),dict) and 'groups' not in wire:return wire
    questions={q['id']:q for q in wire['questions']}
    conditions=[];ids=set()
    for raw in wire['conditions']:
        item={k:raw[k] for k in ('id','question','op','value','evidence_ids')}
        q=questions[item['question']]
        item.update(label=q['label'],unit=q['unit'])
        if item['id'] in ids:raise ValueError('조건 식별자 중복')
        ids.add(item['id']);conditions.append(item)
    groups={}
    for group in wire['groups']:
        if group['id'] in ids or group['id'] in groups:raise ValueError('논리 노드 식별자 중복')
        groups[group['id']]=group
    remaining=10000
    def expand(identity,parents=()):
        nonlocal remaining
        remaining-=1
        if remaining<0:raise ValueError('조건 조합 전개 예산을 초과했습니다. 중복 경로를 줄여 주세요.')
        if identity in ids:return identity
        if identity in parents or len(parents)>18:raise ValueError('조건 조합 순환·깊이 오류')
        group=groups.get(identity)
        if not group:raise ValueError('조건 조합의 참조 누락')
        children=[expand(k,(*parents,identity)) for k in group['children']]
        if not children or group['op']=='not' and len(children)!=1:raise ValueError('빈 조건 조합 또는 NOT 대상 개수 오류')
        return {group['op']:children[0] if group['op']=='not' else children}
    routes=[{**r,'when':expand(r['when'])} for r in wire['routes']]
    # 사용하지 않는 보조 그룹은 출력하지 않는다. 실제 조건의 경로 누락은
    # validate_contract가 전체 conditions와 경로 참조를 대조해 별도로 차단한다.
    def sourced(raw):
        value=dict(raw)
        index=value.pop('document_index')
        if type(index) is not int or not documents or not 0<=index<len(documents):raise ValueError('원문 문서 번호 불일치')
        value['document_sha256']=documents[index]['sha256']
        return value
    evidence={}
    for original in wire['evidence']:
        ev=sourced(original)
        if ev['id'] in evidence:raise ValueError('인용 식별자 중복')
        evidence[ev['id']]={k:ev[k] for k in ('document_sha256','pdf_page','quote')}
    return {**{k:wire[k] for k in ('schema_version','program','questions','unresolved')},
            'pages':[sourced(page) for page in wire['pages']],
            'conditions':conditions,'routes':routes,'evidence':evidence}


# 원문 기반 버전은 인용문 대신 서버 구간 ID만 받는다.
CALC_CASE=obj(key=TEXT,ref=ID)
CALCULATION=obj(id=ID,op={'type':'string','enum':['constant','input','add','subtract','multiply','excess','increase_percent','scale_percent','lookup','income_table','zero_bonus']},
                question=ID,table_id=ID,value={'type':['number','null']},unit=TEXT,args=IDS,
                cases=array(CALC_CASE,100),evidence_ids=IDS)
SOURCE_CONTRACT_SCHEMA=obj(schema_version={'type':'string','enum':['rental-auto-1']},program=TEXT,
    questions=array(QUESTION,80),conditions=array(CONDITION,180),groups=array(GROUP,180),
    calculations=array(CALCULATION,180),routes=array(ROUTE,45),pages=array(PAGE),unresolved=array(TEXT,30))


def normalize_source_wire(wire,documents):
    from copy import deepcopy
    from rental_contract_sources import source_catalog, numeric_facts, bind_source_contract
    from rental_minor_contract import minor_block, attach_minor_block
    from rental_source_tables import income_tables
    if isinstance(wire.get('evidence'),dict) and 'groups' not in wire:return wire
    questions={q['id']:q for q in wire['questions']};conditions=[]
    if len(questions)!=len(wire['questions']):raise ValueError('질문 식별자 중복')
    block=minor_block(documents)
    minor_ids={c['id'] for c in (block or {}).get('conditions',[])}
    def question_ref(ref):
        if isinstance(ref,str) and ref in questions:return ref
        matches=[q['id'] for q in questions.values() if q['label']==ref]
        if len(matches)==1:return matches[0]
        raise ValueError('질문 참조 누락·모호: questions의 고유 id를 사용하세요.')
    for raw in wire['conditions']:
        q=questions[question_ref(raw['question'])]
        conditions.append({**raw,'question':q['id'],'label':q['label'],'unit':q['unit']})
    ids={c['id'] for c in conditions};routes=[]
    def condition_ref(ref):
        if isinstance(ref,str) and ref in ids:return ref
        matches={c['id'] for c in conditions if ref in (c['question'],c['label'])}
        if len(matches)==1:return matches.pop()
        detail=ref if isinstance(ref,str) and ref.isascii() else '조건 식별자를 사용하세요.'
        raise ValueError('조건 참조 누락·모호: '+detail)
    for route in wire['routes']:
        missing=[ref for ref in route['conditions'] if ref not in ids and not any(ref in (c['question'],c['label']) for c in conditions)]
        if missing:raise ValueError(route['id']+' 경로의 조건 참조 누락: '+','.join(sorted(missing)))
        routes.append({'id':route['id'],'label':route['label'],'when':{'all':[condition_ref(ref) for ref in route['conditions']]}})
    pages=[]
    for raw in wire['pages']:
        page=dict(raw);index=page.pop('document_index')
        if type(index) is not int or not 0<=index<len(documents):raise ValueError('원문 문서 번호 오류')
        page['condition_ids']=[condition_ref(ref) for ref in page['condition_ids'] if ref not in minor_ids or ref in ids]
        page['document_sha256']=documents[index]['sha256'];pages.append(page)
    nodes={n['id']:deepcopy(n) for n in wire.get('calculations',[])}
    if len(nodes)!=len(wire.get('calculations',[])) or any(k.startswith('f_') for k in nodes):
        raise ValueError('산식 식별자 중복 또는 원문 수치 예약 식별자 사용')
    tables=income_tables(documents)
    for node in nodes.values():
        if node.get('op') in ('input','lookup','income_table'):node['question']=question_ref(node['question'])
        if node.get('op')=='lookup':node['selector_unit']=questions[node['question']]['unit']
        if node.get('op')=='income_table':
            if node.get('table_id') not in tables:raise ValueError('원문 소득표 식별자 불일치')
            node['evidence_ids']=list(dict.fromkeys(node['evidence_ids']+tables[node['table_id']]['evidence_ids']))
        node['args']=[ref[1:] if ref.startswith('$') else ref for ref in node.get('args',[])]
        for case in node.get('cases',[]):
            if case['ref'].startswith('$'):case['ref']=case['ref'][1:]
    facts=numeric_facts(documents)
    for identity,fact in facts.items():
        nodes[identity]={**fact,'op':'fact','fact_id':identity,'args':[]}
    active={};budget=[2000]
    def include(identity,path=()):
        budget[0]-=1
        if budget[0]<0 or identity in path or len(path)>20:raise ValueError('산식 참조 순환·전개 예산 초과')
        if identity in active:return
        if identity not in nodes:raise ValueError('산식 참조 누락: '+identity)
        node=nodes[identity]
        for key in list(node.get('args') or [])+[case['ref'] for case in node.get('cases',[])]:include(key,(*path,identity))
        active[identity]=node
    for condition in conditions:
        if isinstance(condition['value'],str) and condition['value'].startswith('$'):include(condition['value'][1:])
    used={c['question'] for c in conditions}|{n['question'] for n in active.values() if n.get('op') in ('input','lookup','income_table')}
    result={**{k:wire[k] for k in ('schema_version','program','unresolved')},'questions':[q for q in wire['questions'] if q['id'] in used],
            'conditions':conditions,'routes':routes,'pages':pages,'calculations':list(active.values())}
    result['source_tables']={n['table_id']:tables[n['table_id']] for n in active.values() if n.get('op')=='income_table'}
    result['unresolved']=resolve_verified_income_extension_unresolved(
        result['unresolved'],result['calculations'],result['source_tables'])
    result['runtime_notes']=[]
    for note in wire.get('runtime_notes',[]):
        if note.get('kind')!='income_table_missing_cell' or note.get('table_id') not in result['source_tables']:
            raise ValueError('조건부 소득표 확인 항목의 실제 계산 표 연결 누락')
        result['runtime_notes'].append({**note,'evidence_ids':tables[note['table_id']]['evidence_ids']})
    # 실제 조건의 원문 페이지를 양방향 연결한다. 임의 조건을 추가하거나 제거하지 않는다.
    catalog=source_catalog(documents)
    for condition in conditions:
        locations={(catalog[i]['document_sha256'],catalog[i]['pdf_page']) for i in condition['evidence_ids'] if i in catalog}
        for page in pages:
            if (page['document_sha256'],page['pdf_page']) in locations:
                page['condition_ids']=list(dict.fromkeys(page['condition_ids']+[condition['id']]))
                page['role']='eligibility'
    result=bind_source_contract(result,documents)
    return attach_minor_block(result,block,documents)


def resolve_verified_income_extension_unresolved(unresolved,calculations,source_tables):
    """Clear only model uncertainty that a source-verified income table fully resolves."""
    import re
    if not isinstance(unresolved,list) or not unresolved:
        return unresolved
    table_ids={node.get('table_id') for node in calculations
               if node.get('op')=='income_table' and isinstance(node.get('table_id'),str)}
    supported=any(identity in table_ids and table.get('extension',{}).get('basis')=='rate_scaled'
                  for identity,table in source_tables.items())
    extension_only=all(isinstance(issue,str) and re.search(
        r'(?:\d+인\s*이상.*소득|소득.*\d+인\s*이상).*(?:표|확장|산식)',issue)
        for issue in unresolved)
    return [] if supported and extension_only else unresolved


SOURCE_ROUTE=obj(id=ID,label=TEXT,conditions=IDS)
SOURCE_CONTRACT_SCHEMA['properties']['routes']=array(SOURCE_ROUTE,80)
SOURCE_CONTRACT_SCHEMA['properties'].pop('groups',None)
SOURCE_CONTRACT_SCHEMA['properties']['runtime_notes']=array(obj(kind={'type':'string','enum':['income_table_missing_cell']},table_id=ID),30)
SOURCE_CONTRACT_SCHEMA['required']=list(SOURCE_CONTRACT_SCHEMA['properties'])


def generation_reference(candidate,documents):
    """수정 대상은 모델의 원래 전송 형식이다. 서버가 붙인 사실·미성년 논리는 재생성하지 않는다."""
    from copy import deepcopy
    if not candidate:return None
    if isinstance(candidate.get('wire_candidate'),dict):
        result=deepcopy(candidate['wire_candidate'])
        result['unresolved']=[]  # 과거 사유는 별도 feedback에 남기고 현재 원문으로 다시 검토한다.
        return result
    if not isinstance(candidate.get('evidence'),dict):return deepcopy(candidate)
    result={k:deepcopy(candidate.get(k,[])) for k in ('schema_version','program','questions','conditions','pages','calculations','unresolved')}
    result['runtime_notes']=[{k:deepcopy(note[k]) for k in ('kind','table_id')} for note in candidate.get('runtime_notes',[])]
    minor_ids={c['id'] for c in candidate.get('conditions',[]) if c['id'].startswith('minor_')} if candidate.get('minor_source_checks') else set()
    minor_qids={c['question'] for c in candidate.get('conditions',[]) if c['id'] in minor_ids}
    result['questions']=[{k:q.get(k,'' if k=='reason' else []) for k in QUESTION['properties']} for q in result['questions'] if q['id'] not in minor_qids]
    result['conditions']=[{k:deepcopy(c.get('value_evidence_ids',c[k]) if k=='evidence_ids' else c[k]) for k in CONDITION['properties']}
                          for c in result['conditions'] if c['id'] not in minor_ids]
    def flat_all(part):
        if isinstance(part,str):return [part]
        if isinstance(part,dict) and set(part)=={'all'}:
            return [cid for child in part['all'] for cid in flat_all(child)]
        raise ValueError('전송 형식으로 보존할 수 없는 논리 조합')
    routes=[]
    try:
        for route in candidate.get('routes',[]):
            expression=route['when']
            if minor_ids:
                if not isinstance(expression,dict) or set(expression)!={'all'} or len(expression['all'])!=2:return None
                expression=expression['all'][0]
            routes.append({'id':route['id'],'label':route['label'],'conditions':flat_all(expression)})
    except (ValueError,KeyError,TypeError):return None
    result['routes']=routes
    indexes={d['sha256']:i for i,d in enumerate(documents)}
    for page in result['pages']:
        page['document_index']=indexes[page.pop('document_sha256')]
        old_ids=page['condition_ids'];page['condition_ids']=[cid for cid in old_ids if cid not in minor_ids]
        if old_ids and not page['condition_ids'] and set(old_ids).issubset(minor_ids):
            page.update(role='other',reason='서버 미성년자 원문 블록에서 연결하는 페이지')
    result['calculations']=[{k:deepcopy(n.get(k,[] if k in ('args','cases','evidence_ids') else None if k=='value' else '')) for k in CALCULATION['properties']}
                            for n in result['calculations'] if n.get('op')!='fact']
    result['unresolved']=[]
    return result
