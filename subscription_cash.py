"""공고 납부 일정과 대출 시나리오로 날짜별 필요 현금을 계산합니다."""
from __future__ import annotations

from collections import defaultdict
from datetime import date


def calculate_cash(payments: list[dict], loan_executions: list[dict],
                   existing_loan_repayments: list[dict], costs: list[dict] | None = None) -> dict:
    """일별 순현금과 누계를 원 단위 정수로 계산합니다.

    추가 현금 = 납부대금 + 부대비용 + 기존 대출 상환 - 새 대출 실행.
    """
    if not payments:
        return {"status": "needs_source", "schedule": [], "cumulative_cash_won": None,
                "max_cash_need_won": None}
    for row in payments + loan_executions + existing_loan_repayments + (costs or []):
        value = row.get("amount_won")
        if type(value) is not int or value < 0:
            return {"status": "needs_source", "schedule": [], "cumulative_cash_won": None,
                    "max_cash_need_won": None, "reason": "금액은 0 이상의 원 단위 정수여야 합니다."}
    windows=[]
    for row in payments + (costs or []):
        if row.get('date'):
            continue
        if row.get('due_from') and row.get('due_to'):
            try:
                start=date.fromisoformat(row['due_from']).isoformat()
                end=date.fromisoformat(row['due_to']).isoformat()
                if end < start:
                    raise ValueError()
            except (TypeError,ValueError):
                return {"status":"needs_source","schedule":[],"cumulative_cash_won":None,
                        "max_cash_need_won":None,"reason":"납부 가능 기간을 확인할 수 없습니다."}
            windows.append({'from':start,'to':end,'amount_won':row['amount_won']})
        else:
            return {"status":"needs_source","schedule":[],"cumulative_cash_won":None,
                    "max_cash_need_won":None,"reason":"납부 일정의 날짜 구간을 확인할 수 없습니다."}
    if windows:
        return {"status":"range","schedule":[],"cumulative_cash_won":None,
                "max_cash_need_won":None,"known_total_won":sum(row['amount_won'] for row in payments),
                "due_windows":windows,"scope":"공고의 상대 납부일을 날짜 구간으로 표시; 일별 현금 정점은 계산하지 않음"}
    events = defaultdict(lambda: {"payments": 0, "costs": 0, "repayments": 0, "loans": 0})
    try:
        for row in payments:
            events[date.fromisoformat(row["date"])]["payments"] += int(row["amount_won"])
        for row in costs or []:
            events[date.fromisoformat(row["date"])]["costs"] += int(row["amount_won"])
        for row in existing_loan_repayments:
            events[date.fromisoformat(row["date"])]["repayments"] += int(row["amount_won"])
        for row in loan_executions:
            events[date.fromisoformat(row["date"])]["loans"] += int(row["amount_won"])
    except (KeyError, TypeError, ValueError) as exc:
        return {"status": "needs_source", "schedule": [], "cumulative_cash_won": None,
                "max_cash_need_won": None, "reason": "일정 또는 금액을 원문에서 확인할 수 없습니다."}
    schedule = []
    cumulative = 0
    peak = 0
    for day in sorted(events):
        item = events[day]
        additional = item["payments"] + item["costs"] + item["repayments"] - item["loans"]
        cumulative += additional
        peak = max(peak, cumulative)
        schedule.append({"date": day.isoformat(), **item, "additional_cash_won": additional,
                         "cumulative_cash_won": cumulative})
    return {"status": "calculated", "schedule": schedule,
            "cumulative_cash_won": cumulative, "max_cash_need_won": peak,
            "scope": "입력된 납부금·부대비용·대출 실행·상환 일정 기준"}


def build_cash_scenarios(facts: dict) -> list[dict]:
    """확인된 납부표를 계산한다. 대출 가정이 없으면 전액 자기자금 기준을 쓴다."""
    from datetime import timedelta
    results = []
    for unit in facts.get('unit_plans', []):
        if unit.get('status') != 'verified':
            continue
        base_loans = unit.get('assumed_loans', [])
        repayments = unit.get('assumed_repayments', [])
        variants = [('대출 없음 · 주택대금 기준', [], [], 'cash_only')]
        if base_loans:
            variants = [('명시한 대출 가정 · 실행 보장 아님', base_loans, repayments, 'base'),
                        ('대출 실행액 20% 축소 가정', [{**r, 'amount_won':r['amount_won'] * 80 // 100} for r in base_loans], repayments, 'reduced'),
                        ('대출 실행 30일 지연 가정', [{**r, 'date':(date.fromisoformat(r['date']) + timedelta(days=30)).isoformat()} for r in base_loans], repayments, 'delayed')]
        for assumption, loans, repayment, name in variants:
            result = calculate_cash(unit['payments'], loans, repayment, unit.get('costs', []))
            results.append({**result, 'unit_scope':unit['unit_scope'], 'route':unit.get('route'),
                            'scenario':name, 'assumption':assumption, 'scope':unit.get('cost_scope','주택대금 기준'),
                            'inputs':{'payments':unit['payments'], 'loan_executions':loans, 'existing_loan_repayments':repayment, 'costs':unit.get('costs',[])}})
    return results
