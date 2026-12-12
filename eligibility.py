"""공고 원문에서 확인한 기준만 비교합니다. 신청자 정보는 모델로 전송하지 않습니다."""
import json
import re

from solar import chat
from search import UNKNOWN, money, PASS, REVIEW, MANUAL, FAIL, STATUSES, row_review

OK, NO, CHECK = "충족", "미충족", "확인 필요"


def compact(text):
    return re.sub(r"\s+", "", text)


def youth_rules(title, pages):
    """LH 청년매입임대의 표준 순위표와 기본 요건이 함께 있을 때만 비교합니다."""
    if "청년매입임대" not in compact(title):
        return None
    for page, original in enumerate(pages, 1):
        text = compact(original)
        age = re.search(r"(?:만)?(\d{2})세이상(?:만)?(\d{2})세이하", text)
        if not age or not all(x in text for x in ("무주택자인미혼청년", "취업준비생", "대학교", "입주순위")):
            continue
        table = re.search(r"1순위수급자등자격확인.{0,50}?2순위(본인과부모.{1,350}?)3순위(본인의.{1,350}?자동차[\d,]+만원이하)", text)
        if not table or not all(x in text for x in ("수급자", "한부모가족", "차상위계층")):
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


def check(page, label, value, expected, result):
    return {"확인 항목": label, "내 조건": str(value) if value is not None else UNKNOWN,
            "공고 기준": expected, "결과": CHECK if result is None else OK if result else NO,
            "근거": f"PDF {page}쪽"}


def choice(page, profile, key, label, expected):
    value = profile.get(key)
    return check(page, label, value, expected, None if value in (None, UNKNOWN) else value == expected)


def ceiling(page, profile, key, label, limit):
    value = profile.get(key)
    amount = round(value * 10000, 4) if value is not None else None
    return check(page, label, money(amount), money(limit) + " 이하" if limit else "검증 인원별 기준 확인",
                 amount <= limit if limit and amount is not None else None)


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
                checks=common + [c for items in routes.values() for c in items])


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
        routes[rank] = [ceiling(page, profile, prefix+"monthly", label+"월평균소득" +
                                (" 및 합산 인원" if not count else f" ({count}인)"), income.get(count))]
        for limit, key, name in zip(assets, ("assets","car"), ("총자산","차량가액")):
            routes[rank].append(ceiling(page, profile, prefix+key, label+name, limit))
    if program == "기숙사":
        for rank in (1,2):
            routes[rank].insert(0, check(page, f"{rank}순위 재학 여부", alt, "대학생·대학원생", student))
    result = decide(common, routes)
    if program == "전세" and not in_range and alternative and result["status"] == PASS:
        result.update(status=MANUAL, rank=None, summary="연령 예외 신청은 학교·지역 또는 졸업·취업 요건을 원문에서 확인하세요.")
    return result


def family_result(title, pages, profile):
    for page, body in enumerate(pages, 1):
        if "다자녀" in title and "2명이상의직계비속" in body and "미성년자" in body:
            checks = [choice(page, profile, "children", "양육 중인 미성년 직계비속(태아 포함)", "2명 이상")]
        elif "신혼" in title and all(x in body for x in ("신혼부부","예비신혼부부","한부모가족","유자녀혼인가구","신생아가구")):
            fields = [profile.get(k) for k in ("marriage","wedding","children")]
            excluded = fields == ["미혼","아니요","없음"]
            checks = [check(page, "가구 유형", " · ".join(v or UNKNOWN for v in fields),
                            "혼인·예비혼인 또는 자녀 등 공고상 대상 가구", False if excluded else None)]
        else:
            continue
        result = decide(checks)
        if result["status"] != FAIL:
            result.update(status=MANUAL, summary="가구 유형만 비교했습니다. 세부 공급 대상과 소득·자산 기준은 원문에서 확인하세요.")
        return result


def won(value):
    return int(value.replace(",", ""))


def happy_result(pages, p):
    targets = {}
    for page, body in enumerate(pages, 1):
        for target in ("청년", "대학생"):
            marker = target+"계층■공급대상"
            if marker not in body:
                continue
            section = re.split(r"\d+-\d+\.", body.split(marker,1)[1], 1)[0]
            if not all(x in section for x in ("무주택자로서","혼인중이아닐것","월평균소득")):
                continue
            income = {int(n): won(v) for n,v in re.findall(r"(\d)인([\d,]+)원이하",section.split("구분가구원수출생자녀수")[0])}
            common = [choice(page,p,"home","본인 주택","무주택"), choice(page,p,"marriage","혼인","미혼")]
            if target == "청년":
                age = re.search(r"\(청년\)(\d{2})세이상(\d{2})세이하", section)
                limits = re.search(r"총자산가액이([\d,]+)만원이하.{0,32}?자동차가액이([\d,]+)만원이하", section)
                if not age or not limits or not income.get(1) or "입주전까지주택청약종합저축" not in section:
                    continue
                if p.get("household") != 1 or not int(age[1]) <= p["age"] <= int(age[2]):
                    targets[target] = manual("사회초년생 예외 또는 다인 세대의 소득 기준은 원문에서 확인하세요.")
                    continue
                common += [check(page,"청년 연령", p["age"], f"{age[1]}~{age[2]}세",True),
                           ceiling(page,p,"monthly","1인 월평균소득",income[1]),
                           ceiling(page,p,"assets","총자산",won(limits[1])*10000),
                           ceiling(page,p,"car","차량가액",won(limits[2])*10000),
                           choice(page,p,"savings","입주 전 청약저축 가입 가능","예")]
            else:
                limit = re.search(r"본인의총자산가액합산기준이([\d,]+)만원이하",section)
                if not limit or not income or not all(x in section for x in ("신청자부모와본인의월평균소득합계","취업준비생","졸업또는중퇴한지2년이내","자동차가액산출대상자동차를소유하고있지않을것")):
                    continue
                alt = p.get("alternative")
                common += [check(page,"학업·졸업 상태",alt,"대학생 또는 졸업·중퇴 2년 이내",
                                 None if alt in (UNKNOWN,None) else alt in ("대학생","취업준비생","졸업 2년 이내")),
                           ceiling(page,p,"family_monthly","부모 합산 월평균소득 및 인원",income.get(p.get("members"))),
                           ceiling(page,p,"assets","본인 총자산",won(limit[1])*10000),
                           choice(page,p,"owns_car","산정 대상 자동차 보유","아니요")]
            targets[target] = decide(common)
    if targets:
        best = min(targets.values(), key=lambda r: STATUSES.index(r["status"]))
        return dict(best, targets=targets)


