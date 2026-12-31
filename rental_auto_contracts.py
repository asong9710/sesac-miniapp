"""새 공공임대 유형의 원문 계약을 검증하고 닫힌 비교식으로 실행한다.

계약은 데이터다. 모델이 만든 Python·SQL·함수 호출은 실행하지 않는다.
"""
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re

from notice_contracts import Evidence, Rule, RuleSet
from search import PASS, REVIEW, FAIL

SCHEMA_VERSION = 'rental-auto-1'
POLICY_VERSION = 'rental-auto-1+source-review-25'
from rental_contract_sources import UNITS, numeric_supported, normalize_quantity, count_condition_supported

OPS = {'=', '!=', '<', '<=', '>', '>=', 'in'}


def _flat(value):
    return re.sub(r'\s+', '', str(value))


def source_pages(documents):
    return [{'document_sha256':d['sha256'],'pdf_page':p['pdf_page'],'text':p.get('text','')}
            for d in documents for p in d.get('pages',[])]


def _ids(items, name, issues):
    if not isinstance(items,list) or not items or len(items)>500:
        issues.append(f'{name}: 비어 있거나 크기가 잘못되었습니다.')
        return {}
    output={}
    for item in items:
        identity=item.get('id') if isinstance(item,dict) else None
        if not isinstance(identity,str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}',identity) or identity in output:
            issues.append(f'{name}: 식별자 중복 또는 형식 오류')
        else:output[identity]=item
    return output


def _references(expression, conditions, issues, depth=0):
    if depth>20:
        issues.append('조건 조합 깊이 초과');return set()
    if isinstance(expression,str):
        if expression not in conditions:issues.append('조건 조합의 참조 누락: '+expression)
        return {expression}
    if not isinstance(expression,dict) or len(expression)!=1:
        issues.append('허용되지 않은 조건 조합');return set()
    op,value=next(iter(expression.items()))
    if op=='not':return _references(value,conditions,issues,depth+1)
    if op not in ('all','any') or not isinstance(value,list) or not value:
        issues.append('비어 있거나 지원하지 않는 조건 조합');return set()
    result=set()
    for part in value:result |= _references(part,conditions,issues,depth+1)
    return result


def _all_groups(expression, depth=0):
    """AND 로 동시에 요구되는 조건만 모읍니다. OR 경계는 넘지 않습니다."""
    if depth > 20 or not isinstance(expression, dict) or len(expression) != 1:
        return []
    op, value = next(iter(expression.items()))
    if op == 'not':
        return []
    if op == 'any':
        if not isinstance(value, list):
            return []
        return [group for part in value for group in _all_groups(part, depth + 1)]
    if op != 'all' or not isinstance(value, list):
        return []
    direct = [part for part in value if isinstance(part, str)]
    nested = [group for part in value if isinstance(part, dict)
              for group in _all_groups(part, depth + 1)]
    return ([direct] if direct else []) + nested


def _contradictory_numeric_routes(routes, conditions, questions):
    """같은 숫자 질문에 동시에 만족할 수 없는 하한·상한을 거릅니다."""
    issues = []
    for route in routes.values():
        for group in _all_groups(route.get('when')):
            bounds = {}
            for identity in group:
                condition = conditions.get(identity)
                if not condition or condition.get('op') not in ('<', '<=', '>', '>='):
                    continue
                question = questions.get(condition.get('question'))
                value = _number(condition.get('value'))
                if not question or question.get('kind') != 'number' or value is None:
                    continue
                pair = bounds.setdefault(condition['question'], {'lower': None, 'upper': None})
                side = 'lower' if condition['op'] in ('>', '>=') else 'upper'
                strict = condition['op'] in ('>', '<')
                current = pair[side]
                if current is None or (side == 'lower' and value > current[0]) or (side == 'upper' and value < current[0]):
                    pair[side] = (value, strict)
            for question_id, pair in bounds.items():
                lower, upper = pair['lower'], pair['upper']
                if lower and upper and (lower[0] > upper[0] or
                                         (lower[0] == upper[0] and (lower[1] or upper[1]))):
                    issues.append(f"{route.get('id','경로')}: 같은 숫자 질문 {question_id}의 AND 조건 범위가 서로 모순됩니다. OR 경로인지 원문을 확인하세요.")
    return issues


