"""출처가 검증된 계수만 쓰는 유한 산식. 임의 코드는 실행하지 않는다."""
from decimal import Decimal
import re
from rental_contract_sources import numeric_supported, normalize_quantity, UNITS

def canonical_unit(unit):
    return {'인':'명','원/월':'원'}.get(unit,unit)


OPS={'constant','input','add','subtract','multiply','excess','increase_percent','scale_percent','lookup','fact','income_table','zero_bonus'}


def validate_calculations(nodes,questions,evidence,facts=None,tables=None):
    if not isinstance(nodes,list) or len(nodes)>300:return ['산식 목록·크기 오류']
    by_id={n.get('id'):n for n in nodes if isinstance(n,dict)};qs={q['id']:q for q in questions};issues=[]
    if len(by_id)!=len(nodes) or any(not isinstance(k,str) or not k for k in by_id):return ['산식 식별자 중복·누락']
    facts=facts or {}
    for key,n in by_id.items():
        op=n.get('op');unit=n.get('unit');refs=n.get('evidence_ids') or []
        quotes=[evidence[i].get('quote','') for i in refs if i in evidence]
        args=n.get('args') or []
        if op not in OPS or unit not in UNITS or not refs or len(quotes)!=len(refs):issues.append(f'{key}: 산식 종류·단위·근거 누락');continue
        if op=='zero_bonus':
            if unit!='%p' or args or n.get('value') not in (None,0) or not any(re.search(r'\d+\s*%p.*가산',q,re.S) for q in quotes):
                issues.append(f'{key}: 가산 없는 분기의 덧셈 항등원 근거 불일치')
        elif op=='constant':
            direct_supported=type(n.get('value')) in (int,float) and any(numeric_supported(n['value'],unit,q) for q in quotes)
            # 표 파서가 원문 금액·열·단위를 함께 확인한 사실은 같은 원문
            # 인용이 계약에 연결된 경우에만 상수의 근거로 쓸 수 있다.
            table_fact_supported=any(
                fact.get('value')==n.get('value') and fact.get('unit')==unit
                and fact.get('evidence_ids') and set(fact['evidence_ids']).issubset(refs)
                for fact in facts.values() if isinstance(fact,dict)
            )
            if type(n.get('value')) not in (int,float) or not (direct_supported or table_fact_supported):
                detail=''
                if unit=='%p' and any(numeric_supported(n.get('value'),'%',q) for q in quotes):detail=' · 원문의 기준 비율 %를 가산 %p와 구분하세요.'
                elif n.get('value')==0 and unit in ('%','%p'):detail=' · 원문에 없는 0% 상수 대신 비가산 분기는 zero_bonus(%p)로 표현하세요.'
                issues.append(f'{key}: 산식 계수의 원문 불일치 ({n.get("value")} {unit})'+detail)
        elif op=='fact':
            fact=facts.get(n.get('fact_id'))
            if not fact or fact['value']!=n.get('value') or fact['unit']!=unit or fact['evidence_ids']!=refs:issues.append(f'{key}: 원문 수치 식별자 불일치')
        elif op=='input':
            q=qs.get(n.get('question'))
            if not q or q.get('kind')!='number' or q['unit']!=unit:issues.append(f'{key}: 산식 입력·단위 불일치')
        elif op=='income_table':
            table=(tables or {}).get(n.get('table_id'));q=qs.get(n.get('question'))
            rate=by_id.get(args[0]) if len(args)==1 else None
            same_unit=table and (table['unit']==unit or table['unit']=='원' and unit=='원/월' and table.get('period')=='month')
            if (not same_unit or not q or q.get('kind')!='number'
                    or q.get('unit') not in ('명','인') or not rate or rate['unit']!='%'
                    or not set(table['evidence_ids']).issubset(refs)):
                issues.append(f'{key}: 원문 소득표·가구원·비율·단위 연결 불일치 · 표 단위={(table or {}).get("unit")}, 결과 단위={unit}, 가구원 입력={(q or {}).get("kind")}/{(q or {}).get("unit")}, 비율 단위={(rate or {}).get("unit")} (% 필요)')
        elif op=='lookup':
            q=qs.get(n.get('question'));cases=n.get('cases') or []
            if not q or not cases or len({c.get('key') for c in cases})!=len(cases):issues.append(f'{key}: 산식 선택 분기 오류');continue
            for c in cases:
                target=by_id.get(c.get('ref'))
                if not target or canonical_unit(target.get('unit'))!=canonical_unit(unit):issues.append(f'{key}: 분기 결과의 단위·참조 불일치')
                if q['kind']=='choice' and c.get('key') not in q.get('options',[]):issues.append(f'{key}: 선택값 불일치')
                if q['kind']=='number':
                    selector_quotes=quotes+[evidence[i].get('quote','') for i in q.get('evidence_ids',[]) if i in evidence]
                    value=str(c.get('key','')).removesuffix('+')
                    zero_child=(value=='0' and q['unit'] in ('명','인') and '자녀' in q.get('label','') and any('자녀가 없' in quote or '자녀가없' in quote.replace(' ','') for quote in selector_quotes))
                    if not zero_child and not any(numeric_supported(value,q['unit'],quote) for quote in selector_quotes):issues.append(f'{key}: 분기 가구수·조건의 근거 누락')
        else:
            children=[by_id.get(a) for a in args]
            if op=='add':
                units=[canonical_unit(c.get('unit')) for c in children if c is not None];result_unit=canonical_unit(unit)
                valid_units=units and (all(u==result_unit for u in units)
                    or result_unit=='%' and units[0]=='%' and all(u=='%p' for u in units[1:]))
                if not 2<=len(children)<=8 or any(c is None for c in children) or not valid_units:issues.append(f'{key}: 합산 인수·단위 불일치')
                if not any(any(term in quote for term in ('합산','추가','가산','산정','%','기준')) for quote in quotes):issues.append(f'{key}: 산식의 원문 설명 누락')
                continue
            if len(children)!=2 or any(c is None for c in children):issues.append(f'{key}: 산식 인수 누락');continue
            a,b=children;au,bu=canonical_unit(a['unit']),canonical_unit(b['unit']);unit=canonical_unit(unit)
            if op in ('add','subtract','excess') and not (au==bu==unit or op in ('add','subtract') and au=='%' and bu=='%p' and unit=='%'):issues.append(f'{key}: 합산 단위 불일치')
            if op=='multiply' and not (au==unit and bu in ('명','인','회','호','년','개월')):issues.append(f'{key}: 곱셈 단위 불일치')
            if op in ('increase_percent','scale_percent') and not (au==unit and bu=='%'):issues.append(f'{key}: 가산 비율 단위 불일치')
            if not any(any(term in quote for term in ('합산','추가','가산','산정','%','퍼센트','이상','기준')) for quote in quotes):
                issues.append(f'{key}: 산식의 원문 설명 누락')
    visited=set()
    def visit(key,path=()):
        if key in path or len(path)>20:raise ValueError()
        if key in visited:return
        n=by_id[key]
        for target in list(n.get('args') or [])+[c['ref'] for c in n.get('cases',[])]:
            if target not in by_id:raise ValueError()
            visit(target,(*path,key))
        visited.add(key)
    try:
        for key in by_id:visit(key)
    except (KeyError,TypeError,ValueError):issues.append('산식 참조 누락·순환 또는 깊이 초과')
    return list(dict.fromkeys(issues))


