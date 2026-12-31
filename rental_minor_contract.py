"""원문의 표준 미성년자 세 가지 예외를 사실별 AND/OR 경로로 연결한다."""
from copy import deepcopy
import re
from rental_contract_sources import source_catalog, bind_source_contract


def minor_block(documents):
    catalog=source_catalog(documents)
    for document in documents:
        for page in document.get('pages',[]):
            text=page.get('text','')
            match=re.search(r'미성년자\s*\(\s*(?:만\s*)?19세\s*미만\)',text)
            if not match:continue
            section=text[match.start():]
            end=re.search(r'\n\s*(?:[4-9]\.\s|■)',section[1:])
            if end:section=section[:end.start()+1]
            compact=re.sub(r'\s+','',section)
            if not all(token in compact for token in ('형제','자매','외국인','부모','세대주','자녀')):continue
            if not re.search(r'공급신청(?:할)?수없|신청할수없',compact) or not any(word in compact for word in ('단,','다만,')):continue
            if '세대주여부와관계없이' in compact:continue
            child_match=re.search(r'자녀가있는|미성년자가본인의자녀를부양',compact)
            child_start=child_match.start() if child_match else -1;sibling_start=compact.find('직계존속')
            foreign=re.search(r'(?:부또는모가외국인|외국인부모와)',compact)
            if child_start<0 or sibling_start<=child_start or not foreign or foreign.start()<=sibling_start:continue
            child_text=compact[child_start:sibling_start];sibling_text=compact[sibling_start:foreign.start()];foreign_text=compact[foreign.start():]
            global_head=bool(re.search(r'세대주인미성년자도신청가능',compact)) and len(re.findall(r'(?m)^\s*-\s',section))==3
            if not all('세대주' in part for part in (child_text,sibling_text,foreign_text)) and not global_head:continue
            if '④' in section:continue
            source_requirements={'child_registration':'등재' in child_text,'sibling_registration':'등재' in sibling_text,
                                 'foreign_proxy':bool(re.search(r'외국인부모가?(?:대리하여|대리)',compact)),
                                 'guardian_application':'법정대리인' in compact and '동의' in compact and '계약' not in compact}
            refs=[s['id'] for s in catalog.values() if s['document_sha256']==document['sha256'] and s['pdf_page']==page['pdf_page']]
            questions=[];conditions=[]
            def question(identity,label,options=None):
                questions.append({'id':identity,'label':label,'kind':'choice' if options else 'number',
                  'options':options or [],'unit':'구분' if options else '세','evidence_ids':refs,
                  'reason':'원문 미성년자 예외의 각 사실을 별도로 확인합니다.'})
            def cond(identity,q,op,value):
                conditions.append({'id':identity,'question':q,'label':next(x['label'] for x in questions if x['id']==q),
                    'op':op,'value':value,'unit':'세' if q=='minor_age' else '구분','evidence_ids':refs})
                return identity
            question('minor_age','공고·신청 기준일 현재 만 나이 (세)')
            adult=cond('minor_adult','minor_age','>=',19);minor=cond('minor_under','minor_age','<',19)
            question('minor_head','미성년 신청자가 세대주인가요?',['예','아니요'])
            head=cond('minor_head_yes','minor_head','=','예')
            question('minor_path','미성년 신청자의 실제 가구 유형',['자녀 양육','형제자매 부양','외국인 부모 한부모','해당 없음'])
            child_parts=[cond('minor_child_path','minor_path','=','자녀 양육')]
            # 같은 세대 등재·신고 접수증은 공고가 명시한 예외에만 적용한다.
            if source_requirements['child_registration']:
                question('minor_child_register','양육하는 자녀가 동일 세대 주민등록표에 등재되어 있나요?',['예','아니요'])
                child_parts.append(cond('minor_child_same','minor_child_register','=','예'))
            child={'all':child_parts}
            absence='실종선고 확인' if '실종선고' in compact else '실종 확인'
            missing='행방불명 신고접수증 보유' if '신고' in sibling_text or '증빙' in sibling_text else '행방불명 확인'
            question('minor_ascendants','형제자매 부양 사유가 되는 직계존속 상태',['사망 확인',absence,missing,'해당 없음'])
            if '등' in sibling_text:
                questions[-1]['options'].append('기타 사유·증빙 확인 필요')
                questions[-1]['review_options']=['기타 사유·증빙 확인 필요']
            sibling_parts=[cond('minor_sibling_path','minor_path','=','형제자매 부양'),
                cond('minor_ascendants_proof','minor_ascendants','in',['사망 확인',absence,missing])]
            if source_requirements['sibling_registration']:
                question('minor_sibling_register','부양할 형제자매가 동일 세대 주민등록표에 등재되어 있나요?',['예','아니요'])
                sibling_parts.append(cond('minor_sibling_same','minor_sibling_register','=','예'))
            siblings={'all':sibling_parts}
            foreign_parts=[cond('minor_foreign_path','minor_path','=','외국인 부모 한부모')]
            for key,label in [('minor_korean','미성년 신청자 본인은 내국인인가요?'),
                ('minor_single','한부모가족인가요?'),('minor_foreign_parent','함께 가구를 구성한 부 또는 모가 외국인인가요?'),
                ]:
                if key=='minor_korean' and '내국인' not in foreign_text:continue
                question(key,label,['예','아니요']);foreign_parts.append(cond(key+'_yes',key,'=','예'))
            if source_requirements['foreign_proxy']:
                question('minor_proxy','외국인 부모가 대리 신청하나요?',['예','아니요'])
                foreign_parts.append(cond('minor_proxy_yes','minor_proxy','=','예'))
            extra=[minor,head,{'any':[child,siblings,{'all':foreign_parts}]}]
            if source_requirements['guardian_application']:
                question('minor_guardian','공급 신청에 필요한 법정대리인의 동의 또는 대리 신청이 있나요?',['예','아니요'])
                extra.append(cond('minor_guardian_yes','minor_guardian','=','예'))
            obligations=[]
            if '법정대리인' in section and '동의' in section and '계약' in compact:
                obligations=[{'text':'미성년자의 임대차계약 체결 시 법정대리인의 동의 또는 대리가 필요합니다.',
                               'phase':'contract','evidence_ids':refs,'question':'minor_age','below':19}]
            block={'questions':questions,'conditions':conditions,'when':{'any':[adult,{'all':extra}]},
                   'document_sha256':document['sha256'],'pdf_page':page['pdf_page'],'obligations':obligations,'source_requirements':source_requirements}
            block['truth_cases']=minor_truth_cases(block)
            return block
    return None