def _number(value):
    if isinstance(value,bool) or value is None:return None
    text=str(value).strip()
    if ',' in text and not re.fullmatch(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?',text):return None
    token=text.replace(',','')
    if not re.fullmatch(r'\d+(?:\.\d+)?',token):return None
    try:
        result=Decimal(token)
        return result if result.is_finite() and result<=Decimal('1e16') else None
    except InvalidOperation:return None


def _calculation_covers_choice_condition(condition, questions, calculations):
    """모든 선택지를 산식 분기로 처리한 선택형 조건은 산식 참조도 연결로 인정한다."""
    q=questions.get(condition.get('question'))
    if not q or q.get('kind')!='choice' or condition.get('op') not in ('=','!=','in'):
        return False
    if condition.get('value') not in q.get('options',[]):return False
    for node in calculations:
        if node.get('op')!='lookup' or node.get('question')!=q['id']:continue
        keys={str(case.get('key')) for case in node.get('cases',[])}
        if keys==set(q.get('options',[])) and str(condition.get('value')) in keys:
            return True
    return False


def _numeric_source(value,unit,quote):
    return numeric_supported(value,unit,quote)


def _validate_contract(contract,bundle,documents):
    """기계적으로 증명할 수 없는 조건은 승인 후보에서 제외한다. 의미 검토는 별도 에이전트가 맡는다."""
    issues=[]
    if any(d.get('ocr_status') in ('needs_ocr','needs_review','unsupported_format') for d in documents):
        issues.append('OCR·미지원 문서 형식의 원문 대조가 필요합니다.')
    if not isinstance(contract,dict):return ['계약 JSON 객체가 없습니다.']
    if not contract.get('questions') and isinstance(contract.get('unresolved'),list) and contract['unresolved']:
        return ['계약 생성 확인 필요: '+str(issue) for issue in contract['unresolved']] or ['계약 생성 확인 필요']
    if contract.get('schema_version')!=SCHEMA_VERSION:issues.append('계약 스키마 버전 불일치')
    if not isinstance(contract.get('program'),str) or not contract['program'].strip():issues.append('공급 유형 누락')
    if contract.get('unresolved')!=[]:issues.append('미해결 조건: '+str(contract.get('unresolved'))[:1200])
    questions=_ids(contract.get('questions'),'질문',issues)
    conditions=_ids(contract.get('conditions'),'조건',issues)
    routes=_ids(contract.get('routes'),'경로',issues)
    from rental_minor_contract import validate_minor_binding
    issues.extend(validate_minor_binding(contract,documents))
    pages={(p['document_sha256'],p['pdf_page']):p['text'] for p in source_pages(documents)}
    evidence=contract.get('evidence')
    if not isinstance(evidence,dict) or not evidence:return issues+['원문 인용 누락']
    def refs(item):
        ids=item.get('evidence_ids')
        if not isinstance(ids,list) or not ids or any(not isinstance(i,str) or i not in evidence for i in ids):
            issues.append(f"{item.get('id','항목')}: 근거 참조 누락");return []
        return [evidence[i] for i in ids if isinstance(evidence[i],dict)]
    for key,ev in evidence.items():
        if not isinstance(ev,dict):issues.append(f'{key}: 인용 형식 오류');continue
        quote=ev.get('quote');page=ev.get('pdf_page');digest=ev.get('document_sha256')
        if (type(page) is not int or not isinstance(quote,str) or len(_flat(quote))<4
                or _flat(quote) not in _flat(pages.get((digest,page),''))):
            issues.append(f'{key}: 원문 해시·쪽수·인용 불일치')
    from rental_contract_math import validate_calculations, canonical_unit
    from rental_contract_sources import numeric_facts
    from rental_source_tables import income_tables
    calculations=contract.get('calculations',[])
    tables=income_tables(documents)
    for table_id,table in contract.get('source_tables',{}).items():
        if tables.get(table_id)!=table:issues.append('소득표 원문 셀·단위·연결 불일치')
    required_tables={n.get('table_id') for n in calculations if n.get('op')=='income_table'}
    if required_tables!=set(contract.get('source_tables',{})):issues.append('소득표 스냅샷 누락·불일치')
    for note in contract.get('runtime_notes',[]):
        table=tables.get(note.get('table_id'))
        if (note.get('kind')!='income_table_missing_cell' or note.get('table_id') not in required_tables
                or not table or note.get('evidence_ids')!=table['evidence_ids']):issues.append('조건부 소득표 확인의 원문 연결 불일치')
    issues.extend(validate_calculations(calculations,list(questions.values()),evidence,numeric_facts(documents),tables))
    calculated={node['id']:node for node in calculations}
    from rental_birth_contract import validate_birth_question_scopes
    issues.extend(validate_birth_question_scopes(contract,documents))
    from rental_vehicle_contract import validate_vehicle_scope
    issues.extend(validate_vehicle_scope(contract,documents))
    from rental_priority_contract import validate_priority_scopes
    issues.extend(validate_priority_scopes(contract,documents))
    used_questions={node['question'] for node in calculations if node.get('op') in ('input','lookup','income_table')}

    for key,q in questions.items():
        refs(q)
        if not isinstance(q.get('label'),str) or not q['label'].strip() or q.get('kind') not in ('number','choice'):issues.append(f'{key}: 지원하지 않는 질문')
        if q.get('reason') is not None and not isinstance(q['reason'],str):issues.append(f'{key}: 입력 설명 형식 오류')
        if q.get('kind')=='number':
            if q.get('unit') not in UNITS:issues.append(f'{key}: 수치 단위 누락')
            if q.get('options')!=[]:issues.append(f'{key}: 수치 질문의 선택지는 빈 목록이어야 합니다.')
        if q.get('kind')=='choice':
            review_options=q.get('review_options',[])
            if not isinstance(review_options,list) or any(v not in q.get('options',[]) for v in review_options):issues.append(f'{key}: 확인 필요 선택지 연결 오류')
            if re.search(r'(?:범위|기준|내용|안내).*(?:확인했|읽었|이해했)',q.get('label','')):
                issues.append(f'{key}: 원문 확인 동의는 개인의 자격 사실이 아닙니다. 세대 범위는 객관적 상태 질문의 설명에 보존하세요.')
            if re.search(r'전원(?:이|은|도)?\s*주택[^?]*소유하고\s*있',q.get('label','')):
                issues.append(f'{key}: 전원 소유 질문은 일부 유주택 세대의 의미가 불명확합니다. 공고상 세대 전원 무주택 또는 단 한 명이라도 유주택인지 물어야 합니다.')
            if re.search(r'(?:소득|자산|자동차|차량).*(?:이하|이상|충족|기준)|(?:모든|전체).*(?:자격|요건|조건).*(?:충족|해당)',q.get('label','')):
                issues.append(f'{key}: 수치 비교나 전체 자격을 확인 질문으로 대체할 수 없습니다.')
            options=q.get('options')
            if (not isinstance(options,list) or len(options)<2 or len(options)>50
                    or any(not isinstance(v,str) or not v or v=='모름' for v in options)
                    or len(set(options))!=len(options)):
                issues.append(f'{key}: 선택지 형식 오류')
    for key,c in conditions.items():
        if not isinstance(c.get('label'),str) or not c['label'].strip():issues.append(f'{key}: 조건 이름 형식 오류')
        evs=refs(c);q=questions.get(c.get('question'));used_questions.add(c.get('question'))
        value_ids=c.get('value_evidence_ids',c.get('evidence_ids',[]))
        if not value_ids or any(i not in c.get('evidence_ids',[]) or i not in evidence for i in value_ids):issues.append(f'{key}: 수치 원문 참조 불일치')
        value_evs=[evidence[i] for i in value_ids if i in evidence]
        if not q:issues.append(f'{key}: 질문 참조 누락');continue
        if c.get('op') not in OPS:issues.append(f'{key}: 지원하지 않는 연산자')
        if c.get('unit')!=q.get('unit'):issues.append(f'{key}: 질문과 기준의 단위 불일치')
        if q.get('kind')=='number':
            if isinstance(c.get('value'),str) and c['value'].startswith('$'):
                node=calculated.get(c['value'][1:])
                if not node or canonical_unit(node['unit'])!=canonical_unit(q['unit']) or c.get('op')=='in':issues.append(f'{key}: 산식 참조·단위 오류')
            elif (type(c.get('value')) not in (int,float) or c.get('op')=='in'
                    or not any(_numeric_source(c.get('value'),c.get('unit'),e.get('quote','')) or count_condition_supported(q,c.get('op'),c.get('value'),e.get('quote','')) for e in value_evs)):
                issues.append(f'{key}: 수치·단위의 원문 근거 불일치')
        elif q.get('kind')=='choice':
            vals=c.get('value') if c.get('op')=='in' else [c.get('value')]
            if (c.get('op') not in ('=','!=','in') or not isinstance(vals,list) or not vals
                    or any(v not in q.get('options',[]) for v in vals)):
                issues.append(f'{key}: 선택 조건의 값·연산자 오류')
    if used_questions!=set(questions):issues.append('조건에 연결되지 않은 질문')
    referenced=set()
    for r in routes.values():
        if not isinstance(r.get('label'),str) or not r['label'].strip():issues.append('경로 이름 누락')
        referenced |= _references(r.get('when'),conditions,issues)
    issues.extend(_contradictory_numeric_routes(routes, conditions, questions))
    calculation_covered={key for key,c in conditions.items()
        if _calculation_covers_choice_condition(c,questions,calculations)}
    if referenced|calculation_covered!=set(conditions):
        issues.append('경로에 연결되지 않은 조건: '+','.join(sorted(set(conditions)-referenced-calculation_covered)))
    inventory=contract.get('pages')
    if not isinstance(inventory,list):return list(dict.fromkeys(issues+['전체 페이지 분류 누락']))
    seen=set();covered=set()
    for p in inventory:
        if not isinstance(p,dict):issues.append('페이지 분류 형식 오류');continue
        identity=(p.get('document_sha256'),p.get('pdf_page'))
        if identity not in pages or identity in seen:issues.append('원문 페이지 분류 누락·중복')
        seen.add(identity)
        ids=p.get('condition_ids')
        if (p.get('role') not in ('eligibility','other') or not isinstance(p.get('reason'),str)
                or not p['reason'].strip() or not isinstance(ids,list)):
            issues.append('페이지 역할·분류 사유 누락');continue
        if p['role']=='eligibility' and not ids:issues.append(f'{identity[1]}쪽: 자격 조건 연결 누락')
        for cid in ids:
            if cid not in conditions:issues.append('페이지의 조건 참조 누락');continue
            if not any((e.get('document_sha256'),e.get('pdf_page'))==identity for e in refs(conditions[cid])):
                issues.append(f'{cid}: 페이지와 인용의 연결 불일치')
            covered.add(cid)
    if seen!=set(pages):issues.append('전체 원문 페이지 분류 누락')
    if covered!=set(conditions):issues.append('원문 페이지에 연결되지 않은 조건')
    return list(dict.fromkeys(issues))


def validate_contract(contract,bundle,documents):
    try:
        return _validate_contract(contract,bundle,documents)
    except (TypeError,KeyError,ValueError,AttributeError,RecursionError):
        return ['계약 구조·자료형 오류: 실행 가능한 계약으로 수정해야 합니다.']


def contract_rules(contract,bundle,documents):
    issues=validate_contract(contract,bundle,documents)
    if issues:raise ValueError(' / '.join(issues))
    urls={d['sha256']:d.get('source_url','') for d in documents}
    evs={k:Evidence(v['document_sha256'],v['pdf_page'],v['quote'],urls.get(v['document_sha256'],''))
         for k,v in contract['evidence'].items()}
    binding={'key':asdict(bundle.key),'bundle_version':bundle.version,'contract':deepcopy(contract)}
    rule=Rule('auto_contract',contract['program'],'공통','전체','auto_contract','required',True,'계약',
              list(evs),state='verified',scope_constraints={'auto_contract':binding})
    return RuleSet(bundle.key,bundle.version,[rule],evs)


def get_contract(rules):
    for rule in rules.rules:
        if 'auto_contract' in rule.scope_constraints:return rule.scope_constraints['auto_contract']
    return None


def contract_question_key(rules,question_id):
    binding=get_contract(rules)
    identity=sha256(json.dumps(binding,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:16]
    return f'contract_{identity}_{question_id}'


def contract_inputs(rules):
    binding=get_contract(rules)
    if not binding:return []
    output=[]
    for q in binding['contract']['questions']:
        ev=rules.evidence[q['evidence_ids'][0]]
        output.append({'key':contract_question_key(rules,q['id']),'label':q['label'],'kind':q['kind'],
                       'options':q.get('options',[])+(['모름'] if q['kind']=='choice' else []),
                       'reason':q.get('reason') or f"원문 {ev.pdf_page}쪽 기준 · 단위: {q['unit']}",
                       'unit':q['unit'],'depends_on':[],
                       'source':{'page':ev.pdf_page,'quote':ev.quote,'url':ev.source_url}})
    return output


def _combine(expression,states):
    if isinstance(expression,str):return states.get(expression,'unknown')
    op,value=next(iter(expression.items()))
    if op=='not':return {'satisfied':'not_satisfied','not_satisfied':'satisfied','unknown':'unknown'}[_combine(value,states)]
    values=[_combine(part,states) for part in value]
    if op=='all':return 'not_satisfied' if 'not_satisfied' in values else 'unknown' if 'unknown' in values else 'satisfied'
    return 'satisfied' if 'satisfied' in values else 'unknown' if 'unknown' in values else 'not_satisfied'


def _explanation(expression,states,negated=False):
    if isinstance(expression,str):return [(expression,negated)]
    op,value=next(iter(expression.items()))
    if op=='not':return _explanation(value,states,not negated)
    state=_combine(expression,states)
    children=value
    if op=='any' and state in ('satisfied','unknown'):
        children=[part for part in value if _combine(part,states)==state]
    elif op=='all' and state=='not_satisfied':
        children=[part for part in value if _combine(part,states)==state]
    output=[]
    for part in children:output.extend(_explanation(part,states,negated))
    return output


def contract_view(profile,rules):
    binding=get_contract(rules)
    if (not binding or binding.get('bundle_version')!=rules.version or binding.get('key')!=asdict(rules.notice_key)
            or binding.get('contract',{}).get('schema_version')!=SCHEMA_VERSION):
        return {'status':REVIEW,'rank':None,'summary':'현재 원문 계약을 확인해야 합니다.','checks':[],'selected_rule_ids':[]}
    c=binding['contract'];answers={}
    for q in c['questions']:
        value=profile.get(contract_question_key(rules,q['id']))
        answers[q['id']]=normalize_quantity(value,q['unit']) if q['kind']=='number' else None if value in q.get('review_options',[]) else value
    questions={q['id']:q for q in c['questions']};states={};checks=[]
    for item in c['conditions']:
        q=questions[item['question']];value=answers.get(q['id']);limit=item['value'];op=item['op']
        left=_number(value) if q['kind']=='number' else value if isinstance(value,str) and value in q['options'] else None
        if q['kind']=='number' and isinstance(limit,str) and limit.startswith('$'):
            from rental_contract_math import calculate
            right=calculate(limit[1:],c.get('calculations',[]),answers,tables=c.get('source_tables',{}))
            limit=str(right) if right is not None else '산식 입력 또는 원문 기준 확인 필요'
        else:right=_number(limit) if q['kind']=='number' else limit
        result=None
        if left is not None and right is not None:
            if op=='in':result=left in right
            elif op=='=':result=left==right
            elif op=='!=':result=left!=right
            elif op=='<=':result=left<=right
            elif op=='>=':result=left>=right
            elif op=='<':result=left<right
            elif op=='>':result=left>right
        state='unknown' if result is None else 'satisfied' if result else 'not_satisfied'
        states[item['id']]=state;ev=rules.evidence[item['evidence_ids'][0]]
        checks.append({'rule_id':item['id'],'field':item['question'],'input_value':str(left) if left is not None else None,
           'limit_value':limit,'unit':item['unit'],'outcome':state,'reason':'원문 조건과 입력값 비교',
           'source':{'quote':ev.quote,'page':ev.pdf_page,'url':ev.source_url,'document_sha256':ev.document_sha256},
           '확인 항목':item.get('label') or q['label'],'내 조건':str(value) if left is not None else '입력 필요',
           '공고 기준':f"{op} {limit} {item['unit']}",'결과':{'satisfied':'충족','not_satisfied':'미충족','unknown':'확인 필요'}[state],
           '근거':f'모집공고문 {ev.pdf_page}쪽 · {ev.quote}'})
    paths=[(r,_combine(r['when'],states)) for r in c['routes']]
    state='satisfied' if any(s=='satisfied' for _,s in paths) else 'unknown' if any(s=='unknown' for _,s in paths) else 'not_satisfied'
    selected=[r for r,s in paths if s==state]
    by_id={check['rule_id']:check for check in checks}
    explanations=[]
    for r in selected:explanations.extend(_explanation(r['when'],states))
    checks=[]
    for identity,negated in dict.fromkeys(explanations):
        detail=deepcopy(by_id[identity])
        if negated:
            detail['outcome']={'satisfied':'not_satisfied','not_satisfied':'satisfied','unknown':'unknown'}[detail['outcome']]
            detail['결과']={'satisfied':'충족','not_satisfied':'미충족','unknown':'확인 필요'}[detail['outcome']]
            detail['공고 기준']='반대 조건: '+detail['공고 기준']
            detail['reason']='해당 조건에 해당하지 않아야 하는 경로입니다.'
        checks.append(detail)
    status={'satisfied':PASS,'not_satisfied':FAIL,'unknown':REVIEW}[state]
    summary={'satisfied':'입력한 조건으로 검토 가능한 경로가 있습니다.','not_satisfied':'확인한 경로에서 조건을 충족하지 않습니다.',
             'unknown':'추가 입력 또는 조건 확인이 필요합니다.'}[state]
    return {'status':status,'rank':None,'summary':summary,'checks':checks,'selected_rule_ids':[x['rule_id'] for x in checks],
            'routes':[{'label':r['label'],'state':s} for r,s in paths],
            'contract_obligations':[o['text'] for o in c.get('contract_obligations',[])
                if _number(answers.get(o.get('question'))) is not None and _number(answers[o['question']])<o['below']]}
