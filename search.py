"""지역, 접수 일정, 금액 필터. 비교 단위는 같은 주택의 같은 순위·전환 조건입니다."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
import re

SEOUL = ZoneInfo("Asia/Seoul")
DISTRICTS = {
    "서울": "강남구 강동구 강북구 강서구 관악구 광진구 구로구 금천구 노원구 도봉구 동대문구 동작구 마포구 서대문구 서초구 성동구 성북구 송파구 양천구 영등포구 용산구 은평구 종로구 중구 중랑구".split(),
    "경기": "가평군 고양시 과천시 광명시 광주시 구리시 군포시 김포시 남양주시 동두천시 부천시 성남시 수원시 시흥시 안산시 안성시 안양시 양주시 양평군 여주시 연천군 오산시 용인시 의왕시 의정부시 이천시 파주시 평택시 포천시 하남시 화성시".split(),
}
SORTS = ["추천순", "마감 임박순", "월세 낮은 순", "보증금 낮은 순", "전용면적 넓은 순"]
STATES = ["접수 중", "접수 예정", "일정 확인", "마감"]
UNKNOWN = "확인 필요"
PASS, REVIEW, FAIL = "신청 가능성 있음", "추가 입력 필요", "조건 미충족"
MANUAL = "자동 판단 불가"
NOT_TARGET = "대상 아님"
STATUSES = [PASS, REVIEW, MANUAL, FAIL, NOT_TARGET]


def today():
    return datetime.now(SEOUL).date()


def age_on(birth, now):
    """생년월일과 기준일로 만 나이를 계산합니다."""
    return now.year - birth.year - ((now.month, now.day) < (birth.month, birth.day))


def day(value):
    value = re.sub(r"[.\-/ ]", "", str(value or ""))
    try:
        return datetime.strptime(value, "%Y%m%d").date() if len(value) == 8 else None
    except ValueError:
        return None


def show_date(value):
    return f"{value.year}. {value.month}. {value.day}." if value else UNKNOWN


def phase(start, end, now):
    if end and end < now:
        return "마감"
    if start and start > now:
        return "접수 예정"
    return "접수 중" if start and end else "일정 확인"


def deadline(row):
    end = row["end"]
    if row["state"] != "접수 중" or not end:
        return row["state"]
    delta = (end - today()).days
    return f"접수 중 · D-{delta}" if delta else "오늘 마감 · 시간 확인"


def numeric(value, *, allow_zero=False):
    match = re.fullmatch(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(만원|원|㎡|m²)?", str(value).strip())
    if not match:
        return None
    number = float(match[1].replace(",", "")) * (10000 if match[2] == "만원" else 1)
    return number if (allow_zero or number > 0) and number < 10**14 else None


def money(value):
    if value is None:
        return UNKNOWN
    amount = max(0, int(round(value)))
    if amount == 0:
        return "0원"
    eok, rest = divmod(amount, 100_000_000)
    man, won = divmod(rest, 10_000)
    parts=[]
    if eok:
        parts.append(f"{eok:,}억")
    if man:
        parts.append(f"{man:,}만")
    if won:
        parts.append(f"{won:,}원")
    if not won:
        parts[-1] += " 원"
    return " ".join(parts)


def area_label(row):
    if row.get("area_text"):
        return row["area_text"]
    if row.get("area_range"):
        low, high = row["area_range"]
        return f"{low:g}~{high:g}㎡"
    return f"{row['area']:g}㎡" if row["area"] else UNKNOWN


def options(notice, now):
    for index, raw in enumerate(notice["rows"]):
        start, end = day(raw.get("start_date")), day(raw.get("end_date"))
        address = raw["address"] if raw["address"] != UNKNOWN else raw["local_government"]
        if address == UNKNOWN:
            address = notice["region"]
        base = dict(raw, title=notice.get("title", ""), supply_target=notice.get("supply_target"),
                    apply_method=notice.get("apply_method"), winner_date=notice.get("winner_date"),
                    commute_minutes=notice.get("commute_minutes"),
                    start=start, end=end, state=phase(start, end, now), place=address,
                    area=numeric(raw["exclusive_area"]), row_id=index)
        pairs = []
        for prefix, group, basic, converted in [
            ("rank1", (1,), "1순위 기본", "1순위 최대전환"),
            ("rank23", (2, 3), "2·3순위 기본", "2·3순위 최대전환"),
            ("benefit", (), "수급자·지원대상 한부모·차상위 기본", "수급자·지원대상 한부모·차상위 최대전환"),
            ("other", (), "그 외 소득 70% 이하 기본", "그 외 소득 70% 이하 최대전환"),
            ("standard", (), "기본 임대조건", "최대전환"),
        ]:
            for suffix, label in [("", basic), ("_max", converted)]:
                key = prefix + suffix
                price = (numeric(raw.get(key + "_deposit")),
                         numeric(raw.get(key + "_monthly_rent"), allow_zero=raw.get("official_prices", False)))
                if any(value is not None for value in price):
                    pairs.append((label, group, *price))
        if not pairs:
            label = raw.get("price_note") or ("임대조건 확인 필요" if notice.get("detailed") else "마이홈 공시")
            pairs = [(label, (), numeric(raw.get("api_deposit")), numeric(raw.get("api_monthly_rent")))]
        for label, group, deposit, rent in pairs:
            if notice.get("terms_source") == "전세임대":
                label = "전세임대 지원"
                base["lease"] = notice.get("lease", {})
            yield dict(base, plan=label, ranks=group, deposit=deposit, rent=rent)


def row_review(row, review):
    if "targets" in review:
        # 마이홈 공시 행처럼 공급 대상 표시가 없는 행은 가장 유리한 대상의 판정을 이어 씁니다.
        if not row.get("target") and review.get("best_target"):
            name = review["best_target"]
            return dict(review["targets"][name], summary=f"{name} 계층 기준 · " + review["targets"][name]["summary"])
        return review["targets"].get(row.get("target"), dict(status=MANUAL, rank=None,
            summary="이 공급 대상의 자격을 확인할 수 없습니다. 공식 공고를 확인하세요."))
    return review


def price_key(row):
    return row["housing_name"], row["supply_type"], row["area"], row.get("area_range")


def matches(notice, filters, now, order, rank=None, review=None):
    selected = []
    review = review or {}
    rank = review.get("rank", rank)
    options_list = list(options(notice, now))
    from rental_conversion import converted_rows
    youth_discount = "targets" in review and any(
        re.search(r"소득이없는.{0,2}청년계층.{0,12}동일면적.{0,2}대학생계층임대조건.{0,2}적용", re.sub(r"\s+","",p))
        for p in notice.get("pages", []))
    if not youth_discount:
        options_list.extend(converted_rows(options_list, filters))
    prices = {}
    if youth_discount:
        for item in options_list:
            if item.get("target") == "대학생" and item["housing_name"] != UNKNOWN and (item["area"] or item.get("area_range")):
                prices.setdefault(price_key(item),set()).add((item["deposit"],item["rent"]))
    move_unknown = False
    if filters.get("move") is not None:
        when = re.fullmatch(r"(20\d{2})년(\d{1,2})월(?:예정)? \(PDF \d+(?:~\d+)?쪽\)", notice.get("move", ""))
        if not when or "예비" in notice["title"]:
            move_unknown = True
        else:
            months = 12 * (int(when[1]) - now.year) + int(when[2]) - now.month
            if months > filters["move"]:
                return []
            move_unknown = months < 0
    for row in options_list:
        if row["state"] not in filters["states"]:
            continue
        place = row["place"]
        if (place.startswith("경기") and "경기" not in filters["regions"]) or (
                place.startswith("서울") and "서울" not in filters["regions"]):
            continue
        districts = filters["districts"]
        district_match = any(re.search(r"(?<![가-힣])" + d + r"(?![가-힣])", place) for d in districts)
        lease = row.get("lease")
        # 도 단위 전세임대는 신청 지역을 확인할 때까지 별도로 표시합니다.
        if districts and not district_match and lease is None:
            continue
        households, size = row.get("households"), review.get("household")
        if households and size:
            # '4인 이상'은 4로 들어오므로 4인 이상을 받는 유형은 모두 남깁니다.
            low, high = households
            if not (low <= size and (high is None or size <= high or (size >= 4 and high >= 4))):
                continue
        if rank and row["ranks"] and rank not in row["ranks"]:
            continue
        if row["ranks"] and set(row["ranks"]).issubset(review.get("excluded", ())):
            continue
        # 그 호가 노리는 계층에서 이미 막힌 공고는 추천에 올리지 않습니다.
        # 대상 아님은 여기서 거르지 않고, 카드에 그대로 두어 왜 아닌지 보여 줍니다.
        if "targets" in review and row_review(row, review)["status"] == FAIL:
            continue
        if (review.get("priority") == "해당 없음" and row["plan"].startswith("수급자")):
            continue
        missing = ["입주 시기"] if move_unknown else []
        if review and row["gender_use"] in ("남성전용", "여성전용"):
            if review.get("gender") in ("남성","여성"):
                if not row["gender_use"].startswith(review["gender"]):
                    continue
            else:
                row["needs_gender"] = True
        if youth_discount and row.get("target") == "청년" and review.get("earned") != "예":
            student_prices = prices.get(price_key(row), set())
            if review.get("earned") == "아니요" and len(student_prices) == 1:
                row["deposit"], row["rent"] = next(iter(student_prices))
                row["plan"] = "소득 없는 청년 · 동일 면적 대학생 임대조건"
            else:
                row.update(rent=None, deposit=None, plan="근로·사업소득 및 동일 면적 임대조건 확인")
                missing.append("소득에 따른 임대조건")
        if districts and not district_match:
            if any(re.search(r"(?<![가-힣])" + d + r"(?![가-힣])", place)
                   for entries in DISTRICTS.values() for d in entries):
                continue
            missing.append("신청 가능 시·군·구")
        for key, name in [("deposit", "보증금"), ("rent", "월세"), ("area", "면적")]:
            limit = filters.get(key)
            if limit is None:
                continue
            if key == "area" and lease and lease.get("area_limit") and lease["area_limit"][0] < limit and "청년" in notice["title"]:
                break
            if key == "deposit" and lease is not None and lease.get("deposit"):
                if lease["deposit"][0] > limit:
                    break
                missing.append("실제 보증금")
            elif key == "area" and row.get("area_range"):
                low, high = row["area_range"]
                if high < limit:
                    break
                if low < limit:
                    missing.append(name)
            elif row[key] is None:
                missing.append(name)
            elif (row[key] < limit if key == "area" else row[key] > limit):
                break
        else:
            # 가격·면적·입주 시기를 알 수 없는 주택도 빼지 않고 확인할 항목으로 남깁니다.
            selected.append(dict(row, missing=missing,
                deposit_unknown_reason=("공식 임대조건에서 보증금 값을 확인하지 못했습니다." if row.get("deposit") is None else None),
                monthly_rent_unknown_reason=("공식 임대조건에서 월 임대료 값을 확인하지 못했습니다." if row.get("rent") is None else None),
                area_unknown_reason=("공식 모집 자료에서 전용면적 값을 확인하지 못했습니다." if row.get("area") is None else None),
                commute_unknown_reason=("단지 좌표 또는 출근 위치를 연결하지 못했습니다." if row.get("commute_minutes") is None else None)))
    return sorted(selected, key=lambda r: sort_key(r, order))


def sort_key(row, order):
    latest = row["end"] or date.max
    rent = row["rent"] if row["rent"] is not None else float("inf")
    value = {"마감 임박순": latest, "월세 낮은 순": rent,
             "보증금 낮은 순": row["deposit"] or float("inf"),
             "전용면적 넓은 순": -(row["area"] or 0)}.get(order)
    if value is not None:
        return bool(row["missing"]), value, latest
    return (bool(row["missing"]), STATES.index(row["state"]), latest,
            "최대전환" in row["plan"], rent)
