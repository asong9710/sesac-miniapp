"""청약홈 공고·주택형 사실과 공고문에서 검증한 세부 기준을 묶습니다."""
from __future__ import annotations
from datetime import date, timedelta
from hashlib import sha256
import json
import re


def _number(value):
    try:
        return int(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def exclusive_area(house_type):
    """청약홈 주택형의 전용면적을 읽고, 공급면적은 대신 쓰지 않는다."""
    value=str(house_type or '').strip().upper()
    match=re.fullmatch(r'0*(\d{1,3}(?:\.\d+)?)[A-Z]?(?:형)?',value)
    if not match:
        return None
    area=float(match.group(1))
    return area if 0 < area < 1000 else None


def _flag(value):
    if isinstance(value, bool):
        return value
    normalized=str(value or '').strip().upper()
    if normalized in {'Y','YES','TRUE','1','예','해당'}:
        return True
    if normalized in {'N','NO','FALSE','0','아니오','비해당'}:
        return False
    return None


def _iso_day(value):
    text=str(value or '').strip()
    if len(text)==8 and text.isdigit():
        text=f'{text[:4]}-{text[4:6]}-{text[6:]}'
    else:
        text=text[:10].replace('.','-').replace('/','-')
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _contract_period(notice):
    period=notice.get('contract_period') or {}
    raw=notice.get('raw') or {}
    start=_iso_day(period.get('start') or raw.get('CNTRCT_CNCLS_BGNDE') or raw.get('CNTRCT_BGNDE'))
    end=_iso_day(period.get('end') or raw.get('CNTRCT_CNCLS_ENDDE') or raw.get('CNTRCT_ENDDE'))
    return {'start':start,'end':end} if start and end else None


def _move_in_month_window(notice):
    """청약홈 입주예정월을 월 범위로만 반환하고 날짜를 만들어내지 않습니다."""
    from calendar import monthrange
    raw = notice.get('raw') or {}
    value = str(notice.get('move_in') or raw.get('MVN_PREARNGE_YM') or '').strip()
    match = re.search(r'(20\d{2})\D{0,4}(0?[1-9]|1[0-2])(?:\D|$)', value)
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    return {'start':f'{year:04d}-{month:02d}-01',
            'end':f'{year:04d}-{month:02d}-{monthrange(year, month)[1]:02d}'}


def build_subscription_facts(notice: dict, models: list[dict], rules=None) -> dict:
    housing_types = []
    api_evidence={}
    for row in models:
        amount = _number(row.get("LTTOT_TOP_AMOUNT") or row.get("SUPLY_AMOUNT"))
        model_no=str(row.get("MODEL_NO") or "")
        house_type=str(row.get("HOUSE_TY") or row.get("TP") or "형 확인 필요")
        area=exclusive_area(house_type)
        price_won=amount*10000 if amount is not None else None
        price_evidence_id=None
        if price_won is not None:
            price_evidence_id=sha256(json.dumps([notice.get('notice_id'),model_no,house_type,price_won],ensure_ascii=False).encode()).hexdigest()[:24]
            api_evidence[price_evidence_id]={'source_type':'official_api','provider':'청약홈 주택형별 분양정보 API',
                'field':'price','quote':f'모델 {model_no} · 주택형 {house_type} · 분양최고금액 {amount:,}만원 ({price_won:,}원)',
                'pdf_page':None,'source_url':'https://www.data.go.kr/data/15101047/fileData.do',
                'checked_at':date.today().isoformat()}
        housing_types.append({
            "model_no": model_no,
            "type": house_type,
            "area": area,
            "price_won": price_won,
            "supply_units": _number(row.get("SUPLY_HSHLDCO")),
            "special_units": _number(row.get("SPSPLY_HSHLDCO")),
            "price_source": "청약홈 주택형별 분양최고금액 API" if amount is not None else "공식 가격 확인 필요",
            "price_evidence_id":price_evidence_id,
        })
    verified_rules = [r for r in (rules.rules if rules else []) if r.state == "verified"]
    # 단지 주요정보 상자에서 읽어 검증까지 통과한 항목은 그 값만 씁니다. 모델이 같은
    # 항목을 달리 읽으면 두 값이 함께 남습니다(진위역 서희스타힐스: 전매제한 "없음" ↔
    # 상자 "6개월"). 상자 쪽이 검증에서 떨어지면 모델 값을 그대로 둡니다. 추출 단계에서
    # 미리 빼면, 상자가 떨어진 공고는 그 항목이 통째로 비어 버립니다(디에이치 반포124).
    def _boxed(rule):
        return any(getattr(rules.evidence.get(eid), "table_id", None) == "applyhome-summary-box"
                   for eid in rule.evidence_ids)
    boxed = {r.field for r in verified_rules if _boxed(r)}
    verified_rules = [r for r in verified_rules if r.field not in boxed or _boxed(r)]
    present = {r.field for r in verified_rules if r.value is not None or r.field == "eligibility"}
    required = {"resale_restriction", "residence_obligation", "rewinning_restriction"}
    missing = sorted(required - present)
    raw_regulation=dict(notice.get('regulation') or {})
    overheated=_flag(raw_regulation.get('overheated'))
    adjustment=_flag(raw_regulation.get('adjustment'))
    price_cap=_flag(raw_regulation.get('price_cap'))
    regulation_status='verified' if overheated is not None and adjustment is not None else 'needs_source'
    flag_label=lambda value: '해당' if value is True else '비해당' if value is False else '미확인'
    regulation_quote=(f"투기과열지구: {flag_label(overheated)} / "
                      f"조정대상지역: {flag_label(adjustment)} / "
                      f"분양가상한제: {flag_label(price_cap)}")
    regulation_id=sha256(json.dumps([notice.get('notice_id'),raw_regulation],ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:24]
    detail_endpoint='selectAPTRemndrLttotPblancDetailView.do' if any(r.get('kind')=='residual' for r in notice.get('routes',[])) else 'selectAPTLttotPblancDetailView.do'
    official_url=(f"https://www.applyhome.co.kr/ai/aia/{detail_endpoint}?"
                  f"houseManageNo={notice.get('house_manage_no','')}&pblancNo={notice.get('pblanc_no','')}")
    regulation={**raw_regulation,'status':regulation_status,
                'regulated_area':(overheated or adjustment) if regulation_status=='verified' else None,
                'source':'청약홈 분양정보 API','checked_at':date.today().isoformat(),
                'evidence_id':regulation_id,'personal_ltv_dsr_status':'needs_source'}
    cap_rules=[r for r in verified_rules if r.field=='price_cap']
    cap_values={str(r.value).strip() for r in cap_rules}
    def cap_flag(value):
        if value in ('적용','해당'): return True
        if value in ('미적용','비해당','없음'): return False
        return None
    document_flags={cap_flag(value) for value in cap_values}
    document_value=next(iter(document_flags)) if len(document_flags)==1 else None
    regulation['price_cap_sources']={
        'api':{'value':price_cap,'label':flag_label(price_cap),'evidence_id':regulation_id},
        'document':{'value':document_value,'label':flag_label(document_value),
                    'evidence_ids':list(dict.fromkeys(e for r in cap_rules for e in r.evidence_ids))},
        'conflict':len(document_flags)>1 or (price_cap is not None and document_value is not None and price_cap != document_value),
    }
    evidence=dict(rules.evidence) if rules else {}
    evidence.update(api_evidence)
    evidence[regulation_id]={'source_type':'official_api','provider':'한국부동산원 청약홈',
                            'field':'regulation','quote':regulation_quote,'pdf_page':None,
                            'source_url':official_url,'checked_at':regulation['checked_at']}
    supply_totals = {}
    if housing_types and all(type(item.get('special_units')) is int for item in housing_types):
        supply_totals['special'] = sum(item['special_units'] for item in housing_types)
    if housing_types and all(type(item.get('supply_units')) is int for item in housing_types):
        supply_totals['general'] = sum(item['supply_units'] for item in housing_types)
    if supply_totals:
        supply_id=sha256(json.dumps([notice.get('notice_id'),supply_totals],ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:24]
        supply_totals['evidence_id']=supply_id
        evidence[supply_id]={'source_type':'official_api','provider':'청약홈 주택형별 분양정보 API',
                             'field':'supply_units','quote':'주택형별 공급 세대수 합계: '+', '.join(f'{name} {supply_totals[name]}세대' for name in ('special','general') if name in supply_totals),
                             'pdf_page':None,'source_url':official_url,'checked_at':date.today().isoformat()}
    evidence_ids=list(evidence)
    detailed=build_unit_plans(verified_rules,housing_types,_contract_period(notice),_move_in_month_window(notice))
    if not any(item.get('price_won') is not None for item in housing_types) and not any(r.field=='price' for r in verified_rules):
        missing.append('price')
    if not detailed or any(p["amount_status"] != "verified" for p in detailed):
        missing.append('payment_amount')
    if any(p.get('has_relative_due') or p.get('has_unknown_due') for p in detailed):
        missing.append('payment_date')
    blocking_missing=[field for field in missing if field!='payment_date']
    return {
        "unit_plans": detailed, "missing_fields": missing,
        "core_status": "verified" if not blocking_missing else "needs_source",
        "bundle_version": rules.version if rules else None,
        "evidence": rules.evidence if rules else {},
        "evidence_ids": list(rules.evidence) if rules else [],
        "move_in": notice.get("move_in"),
        "notice_id": notice["notice_id"],
        "name": notice["name"],
        "provider": notice["provider"],
        "region": notice["region"],
        "address": notice["address"],
        "published": notice["published"],
        "routes": notice["routes"],
        "total_units": _number(notice.get("total_units")),
        "regulation": regulation,
        "housing_types": housing_types,
        "supply_totals": supply_totals,
        "verified_rules": verified_rules,
        "evidence": evidence,
        "evidence_ids": evidence_ids,
        "condition_status": "verified" if verified_rules else "needs_document",
        "source": "청약홈 분양정보 API",
    }


def build_unit_plans(rules, housing_types=None, contract_period=None, move_in_window=None):
    from collections import defaultdict
    from datetime import date
    # 주택형을 안 적었거나 "전체"라고 적은 규칙도 버리지 않고 한 묶음으로 모읍니다.
    # 주택형 열이 없는 공고는 모델이 범위를 비워 보내는데, 그걸 버리면 납부표를 다
    # 읽고도 계획이 0개가 됩니다. 대신 회차가 하나도 없는 묶음은 아래에서 뺍니다.
    generic = {"", "전체", "공통", "일반", "해당주택형/호수", "확인필요", "확인못함"}
    groups = defaultdict(list)
    for rule in rules:
        if rule.field not in {"price", "payment_amount", "mandatory_option"}:
            continue
        scope = re.sub(r"\s+", "", rule.unit_scope or "")
        groups[(rule.route, "전체" if scope in generic else rule.unit_scope)].append(rule)
    result = []
    for (route, scope), items in groups.items():
        prices = {r.value for r in items if r.field == "price" and type(r.value) is int and r.unit == "원"}
        payments, costs, missing = [], [], []
        has_relative_due=False
        has_unknown_due=False
        for rule in items:
            if rule.field not in {"payment_amount", "mandatory_option"}:
                continue
            try:
                if type(rule.value) is not int or rule.value < 0 or rule.unit != "원":
                    raise ValueError()
                day=date.fromisoformat(rule.reference_date).isoformat() if rule.reference_date else None
                row = {"date": day, "amount_won": rule.value, "evidence_ids": rule.evidence_ids}
                if day is None:
                    match=re.search(r"계약일\s*로부터\s*(\d+)\s*일",rule.effective_period or "")
                    if rule.effective_period == '계약 시':
                        if contract_period:
                            has_relative_due=True
                            row.update(due_kind='contract_period',days_after_contract=0,
                                       due_from=contract_period['start'],due_to=contract_period['end'],
                                       due_description='계약기간 중 납부')
                        else:
                            has_unknown_due=True
                            missing.append('계약일 확인')
                    elif match:
                        has_relative_due=True
                        days=int(match.group(1))
                        row.update(due_kind='contract_plus_days',days_after_contract=days,
                                   due_description=rule.effective_period)
                        if contract_period:
                            start=date.fromisoformat(contract_period['start'])
                            end=date.fromisoformat(contract_period['end'])
                            row.update(due_from=start.isoformat(),
                                       due_to=(end+timedelta(days=days)).isoformat())
                    elif '입주' in (rule.effective_period or ''):
                        if move_in_window:
                            has_relative_due=True
                            row.update(due_kind='move_in_month',due_from=move_in_window['start'],
                                       due_to=move_in_window['end'],due_description='입주예정월 기준 · 정확한 입주지정일은 미정')
                        else:
                            has_unknown_due=True
                            row.update(due_kind='notice_event',due_description=rule.effective_period)
                    else:
                        has_unknown_due=True
                        missing.append("납부일 확인")
                (payments if rule.field == "payment_amount" else costs).append(row)
            except (TypeError, ValueError):
                missing.append("원 단위 금액 확인")
        api_prices=[item for item in (housing_types or [])
                    if ''.join(str(item.get('type') or '').split()).removesuffix('형') == ''.join(scope.split()).removesuffix('형')
                    and type(item.get('price_won')) is int]
        api_price_values={item['price_won'] for item in api_prices}
        api_price=next(iter(api_price_values)) if len(api_price_values)==1 else None
        price = next(iter(prices)) if len(prices) == 1 else api_price
        price_evidence_id=(next((item.get('price_evidence_id') for item in api_prices if item.get('price_won')==price),None)
                           if not prices else next((r.evidence_ids[0] for r in items if r.field=='price' and r.evidence_ids),None))
        price_source='공고문 원문' if prices else '청약홈 주택형별 분양최고금액 API'
        payments = sorted(payments, key=lambda p: p.get("date") or p.get("due_from") or p.get("due_description") or "")
        if len(prices)>1 or (not prices and len(api_price_values)>1):
            missing.append('주택형 가격 출처 충돌')
            price=None
        if price is None or not payments or sum(p["amount_won"] for p in payments) != price:
            missing.append("가격·납부금 합계 대조")
        # 회차가 없는 "전체" 묶음은 주택형 계획이 아닙니다. 총 분양대금 같은 총액이
        # 여기로 들어오는데, 총액에는 회차가 붙을 수 없어 합계 대조에서 떨어지고
        # 주택형 하나만 막혀도 공고 전체가 막히므로 그 한 줄이 공고를 비공개로 만듭니다.
        if scope == "전체" and not payments:
            continue
        amount_missing=[item for item in missing if item!='납부일 확인']
        result.append({"route": route, "unit_scope": scope, "price_won": price,
                       "payments": payments, "costs": costs,
                       "status": "verified" if not amount_missing and not has_unknown_due else "needs_source",
                       "amount_status":"verified" if not amount_missing else "needs_source",
                       "has_relative_due":has_relative_due,"has_unknown_due":has_unknown_due,
                       "missing": missing,"price_source":price_source,"price_evidence_id":price_evidence_id,
                       "cost_scope": "주택대금과 원문에서 확인된 필수 옵션; 세금·이자·등기비 별도"})
    return result
