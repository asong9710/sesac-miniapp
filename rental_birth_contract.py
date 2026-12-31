"""원문에 명시된 가산 자녀 정의를 실제 계산 선택 질문과 대조한다."""
import re
from rental_contract_sources import source_catalog


def birth_scope_definitions(documents):
    catalog=source_catalog(documents);result=[]
    for doc in documents:
        for page in doc.get('pages',[]):
            text=re.sub(r'\s+','',page.get('text',''))
            if not ('기준일이전' in text and ('미성년자녀' in text or '이전출생자녀' in text)
                    and ('포함' in text or '합산' in text)):continue
            refs=[s['id'] for s in catalog.values() if s['document_sha256']==doc['sha256'] and s['pdf_page']==page['pdf_page']]
            result.append({'document_sha256':doc['sha256'],'pdf_page':page['pdf_page'],'evidence_ids':refs,
                'includes_older_minor_if_post_cutoff_child':True,
                'same_household_required':bool(re.search(r'(?:같은|동일한?)세대별주민등록표',text)),
                'definition':'기준일 이후 출생자녀가 있으면 기준일 이전 기존 미성년 자녀도 가산 인원에 포함합니다. 원문이 정한 등재·태아·입양 조건을 유지합니다.'})
    return result


def validate_birth_question_scopes(contract,documents):
    definitions=birth_scope_definitions(documents)
    if not definitions:return []
    selectors={n.get('question') for n in contract.get('calculations',[]) if n.get('op')=='lookup'}
    issues=[]
    for q in contract.get('questions',[]):
        label=q.get('label','');reason=q.get('reason','');text=re.sub(r'\s+','',label+' '+reason)
        if q['id'] not in selectors or '자녀' not in label or not re.search('출생|출산|가산|기준일|2023',label):continue
        if not (re.search('기존|이전',text) and re.search('포함|합산',text)):
            issues.append(q['id']+': 가산 자녀 정의에서 기준일 이전 기존 미성년 자녀의 조건부 합산이 누락됐습니다.')
        if re.search(r'이후.*(?:출생|출산).*자녀\s*수',label) and not re.search('기존|합산|가산적용',re.sub(r'\s+','',label)):
            issues.append(q['id']+': 기준일 이후 출생자녀만 묻는 라벨을 공고상 가산 적용 인원으로 바꾸고 기존 미성년 자녀 합산 정의를 명시하세요.')
        if any(d['same_household_required'] for d in definitions) and not re.search('주민등록표|같은세대|동일세대',text):
            issues.append(q['id']+': 원문 가산 자녀의 동일 세대 등재 범위가 입력 설명에 없습니다.')
    return issues