def minor_truth_cases(block):
    from rental_auto_contracts import _combine
    cases=[('성년19세',{'minor_age':19},'satisfied'),
           ('미성년예외없음',{'minor_age':18,'minor_path':'해당 없음'},'not_satisfied'),
           ('자녀부양',{'minor_age':18,'minor_head':'예','minor_path':'자녀 양육','minor_child_register':'예'},'satisfied'),
           ('세대주아님',{'minor_age':18,'minor_head':'아니요','minor_path':'자녀 양육','minor_child_register':'예'},'not_satisfied'),
           ('자녀미등재',{'minor_age':18,'minor_head':'예','minor_path':'자녀 양육','minor_child_register':'아니요'},'not_satisfied'),
           ('외국인부모대리없음',{'minor_age':18,'minor_head':'예','minor_path':'외국인 부모 한부모',
              'minor_korean':'예','minor_single':'예','minor_foreign_parent':'예','minor_proxy':'아니요'},'not_satisfied')]
    if any(q.get('review_options') for q in block['questions']):
        cases.append(('기타직계존속사유',{'minor_age':18,'minor_head':'예','minor_path':'형제자매 부양',
            'minor_ascendants':'기타 사유·증빙 확인 필요','minor_sibling_register':'예'},'unknown'))
    if block['source_requirements'].get('guardian_application'):
        for _,answers,_ in cases:
            if answers.get('minor_age',19)<19:answers['minor_guardian']='예'
        for value,expected in [('아니요','not_satisfied'),(None,'unknown')]:
            cases.append(('신청대리인동의_'+str(value),{'minor_age':18,'minor_head':'예','minor_path':'자녀 양육',
                'minor_child_register':'예','minor_guardian':value},expected))
    output=[]
    for name,answers,expected in cases:
        if name=='외국인부모대리없음' and not block['source_requirements']['foreign_proxy']:expected='satisfied'
        if name=='자녀미등재' and not block['source_requirements']['child_registration']:expected='satisfied'
        states={}
        for condition in block['conditions']:
            value=answers.get(condition['question']);target=condition['value'];op=condition['op']
            question=next(q for q in block['questions'] if q['id']==condition['question'])
            if value in question.get('review_options',[]):value=None
            if value is None:state='unknown'
            else:
                ok=(value==target if op=='=' else value in target if op=='in' else value>=target if op=='>=' else value<target)
                state='satisfied' if ok else 'not_satisfied'
            states[condition['id']]=state
        actual=_combine(block['when'],states)
        output.append({'name':name,'inputs':answers,'expected':expected,'actual':actual,'passed':actual==expected})
    return output