def calculate(identity,nodes,answers,tables=None):
    by_id={n['id']:n for n in nodes};cache={};budget=[1000]
    def compute(key,path=()):
        budget[0]-=1
        if budget[0]<0 or key in path or len(path)>20:raise ValueError()
        if key in cache:return cache[key]
        n=by_id[key];op=n['op']
        if op=='zero_bonus':result=Decimal(0)
        elif op in ('constant','fact'):result=Decimal(str(n['value']))
        elif op=='input':
            result=normalize_quantity(answers.get(n['question']),n['unit'])
        elif op=='income_table':
            from rental_source_tables import table_amount
            table=(tables or {}).get(n.get('table_id'))
            rate=compute(n['args'][0],(*path,key))
            amount=table_amount(table,answers.get(n['question']),rate) if table else None
            result=Decimal(str(amount)) if amount is not None else None
        elif op=='lookup':
            value=answers.get(n['question']);target=None;best_bound=None
            if n.get('selector_unit') in ('명','인','세','회','호','순위'):value=normalize_quantity(value,n['selector_unit'])
            if value is not None:
                for case in n['cases']:
                    token=str(case['key'])
                    if token.endswith('+'):
                        from rental_auto_contracts import _number
                        number=_number(value)
                        if number is not None and number>=Decimal(token[:-1]) and (best_bound is None or Decimal(token[:-1])>best_bound):
                            target=case['ref'];best_bound=Decimal(token[:-1])
                    elif str(value)==token:target=case['ref'];break
            result=compute(target,(*path,key)) if target else None
        elif op=='add':
            values=[compute(k,(*path,key)) for k in n['args']]
            result=sum(values,Decimal(0)) if all(v is not None for v in values) else None
        else:
            a,b=(compute(k,(*path,key)) for k in n['args'])
            if a is None or b is None:result=None
            elif op=='add':result=a+b
            elif op=='subtract':result=a-b
            elif op=='excess':result=max(Decimal(0),a-b)
            elif op=='multiply':result=a*b
            elif op=='increase_percent':result=a*(1+b/100)
            elif op=='scale_percent':result=a*b/100
            else:raise ValueError()
        if result is not None and (not result.is_finite() or abs(result)>Decimal('1e18')):raise ValueError()
        cache[key]=result;return result
    try:return compute(identity)
    except (KeyError,TypeError,ValueError,ArithmeticError):return None
