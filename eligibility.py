"""공고 원문에서 확인한 기준만 비교합니다. 신청자 정보는 모델로 전송하지 않습니다."""
import json
import re
from datetime import date
from urllib.parse import parse_qs, urlparse

from family_criteria import extract_family_criteria, program as family_program
from general_purchase import extract_general_purchase
import notice_criteria as criteria_form
from notice_index import SOURCES
from notice_rules import DEFAULT_RULES
from solar import chat
from search import UNKNOWN, age_on, money, PASS, REVIEW, MANUAL, FAIL, NOT_TARGET, STATUSES, row_review
from saved_documents import page_label, review_sources

OK, NO, CHECK = "충족", "미충족", "확인 필요"


# 공고 탐색 첫 화면의 혼인 여부·1순위 조건 선택지입니다.
MARRIAGES = ["미혼", "결혼 예정", "7년 이내", "7년 넘음"]
PRIORITIES = ["해당 없음", "수급자 가구", "지원대상 한부모 가족", "차상위계층 가구"]


def marriage_profile(choice):
    """혼인 여부 선택을 비교에 쓰는 값(marriage, wedding, marriage_7years)으로 바꿉니다. 고르지 않으면 빈 dict입니다."""
    return {"미혼": dict(marriage="미혼", wedding="아니요"),
            "결혼 예정": dict(marriage="미혼", wedding="예"),
            "7년 이내": dict(marriage="기혼", marriage_7years="예"),
            "7년 넘음": dict(marriage="기혼", marriage_7years="아니요")}.get(choice, {})


def form_prefill(household, home, car, monthly, children):
    """첫 화면 값으로 판단 근거 창에서 같은 내용을 묻는 항목을 미리 채웁니다. 창에서 '바꾸기'로 고칠 수 있어요."""
    values = {}
    if household in ("1인", "2인", "3인"):
        # '4인 이상'은 정확한 인원을 몰라 창에서 4인부터 고르게 합니다.
        values["general_members"] = int(household[0])
        if household != "1인":
            values["family_members"] = int(household[0])
    if home:
        values["family_home"] = "모두 무주택" if home == "무주택" else "주택 보유"
    if car == "없음":
        values.update(car=0, household_car=0)
    if household == "1인":
        # 혼자 사는 세대는 본인 소득이 곧 세대 합산 소득이에요.
        values["household_monthly"] = monthly
    if children == "없음":
        values["recent_children"] = "없음"
    return values


def priority_profile(choice):
    """1순위 조건 선택을 비교에 쓰는 값으로 바꿉니다.

    수급자에는 생계·의료·주거급여가 섞여 있어 국민·일반매입임대의 '생계·의료급여 수급'은 정하지 않고,
    지원대상 한부모 가족만 그 항목에 바로 넣습니다.
    """
    if choice not in PRIORITIES:
        return {}
    hit = "해당 없음" if choice == "해당 없음" else "해당"
    values = dict(priority=hit, family_benefit=hit)
    if choice == "지원대상 한부모 가족":
        values["general_priority"] = "지원대상 한부모가족"
    return values


def family_type(profile):
    """신혼·신생아 공고의 공급 대상 가구 유형을 비교합니다. (판정, 순위) 를 돌려줍니다.

    공고 기준: 신혼부부(혼인 7년 이내)·예비신혼부부·한부모가족·유자녀 혼인가구·신생아 가구(2년 이내 출산, 태아 포함).
    1순위 신생아 가구·지원대상 한부모가족, 2순위 미성년 자녀가 있는 신혼·예비신혼, 3순위 자녀가 없는 신혼·예비신혼.
    """
    marriage, wedding = profile.get("marriage"), profile.get("wedding")
    recent, children = profile.get("marriage_7years"), profile.get("children")
    newborn = profile.get("newborn") == "예"
    couple = (marriage == "기혼" and recent == "예") or (marriage == "미혼" and wedding == "예")
    single_parent = profile.get("general_priority") == "지원대상 한부모가족" and children not in ("없음",)
    if newborn or couple:
        ok = True
    elif children == "없음" and ((marriage == "미혼" and wedding == "아니요") or (marriage == "기혼" and recent == "아니요")):
        ok = False
    else:
        ok = None
    rank = (1 if newborn or single_parent else
            2 if couple and children in ("1명", "2명 이상") else
            3 if couple and children == "없음" else None)
    return ok, rank


def family_type_label(profile):
    marriage = profile.get("marriage") or UNKNOWN
    if marriage == "기혼":
        marriage += " " + {"예": "7년 이내", "아니요": "7년 넘음"}.get(profile.get("marriage_7years"), "기간 모름")
    elif profile.get("wedding") == "예":
        marriage = "결혼 예정"
    return f"혼인 {marriage} · 미성년 자녀 {profile.get('children') or UNKNOWN} · 신생아 {profile.get('newborn') or UNKNOWN}"


def compact(text):
    return re.sub(r"\s+", "", text)


def youth_rules(title, pages):
    """LH 청년매입임대의 표준 순위표와 기본 요건이 함께 있을 때만 비교합니다."""
    if "청년매입임대" not in compact(title):
        return None
    normalized = [compact(original) for original in pages]
    for page, text in enumerate(normalized, 1):
        age = re.search(r"(?:만)?(\d{2})세이상(?:만)?(\d{2})세이하", text)
        if (not age or not all(x in text for x in ("무주택자인미혼청년", "취업준비생", "대학교", "입주순위"))
                or not all(x in text for x in ("수급자", "한부모가족", "차상위계층"))):
            continue
        for table_text in normalized[page - 1:page + 1]:
            table = re.search(r"1순위수급자등자격확인.{0,50}?2순위(본인과부모.{1,350}?)3순위(본인의.{1,350}?자동차[\d,]+만원이하)", table_text)
            if not table:
                continue
            limits = {}
            for rank, section in enumerate(table.groups(), 2):
                income = {int(n): int(v.replace(",", "")) for n, v in re.findall(r"\((\d)인\)([\d,]+)원", section)}
                assets = re.search(r"총자산([\d,]+)만원이하[,·]?자동차([\d,]+)만원이하", section)
                if not assets or not income or "월평균소득" not in section or "이하" not in section:
                    break
                limits[rank] = (income, *(int(v.replace(",", "")) * 10000 for v in assets.groups()))
            if len(limits) == 2:
                return dict(page=page, low=int(age[1]), high=int(age[2]), limits=limits,
                            nationals="외국인은신청불가" in text)
    return None


def manual(reason):
    return dict(status=MANUAL, summary=reason, checks=[], rank=None)


def check(page, label, value, expected, result, source=None):
    location = f"PDF {page}쪽"
    if source:
        location = f"PDF {source['pdf_page']}쪽 · 인쇄 {source['printed_page']}쪽"
        if source.get("pdf_page_end", source["pdf_page"]) > source["pdf_page"]:
            location = f"PDF {source['pdf_page']}~{source['pdf_page_end']}쪽"
        if source.get("side") not in (None, "전체"):
            location += f" {source['side']}"
    return {"확인 항목": label, "내 조건": str(value) if value is not None else UNKNOWN,
            "공고 기준": expected, "결과": CHECK if result is None else OK if result else NO,
            "근거": location}


def choice(page, profile, key, label, expected):
    value = profile.get(key)
    return check(page, label, value, expected, None if value in (None, UNKNOWN) else value == expected)


def range_label(low, high):
    if high == 0:
        return "소득 없음"
    return f"월 {low:g}만 원 초과" if high is None else f"월 {low:g}만~{high:g}만 원"


def amount_label(value):
    """총자산·차량가액 입력을 보여 줍니다. 구간 답 (하한, 상한)은 만 원 단위이고 하한 0은 '이하'입니다."""
    if not isinstance(value, tuple):
        return money(round(value * 10000, 4) if value is not None else None)
    low, high = value
    if high is None:
        return money(low * 10000) + " 초과"
    if not low:
        return money(high * 10000) + " 이하"
    return f"{money(low * 10000)} 초과 {money(high * 10000)} 이하"


def within(page, profile, key, label, low, high, expected, source=None):
    """기준이 입력하지 않은 조건에 따라 low~high(원)로 갈릴 때 비교합니다. 숫자 입력과 '기준 이하인지' 구간 답을 모두 받습니다.

    값(또는 구간 전체)이 low 이하면 충족, high 를 넘으면 미충족, 그 사이면 확인 필요입니다.
    """
    value = profile.get(key)
    if isinstance(value, tuple):
        floor, top = value
        ok = (True if low and top is not None and top * 10000 <= low else
              False if high and (floor or 0) * 10000 >= high else None)
        shown = range_label(floor, top) if key.endswith("monthly") else amount_label(value)
    else:
        amount = value * 10000 if value is not None else None
        ok = (None if amount is None or not low else True if amount <= low else
              False if high and amount > high else None)
        shown = money(amount)
    return tag(check(page, label, shown, expected, ok, source), key, low, high or low)


def tag(item, key, low, high):
    """판단 근거 창이 '기준 이하인지' 묻는 질문을 만들 수 있도록 입력 키와 기준 금액(원)을 붙여 둡니다."""
    return dict(item, _key=key, _limit=(low, high))


def ceiling(page, profile, key, label, limit, source=None):
    value = profile.get(key)
    # 소득·자산을 구간으로 받으면 구간 전체가 기준 이하일 때만 충족, 구간 전체가 넘을 때만 미충족입니다.
    if isinstance(value, tuple):
        low, high = value
        expected = money(limit) + " 이하" if limit else "검증 인원별 기준 확인"
        if not limit:
            result = None
        elif high is not None and high * 10000 <= limit:
            result = True
        elif (low or 0) * 10000 >= limit:
            result = False
        else:
            result = None
        shown = range_label(low, high) if key.endswith("monthly") else amount_label(value)
        return tag(check(page, label, shown, expected, result, source), key, limit, limit)
    amount = round(value * 10000, 4) if value is not None else None
    return tag(check(page, label, money(amount), money(limit) + " 이하" if limit else "검증 인원별 기준 확인",
                     amount <= limit if limit and amount is not None else None, source), key, limit, limit)


def verified_notice_source(notice):
    """LH 공고 상세의 panId로 검증 표본을 식별합니다."""
    parsed = urlparse(notice.get("notice_url") or "")
    if parsed.hostname != "apply.lh.or.kr":
        return None
    ids = parse_qs(parsed.query).get("panId", [])
    approval = notice.get("verification") or {}
    approved_source = approval.get("source") or {}
    if approval.get("status") == "approved" and ids == [approved_source.get("notice_id")]:
        return approved_source
    return next((source for source in SOURCES if ids == [source["notice_id"]]), None)


def verified_pdf_source(notice):
    """검증 표본에 쓰인 LH PDF 파일 ID를 식별합니다."""
    pdf = urlparse(notice.get("pdf") or "")
    if pdf.hostname != "apply.lh.or.kr":
        return None
    ids = parse_qs(pdf.query).get("fileid", [])
    approval = notice.get("verification") or {}
    approved_source = approval.get("source") or {}
    if approval.get("status") == "approved" and ids == [approved_source.get("file_id")]:
        return approved_source
    return next((source for source in SOURCES if ids == [source["file_id"]]), None)


