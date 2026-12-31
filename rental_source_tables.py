"""공고의 소득표를 행·열·단위와 함께 읽는다. 표 범위 안은 원문 셀을 우선한다."""
from decimal import Decimal, ROUND_FLOOR
import re
from rental_contract_sources import source_catalog, normalize_quantity

MONEY=r'(?<![\d,])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,])'
TOKEN=re.compile(MONEY+r'|(?<![\d-])-(?![\d-])')


def _unit(text,row):
    headers=list(re.finditer(r'단위\s*[:：]\s*(원/월|만원|천원|원(?:/㎡)?)',text))
    if headers:
        unit=headers[-1][1]
        if unit=='원/㎡':return None
        return unit
    if re.search(r'월평균\s*소득\s*[（(]\s*원\s*[)）]',text):return '원/월'
    if re.search(MONEY+r'\s*원',row):return '원/월' if '월평균' in text else '원'
    return None


def income_tables(documents):
    tables={};catalog=source_catalog(documents)
    for di,document in enumerate(documents):
        for page in document.get('pages',[]):
            text=page.get('text','');lines=text.splitlines()
            if not re.search('소득|중위',text):continue
            refs=[s['id'] for s in catalog.values() if s['document_sha256']==document['sha256'] and s['pdf_page']==page['pdf_page']]
            for hi,line in enumerate(lines):
                percents=re.findall(r'(?<!\d)(\d{2,3})\s*%',line)
                sizes=re.findall(r'(?<!\d)(\d+)\s*인\s*가구',line)
                orientation='percent_columns' if len(percents)>=2 and len(set(percents))==len(percents) and not re.search(MONEY,line) else 'household_columns' if len(sizes)>=3 and len(set(sizes))==len(sizes) else None
                if not orientation:continue
                rows={};unit=None
                for row in lines[hi+1:hi+20]:
                    if orientation=='percent_columns':
                        match=re.match(r'\s*(\d+)\s*인(?:가구)?\s+(.*)',row)
                        if not match or '%' in match[2]:
                            if rows:break
                            continue
                        values=[None if t=='-' else int(t.replace(',','')) for t in TOKEN.findall(match[2])]
                        if len(values)!=len(percents):
                            if rows:break
                            continue
                        unit=_unit('\n'.join(lines[:hi+1]),row)
                        if not unit:continue
                        rows[match[1]]={p:v for p,v in zip(percents,values)}
                    else:
                        # 두 인쇄 페이지가 한 PDF 페이지로 묶이면 왼쪽 칼럼 설명 뒤에 표 행이 붙는다.
                        match=re.search(r'(?<![\d.])(\d{2,3})\s*%\s+('+MONEY+r'.*)',row)
                        if not match:
                            if rows:break
                            continue
                        values=[int(t.replace(',','')) for t in re.findall(MONEY,match[2])]
                        if len(values)!=len(sizes):break
                        unit=_unit('\n'.join(lines[:hi+1]),row)
                        if not unit:continue
                        for size,value in zip(sizes,values):rows.setdefault(size,{})[match[1]]=value
                if len(rows)<2 or not unit:continue
                identity=f't{di}p{page["pdf_page"]}h{hi}'
                table={'id':identity,'document_sha256':document['sha256'],'pdf_page':page['pdf_page'],
                       'unit':unit,'rows':rows,'evidence_ids':refs,'orientation':orientation}
                table['period']='month' if '월평균소득' in re.sub(r'\s+','',text) else 'unspecified'
                # 기준 비율과 소득 표의 각주에 이미 포함된 가구원 가산을 명시한다.
                table['included_household_bonus']=bool(re.search(r'2인가구는\s*10%p?\s*가산한',text))
                beyond=re.search(r'(\d+)\s*인(?:을)?\s*초과[^\n]*?('+MONEY+r')\s*원씩\s*증가',text)
                explicit_average=re.search(
                    r'(\d+)\s*인\s*이상\s*가구는\s*(\d+)\s*인\s*가구'
                    r'[\s\S]{0,200}?1인당\s*평균금액[\s\S]{0,60}?\(\s*('+MONEY+r')\s*원\s*\)\s*=',text)
                extra=re.search(r'(\d+)\s*인\s*이상[^\n]*?(\d+)\s*인\s*가구[^\n]*?('+MONEY+r')\s*원',text)
                general=re.search(r'(\d+)\s*인\s*이상\s*가구는\s*(\d+)\s*인\s*가구[^\n]*\n?[^\n]*?1인당\s*평균금액[^\n]*\n?[^\n]*?('+MONEY+r')\s*원',text)
                if beyond:
                    table['extension']={'base_size':int(beyond[1]),'start':int(beyond[1])+1,
                         'step':int(beyond[2].replace(',','')),'basis':'base100'}
                elif explicit_average:
                    table['extension']={'base_size':int(explicit_average[2]),'start':int(explicit_average[1]),
                         'step':int(explicit_average[3].replace(',','')),'basis':'rate_scaled'}
                elif extra or general:
                    found=extra or general
                    table['extension']={'base_size':int(found[2]),'start':int(found[1]),
                         'step':int(found[3].replace(',','')),'basis':'same_column'}
                extension=table.get('extension')
                if extension and extension['basis']=='rate_scaled':
                    base=rows.get(str(extension['base_size']),{});step=extension['step'];checks=[]
                    for size,row_values in rows.items():
                        if int(size)<extension['start']:continue
                        for percent,value in row_values.items():
                            if value is None or base.get(percent) is None:continue
                            predicted=Decimal(base[percent])+Decimal(int(size)-extension['base_size'])*step*Decimal(percent)/100
                            checks.append(int(predicted.to_integral_value(rounding=ROUND_FLOOR))==value)
                    if not checks or not all(checks):extension['basis']='unresolved'
                if extension and extension['basis']=='same_column' and extension['base_size']<max(map(int,rows)):
                    base=rows.get(str(extension['base_size']),{});step=extension['step'];checks=[]
                    for size,row_values in rows.items():
                        if int(size)<=extension['base_size']:continue
                        for percent,value in row_values.items():
                            if value is None or base.get(percent) is None:continue
                            predicted=Decimal(base[percent])+Decimal(int(size)-extension['base_size'])*step*Decimal(percent)/100
                            checks.append(int(predicted.to_integral_value(rounding=ROUND_FLOOR))==value)
                    if len(checks)>=3 and all(checks):
                        # 셀들의 절사 일치는 각주에 없는 미래 셀의 반올림 근거가 아니다.
                        extension.update(basis='unresolved',verified_cells=len(checks))
                    else:
                        literal=[base.get(percent) is not None and base[percent]+(int(size)-extension['base_size'])*step==value
                                 for size,row_values in rows.items() if int(size)>extension['base_size']
                                 for percent,value in row_values.items() if value is not None]
                        if not literal or not all(literal):extension['basis']='unresolved'
                tables[identity]=table
    return tables


