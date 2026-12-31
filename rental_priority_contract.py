"""원문 순위표의 적용 범위를 보존하고 알려진 다자녀 전세임대 구조의 오적용을 차단한다."""
import re


def eligibility_table_context(documents):
    result=[];seen=set()
    for di,doc in enumerate(documents):
        for chunk in doc.get('chunks',[]):
            for table in chunk.get('tables',[]):
                rows=table.get('rows',[]);text=' '.join(str(cell or '') for row in rows for cell in row)
                if not re.search(r'[123]\s*순위',text) or not re.search('자격|수급|신생아|한부모|입주대상|소득',text):continue
                if re.search('배점|점수',text) and not re.search('신생아|수급자가구',text):continue
                identity=(di,table.get('pdf_page',chunk['pdf_page']),str(rows))
                if identity in seen:continue
                seen.add(identity)
                result.append({'document_index':di,'pdf_page':identity[1],'rows':rows})
    return result


def validate_priority_scopes(contract,documents):
    headers=['\n'.join(d.get('pages',[{}])[0].get('text','').splitlines()[:8]) for d in documents if d.get('pages')]
    if not any(re.search(r'다자녀\s*전세임대',header) for header in headers):return []
    contexts=eligibility_table_context(documents)
    recognized=False;source_rows=[]
    for table in contexts:
        all_text=re.sub(r'\s+','',''.join(str(c or '') for row in table['rows'] for c in row))
        if all(token in all_text for token in ('1순위','2순위','3순위','신생아','수급','차상위','70%','자산기준')):
            recognized=True
            current_rank=None
            for row in table['rows']:
                if len(row)<3:continue
                rank=re.search(r'([123])\s*순위',str(row[0] or ''))
                if rank:current_rank=int(rank[1])
                if not current_rank:continue
                target=str(row[1] or '');criteria=' '.join(str(cell or '') for cell in row[1:])
                roles=set()
                if re.search(r'소득.*(?:이하|이상)|\d+\s*%',criteria):roles.add('income')
                if re.search(r'자산.*(?:기준|이하|충족)',criteria):roles.add('assets')
                if re.search('자동차|차량',criteria):roles.add('car')
                source_rows.append({'rank':current_rank,'target':target,'roles':roles})
    if not recognized:return []
    qs={q['id']:q for q in contract.get('questions',[])};monetary={}
    for condition in contract.get('conditions',[]):
        q=qs.get(condition['question'],{})
        if q.get('kind')!='number':continue
        label=q.get('label','')
        role='income' if '소득' in label else 'assets' if '자산' in label else 'car' if re.search('자동차|차량',label) else None
        if role:monetary[condition['id']]=role
    def mandatory(part):
        if isinstance(part,str):return {part}
        if not isinstance(part,dict) or len(part)!=1:return set()
        op,children=next(iter(part.items()))
        if op not in ('all','any') or not isinstance(children,list) or not children:return set()
        sets=[mandatory(child) for child in children]
        return set.union(*sets) if op=='all' else set.intersection(*sets)
    issues=[];seen=set()
    for route in contract.get('routes',[]):
        rank=re.search(r'([123])\s*순위',route.get('label',''))
        if not rank:continue
        rank=int(rank[1]);seen.add(rank)
        roles={monetary[c] for c in mandatory(route.get('when')) if c in monetary}
        rows=[r for r in source_rows if r['rank']==rank]
        for marker in ('신생아','수급','차상위','한부모'):
            if marker in route['label']:
                rows=[r for r in rows if marker in r['target']];break
        scopes={frozenset(r['roles']) for r in rows}
        if len(scopes)!=1:
            issues.append(route['id']+': 동일 순위 안의 유형별 소득·자산 적용이 다릅니다. 원문 순위와 대상 유형을 함께 연결하세요.');continue
        expected=set(next(iter(scopes)))
        if not expected and roles:
            issues.append(route['id']+': 복지자격 1·2순위 유형에 다른 소득심사 유형의 소득·자산·차량 한도를 강제하면 안 됩니다.')
        if expected and not expected.issubset(roles):
            issues.append(route['id']+': 원문 해당 순위·유형에 명시된 소득·자산·자동차 기준 연결이 누락됐습니다.')
    if seen!={1,2,3}:issues.append('다자녀 전세임대 원문 순위표의 1·2·3순위별 경로를 명확히 연결하세요.')
    return issues