def verified_limits(notice, source):
    """공고 ID·PDF 파일 ID·해시와 셀 내용을 모두 확인한 기준만 반환합니다."""
    if source.get("superseded_by"):
        return None
    pdf = urlparse(notice.get("pdf") or "")
    file_ids = parse_qs(pdf.query).get("fileid", [])
    if (pdf.hostname != "apply.lh.or.kr" or file_ids != [source["file_id"]]
            or notice.get("pdf_sha256") != source["sha256"]):
        return None
    try:
        if "rules" in source:
            rows = source["rules"]
        else:
            payload = json.loads(DEFAULT_RULES.read_text(encoding="utf-8"))
            if payload.get("schema_version") != 1:
                return None
            rows = [row for row in payload["rules"] if row["notice_id"] == source["notice_id"]]
        if len(rows) != 8:
            return None
        limits, evidence = {}, {}
        for rank in (2, 3):
            income = {}
            for kind, people in (("월평균소득", 1), ("월평균소득", 2), ("월평균소득", 3),
                                 ("총자산", None), ("자동차가액", None)) if rank == 2 else (
                                     ("월평균소득", 1), ("총자산", None), ("자동차가액", None)):
                matches = [row for row in rows if row["rank"] == rank and row["kind"] == kind
                           and row["verified_people"] == people]
                if len(matches) != 1:
                    return None
                row = matches[0]
                cell = row["source"]
                if (row["pdf_sha256"] != source["sha256"] or row["operator"] != "<="
                        or not isinstance(row["ceiling_won"], int) or row["ceiling_won"] <= 0
                        or cell["row_label"] != f"{rank}순위"
                        or cell["column_label"] != ("소득기준" if kind == "월평균소득" else "자산기준")
                        or cell["column_number"] != (1 if kind == "월평균소득" else 2)
                        or cell["source_url"] != f"{notice['pdf']}#page={cell['pdf_page']}"):
                    return None
                if kind == "월평균소득":
                    amounts = {int(n): int(v.replace(",", "")) for n, v in
                               re.findall(r"\((\d+)인\)\s*([\d,]+)원", cell["cell_text"])}
                    if (row["subjects"] != ("본인과 검증 대상 부모" if rank == 2 else "본인")
                            or amounts.get(people) != row["ceiling_won"] or "이하" not in cell["cell_text"]
                            or not any("가산 적용한 금액" in note["text"] for note in row["footnotes"])
                            or (rank == 2 and not any("부모의 범위" in note["text"] for note in row["footnotes"]))):
                        return None
                    income[people] = row["ceiling_won"]
                else:
                    marker = "총자산" if kind == "총자산" else "자동차"
                    amount = re.search(rf"{marker}\s*([\d,]+)\s*만원\s*이하", cell["cell_text"])
                    if not amount or int(amount[1].replace(",", "")) * 10000 != row["ceiling_won"]:
                        return None
                evidence[rank, kind, people] = cell
            limits[rank] = (income, next(row["ceiling_won"] for row in rows if row["rank"] == rank and row["kind"] == "총자산"),
                            next(row["ceiling_won"] for row in rows if row["rank"] == rank and row["kind"] == "자동차가액"))
        return limits, evidence
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None


def decide(common, routes=None):
    # 각 순위의 탈락 사유는 다른 순위의 비교 결과와 별도로 유지합니다.
    routes = routes or {None: []}
    excluded = [k for k, items in routes.items() if any(c["결과"] == NO for c in items)]
    viable = [k for k in routes if k not in excluded]
    failed = [c for c in common if c["결과"] == NO]
    rank = None
    if failed or not viable:
        status = FAIL
        reasons = failed or [next(c for c in items if c["결과"] == NO) for items in routes.values()]
        summary = " · ".join(f"{c['확인 항목']} 미충족 (입력 {c['내 조건']}, 기준 {c['공고 기준']}, {c['근거']})" for c in reasons)
    else:
        best = min(viable, key=lambda k: sum(c["결과"] == CHECK for c in routes[k]))
        pending = [c["확인 항목"] for c in common + routes[best] if c["결과"] == CHECK]
        if pending:
            status = REVIEW
            summary = "더 필요한 정보 · " + ", ".join(pending)
        else:
            rank, status = best, PASS
            summary = (f"{rank}순위 " if rank else "") + "예비 비교 통과 · " + ", ".join(
                c["확인 항목"] for c in common + routes[best])
    return dict(status=status, rank=rank, summary=summary, excluded=excluded,
                checks=list({id(c): c for c in common + [c for items in routes.values() for c in items]}.values()))


def youth_program(title, pages):
    if "청년매입임대" in title:
        rules = youth_rules(title, pages)
        return dict(rules, program="매입") if rules else None
    for page, body in enumerate(pages, 1):
        if not all(v in body for v in ("수급자", "한부모가족", "차상위계층", "1순위")):
            continue
        base = dict(page=page, nationals="외국인은신청불가" in body)
        if "청년전세임대" in title and "1순위" in title:
            match = re.search(r"신청일현재본인이무주택자이면서혼인중이아닌대학생.{0,12}취업준비생.{0,12}(\d{2})[~∼～](\d{2})세(?:\d\))?로아래1순위유형", body)
            if match:
                return dict(base, program="전세", low=int(match[1]), high=int(match[2]), limits={})
        if "기숙사형" in title and all(v in body for v in ("무주택자인미혼청년","대학교및대학원재학생","3순위에한하여")):
            age = re.search(r"(\d{2})세이상(\d{2})세이하", body)
            table = re.search(r"1순위수급자등자격확인2순위(본인과부모의월평균소득.{0,170}?이하.{0,120}?)3순위(본인(?:의)?월평균소득.{0,170}?이하.{0,15}?\(1인\)[\d,]+원)", body)
            if age and table and "총자산" not in table[0]:
                limits = {k: ({int(n): int(v.replace(",", "")) for n,v in re.findall(r"\((\d)인\)([\d,]+)원", s)},)
                          for k,s in enumerate(table.groups(), 2)}
                if all(v[0] for v in limits.values()):
                    return dict(base, program="기숙사", low=int(age[1]), high=int(age[2]), limits=limits)
    return None


def youth_result(rules, profile):
    page, program = rules["page"], rules["program"]
    age, alt = profile["age"], profile.get("alternative")
    in_range = rules["low"] <= age <= rules["high"]
    student = None if alt in (None, UNKNOWN) else alt in ("대학생", "대학원생")
    if program == "기숙사":
        alternative, allowed = student, "대학생·대학원생"
    else:
        alternative = None if alt in (None, UNKNOWN) else alt in ("대학생", "취업준비생")
        allowed = "대학생·취업준비생"
    common = [check(page, "연령·신분", f"만 {age}세 · {alt or UNKNOWN}",
                    f"만 {rules['low']}~{rules['high']}세 또는 {allowed}", in_range or alternative),
              choice(page, profile, "home", "본인 주택", "무주택"),
              choice(page, profile, "marriage", "혼인", "미혼")]
    if rules["nationals"]:
        common.append(choice(page, profile, "national", "국적", "대한민국 국적"))
    first = profile.get("priority")
    routes = {1: [check(page, "1순위 복지 자격", first, "수급자·차상위 가구 또는 지원대상 한부모가족",
                         None if first in (None, UNKNOWN) else first == "해당")]}
    for rank, (income, *assets) in rules["limits"].items():
        count = profile.get("members") if rank == 2 else 1
        prefix = "family_" if rank == 2 else ""
        who = "본인과 부모" if rank == 2 else "본인"
        label = f"{rank}순위 {who} "
        sources = rules.get("verified_sources", {})
        routes[rank] = [ceiling(page, profile, prefix+"monthly", label+"월평균소득" +
                                (" 및 합산 인원" if not count else f" ({count}인)"), income.get(count),
                                sources.get((rank, "월평균소득", count)))]
        for limit, key, name, kind in zip(assets, ("assets","car"), ("총자산","차량가액"),
                                          ("총자산", "자동차가액")):
            routes[rank].append(ceiling(page, profile, prefix+key, label+name, limit,
                                        sources.get((rank, kind, None))))
        if rank == 2 and sources:
            routes[rank].append(check(page, "2순위 부모 검증 범위", UNKNOWN,
                                      "공고 Q&A에 따른 부모 검증 대상 확인", None))
    if program == "기숙사":
        for rank in (1,2):
            routes[rank].insert(0, check(page, f"{rank}순위 재학 여부", alt, "대학생·대학원생", student))
    result = decide(common, routes)
    if rules.get("verified_sources"):
        result["verified_limits"] = True
        result["verified_table_url"] = rules["verified_sources"][3, "월평균소득", 1]["source_url"]
    if program == "전세" and not in_range and alternative and result["status"] == PASS:
        result.update(status=MANUAL, rank=None, summary="연령 예외 신청은 학교·지역 또는 졸업·취업 요건을 원문에서 확인하세요.")
    return result


def family_criteria(title, pages):
    """다자녀·신혼 공고에서 가구 유형 자격만 담은 기준 틀을 채웁니다(소득·자산은 원문 확인)."""
    for page, body in enumerate(pages, 1):
        if "다자녀" in title and "2명이상의직계비속" in body and "미성년자" in body:
            need = dict(name="다자녀", page=page, quote="2명이상의직계비속")
        elif "신혼" in title and all(x in body for x in ("신혼부부", "예비신혼부부", "한부모가족", "유자녀혼인가구", "신생아가구")):
            need = dict(name="신혼·신생아가구", page=page, quote="유자녀혼인가구")
        else:
            continue
        return dict(target=need["name"], requires=[need],
                    partial="가구 유형만 비교했습니다. 세부 공급 대상과 소득·자산 기준은 원문에서 확인하세요.")
    return None


def family_result(title, pages, profile):
    return criteria_result(family_criteria(title, pages), pages, profile)