def attach_minor_block(contract,block,documents):
    if not block:return contract
    result=deepcopy(contract)
    if {q['id'] for q in result['questions']} & {q['id'] for q in block['questions']}:
        raise ValueError('서버 미성년자 질문과 생성 질문 식별자가 중복됩니다.')
    result['questions'].extend(block['questions']);result['conditions'].extend(block['conditions'])
    result['contract_obligations']=block.get('obligations',[])
    result['minor_source_checks']=block.get('truth_cases',[])
    for route in result['routes']:
        route['when']={'all':[route['when'],deepcopy(block['when'])]} if route.get('when') else deepcopy(block['when'])
    for page in result['pages']:
        if (page['document_sha256'],page['pdf_page'])==(block['document_sha256'],block['pdf_page']):
            page['role']='eligibility';page['reason']='미성년자 표준 예외의 원문'
            page['condition_ids']=list(dict.fromkeys(page.get('condition_ids',[])+[c['id'] for c in block['conditions']]))
    return bind_source_contract(result,documents)


def refresh_minor_block(contract,documents):
    """과거 정책 초안의 서버 공통 블록만 현재 원문의 예외로 다시 구성한다."""
    if not contract.get('minor_source_checks'):return bind_source_contract(contract,documents)
    ids={'minor_adult','minor_under','minor_head_yes','minor_child_path','minor_child_same',
         'minor_sibling_path','minor_ascendants_proof','minor_sibling_same','minor_foreign_path',
         'minor_korean_yes','minor_single_yes','minor_foreign_parent_yes','minor_proxy_yes','minor_guardian_yes'}
    qids={'minor_age','minor_head','minor_path','minor_child_register','minor_ascendants','minor_sibling_register',
          'minor_korean','minor_single','minor_foreign_parent','minor_proxy','minor_guardian'}
    result=deepcopy(contract)
    def references(part):
        if isinstance(part,str):return {part}
        out=set()
        for op,value in part.items():
            for child in (value if isinstance(value,list) else [value]):out |= references(child)
        return out
    for route in result['routes']:
        parts=route['when'].get('all',[]) if isinstance(route['when'],dict) else []
        if len(parts)!=2 or not references(parts[1]).issubset(ids) or references(parts[0])&ids:
            raise ValueError('이전 서버 미성년 블록의 경로를 안전하게 구분하지 못했습니다.')
        route['when']=parts[0]
    result['questions']=[q for q in result['questions'] if q['id'] not in qids]
    result['conditions']=[c for c in result['conditions'] if c['id'] not in ids]
    for page in result['pages']:page['condition_ids']=[c for c in page['condition_ids'] if c not in ids]
    return attach_minor_block(result,minor_block(documents),documents)


def validate_minor_binding(contract,documents):
    block=minor_block(documents)
    if not block:return []
    issues=[]
    if not contract.get('minor_source_checks'):return ['현재 원문의 공통 미성년자 예외 블록을 새로 연결해야 합니다.']
    qs={q['id']:q for q in contract.get('questions',[])};cs={c['id']:c for c in contract.get('conditions',[])}
    for expected in block['questions']:
        actual=qs.get(expected['id'],{})
        if (any(actual.get(k)!=expected.get(k) for k in ('label','kind','unit','options','review_options'))
                or not set(expected['evidence_ids']).issubset(actual.get('evidence_ids',[]))):
            issues.append(expected['id']+': 원문 미성년자 예외 입력·증빙 범위 불일치')
    for expected in block['conditions']:
        actual=cs.get(expected['id'],{})
        if any(actual.get(k)!=expected.get(k) for k in ('question','op','value','unit')):
            issues.append(expected['id']+': 원문 미성년자 필수 조건 불일치')
    for route in contract.get('routes',[]):
        when=route.get('when');parts=when.get('all',[]) if isinstance(when,dict) else []
        if when!=block['when'] and not (len(parts)==2 and parts[1]==block['when']):
            issues.append(route['id']+': 미성년자 원문 예외를 우회하는 경로입니다.')
    return issues
