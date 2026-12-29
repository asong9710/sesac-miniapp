"""페이지에 걸쳐 병합된 3회 중도금 표를 PDF 좌표와 함께 읽는다."""
from __future__ import annotations

import re
from datetime import date


def extract_three_installment_rows(page, page_number, carry=None):
    """인식이 확실한 표만 반환하며 주택형이 모호한 행은 추정하지 않는다."""
    settings={'vertical_strategy':'lines','horizontal_strategy':'lines',
              'edge_min_length':0.2,'edge_min_length_prefilter':0.1,'join_tolerance':3}
    for table_index,table in enumerate(page.find_tables(settings)):
        extracted=table.extract()
        if len(extracted)<4:
            continue
        header=extracted[0]
        normalized=[re.sub(r'\s+','',str(value or '')) for value in header]
        combined=''.join(normalized)
        if not all(word in combined for word in ('약식표기(타입)','구분(층)','공급금액','계약금','중도금','잔금')):
            continue
        try:
            floor_index=normalized.index('구분(층)')
            type_index=normalized.index('약식표기(타입)')
            type_cell=table.rows[0].cells[type_index]
            second=extracted[1]
            land_index=next(index for index,value in enumerate(second) if re.sub(r'\s+','',str(value or ''))=='대지비')
            amount_start=table.rows[1].cells[land_index][0]
            header_bottom=table.rows[1].bbox[3]
        except (ValueError,IndexError,TypeError,StopIteration):
            continue
        header_text=page.crop((max(0,table.bbox[0]),table.bbox[1],min(page.width,table.bbox[2]),header_bottom)).extract_text() or ''
        date_matches=re.findall(r'(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})',header_text)
        try:
            dates=[date(int(y),int(m),int(d)).isoformat() for y,m,d in date_matches]
        except ValueError:
            continue
        if len(dates)!=3 or len(set(dates))!=3 or dates!=sorted(dates):
            continue
        words=page.extract_words()
        boundaries=sorted(set(round(line['top'],1) for line in page.lines
            if abs(line['top']-line['bottom'])<0.2 and line['x0']<=type_cell[0]+1
            and line['x1']>=table.bbox[2]-2 and header_bottom+1<line['top']<=table.bbox[3]+1))
        groups=[]
        lower=header_bottom
        last_anchor=None
        for upper in boundaries:
            if upper-lower<3:
                continue
            labels=[w for w in words if type_cell[0]-1<=w['x0'] and w['x1']<=type_cell[2]+1
                    and lower<=((w['top']+w['bottom'])/2)<upper
                    and re.fullmatch(r'\d{2,3}[A-Z]',w['text'])]
            anchor=None
            if len(labels)==1:
                label=labels[0]
                anchor={'value':label['text'],'page':page_number,
                        'bbox':[label['x0'],label['top'],label['x1'],label['bottom']]}
            elif not labels and lower==header_bottom and carry and carry.get('page')==page_number-1 and carry.get('dates')==dates:
                anchor=carry.get('anchor')
            groups.append((lower,upper,anchor))
            last_anchor=anchor
            lower=upper
        rows=[]
        for index,row in enumerate(extracted[3:],start=3):
            if floor_index>=len(row) or floor_index>=len(table.rows[index].cells):
                continue
            floor_text=str(row[floor_index] or '').strip()
            floor= re.fullmatch(r'\d+(?:\s*~\s*\d+)?\s*층(?:\s*이상)?',floor_text)
            floor_cell=table.rows[index].cells[floor_index]
            if not floor or not floor_cell:
                continue
            middle=(floor_cell[1]+floor_cell[3])/2
            group=next((group for group in groups if group[0]<=middle<group[1]),None)
            if not group or not group[2]:
                continue
            raw=page.crop((amount_start,floor_cell[1],min(page.width,table.bbox[2]),floor_cell[3])).extract_text() or ''
            tokens=re.findall(r'(?<!\d)\d{1,3}(?:,\d{3})+(?!\d)',raw)
            if len(tokens) not in (8,9):
                continue
            values=[int(token.replace(',','')) for token in tokens]
            components,price,payments=values[:-6],values[-6],values[-5:]
            if sum(components)!=price or sum(payments)!=price:
                continue
            anchor=group[2]
            rows.append({'page':page_number,'line':index,
                'table_id':f'applyhome-payment-schedule:geometry:{table_index}',
                'quote':floor_text+' | '+' | '.join(tokens),
                'unit_scope':anchor['value']+' '+re.sub(r'\s+','',floor_text),
                'price':price,'payments':payments,'dates':dates,
                'periods':['계약 시','','','','입주 지정일'],
                'reference_dates':[None,*dates,None],
                'scope_page':anchor['page'],'scope_quote':anchor['value'],
                'scope_bbox':anchor['bbox'],
                'bbox':[amount_start,floor_cell[1],min(page.width,table.bbox[2]),floor_cell[3]]})
        next_carry={'page':page_number,'dates':dates,'anchor':last_anchor} if rows and last_anchor else None
        return rows,next_carry
    return [],None