def family_lease_result(notice, profile):
    """공식 전세임대 PDF에서 읽은 가구 소득·자산 기준을 비교합니다."""
    criteria = extract_family_criteria(notice)
    if criteria is None:
        return manual("공식 PDF의 가구 자격·소득·자산 기준표를 검증하지 못했습니다. 원문을 확인하세요.")
    kind = criteria["kind"]
    qualification = criteria["qualification_source"]
    income_source = criteria["income_source"]
    asset_source = criteria["asset_source"]
    page = qualification["pdf_page"]
    checks = []
    criteria_checks = []

    if kind == "다자녀":
        children = profile.get("children")
        checks.append(check(page, "미성년 직계비속(태아 포함)", children, "2명 이상",
                            None if children in (None, UNKNOWN) else children == "2명 이상", qualification))
    else:
        family_ok, family_rank = family_type(profile)
        checks.append(check(page, "신혼·예비신혼·신생아 등 공급 대상", family_type_label(profile),
                            "혼인 7년 이내·예비신혼·신생아 가구 등 공고상 대상", family_ok, qualification))

    applicant_home = profile.get("home")
    family_home = profile.get("family_home")
    all_without_home = (False if applicant_home == "주택 보유" or family_home == "주택 보유" else
                        True if family_home == "모두 무주택" else None)
    checks.append(check(page, "세대구성원 무주택", family_home, "세대구성원 모두 무주택", all_without_home,
                        qualification))

    members = profile.get("family_members")
    minimum = 3 if kind == "다자녀" else 2
    members_ok = None if members is None else minimum <= members <= 8
    criteria_checks.append(check(income_source["pdf_page"], "소득 검증 인원", members,
                                 f"{minimum}~8인 (태아 포함)", members_ok, income_source))

    dual = profile.get("both_earn") if kind != "다자녀" else "아니요"
    lower = 70 if kind != "신혼Ⅱ" else 130
    upper = 90 if kind == "신혼Ⅰ" else 200
    monthly = profile.get("household_monthly")
    income = criteria["income"]
    low_limit = income[lower].get(members)
    high_limit = income.get(upper, {}).get(members)
    if dual == "예":
        income_limit = high_limit
        income_label = f"맞벌이 {upper}%"
    else:
        income_limit = low_limit
        income_label = f"일반 {lower}%"
    if kind != "다자녀" and dual in (None, UNKNOWN) and low_limit and high_limit:
        expected = f"{money(low_limit)} 이하 (일반), {money(high_limit)} 이하 (맞벌이)"
        criteria_checks.append(within(income_source["pdf_page"], profile, "household_monthly", "세대구성원 합산 월평균소득",
                                      low_limit, high_limit, expected, income_source))
    else:
        item = ceiling(income_source["pdf_page"], profile, "household_monthly",
                       f"세대구성원 합산 월평균소득 ({income_label})",
                       income_limit, income_source)
        criteria_checks.append(item)

    recent = profile.get("recent_children")
    index = {"없음": 0, "1명": 1, "2명 이상": 2}.get(recent)
    for key, label, limits in (("household_assets", "세대구성원 합산 총자산", criteria["assets"]),
                               ("household_car", "세대구성원 자동차가액", criteria["cars"])):
        if not limits:
            continue
        value = profile.get(key)
        if index is not None:
            criteria_checks.append(ceiling(asset_source["pdf_page"], profile, key, label, limits[index], asset_source))
        else:
            expected = (f"{money(limits[0])} 이하 (기본), 최대 {money(limits[-1])} 이하 "
                        "(출생자녀 완화)")
            criteria_checks.append(within(asset_source["pdf_page"], profile, key, label,
                                          limits[0], limits[-1], expected, asset_source))

    if kind == "다자녀":
        benefit = profile.get("family_benefit")
        welfare = check(page, "2순위 복지 자격", benefit,
                        "수급자·차상위계층·지원대상 한부모가족",
                        None if benefit in (None, UNKNOWN) else benefit == "해당", qualification)
        newborn = profile.get("newborn")
        newborn_check = check(page, "신생아가구(2년 이내 출산·태아 포함)", newborn, "예",
                              None if newborn in (None, UNKNOWN) else newborn == "예", qualification)
        second = [newborn_check, *criteria_checks] if newborn == "예" and welfare["결과"] == NO else [welfare]
        result = decide(checks, {1: [newborn_check, welfare], 2: second, 3: criteria_checks})
        if result["status"] == REVIEW and welfare["결과"] == CHECK:
            needed = [item["확인 항목"] for item in checks + criteria_checks if item["결과"] == CHECK]
            result["summary"] = "더 필요한 정보 · 2순위 복지 자격 또는 3순위 " + ", ".join(needed)
        elif result["status"] == PASS and result["rank"] == 2 and newborn in (None, UNKNOWN):
            result["summary"] = "복지 자격 경로 예비 비교 통과 · 신생아가구면 1순위로 올라가요. 신생아 여부를 확인하세요."
    else:
        result = decide(checks + criteria_checks)
        if result["status"] == PASS and family_rank:
            result.update(rank=family_rank, summary=f"{family_rank}순위 " + result["summary"])
    result["criteria_source_url"] = income_source["source_url"]
    result["criteria_pdf_sha256"] = criteria["pdf_sha256"]
    return result


def senior_purchase_criteria(pages):
    """고령자 매입임대 원문에서 연령 기준만 담은 기준 틀을 채웁니다(순위·소득·자산·거주지는 원문 확인)."""
    pattern = r"고령자매입임대주택은(\d{2})세이상고령자만신청가능"
    for page, body in enumerate(pages, 1):
        found = re.search(pattern, body)
        if found:
            return dict(target="고령자", age_range=dict(min=int(found[1]), max=None, page=page, quote=found[0]),
                        partial="연령 외에 순위·소득·자산·거주지 기준을 확인해야 합니다.")
    return None


def senior_purchase_result(notice, pages, profile):
    """고령자 공고의 명시된 연령 제한을 우선 비교합니다."""
    pdf = urlparse(notice.get("pdf") or "")
    if pdf.hostname != "apply.lh.or.kr" or not re.fullmatch(r"[0-9a-f]{64}", notice.get("pdf_sha256") or ""):
        return manual("고령자 공고의 공식 PDF를 확인하지 못했습니다. 원문을 확인하세요.")
    result = criteria_result(senior_purchase_criteria(pages), pages, profile)
    return result or manual("고령자 공고의 연령 기준을 읽지 못했습니다. 원문을 확인하세요.")


