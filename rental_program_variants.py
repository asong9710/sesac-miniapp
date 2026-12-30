"""원문 구조로 확인한 일반 매입임대 동호지정형의 자격 계약."""
import re


def direct_purchase_document(document):
    text='\n'.join(p.get('text','') for p in document.get('pages',[]))
    compact=re.sub(r'\s+','',text)
    # 같은 표제라도 별도 자산/차량 금액이 추가된 공고에는 무자산 계약을 적용하지 않는다.
    if (any(token in compact for token in ('총자산','자동차가액','차량가액','자산기준','자산보유기준'))
            or re.search(r'(?:자산|자동차|차량)[^\d]{0,20}\d[\d,.억천백십만원]{0,25}원',compact)):
        return False
    return all(token in compact for token in ('일반매입임대주택','동·호를지정하여','주민등록등재여부와관계없이',
                                              '입주자선정순위','소득보유기준','2순위','차상위계층','100%이하'))


def direct_purchase_candidates(document):
    if not direct_purchase_document(document):
        return []
    found=[]
    def add(field,page,quote,kind,route='공통',value=None,operator='required',unit='여부',**params):
        found.append(dict(field=field,operator=operator,value=value,unit=unit,pdf_page=page,
                          quote=quote,scope={'kind':kind,'program_variant':'direct_purchase','route':route,**params}))
    for page in document['pages']:
        text=page.get('text','')
        if '입주자격' in text and '무주택세대구성원' in text:
            home=re.search(r'무주택세대구성원[^\n]*',text)
            age=re.search(r'미성년자\((\d+)세 미만\)[^\n]*',text)
            day=re.search(r'모집공고일\((20\d{2})\.(\d{1,2})\.(\d{1,2})\.?\)',text)
            if home and not any(x['field']=='homeless' for x in found):add('homeless',page['pdf_page'],home.group(),'household_home')
            if age and day:
                start=min(day.start(),age.start());end=max(day.end(),age.end())
                add('age',page['pdf_page'],text[start:end],'notice_age',value=int(age.group(1)),operator='>=',unit='세',
                    as_of='-'.join([day[1],day[2].zfill(2),day[3].zfill(2)]),minor_exceptions=True)
        if '■ 세부 자격요건' in text and '■ 소득보유기준' in text:
            quote=text.split('■ 소득보유기준')[0]
            add('priority_eligible',page['pdf_page'],quote,'direct_purchase_priority',route='1순위 우선')
        match=re.search(r'주민등록 등재 여부와 관계없이[^\n]*',text)
        if match:add('residence_eligible',page['pdf_page'],match.group(),'residence_unrestricted')
    return found if {'household_home','notice_age','direct_purchase_priority','residence_unrestricted'} <= {x['scope']['kind'] for x in found} else []
