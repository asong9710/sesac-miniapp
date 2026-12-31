"""잘못된 매핑은 차단하고 원문에 맞는 대상 연결만 승인하는지 확인한다."""
import json
from copy import deepcopy
from pathlib import Path

import pytest

from document_condition_candidates import (
    income_candidates, resolve_unmapped_income_scopes, _income_scope_layout_evidence,
    _attach_layout_rank_citations, _validate_income_scope_mappings,
)
from document_sources import parse_pdf
from notice_repository import NoticeRepository


# 이 시험의 정답은 아래 공고 원문 하나에만 해당한다. `8a*.pdf` 로 집으면 뒤에 받은
# 다른 공고를 집어 논리와 상관없는 실패가 난다. 원문을 해시로 지정한다.
NOTICE_SHA256 = '8a6023cb889535d1362a8b7915c80d6997281b37048f0ad77ee0af02d58f6a91'


@pytest.fixture(scope='module')
def source():
    pdf = Path(__file__).parent / 'data/notice_sources' / f'{NOTICE_SHA256}.pdf'
    if not pdf.exists():
        pytest.skip('이 시험이 쓰는 공고 원문이 없는 환경입니다.')
    doc = parse_pdf(pdf.read_bytes(), pdf.stem)
    items = income_candidates(doc)
    for item in items:
        item['scope'].pop('target_links', None)
        item['scope']['scope_review_required'] = True
    layout = _income_scope_layout_evidence(doc, items, [70])
    links = []
    for group in layout:
        for row in group['rows']:
            if not row['effective_rank']:
                continue
            links.append({'route': row['effective_rank'], 'label': row['cells'][1],
                          'profile_requirements': {'newborn': '예'} if row['effective_rank'] == '2순위' else {},
                          'evidence_quotes': [{'pdf_page': group['pdf_page'], 'quote': '\n'.join(row['cells'])}]})
    return doc, items, layout, [{'threshold_percent': 70, 'target_links': links}]


def validate(doc, mappings):
    pages = {page['pdf_page']: page['text'] for page in doc['pages']}
    return _validate_income_scope_mappings(mappings, [70], {70: ['2', '3']}, pages, {1}, doc)


def test_layout_anchor_and_priority_policy_preserve_gold(source):
    doc, _, layout, mappings = source
    normalized = _attach_layout_rank_citations(mappings, layout)
    accepted, issues = validate(doc, normalized)
    assert not issues
    links = accepted[70]
    assert links[0]['profile_requirements'] == {'newborn': '예', 'family_benefit': '해당 없음'}
    assert links[1]['profile_requirements'] == {}


@pytest.mark.parametrize('fault', ['fabricated_quote', 'missing_route', 'wrong_disability', 'missing_newborn'])
def test_invalid_mapping_cannot_pass(source, fault):
    doc, _, layout, mappings = source
    altered = _attach_layout_rank_citations(mappings, layout)
    links = altered[0]['target_links']
    if fault == 'fabricated_quote':
        links[0]['evidence_quotes'].append({'pdf_page': 1, 'quote': '원문에 존재하지 않는 조건'})
    elif fault == 'missing_route':
        links.pop()
    elif fault == 'wrong_disability':
        links[1]['profile_requirements']['general_disability'] = '예'
    else:
        links[0]['profile_requirements'].pop('newborn')
    accepted, issues = validate(doc, altered)
    assert not accepted and issues


def test_reviewer_veto_and_approved_cache(source, tmp_path):
    doc, items, _, mappings = source
    calls = []
    def agent(messages, **settings):
        request = json.loads(messages[1]['content'])
        reviewer = 'proposed_mappings' in request
        calls.append(reviewer)
        payload = ({'approved': request['attempt'] > 1, 'issues': [] if request['attempt'] > 1 else ['재검토 필요']}
                   if reviewer else {'mappings': mappings})
        return {'choices': [{'message': {'content': json.dumps(payload, ensure_ascii=False)}}]}
    repo = NoticeRepository(tmp_path / 'qa.sqlite')
    out = resolve_unmapped_income_scopes([doc], {doc['sha256']: deepcopy(items)}, repo=repo, chat_func=agent)
    assert calls == [False, True, False, True]
    assert all(not item['scope']['scope_review_required'] for item in out[doc['sha256']])
    cached = resolve_unmapped_income_scopes([doc], {doc['sha256']: deepcopy(items)}, repo=repo,
                                          chat_func=lambda *_a, **_k: pytest.fail('캐시가 재호출했습니다.'))
    assert all(item['scope']['scope_resolution_source'] == 'llm_exact_quote_cache'
               for item in cached[doc['sha256']])


def test_three_rejections_stay_pending_without_cache(source, tmp_path):
    doc, items, _, mappings = source
    calls = []
    def reject(messages, **settings):
        request = json.loads(messages[1]['content'])
        reviewer = 'proposed_mappings' in request
        calls.append(reviewer)
        payload = {'approved': False, 'issues': ['대상 연결 확인 필요']} if reviewer else {'mappings': mappings}
        return {'choices': [{'message': {'content': json.dumps(payload, ensure_ascii=False)}}]}
    repo = NoticeRepository(tmp_path / 'held.sqlite')
    out = resolve_unmapped_income_scopes([doc], {doc['sha256']: deepcopy(items)}, repo=repo, chat_func=reject)
    assert calls == [False, True] * 3
    assert all(item['scope']['scope_review_required'] and item['scope']['scope_resolution_rounds'] == 3
               for item in out[doc['sha256']])
    assert not repo.execute("SELECT id FROM housing_records WHERE kind='income_scope_mapping'").fetchall()
