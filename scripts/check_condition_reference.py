"""평가 정답 파일의 출처와 금액을 대조한다. 운영 추출기를 호출하지 않는다."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def check():
    sample = json.loads((ROOT / 'data/goldens/notice_condition_reference.json').read_text())
    pages = {}
    for doc_id, doc in sample['documents'].items():
        path = ROOT / doc['path']
        if sha256(path.read_bytes()).hexdigest() != doc['document_sha256']:
            raise ValueError(f'{doc_id}: 원본 해시 불일치')
        reader = PdfReader(path)
        if len(reader.pages) != doc['pages']:
            raise ValueError(f'{doc_id}: 쪽수 불일치')
        for ref in sample['evidence'].values():
            if ref['document'] == doc_id:
                number = ref['pdf_page']
                if not 1 <= number <= len(reader.pages):
                    raise ValueError(f'{doc_id}: 원문 쪽 범위 오류')
                key = (doc_id, number)
                if key not in pages:
                    pages[key] = reader.pages[number - 1].extract_text()

    for name, ref in sample['evidence'].items():
        text = pages[ref['document'], ref['pdf_page']]
        if not ref['quotes'] or any(not q or q not in text for q in ref['quotes']):
            raise ValueError(f'{name}: 원문 인용 불일치')

    seen = set()
    payments = defaultdict(list)
    prices = {}
    counts = Counter()
    for case in sample['cases']:
        name = case['id']
        if name in seen:
            raise ValueError(f'{name}: 중복 정답')
        seen.add(name)
        refs = [sample['evidence'][key] for key in case['evidence_ids']]
        if len({ref['document'] for ref in refs}) != 1:
            raise ValueError(f'{name}: 근거 문서 오류')
        expect = case['expected']
        state, amount = expect['state'], expect['value']
        counts[state] += 1
        if state == 'verified':
            if not isinstance(amount, int) or not any(f'{amount:,}' in q for q in refs[-1]['quotes']):
                raise ValueError(f'{name}: 금액 근거 불일치')
        elif state not in {'not_applicable', 'conflict', 'missing'} or amount is not None:
            raise ValueError(f'{name}: 상태와 금액 불일치')
        if state == 'conflict' and not any(expect['source_literal'] in q for q in refs[-1]['quotes']):
            raise ValueError(f'{name}: 원문 이상 표기 누락')
        group = case['evidence_ids'][-1]
        if case['field'] == 'price':
            prices[group] = amount
        if case['field'] == 'payment_amount' and state != 'not_applicable':
            payments[group].append(amount)
    for group, price in prices.items():
        amounts = payments[group]
        if None not in amounts and sum(amounts) != price:
            raise ValueError(f'{group}: 납부액 합계 불일치')
    print(f"문서 {len(sample['documents'])}개, 정답 {len(seen)}건, 근거 묶음 {len(sample['evidence'])}개")
    print(dict(counts))


if __name__ == '__main__':
    check()
