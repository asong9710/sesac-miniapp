"""같은 주택·순위의 공시된 두 임대조건 사이에서만 전환 참고값을 계산합니다."""
from fractions import Fraction
from math import ceil


def converted_rows(rows, filters):
    limit = filters.get("rent")
    if limit is None:
        return []
    result = []
    for base in rows:
        if "기본" not in base["plan"] or base.get("deposit") is None or base.get("rent") is None:
            continue
        if base["rent"] <= limit:
            continue
        for maximum in rows:
            if (maximum["row_id"] != base["row_id"] or maximum["ranks"] != base["ranks"]
                    or maximum["plan"] != ("최대전환" if base["plan"] == "기본 임대조건" else base["plan"].replace("기본", "최대전환"))
                    or maximum.get("deposit") is None or maximum.get("rent") is None):
                continue
            d0, d1, r0, r1 = map(lambda v: Fraction(str(v)),
                                 (base["deposit"], maximum["deposit"], base["rent"], maximum["rent"]))
            if d1 <= d0 or r1 >= r0 or limit < r1:
                continue
            added = ceil((r0 - Fraction(str(limit))) * (d1 - d0) / (r0 - r1) / 100000) * 100000
            deposit = int(d0 + added)
            rent = ceil(r0 - added * (r0 - r1) / (d1 - d0))
            if deposit > d1 or (filters.get("deposit") is not None and deposit > filters["deposit"]):
                continue
            result.append(dict(base, deposit=deposit, rent=rent, calculated=True, conversion_added=added,
                               plan=base["plan"].replace("기본", "보증금 전환 계산"),
                               conversion_source=f"기본 보증금 {int(d0):,}원·월세 {int(r0):,}원 ~ "
                                                 f"최대전환 보증금 {int(d1):,}원·월세 {int(r1):,}원"))
    return result
