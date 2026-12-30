"""원문 숫자 오타 후보를 산술 대조하고 별도 검토 에이전트에 넘깁니다."""
from __future__ import annotations

import json
import re

from notice_repository import plain
from solar import chat


def propose_payment_amount_corrections(rules, evidence: dict, official_prices: list[int], documents=None) -> list[dict]:
    """반복 납부액과 전체 합계가 함께 맞는 단일 10배 오타 후보만 만듭니다."""
    groups: dict[tuple[str, str], list] = {}
    for rule in rules:
        if rule.field in {"payment_amount", "price"} and rule.unit_scope:
            groups.setdefault((rule.route, rule.unit_scope), []).append(rule)
    candidates = []
    for (route, scope), group in groups.items():
        payments = [r for r in group if r.field == "payment_amount" and r.unit == "원" and type(r.value) is int]
        prices = {r.value for r in group if r.field == "price" and r.unit == "원"
                  and type(r.value) is int and r.state == "verified"}
        prices.update(price for price in official_prices if sum(r.value for r in payments) == price)
        for target in payments:
            if not target.evidence_ids:
                continue
            evidence_id = target.evidence_ids[0]
            source = evidence.get(evidence_id)
            quote = source.get("quote", "") if isinstance(source, dict) else getattr(source, "quote", "")
            if not quote:
                continue
            numbers = [int(token.replace(",", "")) for token in re.findall(r"\d[\d,]*", quote)]
            corrected = target.value
            observed_matches = [value for value in numbers if value * 10 == corrected]
            if len(observed_matches) != 1:
                continue
            siblings = [r for r in payments if r is not target]
            if sum(r.value == corrected for r in siblings) < 2:
                continue
            corrected_total = sum(r.value for r in payments)
            if corrected_total not in prices:
                continue
            candidates.append({"rule_id": target.rule_id, "route": route, "unit_scope": scope,
                               "evidence_id": evidence_id, "original_quote": quote,
                               "observed_value_won": observed_matches[0],
                               "proposed_value_won": corrected,
                               "total_payment_won": corrected_total,
                               "verified_price_won": corrected_total,
                               "proof": "다른 회차에서 같은 금액이 반복되고, 정정 후보를 포함한 납부액 합계가 공식 분양가와 일치"})
    existing={candidate['rule_id'] for candidate in candidates}
    # LLM이 전체 납부표를 한 규칙으로 묶거나 회차 일부만 반환해도 표 행 자체로 산술 대조합니다.
    for rule in rules:
        if rule.field!='payment_amount' or rule.rule_id in existing or type(rule.value) is not int or not rule.evidence_ids:
            continue
        evidence_id=rule.evidence_ids[0]
        source=evidence.get(evidence_id)
        if isinstance(source,dict):
            digest,page,quote=source.get('document_sha256'),source.get('pdf_page'),source.get('quote','')
        else:
            digest,page,quote=getattr(source,'document_sha256',None),getattr(source,'pdf_page',None),getattr(source,'quote','')
        page_text=next((p.get('text','') for doc in (documents or []) if doc.get('sha256')==digest
                        for p in doc.get('pages',[]) if p.get('pdf_page')==page),'')
        quote_numbers=re.findall(r"\d[\d,]*",quote)
        if not any(int(token.replace(',',''))*10==rule.value for token in quote_numbers):
            continue
        for line in page_text.splitlines():
            if quote_numbers and not any(token in line for token in quote_numbers):
                continue
            floor=re.search(r"(\d{1,2}\s*~\s*\d{1,2}층)\s+\d+\s+(.+)$",line)
            if not floor:
                continue
            amounts=[int(token.replace(',','')) for token in re.findall(r"\d[\d,]*",floor.group(2))]
            if len(amounts)!=12:
                continue
            total=amounts[2]
            payments=amounts[3:]
            for index,value in enumerate(payments):
                if value*10!=rule.value or payments.count(rule.value)<2:
                    continue
                corrected_payments=payments.copy()
                corrected_payments[index]=rule.value
                if sum(corrected_payments)!=total or total not in official_prices:
                    continue
                candidates.append({"rule_id":rule.rule_id,"route":rule.route,"unit_scope":rule.unit_scope or floor.group(1),
                                   "evidence_id":evidence_id,"original_quote":quote,
                                   "observed_value_won":value,"proposed_value_won":rule.value,
                                   "total_payment_won":total,"verified_price_won":total,
                                   "proof":"공식 PDF 납부표의 같은 행에서 다른 회차 금액이 반복되고, 정정 후 합계가 청약홈 공식 주택형 최고 분양가와 일치"})
                break
    unique={}
    for candidate in candidates:
        unique[(candidate['rule_id'],candidate['evidence_id'],candidate['proposed_value_won'])]=candidate
    return list(unique.values())


def review_payment_amount_correction(candidate: dict) -> dict:
    """계산으로 검출한 단일 정정 후보를 독립 검토 에이전트가 승인할지 판단합니다."""
    system = """공고문 숫자 오타 정정 후보를 검토하는 에이전트입니다. 원문 인용은 수정하지 않습니다.
후보 값이 같은 납부 회차에서 반복되고, 모든 납부액 합계가 확인된 분양가와 정확히 일치하는지 봅니다.
이 두 조건이 모두 맞을 때만 승인하세요. 아니면 반려하세요.
JSON으로만 답하세요: {\"approved\":true|false,\"reason\":\"한국어 근거\"}."""
    response = chat([{"role": "system", "content": system},
                     {"role": "user", "content": json.dumps(plain(candidate), ensure_ascii=False)}],
                    temperature=0, max_tokens=500, response_format={"type": "json_object"})
    try:
        data = json.loads(response["choices"][0]["message"]["content"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("정정 검토 에이전트 응답을 읽지 못했습니다.") from exc
    approved = (data.get("approved") is True and candidate.get("total_payment_won") == candidate.get("verified_price_won"))
    return {"approved": approved, "reason": str(data.get("reason") or "검토 근거 없음")}
