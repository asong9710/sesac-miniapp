"""LH 다자녀·신혼 전세임대 PDF의 신청 기준표를 원문 쪽과 함께 읽습니다."""
import re
from urllib.parse import urlparse


AMOUNT = r"\d{1,3},\d{3},\d{3}"


def compact(value):
    return re.sub(r"\s+", "", value)


def program(title):
    title = compact(title)
    if "다자녀전세임대" in title:
        return "다자녀"
    if "신혼" in title and "전세임대" in title:
        return "신혼Ⅱ" if "Ⅱ" in title or "II" in title else "신혼Ⅰ"
    return None


def location(pdf, page_number, text, offset):
    printed = re.findall(r"-(\d+)-", text[:offset])
    return dict(pdf_page=page_number, printed_page=int(printed[-1]) if printed else page_number,
                side="전체", source_url=f"{pdf}#page={page_number}")


def extract_family_criteria(notice):
    """머리글·행 수·원문 요건이 모두 맞는 PDF만 구조화합니다."""
    kind = program(notice.get("title", ""))
    pdf = notice.get("pdf") or ""
    digest = notice.get("pdf_sha256") or ""
    if (kind is None or urlparse(pdf).hostname != "apply.lh.or.kr"
            or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        return None
    pages = [compact(page) for page in notice.get("pages", [])]
    expected = (70,) if kind == "다자녀" else (70, 90) if kind == "신혼Ⅰ" else (130, 200)
    qualification = None
    for number, text in enumerate(pages, 1):
        marker = text.find("신청자격")
        if marker < 0 or "무주택세대구성원" not in text[marker:]:
            continue
        if kind == "다자녀":
            valid = "2명이상의직계비속" in text and "미성년" in text
        else:
            valid = all(word in text for word in ("신혼부부", "예비신혼부부", "한부모가족",
                                                  "유자녀혼인가구", "신생아가구"))
        if valid:
            qualification = location(pdf, number, text, marker)
            break
    if qualification is None:
        return None

    for number, text in enumerate(pages, 1):
        section = text.find("■소득")
        if section < 0:
            continue
        table = re.search(r"구분((?:[2-8]인가구){6,7})", text[section:])
        if not table:
            continue
        offset = section + table.start()
        members = [int(value) for value in re.findall(r"([2-8])인가구", table[1])]
        if members != list(range(3 if kind == "다자녀" else 2, 9)):
            continue
        tail = text[section + table.end():section + table.end() + 1000]
        incomes = {}
        for percent in expected:
            row = re.search(rf"{percent}%((?:{AMOUNT}){{{len(members)}}})", tail)
            if not row:
                break
            amounts = re.findall(AMOUNT, row[1])
            if len(amounts) != len(members):
                break
            incomes[percent] = {people: int(amount.replace(",", ""))
                                for people, amount in zip(members, amounts)}
        if len(incomes) != len(expected):
            continue
        assets = re.search(rf"총자산가액((?:{AMOUNT}원이하){{3}})", tail)
        cars = re.search(rf"자동차가액((?:{AMOUNT}원이하){{3}})", tail)
        if not assets or (kind != "신혼Ⅱ" and not cars):
            continue
        asset_values = [int(amount.replace(",", "")) for amount in re.findall(AMOUNT, assets[1])]
        car_values = [int(amount.replace(",", "")) for amount in re.findall(AMOUNT, cars[1])] if cars else []
        if len(asset_values) != 3 or (kind != "신혼Ⅱ" and len(car_values) != 3):
            continue
        return dict(kind=kind, pdf_sha256=digest, income=incomes, assets=asset_values,
                    cars=car_values, qualification_source=qualification,
                    income_source=location(pdf, number, text, offset),
                    asset_source=location(pdf, number, text, section + assets.start()))
    return None