def table_amount(table,members,percent):
    size=normalize_quantity(members,'명');rate=normalize_quantity(percent,'%')
    if size is None or rate is None:return None
    key=str(int(size));column=str(int(rate)) if rate==int(rate) else str(rate)
    if key in table['rows']:return table['rows'][key].get(column)
    extension=table.get('extension') or {}
    if size<extension.get('start',Decimal('Infinity')) or extension.get('basis')=='unresolved':return None
    base=table['rows'].get(str(extension['base_size']),{})
    if extension['basis']=='base100':
        if base.get('100') is None:return None
        return (Decimal(base['100'])+(size-extension['base_size'])*extension['step'])*rate/100
    if extension['basis']=='rate_scaled':
        if base.get(column) is None:return None
        amount=Decimal(base[column])+(size-extension['base_size'])*extension['step']*rate/100
        return int(amount.to_integral_value(rounding=ROUND_FLOOR))
    if base.get(column) is None:return None
    step=Decimal(extension['step'])
    amount=Decimal(base[column])+(size-extension['base_size'])*step
    return amount


def asset_table_facts(documents):
    """자산 두 열의 기준 행과 명시 금액·단위가 모두 일치할 때 같은 열의 원 단위를 연결한다.

    금액 자체를 변환해 출력하지 않는다. 표에 인쇄된 원 단위 셀을 반환하고,
    만원 단위 본문과의 정확한 등가 관계를 단위 증명으로 보존한다.
    """
    facts={};catalog=source_catalog(documents)
    for di,doc in enumerate(documents):
        for page in doc.get('pages',[]):
            text=page.get('text','');lines=text.splitlines()
            if not all(word in text for word in ('총자산가액','자동차가액')):continue
            anchors=[]
            for m in re.finditer('('+MONEY+r')\s*[)）]?\s*(만원|원)(?!\s*/)',text):
                start=text.rfind('\n',0,m.start())+1
                context=text[max(0,start-180):m.start()]
                if not re.search(r'자산|합산\s*기준|자동차',context):continue
                amount=int(m[1].replace(',',''))*(10000 if m[2]=='만원' else 1)
                anchors.append({'source_value':m[1],'source_unit':m[2],'won':amount})
            rows=[]
            for index,line in enumerate(lines):
                match=re.search(r'\d{2,3}%\s+('+MONEY+r')\s+('+MONEY+r')\s*$',line)
                if not match:continue
                context=''.join(lines[max(0,index-12):index])
                if not rows and not ('총자산가액' in context and '자동차가액' in context):continue
                rows.append((index,[int(match[i].replace(',','')) for i in (1,2)]))
            amounts={a['won'] for a in anchors}
            if not rows or not any(all(value in amounts for value in values) for _,values in rows):continue
            refs=[s['id'] for s in catalog.values() if s['document_sha256']==doc['sha256'] and s['pdf_page']==page['pdf_page']]
            if not refs:continue
            for row_index,values in rows:
                for column,value in enumerate(values):
                    identity=f'f_asset_d{di}p{page["pdf_page"]}r{row_index}c{column}'
                    facts[identity]={'id':identity,'value':value,'unit':'원','evidence_ids':refs,
                        'column':'총자산가액' if column==0 else '자동차가액','unit_links':anchors}
    return facts