def card_money(amount):
    """카드 문구의 원 단위 상한을 억·만 원으로 읽기 좋게 표시합니다."""
    eok, man = divmod(amount // 10000, 10000)
    if eok and man:
        return f"{eok}억 {man:,}만 원"
    return f"{eok}억 원" if eok else f"{man:,}만 원"


def general_purchase_result(notice, profile):
    """서울 일반 매입임대의 순위별 자격을 검증된 PDF 표와 비교합니다."""
    rules = extract_general_purchase(notice)
    if rules is None:
        return manual("이 일반 매입임대 공고의 공식 PDF 버전 또는 기준표를 검증하지 못했습니다. 원문을 확인하세요.")
    eligibility_source = rules["qualification_source"]
    rank_source = rules["rank_source"]
    income_source = rules["income_source"]
    asset_source = rules["asset_source"]
    page = eligibility_source["pdf_page"]
    members = profile.get("general_members")
    if members is None and profile.get("household") == 1:
        members = 1
    applicant_home = profile.get("home")
    family_home = profile.get("family_home")
    home_ok = (False if applicant_home == "주택 보유" or family_home == "주택 보유" else
               True if family_home == "모두 무주택" or (members == 1 and applicant_home == "무주택") else None)
    district = profile.get("registered_district")
    district_ok = (None if district in (None, UNKNOWN) else district in rules["districts"])
    previous = profile.get("general_prior_resident")
    prior_ok = None if previous in (None, UNKNOWN) else previous == "아니요"
    birthday = profile.get("birth")
    age = profile.get("age")
    if isinstance(birthday, date):
        age_ok = True if age_on(birthday, date(2026, 11, 24)) >= 19 else None
    else:
        age_ok = True if age is not None and age >= 20 else None
    common = [
        check(page, "세대구성원 무주택", family_home or applicant_home,
              "세대구성원 전원 무주택", home_ok, eligibility_source),
        check(page, "신청 지역 주민등록", district, "공고의 9개 자치구 중 신청 자치구와 일치",
              district_ok, eligibility_source),
        check(page, "기존 일반 매입임대 입주", previous, "기입주자가 아님", prior_ok, eligibility_source),
        check(page, "성년 신청", f"만 {age}세" if age is not None else None,
              "공고일 기준 19세 이상 (미성년 예외는 별도 확인)", age_ok, eligibility_source),
    ]
    priority = profile.get("general_priority")
    direct = (True if priority in ("생계·의료급여 수급", "지원대상 한부모가족") else
              False if priority == "해당 없음" else None)
    benefit = check(rank_source["pdf_page"], "1순위 복지 자격", priority,
                    "생계·의료급여 수급자 또는 지원대상 한부모가족",
                    direct, rank_source)

    monthly = profile.get("household_monthly")
    if monthly is None and members == 1:
        monthly = profile.get("monthly")
    income_profile = dict(profile, general_monthly=monthly)
    member_check = check(income_source["pdf_page"], "소득 검증 인원", members,
                         "1~7인, 태아 포함", None if members is None else 1 <= members <= 7,
                         income_source)
    disability = profile.get("general_disability")
    disability_check = check(rank_source["pdf_page"], "장애인 순위 자격", disability,
                             "장애인등록증 대상자", None if disability in (None, UNKNOWN) else disability == "예",
                             rank_source)
    recent = profile.get("recent_children")
    index = {"없음": 0, "1명": 1, "2명 이상": 2}.get(recent)
    asset_checks = []
    for key, label, limits in (("household_assets", "세대구성원 합산 총자산", rules["assets"]),
                               ("household_car", "세대구성원 최고 자동차가액", rules["cars"])):
        value = profile.get(key)
        if key == "household_car" and value is None and members == 1 and profile.get("owns_car") == "아니요":
            value = 0
        check_profile = dict(profile, **{key: value})
        if index is not None:
            asset_checks.append(ceiling(asset_source["pdf_page"], check_profile, key, label,
                                        limits[index], asset_source))
        else:
            expected = f"{money(limits[0])} 이하 (기본), 최대 {money(limits[-1])} 이하 (출생자녀 완화)"
            asset_checks.append(within(asset_source["pdf_page"], check_profile, key, label,
                                       limits[0], limits[-1], expected, asset_source))
    routes = {"1순위 복지": [benefit]}
    for name, percent, proof in (("1순위 장애인", 70, True), ("2순위 일반", 50, False),
                                  ("2순위 장애인", 100, True)):
        income_check = ceiling(income_source["pdf_page"], income_profile, "general_monthly",
                               f"세대구성원 합산 월평균소득 ({percent}%)",
                               rules["income"][percent].get(members), income_source)
        # 판단 근거 창의 '기준 이하인지' 질문은 세대 합산 소득(household_monthly)으로 답을 받습니다.
        income_check["_key"] = "household_monthly"
        routes[name] = ([disability_check] if proof else []) + [member_check, income_check] + asset_checks

    failed_common = [item for item in common if item["결과"] == NO]
    viable = [(name, items) for name, items in routes.items() if not any(item["결과"] == NO for item in items)]
    if failed_common or not viable:
        if failed_common:
            failing, shown = failed_common, []
        else:
            _, shown = min(routes.items(), key=lambda route: (sum(item["결과"] == NO for item in route[1]),
                                                        -sum(item["결과"] == OK for item in route[1])))
            failing = [item for item in shown if item["결과"] == NO]
        result = dict(status=FAIL, rank=None, excluded=[name for name in routes if name not in dict(viable)],
                      checks=common + shown,
                      summary=" · ".join(f"{item['확인 항목']} 미충족 (입력 {item['내 조건']}, 기준 {item['공고 기준']}, {item['근거']})"
                                         for item in failing))
    else:
        complete = [(name, items) for name, items in viable if all(item["결과"] == OK for item in items)]
        name, items = (min(complete, key=lambda route: int(route[0][0])) if complete else
                       max(viable, key=lambda route: (sum(item["결과"] == OK for item in route[1]),
                                                      -sum(item["결과"] == CHECK for item in route[1]))))
        selected = common + items
        pending = [item["확인 항목"] for item in selected if item["결과"] == CHECK]
        summary = ("더 필요한 정보 · " + ", ".join(pending) if pending else
                   f"{name} 예비 비교 통과 · " + ", ".join(item["확인 항목"] for item in selected))
        if pending and name == "2순위 일반":
            asset_limit = rules["assets"][index or 0]
            car_limit = rules["cars"][index or 0]
            criteria = ["지원 전 확인할 기준", "주민등록 자치구 일치", "기존 입주 여부",
                        f"세대 총자산 {card_money(asset_limit)} 이하",
                        f"자동차 {card_money(car_limit)} 이하"]
            if index is None:
                criteria.append("출생자녀 기준 완화 가능")
            if member_check["결과"] == CHECK:
                criteria.append("소득 검증 인원 확인")
            selected_income = next(item for item in items if "합산 월평균소득" in item["확인 항목"])
            if selected_income["결과"] == CHECK:
                limit = rules["income"][50].get(members)
                criteria.append(f"세대 합산 월평균소득 {card_money(limit)} 이하" if limit else
                                "세대 합산 월평균소득 확인")
            if common[0]["결과"] == CHECK:
                criteria.append("세대구성원 무주택 확인")
            if common[3]["결과"] == CHECK:
                criteria.append("성년 신청 요건 확인")
            summary = " · ".join(criteria)
        result = dict(status=REVIEW if pending else PASS, rank=None if pending else int(name[0]),
                      excluded=[key for key in routes if key not in dict(viable)], checks=selected,
                      summary=summary)
    result.update(criteria_source_url=income_source["source_url"],
                  criteria_pdf_sha256=rules["pdf_sha256"],
                  general_registered_district=district,
                  general_district_source=eligibility_source,
                  general_districts=rules["districts"])
    return result


def won(value):
    return int(value.replace(",", ""))


NEWLYWED = "신혼부부·한부모"
NEWLYWED_MARKER = "신혼부부·한부모가족계층■일반공급대상자"
COUNTS = {"없음": 0, "1명": 1, "2명 이상": 2}


def span(page, profile, key, label, low, high, expected):
    """기준 금액이 입력 안 한 조건(맞벌이·출생자녀·가구원 수)에 따라 low~high 로 갈릴 때 비교합니다.

    low 이하면 충족, high 초과면 미충족, 그 사이거나 high 가 정해지지 않으면 확인 필요입니다.
    """
    first = ceiling(page, profile, key, label, low)
    result = first["결과"]
    if low != high and result == NO:
        result = NO if high is not None and ceiling(page, profile, key, label, high)["결과"] == NO else CHECK
    # 판단 근거 창의 '기준 이하인지' 질문이 이하·사이·초과 구간을 만들 수 있도록 두 기준을 함께 붙입니다.
    return tag(dict(first, **{"공고 기준": expected, "결과": result}), key, low, low if high is None else high)


AMOUNT = r"\d{1,3},\d{3},\d{3}"


def size_table(text):
    """'70%80%90%…' 머리 다음의 '1인 금액…' 줄을 {가구원 수: {비율: 원}}으로 읽습니다. 머리가 여럿이면 합칩니다."""
    table = {}
    heads = list(re.finditer(r"(?:\d{2,3}%){3,6}", text))
    for i, head in enumerate(heads):
        pcts = list(map(int, re.findall(r"\d+", head.group())))
        stop = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[head.end():min(stop, head.end() + 1500)]
        for n, values in re.findall(r"(\d)인((?:" + AMOUNT + "){" + str(len(pcts)) + "})", body):
            table.setdefault(int(n), {}).update(zip(pcts, map(won, re.findall(AMOUNT, values))))
    return table


def table_amount(table, size, pct):
    """표에 그 비율이 없으면 같은 가구원 수의 100% 금액(없으면 다른 비율)에서 원 단위로 셉니다."""
    row = table.get(size) or {}
    if pct in row:
        return row[pct]
    if not row:
        return None
    base, amount = (100, row[100]) if 100 in row else next(iter(sorted(row.items())))
    return round(amount * pct / base)


def household_sizes(p, available):
    """비교할 가구원 수들과, 표보다 큰 가구까지 열려 있는지. '4인 이상'·미입력은 큰 쪽을 미충족으로 단정하지 않습니다."""
    n = p.get("household") if p.get("household_known", True) else None
    if n in (1, 2, 3):
        return [n], False
    return ([s for s in available if s >= 4] if n == 4 else sorted(available)), True


def birth_counts(p, size=None):
    kids = ([0] if p.get("children") == "없음" else [COUNTS[p["recent_children"]]]
            if p.get("recent_children") in COUNTS else [0, 1, 2])
    return kids


def earn_options(p):
    return {"예": [True], "아니요": [False]}.get(p.get("both_earn"), [False, True])


def income_key(p):
    return "household_monthly" if p.get("household_monthly") is not None else "monthly"


def size_income(page, p, label, options, open_ended, extra=""):
    """options: [(가구원 수, 비율, 금액)]. 가장 낮은 금액 이하면 충족, 가장 높은 금액을 넘으면 미충족입니다."""
    amounts = [a for _, _, a in options if a]
    if not amounts:
        return check(page, label, None, "가구원 수별 기준 확인", None)
    low = min(amounts)
    high = None if open_ended or len(amounts) < len(options) else max(amounts)
    if low == high:
        names = sorted({f"{s}인 가구" + (f" {pct}%" if pct else "") for s, pct, a in options if a == low})
        expected = f"{money(low)} 이하 ({', '.join(names)}{extra})"
    else:
        expected = f"{money(low)} 이하 (가구원 수·출생자녀 등에 따라 최대 {money(high) if high else '가구원 수별 기준'})"
    return span(page, p, income_key(p), label, low, high, expected)


def newlywed_type(page, p, route):
    """신혼부부·예비신혼부부·한부모가족 중 어느 경로에 해당하는지 기존 혼인·자녀 입력으로 비교합니다."""
    marriage, wedding = p.get("marriage"), p.get("wedding")
    recent, children = p.get("marriage_7years"), p.get("children")
    known = lambda v: v not in (None, UNKNOWN)
    if route == "신혼부부":
        # ② 혼인 7년 이내 또는 6세 이하 자녀(태아 포함)를 둔 자. 6세 이하 여부는 입력이 없어 확인 필요로 둡니다.
        ok = (None if not known(marriage) else False if marriage != "기혼" else True if recent == "예"
              else False if children == "없음" else None)
        value = "기혼 " + {"예": "7년 이내", "아니요": "7년 넘음"}.get(recent, "기간 모름") if marriage == "기혼" else marriage
        return check(page, "신혼부부 (혼인 중·7년 이내 또는 6세 이하 자녀)", value,
                     "혼인 중이고 혼인 7년 이내 또는 6세 이하 자녀(태아 포함)", ok)
    if route == "예비신혼부부":
        ok = (False if marriage == "기혼" else None if not known(marriage) or not known(wedding)
              else wedding == "예")
        value = "결혼 예정" if marriage == "미혼" and wedding == "예" else marriage
        return check(page, "예비신혼부부 (입주 전 혼인)", value, "입주 전까지 혼인사실 증명", ok)
    # 한부모가족: 6세 이하 자녀(태아 포함)를 둔 한부모. 한부모 여부·자녀 나이는 입력이 없어 충족으로 보지 않습니다.
    ok = False if marriage == "기혼" or wedding == "예" or children == "없음" else None
    return check(page, "한부모가족 (6세 이하 자녀)", f"혼인 {marriage or UNKNOWN} · 미성년 자녀 {children or UNKNOWN}",
                 "6세 이하 자녀(태아 포함)를 둔 한부모", ok)


def where(pages, text, start=1):
    """start 쪽부터 text 가 처음 나오는 쪽 번호."""
    return next((page for page, body in enumerate(pages, 1) if page >= start and text in body), None)


def happy_newlywed_criteria(pages):
    """행복주택 신혼부부·한부모가족 계층 원문에서 기준 틀을 채웁니다. 세 대상 갈래마다 소득 기준이 다릅니다."""
    rule_page, body = page_of(pages, NEWLYWED_MARKER)
    if not body:
        return None
    section = (body + "".join(pages[rule_page:rule_page + 1])).split(NEWLYWED_MARKER, 1)[1]
    assets = re.search(r"총자산가액합산기준([\d,]+)만원이하이고,총자산중자동차가액이([\d,]+)만원이하", section)
    if not assets or not all(x in section for x in (
            "혼인중인자", "혼인기간이7년이내", "6세이하자녀를둔한부모", "100퍼센트이하(맞벌이부부120퍼센트이하)",
            "주택청약종합저축")):
        return None
    income, limits, quotes, table_page = {}, {}, [], None
    for page, text in enumerate(pages, 1):
        head = "가구당월평균소득100%110%120%130%140%"
        if head not in text:
            continue
        for n, *cells in re.findall(r"(\d)인(-|[\d,]+원이하)([\d,]+)원이하([\d,]+)원이하([\d,]+)원이하([\d,]+)원이하",
                                    text.split(head, 1)[1]):
            income[str(n)] = {str(pct): won(v.removesuffix("원이하")) for pct, v in zip(range(100, 150, 10), cells) if v != "-"}
        for m in re.finditer(r"(\d)인(?:이상)?(\d{3})%(\d{3},\d{3},\d{3})원(\d{2},\d{3},\d{3})원", text):
            if int(m[1]) not in limits:
                limits[int(m[1])] = (won(m[3]), won(m[4]))
                quotes.append(m[0])
        table_page = page
        break
    base = (won(assets[1]) * 10000, won(assets[2]) * 10000)
    if not table_page or sorted(income) != list("23456") or sorted(limits) != [0, 1, 2] or limits[0] != base:
        return None
    births = [{"if": {"births_min": 1}, "add": 10}, {"if": {"births_min": 2}, "add": 10}]

    def route_income(adults):
        # 기준 100%, 2인 가구 110%, 맞벌이 부부 +20%, 출산자녀 1명당 +10%(가구원 수에서 어른을 뺀 만큼까지)
        rules = [{"if": {"size": 2}, "add": 10}] + ([{"if": {"both_earn": True}, "add": 20}] if adults == 2 else []) + births
        return dict(page=table_page, base=100, table=income, rules=rules, min_size=2, adults=adults)

    savings_page = rule_page if "주택청약종합저축" in body else rule_page + 1
    criteria = dict(
        target=NEWLYWED,
        home=dict(scope="혼인세대", page=rule_page),
        requires=[dict(name="청약저축", page=savings_page, quote="주택청약종합저축")],
        routes=dict(kind="대상", items=[
            dict(name="신혼부부", requires=[dict(name="신혼부부", page=rule_page, quote="혼인중인자")],
                 income=route_income(2)),
            dict(name="예비신혼부부", requires=[dict(name="예비신혼부부", page=rule_page)], income=route_income(2)),
            dict(name="한부모가족", requires=[dict(name="한부모가족", page=rule_page, quote="6세이하자녀를둔한부모")],
                 income=route_income(1))]),
        # 총자산·자동차 기준은 출생자녀 수로만 달라져 세 대상이 같습니다.
        assets=dict(label="세대 총자산", shared=True, limit=limits[0][0], births={"1": limits[1][0], "2": limits[2][0]},
                    page=table_page, quotes=quotes),
        car=dict(label="자동차가액", shared=True, limit=limits[0][1], births={"1": limits[1][1], "2": limits[2][1]},
                 page=table_page, quotes=quotes))
    return criteria


def happy_student_criteria(pages, page, section):
    """행복주택 대학생 계층 문단에서 기준 틀을 채웁니다. 소득은 부모와 본인의 합계, 자동차는 보유하지 않아야 합니다."""
    limit = re.search(r"본인의총자산가액합산기준이([\d,]+)만원이하", section)
    rows = re.findall(r"(\d)인([\d,]+)원이하", section.split("구분가구원수출생자녀수")[0])
    needs = ("신청자부모와본인의월평균소득합계", "취업준비생", "졸업또는중퇴한지2년이내",
             "자동차가액산출대상자동차를소유하고있지않을것")
    if not limit or not rows or not all(x in section for x in needs):
        return None
    at = lambda text: where(pages, text, page)
    limits = {n: won(v) for n, v in rows}
    return dict(
        target="대학생",
        home=dict(scope="본인", page=page, quote="무주택자로서"),
        requires=[dict(name="미혼", page=at("혼인중이아닐것"), quote="혼인중이아닐것"),
                  dict(name="대학생·취업준비생", page=at("졸업또는중퇴한지2년이내"), quote="졸업또는중퇴한지2년이내"),
                  dict(name="자동차미보유", page=at(needs[3]), quote=needs[3])],
        income=dict(basis="부모합산", page=at(f"{rows[0][0]}인{rows[0][1]}원이하"), limits=limits,
                    quotes=["신청자부모와본인의월평균소득합계"]),
        assets=dict(label="본인 총자산", limit=won(limit[1]) * 10000, page=at(limit[0]), quote=limit[0]))


def happy_youth_criteria(pages, page, section):
    """행복주택 청년 계층 문단에서 기준 틀을 채웁니다. 문단은 다음 쪽까지 이어질 수 있습니다."""
    age = re.search(r"\(청년\)(\d{2})세이상(\d{2})세이하", section)
    limits = re.search(r"총자산가액이([\d,]+)만원이하.{0,32}?자동차가액이([\d,]+)만원이하", section)
    head = section.split("구분가구원수출생자녀수")[0]
    flat = {n: won(v) for n, v in re.findall(r"(\d)인([\d,]+)원이하", head)}
    if not age or not limits or not flat.get("1") or "입주전까지주택청약종합저축" not in section:
        return None
    at = lambda text: where(pages, text, page)
    # 세대주인 청년은 세대 기준 가구원 수별 금액(1인 120%·2인 110%·3인 이상 100%)에 출산자녀 가산(1명 10%,
    # 2명 이상 20%)을 비율대로 더합니다. 비율 없이 1인 금액만 있는 공고는 1인 기준만 봅니다.
    found = list(re.finditer(r"(\d)인([\d,]+)원이하(\d{3})%", head))
    births = "출산자녀1인10%가산" in section
    if found:
        rows = {int(m[1]): (won(m[2]), int(m[3])) for m in found}
        base = rows[max(rows)][1]
        rules = [{"if": {"size": s}, "set": pct} for s, (_, pct) in sorted(rows.items()) if pct != base]
        if births:
            rules += [{"if": {"births_min": 1}, "add": 10}, {"if": {"births_min": 2}, "add": 10}]
        income = dict(page=at(found[0][0]), base=base, table={str(s): {str(pct): v} for s, (v, pct) in rows.items()},
                      rules=rules, quotes=[m[0] for m in found] + (["출산자녀1인10%가산"] if births else []))
        if len(rows) < 2:
            income["sizes"] = sorted(rows)
    else:
        income = dict(page=at(f"1인{criteria_form.amount_text(flat['1'])}원이하"), limits={"1": flat["1"]}, sizes=[1])
    income["unknown_size"] = 1  # 가구원 수를 입력하지 않은 청년은 1인 가구로 봅니다.
    asset_page = at(limits[0])
    return dict(
        target="청년",
        home=dict(scope="본인", page=page, quote="무주택자로서"),
        requires=[dict(name="미혼", page=at("혼인중이아닐것"), quote="혼인중이아닐것"),
                  dict(name="청약저축", page=at("입주전까지주택청약종합저축"), quote="입주전까지주택청약종합저축")],
        age_range=dict(min=int(age[1]), max=int(age[2]), exception="사회초년생", page=at(age[0]), quote=age[0]),
        income=income,
        assets=dict(limit=won(limits[1]) * 10000, page=asset_page, quote=limits[0], **({"births": "open"} if births else {})),
        car=dict(limit=won(limits[2]) * 10000, page=asset_page, quote=limits[0]))


def happy_result(pages, p):
    targets = {}
    for page, body in enumerate(pages, 1):
        for target in ("청년", "대학생"):
            marker = target+"계층■공급대상"
            if marker not in body:
                continue
            # 공급대상 문단이 다음 쪽으로 이어지는 공고(예: 부천 행복주택 청년 계층)가 있어 다음 쪽까지 붙여 읽습니다.
            section = re.split(r"\d+-\d+\.", (body + "".join(pages[page:page+1])).split(marker,1)[1], 1)[0]
            if not all(x in section for x in ("무주택자로서","혼인중이아닐것","월평균소득")):
                continue
            fill = happy_youth_criteria if target == "청년" else happy_student_criteria
            result = criteria_result(fill(pages, page, section), pages, p)
            if result:
                targets[target] = result
    newlywed = criteria_result(happy_newlywed_criteria(pages), pages, p)
    if newlywed:
        targets[NEWLYWED] = newlywed
    if targets:
        # 판정이 같으면 확인할 항목이 적은 대상을, 그래도 같으면 청년 계층을 대표로 씁니다.
        name = min(targets, key=lambda t: (STATUSES.index(targets[t]["status"]),
                                           sum(c.get("결과") != "충족" for c in targets[t].get("checks", [])),
                                           ("청년", "대학생", NEWLYWED).index(t)))
        return dict(targets[name], targets=targets, best_target=name)
    # 청년·대학생 계층 문단이 없으면 신혼부부·한부모·고령자 등 다른 계층 공고입니다. 어떤 계층인지 알려 줍니다.
    # '65세이상고령자' 같은 안내 문구는 빼고, '신혼부부·한부모가족계층'처럼 '계층' 바로 앞에 나온 이름만 셉니다.
    names = "신혼부부|한부모가족|고령자|주거급여수급자|산업단지근로자"
    heads = "·".join(m[1] for b in pages for m in re.finditer(rf"((?:{names})(?:[·․ㆍ](?:{names}))*)계층", b))
    groups = [g for g in names.split("|") if g in heads]
    if groups and not any(t + "계층" in b for b in pages for t in ("청년", "대학생")):
        return manual(f"행복주택은 청년·대학생, 신혼부부·한부모가족 계층 기준표를 자동으로 비교해요. 이 공고는 "
                      f"{'·'.join(groups)} 계층 대상인데 기준을 읽지 못했어요. 공식 공고의 신청 자격을 확인하세요.")


def national_criteria(pages):
    """국민임대 원문에서 기준 틀(notice_criteria)을 채웁니다. 기준표를 못 찾으면 None."""
    req_page, _ = page_of(pages, "무주택세대구성원", "미성년자(19세미만)")
    if not req_page:
        return None
    for page, body in enumerate(pages, 1):
        if "월평균소득(원)" not in body:
            continue
        table = size_table(body.split("월평균소득(원)", 1)[1])
        asset = re.search(r"총자산가액합산기준\(([\d,]+)\)백만원이하", body)
        car = re.search(r"개별자동차가액\(([\d,]+)\)만원이하", body)
        if not (table.get(1, {}).get(90) and asset and car and "1인가구20%가산" in body):
            continue
        # 기준 70%에 1인 가구 20%·2인 가구 10%를 더하고, 출산자녀 가산은 원문에 있을 때만 더합니다.
        births = "출산자녀1인10%가산" in body
        # 가구원 수 가산 비율은 원문 문장에서 읽습니다(보통 1인 20%, 2인 10%).
        bonus = re.search(r"1인가구(\d+)%가산(?:,2인가구(\d+)%가산)?", body)
        rules = [{"if": {"size": size}, "add": int(value)} for size, value in enumerate(bonus.groups(), 1) if value]
        if births:
            rules += [{"if": {"births_min": 1}, "add": 10}, {"if": {"births_min": 2}, "add": 10}]
        sizes_quote = bonus[0]
        return dict(
            target="일반",
            home=dict(scope="세대", page=req_page, quote="무주택세대구성원"),
            min_age=dict(value=19, exception=True, page=req_page, quote="미성년자(19세미만)"),
            income=dict(page=page, base=70, table=json_table(table), rules=rules,
                        quotes=[sizes_quote] + (["출산자녀1인10%가산"] if births else [])),
            assets=dict(limit=won(asset[1]) * 1000000, page=page, quote=asset[0]),
            car=dict(limit=won(car[1]) * 10000, page=page, quote=car[0]),
            exceptions=[dict(label="단독세대주", page=i) for i, text in enumerate(pages, 1) if "단독세대주" in text][:1])
    return None


def json_table(table):
    """size_table 의 {가구원 수: {비율: 금액}} 을 기준 틀(JSON) 모양으로 바꿉니다."""
    return {str(s): {str(k): v for k, v in row.items()} for s, row in table.items()}


def compared_sizes(income, p):
    """이 소득 기준으로 비교할 가구원 수들과, 표보다 큰 가구까지 열려 있는지."""
    if income.get("unknown_size") and not p.get("household_known", True):
        return [income["unknown_size"]], False
    sizes, open_ended = household_sizes(p, criteria_form.sizes_of(income))
    if income.get("min_size"):
        sizes = sorted({max(s, income["min_size"]) for s in sizes})
    return sizes, open_ended


def income_check(income, p, name=None, kind=None):
    """기준 틀의 소득 기준 하나를 내 조건과 비교합니다. 원문이 밝히지 않은 가구원 수면 None."""
    if income.get("basis") == "부모합산":
        # 부모와 본인의 소득 합계를 부모·본인 인원수의 금액과 비교합니다. 인원을 모르면 확인 필요입니다.
        members = p.get("members")
        return ceiling(income["page"], p, "family_monthly", "부모 합산 월평균소득 및 인원",
                       (income.get("limits") or {}).get(str(members)))
    covered = criteria_form.sizes_of(income)
    sizes, open_ended = compared_sizes(income, p)
    label = f"{'1인' if sizes == [1] else '세대'} 월평균소득"
    if name:
        label = f"{name} {label}" if kind == "대상" else f"{label} · {name}"
    if income.get("sizes") and (not sizes or not set(sizes) <= set(covered)):
        return None
    if income.get("limits"):
        options = [(s, None, income["limits"].get(str(s))) for s in sizes]
        return size_income(income["page"], p, label, options, open_ended)
    # 1인 가구에는 출산자녀 가산이 없습니다(1인 가구인데 출산자녀를 입력했으면 1인 기준으로 봅니다).
    births = birth_counts(p) if criteria_form.uses(income, "births_min") and sizes != [1] else [0]
    earn = earn_options(p) if criteria_form.uses(income, "both_earn") else [False]
    # 어른 수가 정해진 기준(예: 부부)은 출산자녀 가산을 가구원 수에서 어른 수를 뺀 만큼까지만 셉니다.
    # 정해지지 않았으면 가구원 수보다 출산자녀가 많은 조합(입력끼리 맞지 않음)은 비교하지 않습니다.
    adults = income.get("adults")
    counted = [(s, max(min(k, s - adults), 0)) if adults else (s, k) for s in sizes for k in births
               if adults or k <= s - 1]
    options = [(s, pct, criteria_form.amount(income, s, pct)) for s, k in counted
               for both in earn for pct in [criteria_form.percent(income, s, k, both and s >= 2)]]
    return size_income(income["page"], p, label, options, open_ended)


def limit_check(item, p, key, label, one_person):
    """총자산·자동차 한도 하나를 비교합니다. 본문·표 두 금액, 출산자녀 수에 따른 가산을 함께 봅니다."""
    label = item.get("label", label)
    if item.get("shared") and p.get(key) is None and p.get("household_" + key) is not None:
        # 이 공고 추가 입력이 없으면 다른 공고에서 받은 세대 합산 값을 씁니다.
        key = "household_" + key
    page, births = item["page"], item.get("births")
    if "limits" in item:
        return bounded(page, p, key, label, min(item["limits"]), max(item["limits"]))
    kids = [0] if not births or one_person else birth_counts(p)
    if births == "open":
        if kids == [0]:
            return ceiling(page, p, key, label, item["limit"])
        return span(page, p, key, label, item["limit"], None, f"{money(item['limit'])} 이하 (출산자녀가 있으면 가산)")
    if births:
        amounts = {0: item["limit"], **{int(k): v for k, v in births.items()}}
        low, high = amounts[min(kids)], amounts[max(kids)]
        note = f"{money(low)} 이하" + ("" if low == high else f" (출생자녀 수에 따라 최대 {money(high)})")
        return span(page, p, key, label, low, high, note)
    return ceiling(page, p, key, label, item["limit"])


def judge_criteria(c, p):
    """기준 틀(notice_criteria)과 내 조건을 비교하는 공통 판정기. 유형과 상관없이 같은 항목을 같은 방식으로 봅니다."""
    age = p.get("age")
    minimum = c.get("min_age")
    minor = minimum and minimum.get("exception") and age is not None and age < minimum["value"]
    if minor or c.get("exceptions"):
        labels = "·".join((["미성년"] if minimum and minimum.get("exception") else []) + [e["label"] for e in c.get("exceptions", [])])
        return manual(f"{labels} 예외 기준은 원문에서 확인하세요.")
    ages = c.get("age_range")
    outside = ages and age is not None and not ages["min"] <= age <= (ages["max"] if ages["max"] is not None else age)
    if outside and ages.get("exception"):
        return manual(f"{ages['exception']} 예외 기준은 원문에서 확인하세요.")
    alone = single_only(p)
    common = []
    if c.get("home"):
        home = c["home"]
        # 혼자 사는 미혼·무자녀 신청자는 세대가 곧 본인입니다. 혼인으로 꾸릴 세대처럼 세대가 정해진 경우는 세대로 씁니다.
        mine = home["scope"] == "본인" or (home["scope"] == "세대" and alone)
        common.append(choice(home["page"], p, "home", "본인 주택" if mine else "세대 무주택 (무주택세대구성원)", "무주택"))
    common += [requirement(need, p) for need in c.get("requires", []) if need["name"] != "청약저축"]
    if minimum:
        common.append(adult(minimum["page"], age))
    if ages:
        expected = (f"공고일 기준 만 {ages['min']}세 이상" if ages["max"] is None else f"{ages['min']}~{ages['max']}세")
        common.append(check(ages["page"], f"{c.get('target', '')} 연령".strip(), f"만 {age}세" if age is not None else None, expected,
                            None if age is None else not outside))
    if c.get("nationality"):
        common.append(choice(c["nationality"]["page"], p, "national", "국적", "대한민국 국적"))
    uncovered = False
    if c.get("income"):
        checked = income_check(c["income"], p)
        uncovered = not checked
        if checked:
            common.append(checked)
    routes = None
    if c.get("routes"):
        routes = {}
        kind = c["routes"]["kind"]
        for item in c["routes"]["items"]:
            routes[item["name"]] = [requirement(need, p) for need in item.get("requires", [])]
            if item.get("income"):
                checked = income_check(item["income"], p, item["name"], kind)
                uncovered = uncovered or not checked
                if checked:
                    routes[item["name"]].append(checked)
    # 총자산의 출산자녀 가산은 1인 가구에는 없습니다.
    first = c.get("income") or next((i["income"] for i in (c.get("routes") or {}).get("items", []) if i.get("income")), None)
    one_person = bool(first) and compared_sizes(first, p)[0] == [1]
    for key, label in (("assets", "총자산"), ("car", "차량가액")):
        if c.get(key):
            common.append(limit_check(c[key], p, key, label, one_person))
    # 청약저축처럼 입주 전까지 갖추면 되는 자격은 끝에 둡니다.
    common += [requirement(need, p) for need in c.get("requires", []) if need["name"] == "청약저축"]
    result = decide(common, routes)
    if uncovered and result["status"] != FAIL:
        # 원문이 밝히지 않은 가구원 수의 소득 기준은 다른 항목이 모두 맞아도 정할 수 없어 원문 확인으로 둡니다.
        return manual(UNCOVERED)
    if routes and c["routes"]["kind"] != "순위":
        # 단지·대상처럼 순위가 아닌 갈래는 어느 쪽이든 신청할 수 있으니, 단지면 소득을 통과한 단지를,
        # 대상이면 통과한 대상을 알려 줍니다.
        best = result["rank"]
        result.update(rank=None, excluded=[])
        incomes = all(item.get("income") for item in c["routes"]["items"])
        if result["status"] == PASS and c["routes"]["kind"] == "단지" and incomes:
            allowed = [name for name, items in routes.items() if items[0]["결과"] == OK]
            result["summary"] = f"예비 비교 통과 · 소득 기준 충족 {c['routes']['kind']}: " + ", ".join(allowed)
        elif best:
            result["summary"] = f"{best} 기준 " + result["summary"].removeprefix(f"{best}순위 ")
    if c.get("partial") and result["status"] != FAIL:
        # 틀에 일부 기준만 담은 공고: 비교한 항목은 보여 주고, 나머지는 원문에서 확인하게 합니다.
        return dict(manual(c["partial"]), checks=result["checks"])
    if result["status"] == PASS and c.get("note"):
        result["summary"] = "예비 비교 통과 · " + c["note"]
    elif result["status"] == REVIEW and any("원문 본문·표" in x["공고 기준"] and x["결과"] == CHECK
                                            and x["내 조건"] != UNKNOWN for x in common):
        # 금액을 입력했는데 원문 본문과 표의 두 기준 사이에 있으면 더 입력해도 정할 수 없으므로 원문 확인으로 둡니다.
        result.update(status=MANUAL, summary="총자산 또는 차량가액이 원문 본문과 표의 금액 사이에 있습니다. 원문을 확인하세요.")
    return result


def requirement(need, p):
    """자격 하나(notice_criteria.REQUIREMENTS)를 내 조건과 비교합니다."""
    page, name = need["page"], need["name"]
    if name == "성년":
        return adult(page, p.get("age"))
    if name == "미혼":
        return choice(page, p, "marriage", "혼인", "미혼")
    if name == "청약저축":
        return choice(page, p, "savings", "입주 전 청약저축 가입 가능", "예")
    if name in ("신혼부부", "예비신혼부부", "한부모가족"):
        return newlywed_type(page, p, name)
    if name == "대학생·취업준비생":
        alt = p.get("alternative")
        return check(page, "학업·졸업 상태", alt, "대학생 또는 졸업·중퇴 2년 이내",
                     None if alt in (UNKNOWN, None) else alt in ("대학생", "취업준비생", "졸업 2년 이내"))
    if name == "자동차미보유":
        return choice(page, p, "owns_car", "산정 대상 자동차 보유", "아니요")
    if name == "다자녀":
        return choice(page, p, "children", "양육 중인 미성년 직계비속(태아 포함)", "2명 이상")
    if name == "신혼·신생아가구":
        # 가구 유형이 맞는지는 원문의 세부 대상과 함께 확인해야 해 충족으로 단정하지 않습니다.
        ok, _ = family_type(p)
        return check(page, "가구 유형", family_type_label(p), "혼인·예비혼인 또는 자녀 등 공고상 대상 가구",
                     False if ok is False else None)
    if name == "장애인등록":
        disabled = p.get("general_disability")
        return check(page, "장애인등록", disabled, "「장애인복지법」상 등록 장애인",
                     None if disabled in (None, UNKNOWN) else disabled == "예")
    children = p.get("children")
    return check(page, "미성년 자녀 양육 (같은 등본)", children, "만 19세 미만 자녀 1명 이상",
                 False if p.get("household") == 1 or children == "없음" else
                 None if children in (None, UNKNOWN) else True)


UNCOVERED = "1인 가구의 소득 기준만 비교합니다. 가구원 수·맞벌이·출생자녀 가산 기준은 원문에서 확인하세요."


def criteria_result(c, pages, p):
    """채운 틀이 원문과 맞을 때만 판정합니다. 맞지 않으면 숫자를 지어내지 않고 원문 확인으로 둡니다."""
    if not c:
        return None
    if criteria_form.verify(c, pages):
        return manual("원문에서 읽은 기준을 원문과 맞춰 보지 못했어요. 공식 공고의 신청 자격을 확인하세요.")
    return judge_criteria(c, p)


def national_result(pages, p):
    return criteria_result(national_criteria(pages), pages, p)


def page_of(pages, *markers):
    """모든 표지 문구가 함께 있는 첫 쪽 번호와 본문을 돌려줍니다."""
    return next(((page, body) for page, body in enumerate(pages, 1) if all(m in body for m in markers)), (None, None))


def adult(page, age):
    return check(page, "성년 신청", f"만 {age}세" if age is not None else None, "만 19세 이상 (미성년 예외는 원문 확인)",
                 None if age is None else age >= 19)


def bounded(page, profile, key, label, low, high):
    """원문 안에서 금액이 둘로 갈릴 때, 낮은 값 이하만 충족·높은 값 초과만 미충족으로 봅니다."""
    if low == high:
        return ceiling(page, profile, key, label, low)
    return within(page, profile, key, label, low, high, f"{money(low)} 이하 (원문 본문·표 금액이 달라 최대 {money(high)})")


def single_only(p):
    return p.get("household") == 1 and p.get("marriage") in (None, UNKNOWN, "미혼") and p.get("children") in (None, UNKNOWN, "없음")


def longterm_jeonse_criteria(pages):
    """장기전세 원문에서 기준 틀을 채웁니다. 단지(면적)마다 소득 기준이 달라 단지별 갈래로 적습니다."""
    rule_page, _ = page_of(pages, "무주택세대구성원", "미성년자(만19세미만)는공급신청할수없습니다")
    if not rule_page:
        return None
    national_page, _ = page_of(pages, "외국인은신청불가")
    for page, body in enumerate(pages, 1):
        # (단지:면적)마다 기준 비율과 1인·2인·맞벌이·맞벌이 2인 가구 비율을 읽습니다. 뒤 셋이 없는 옛 문장도 1인 기준은 씁니다.
        complexes = list(re.finditer(r"\(([^:()]+):([^()]*?)\)해당세대의월평균소득이전년도도시근로자가구원수별가구당월평균소득의"
                                     r"(\d+)%\(1인가구(\d+)%(?:,2인가구(\d+)%,맞벌이가구(\d+)%,맞벌이2인가구(\d+)%)?", body))
        table = size_table(body)
        asset = re.search(r"총자산가액([\d,]+)만원이하", body)
        car = re.search(r"개별자동차가액([\d,]+)만원이하", body)
        if not complexes or not asset or not car or any(not table_amount(table, 1, int(m[4])) for m in complexes):
            continue
        full = all(m[5] for m in complexes)
        items = []
        for m in complexes:
            base, one, two, dual, dual_two = (int(x) if x else None for x in m.groups()[2:7])
            rules = [{"if": {"size": 1}, "set": one}]
            if full:
                rules += [{"if": {"size": 2, "both_earn": False}, "set": two},
                          {"if": {"size": 2, "both_earn": True}, "set": dual_two},
                          {"if": {"size_min": 3, "both_earn": True}, "set": dual}]
            income = dict(page=page, base=base, table=json_table(table), rules=rules, quotes=[m[0]])
            if not full:
                income["sizes"] = [1]
            items.append(dict(name=f"{m[1]}({m[2]})", income=income))
        criteria = dict(
            target="일반",
            home=dict(scope="세대", page=rule_page, quote="무주택세대구성원"),
            min_age=dict(value=19, exception=False, page=rule_page, quote="미성년자(만19세미만)는공급신청할수없습니다"),
            routes=dict(kind="단지", items=items),
            assets=dict(limit=won(asset[1]) * 10000, page=page, quote=asset[0]),
            car=dict(limit=won(car[1]) * 10000, page=page, quote=car[0]))
        if national_page:
            criteria["nationality"] = dict(page=national_page, quote="외국인은신청불가")
        return criteria
    return None


def longterm_jeonse_result(pages, p):
    """장기전세: 무주택·성년·국적, 단지별 소득 상한, 총자산·자동차를 기준 틀로 비교합니다."""
    return criteria_result(longterm_jeonse_criteria(pages), pages, p)


def landlord_rental_criteria(pages):
    """집주인 임대주택: 원문에 소득·자산 기준이 없고 무주택세대구성원·성년만 요구합니다."""
    rule_page, rule = page_of(pages, "무주택세대구성원", "미성년자(19세미만)는공급신청할수없습니다")
    supply_page, supply = page_of(pages, "주거급여수급자", "일반공급", "무주택세대구성원인사람")
    if not rule or not supply or any(x in body for body in pages for x in ("월평균소득", "총자산")):
        return None
    return dict(
        target="일반",
        home=dict(scope="본인", page=rule_page, quote="무주택세대구성원"),
        min_age=dict(value=19, exception=False, page=rule_page, quote="미성년자(19세미만)는공급신청할수없습니다"),
        note=(f"소득·자산 기준 없음 · 우선공급은 주거급여수급자, 일반공급은 우선공급 미달 시에만 접수 "
              f"(PDF {supply_page}쪽)"))


def landlord_rental_result(pages, p):
    return criteria_result(landlord_rental_criteria(pages), pages, p)


def independent_living_criteria(pages):
    """장애인 자립특화형 주택 원문에서 기준 틀을 채웁니다. 장애인·아동양육 두 대상 갈래가 있습니다."""
    page, body = page_of(pages, "장애인등록을한자", "만19세미만의미성년자녀를양육하는가구", "무주택세대구성원")
    if not body:
        return None
    one = re.search(r"1인([\d,]+)원이하120%", body)
    text_limits = re.search(r"총자산가액([\d,]+)만원이하이고,?자동차가액([\d,]+)만원이하", body)
    table_limits = re.search(r"1인0인120%([\d,]+)원([\d,]+)원", body)
    if not one or not text_limits:
        return None
    # '1인 4,576,036원이하 120% 2인 … 110% …' 줄에서 가구원 수별 금액과 비율을 읽습니다.
    found = list(re.finditer(r"(\d)인([\d,]+)원이하(\d{3})%", body))
    rows = {int(m[1]): (won(m[2]), int(m[3])) for m in found}
    base = rows[max(rows)][1]
    rules = [{"if": {"size": size}, "set": pct} for size, (_, pct) in sorted(rows.items()) if pct != base]
    quotes = [m[0] for m in found]
    if "출산자녀1인10%가산" in body:
        # 출산자녀 가산(1명 10%, 2명 이상 20%)은 그 가구원 수 비율에 더하고, 표 금액을 비율대로 늘려 셉니다.
        rules += [{"if": {"births_min": 1}, "add": 10}, {"if": {"births_min": 2}, "add": 10}]
        quotes.append("출산자녀1인10%가산")
    income = dict(page=page, base=base, table={str(s): {str(pct): v} for s, (v, pct) in rows.items()},
                  rules=rules, quotes=quotes)
    if 1 not in rows or len(rows) < 2:
        income["sizes"] = sorted(rows)

    def limit(text_value, table_value):
        values = [won(text_value) * 10000] + ([won(table_value)] if table_limits else [])
        quotes = [text_limits[0]] + ([table_limits[0]] if table_limits else [])
        return dict(limits=sorted(values), page=page, quotes=quotes) if len(set(values)) > 1 else \
            dict(limit=values[0], page=page, quotes=quotes)

    criteria = dict(
        target="장애인·아동양육",
        home=dict(scope="세대", page=page, quote="무주택세대구성원"),
        income=income,
        routes=dict(kind="대상", items=[
            dict(name="장애인", requires=[dict(name="장애인등록", page=page, quote="장애인등록을한자"),
                                          dict(name="성년", page=page)]),
            dict(name="아동양육", requires=[dict(name="미성년자녀양육", page=page,
                                                  quote="만19세미만의미성년자녀를양육하는가구")])]),
        assets=limit(text_limits[1], table_limits[1] if table_limits else None),
        car=limit(text_limits[2], table_limits[2] if table_limits else None),
        note="서류·면접 심사로 최종 선정됩니다.")
    national_page, _ = page_of(pages, "외국인은신청이불가")
    if national_page:
        criteria["nationality"] = dict(page=national_page, quote="외국인은신청이불가")
    return criteria


def independent_living_result(pages, p):
    """장애인 자립특화형 주택: 무주택·국적, 가구원 수별 소득, 자산, 장애인·아동양육 대상을 기준 틀로 비교합니다."""
    return criteria_result(independent_living_criteria(pages), pages, p)


# 공고 기준을 쓸 수 없는 까닭과, 그래서 사용자가 할 일입니다.
# 기다리면 되는 것과 직접 봐야 하는 것을 가릅니다.
CONTEXT_REASONS = {
    "cancelled": "이 공고는 취소됐습니다. 신청을 받지 않습니다.",
    "pending": "이 공고의 자격 기준을 검토하는 중입니다. 검토가 끝나면 자동으로 비교해 드립니다.",
    "conflict": "공고 원문과 저장된 기준이 서로 달라 비교를 멈췄습니다. 공식 공고의 자격 기준을 확인하세요.",
    "error": "이 공고의 자격 기준을 읽지 못했습니다. 공식 공고의 자격 기준을 확인하세요.",
}


def screen_source(notice):
    """원문·검증 상태로 자동 비교를 할 수 있는지 가립니다(그래프의 check_source).

    자동 비교를 못 하면 dict(result=자동 판단 불가 결과), 할 수 있으면 dict(rules=청년매입임대 규칙 또는 None).
    """
    context = notice.get("_rule_source_context")
    if context and context.state == "ready" and context.engine == "normalized" and context.rules:
        return dict(rules=context.rules, rule_source=context)
    # 네 상태는 사용자가 할 일이 서로 다르므로 한 문장으로 뭉뚱그리지 않습니다.
    # superseded 는 아래 정정공고 분기가 대체 공고 링크까지 붙여 주므로 여기서 가로채지 않습니다.
    if context and context.state in ("cancelled", "conflict", "error", "pending"):
        return dict(result=manual(CONTEXT_REASONS[context.state]))
    title = compact(notice["title"])
    pages = [compact(s) for s in notice.get("pages", [])]
    rules = youth_program(title, pages)
    verification = notice.get("verification") or {}
    notice_source = verified_notice_source(notice)
    pdf_source = verified_pdf_source(notice)
    known_sample = bool(notice_source or pdf_source or "청년매입임대" in title)
    if known_sample:
        verified = (verified_limits(notice, notice_source)
                    if (verification.get("status") in (None, "approved") and notice_source
                        and notice_source == pdf_source and "청년매입임대" in title) else None)
        if rules and verified:
            rules.update(limits=verified[0], verified_sources=verified[1])
        else:
            rules = None
    if known_sample and not rules:
        successor = verification.get("replacement_id") or (notice_source or pdf_source or {}).get("superseded_by")
        if successor:
            result = manual("이 공고는 정정공고로 대체됐습니다. 정정공고의 원문과 기준을 확인하세요.")
            result["replacement_notice_url"] = (
                "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do"
                f"?aisTpCd=26&ccrCnntSysDsCd=03&panId={successor}&uppAisTpCd=13")
        elif context is not None and context.state == "superseded":
            result = manual("이 공고에 새 공고문이 올라왔습니다. 새 기준을 검토하는 동안에는"
                            " 이전 기준으로 비교하지 않습니다. 공식 공고를 확인하세요.")
        elif verification.get("status") == "unavailable":
            result = manual("공식 PDF 또는 정정 관계를 확인하지 못했습니다. 공식 공고를 확인하세요.")
        elif verification.get("candidate_status") == "error":
            result = manual("기준표 자동 검증에 실패했습니다. 공식 공고의 자격 기준을 직접 확인하세요.")
        elif verification.get("status") == "pending" or not notice_source:
            result = manual("새 공고 또는 변경된 PDF의 자격 기준을 검증 중입니다. 공식 공고를 확인하세요.")
        else:
            result = manual("검증된 공고의 PDF 버전 또는 기준표를 확인할 수 없습니다. 공식 공고를 확인하세요.")
        return dict(result=result)
    # 청년매입임대가 아닌 공고의 superseded 도 이전 기준으로 비교하지 않습니다.
    if context is not None and context.state == "superseded":
        return dict(result=manual("이 공고에 새 공고문이 올라왔습니다. 새 기준을 검토하는 동안에는"
                                  " 이전 기준으로 비교하지 않습니다. 공식 공고를 확인하세요."))
    if not any(pages):
        return dict(result=manual("자격 기준이 있는 원문을 확보하지 못했습니다. 공식 공고를 확인하세요."))
    return dict(rules=rules)


def type_result(notice, profile, rules=None):
    """공고 유형별 자격 규칙을 적용합니다(그래프의 type_rules). 규칙이 없거나 기준표를 못 읽으면 자동 판단 불가."""
    from rental_conditions import stored_rental_result, legacy_result
    context = notice.get("_rule_source_context")
    if context and context.state == "ready" and context.engine == "normalized" and context.rules:
        return legacy_result(profile, context.rules)
    try:
        stored_result = stored_rental_result(notice, profile, context=context)
    except Exception:
        stored_result = manual("공고 기준 저장소 연결을 확인할 수 없습니다.")
    if stored_result is not None:
        return stored_result
    title = compact(notice["title"])
    pages = [compact(s) for s in notice.get("pages", [])]
    # 유형 분기를 탔는지 기록합니다. 안 탔으면 "규칙이 없는 유형",
    # 탔는데 빈손이면 "기준표를 못 읽음"이라 사용자에게 할 일이 다릅니다.
    known_type = True
    if rules:
        result = youth_result(rules,profile)
    elif family_program(title):
        result = family_lease_result(notice, profile)
    elif "고령자매입임대" in title:
        result = senior_purchase_result(notice, pages, profile)
    elif "일반매입임대주택" in title:
        result = general_purchase_result(notice, profile)
    elif "행복주택" in title:
        result = happy_result(pages,profile)
    elif "국민임대" in title:
        result = national_result(pages,profile)
    elif "장기전세" in title:
        result = longterm_jeonse_result(pages, profile)
    elif "집주인임대" in title:
        result = landlord_rental_result(pages, profile)
    elif "자립특화" in title:
        result = independent_living_result(pages, profile)
    else:
        result = family_result(title,pages,profile)
        known_type = result is not None
    if not result:
        result = manual("기준표 형식을 읽지 못했어요. 공식 공고의 신청 자격을 확인하세요." if known_type else
                        "이 공고 유형은 아직 자동 비교를 지원하지 않아요. 공식 공고의 신청 자격을 확인하세요.")
    return result


def finish_review(notice, profile, result, rules=None):
    """판정에 화면이 쓰는 내 조건 값(성별·순위·가구원 수 등)을 붙입니다."""
    if "청년매입임대" in compact(notice["title"]) and profile.get("priority") == "해당 없음" and not rules:
        result["excluded"] = [1]
    result = review_sources(result, notice.get("pages", []))
    return dict(result, gender=profile.get("gender"), priority=profile.get("priority"), earned=profile.get("earned"),
                household=profile.get("household") if profile.get("household_known") else None,
                profile={key:profile.get(key) for key in ("marriage","wedding","children","age")})


def compare(notice, profile, context=None):
    """공고 하나를 현재 승인 출처로 비교합니다. context는 검색 그래프와 같은 선택 결과입니다."""
    notice = dict(notice)
    if context is None and notice.get("notice_id"):
        from notice_repository import open_repository
        from rental_dispatch import resolve_rental_context
        repo = open_repository()
        try:
            context = resolve_rental_context(notice, repo)
        finally:
            repo.close()
    if context is not None:
        notice["_rule_source_context"] = context
    screened = screen_source(notice)
    rules = screened.get("rules")
    result = screened["result"] if "result" in screened else type_result(notice, profile, rules)
    return finish_review(notice, profile, result, rules)


def result_for_row(row, review):
    result = row_review(row, review)
    # 명확한 공급 대상 탈락은 추가 질문으로 뒤집히지 않으므로 가장 먼저 확정합니다.
    target = str(row.get("supply_target") or row.get("target") or "")
    if not target:
        title = compact(str(row.get("title") or row.get("notice_title") or ""))
        target = ("신혼·신생아" if "신혼" in title or "신생아" in title else
                  "다자녀" if "다자녀" in title else "청년" if "청년" in title else
                  "고령자" if "고령자" in title else "")
    elif "신혼" in target or "신생아" in target:
        target="신혼·신생아"
    elif "다자녀" in target:
        target="다자녀"
    elif "청년" in target or "대학생" in target:
        target="청년"
    elif "고령자" in target:
        target="고령자"
    profile = review.get("profile") or {}
    children = profile.get("children")
    marriage = profile.get("marriage")
    wedding = profile.get("wedding")
    excluded = ((target == "신혼·신생아" and marriage == "미혼" and wedding != "예" and children == "없음") or
                (target == "다자녀" and children not in (None, UNKNOWN, "2명 이상")))
    age_match = re.search(r"(\d{2})\s*[~∼-]\s*(\d{2})\s*세", str(row.get("target_age_range") or ""))
    if target in ("청년", "고령자") and age_match and profile.get("age") is not None:
        excluded = excluded or not (int(age_match[1]) <= profile["age"] <= int(age_match[2]))
    if excluded:
        label = "혼인·미성년 자녀 조건" if target == "신혼·신생아" else "미성년 자녀 2명 이상" if target == "다자녀" else "연령 범위"
        return dict(result, status=NOT_TARGET, qualification_status=NOT_TARGET,
                    summary=f"입력한 {label}이 공급 대상 기준과 맞지 않아 여기서 제외합니다.",
                    qualification_summary=f"입력한 {label}이 공급 대상 기준과 맞지 않아 여기서 제외합니다.",
                    checks=[], missing=[])
    if "general_districts" in result and result.get("general_registered_district") not in (None, UNKNOWN):
        district = result["general_registered_district"]
        row_district = next((value for value in result["general_districts"]
                             if value in str(row.get("local_government") or row.get("place") or "")), None)
        if row_district != district:
            location = check(result["general_district_source"]["pdf_page"], "신청 자치구 주민등록", district,
                             f"공급 자치구 {row_district or '확인 필요'}와 일치",
                             False if row_district else None, result["general_district_source"])
            checks = result["checks"] + [location]
            result = dict(result, checks=checks, status=FAIL if row_district else REVIEW,
                          summary=(f"신청 자치구 주민등록 미충족 (입력 {district}, 공급 {row_district}, {location['근거']})"
                                   if row_district else "공급 자치구를 확인하지 못했습니다. 원문을 확인하세요."))
    if result["status"] == PASS and row.get("needs_gender"):
        result = dict(result, status=REVIEW, summary="이 주택은 성별 제한이 있습니다. 입주자 성별을 입력하세요.")
    # 성별·주민등록 등 필수 자격을 먼저 보존합니다. 예산이나 일정의 미확인은 별개입니다.
    result = dict(result, qualification_status=result["status"], qualification_summary=result.get("summary", ""))
    if result["status"] == PASS and (row["missing"] or row["state"] not in ("접수 중", "접수 예정")):
        return dict(result, status=MANUAL, summary="자격 예비 비교는 통과했지만 희망 조건 또는 접수 일정을 확인해야 합니다.")
    return result


def application_notes(pages):
    """문서에 명시된 항목만 안내하고, 날짜는 원문 문맥을 유지합니다."""
    notes, docs = {}, {}
    for page, original in enumerate(pages, 1):
        text = compact(original)
        for label, pattern in {
            "청약 접수": r"청약신청(\d{1,2}\.\d{1,2}\.?(?:\([월화수목금토일]\))?\d{1,2}:\d{2}~\d{1,2}\.\d{1,2}\.?(?:\([월화수목금토일]\))?\d{1,2}:\d{2})",
            "서류 대상 발표": r"서류제출대상자발표(\d{1,2}\.\d{1,2}\.?(?:\([월화수목금토일]\))?)",
            "서류 제출": r"대상자서류제출(\d{1,2}\.\d{1,2}\.?(?:\([월화수목금토일]\))?~\d{1,2}\.\d{1,2}\.?(?:\([월화수목금토일]\))?)",
            "예비자 순번 발표": r"예비자순번발표(\d{1,2}\.\d{1,2}\.?(?:\([월화수목금토일]\))?)",
            "입주 예정": r"입주예정(?:시기|일)?[:：]?(20\d{2}년\d{1,2}월(?:이후|예정)?)",
        }.items():
            match = re.search(pattern, text)
            if match:
                notes.setdefault(label, f"{match[1].replace('~', ' ~ ')} (PDF {page_label(pages, page)}쪽)")
        if "제출서류" in text or "공통서류" in text:
            for doc in ["주민등록표등본", "주민등록표초본", "가족관계증명서", "개인정보수집", "금융정보", "자산보유사실확인서", "재학증명서"]:
                if doc in text:
                    docs.setdefault({"금융정보": "금융정보 제공 동의 관련 서류", "개인정보수집": "개인정보 수집 동의 관련 서류"}.get(doc, doc), page_label(pages, page) if hasattr(pages, "ranges") else page)
    return notes, docs


def excerpt(pages):
    selected = {}
    for i, page in enumerate(pages, 1):
        match = re.search(r"(입주|신청)\s*자격|소득\s*기준|입주\s*순위", page)
        if match:
            part = page[max(0, match.start()-30):match.start()+2100]
            selected[page_label(pages, i)] = re.sub(r"\d{2,4}[-)]\s*\d{3,4}-\d{4}", "[생략]", part)
        if len(selected) == 4:
            break
    return selected


def solar_quotes(pages, prompt, source=None):
    """Solar가 고른 문구 중 제공한 쪽에서 일치하는 인용문만 보여 줍니다.
    source(dict[쪽, 글])를 주면 그 근거를 쓰고, 없으면 정규식 발췌를 씁니다(quote_source.eligibility_source 참고)."""
    source = source or excerpt(pages)
    if not source:
        return []
    result = chat([{"role": "system", "content": prompt},
                   {"role": "user", "content": json.dumps(source, ensure_ascii=False)}],
                  model="solar-mini-4-5", temperature=0, max_tokens=1000,
                  response_format={"type": "json_object"})
    items = json.loads(result["choices"][0]["message"]["content"])["items"]
    verified = []
    for item in items[:5]:
        page, quote = str(item["page"]), item["quote"].strip()
        if 8 <= len(quote) <= 180 and quote in source.get(page, ""):
            verified.append(f"PDF {page}쪽 · {quote}")
    return verified