def national_result(pages, p):
    requirement = next(((j, body) for j, body in enumerate(pages,1)
                        if "무주택세대구성원" in body and "미성년자(19세미만)" in body), None)
    if not requirement:
        return
    for page, body in enumerate(pages,1):
        income = re.search(r"월평균소득\(원\)70%80%90%(?:참고사항)?1인\d{1,3},\d{3},\d{3}\d{1,3},\d{3},\d{3}(\d{1,3},\d{3},\d{3})(?!\d)",body)
        asset = re.search(r"총자산가액합산기준\(([\d,]+)\)백만원이하",body)
        car = re.search(r"개별자동차가액\(([\d,]+)\)만원이하",body)
        if income and asset and car and "1인가구20%가산" in body:
            if (p.get("household") != 1 or p.get("marriage") != "미혼" or p.get("children") != "없음"
                    or p["age"] < 19 or any("단독세대주" in t for t in pages)):
                return manual("성인 1인 가구의 일반 기준만 비교합니다. 세대 범위와 예외 기준은 원문에서 확인하세요.")
            return decide([choice(requirement[0],p,"home","1인 세대 주택","무주택"),
                           check(requirement[0],"성년",p["age"],"19세 이상",True),
                           ceiling(page,p,"monthly","1인 월평균소득",won(income[1])),
                           ceiling(page,p,"assets","총자산",won(asset[1])*1000000),
                           ceiling(page,p,"car","차량가액",won(car[1])*10000)])


def compare(notice, profile):
    title = compact(notice["title"])
    pages = [compact(s) for s in notice.get("pages", [])]
    rules = youth_program(title, pages)
    if not any(pages):
        result = manual("자격 기준이 있는 원문을 확보하지 못했습니다. 공식 공고를 확인하세요.")
    elif rules:
        result = youth_result(rules,profile)
    elif "행복주택" in title:
        result = happy_result(pages,profile)
    elif "국민임대" in title:
        result = national_result(pages,profile)
    else:
        result = family_result(title,pages,profile)
    if not result:
        result = manual("이 유형 또는 자격 기준표 형식을 읽지 못했습니다. 공식 공고를 확인하세요.")
    if "청년매입임대" in title and profile.get("priority") == "해당 없음" and not rules:
        result["excluded"] = [1]
    return dict(result, gender=profile.get("gender"), priority=profile.get("priority"), earned=profile.get("earned"))


def result_for_row(row, review):
    result = row_review(row, review)
    if result["status"] == PASS:
        if row.get("needs_gender"):
            return dict(result, status=REVIEW, summary="이 주택은 성별 제한이 있습니다. 입주자 성별을 입력하세요.")
        if row["missing"] or row["state"] not in ("접수 중", "접수 예정"):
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
                notes.setdefault(label, f"{match[1].replace('~', ' ~ ')} (PDF {page}쪽)")
        if "제출서류" in text or "공통서류" in text:
            for doc in ["주민등록표등본", "주민등록표초본", "가족관계증명서", "개인정보수집", "금융정보", "자산보유사실확인서", "재학증명서"]:
                if doc in text:
                    docs.setdefault({"금융정보": "금융정보 제공 동의 관련 서류", "개인정보수집": "개인정보 수집 동의 관련 서류"}.get(doc, doc), page)
    return notes, docs


def excerpt(pages):
    selected = {}
    for i, page in enumerate(pages, 1):
        match = re.search(r"(입주|신청)\s*자격|소득\s*기준|입주\s*순위", page)
        if match:
            part = page[max(0, match.start()-30):match.start()+2100]
            selected[str(i)] = re.sub(r"\d{2,4}[-)]\s*\d{3,4}-\d{4}", "[생략]", part)
        if len(selected) == 4:
            break
    return selected


def solar_quotes(pages, prompt):
    """Solar가 고른 문구 중 제공한 쪽에서 일치하는 인용문만 보여 줍니다."""
    source = excerpt(pages)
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
