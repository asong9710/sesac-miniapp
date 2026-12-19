"""공고의 같은 주택·순위 기본/최대전환 범위 안에서만 계산합니다."""
from unittest import TestCase
from rental_conversion import converted_rows


def prices():
    base = dict(row_id=1, ranks=(1,), plan="1순위 기본", deposit=1000000, rent=300000)
    return [base, dict(base, plan="1순위 최대전환", deposit=11000000, rent=200000)]


class ConversionTests(TestCase):
    def test_minimum_extra_deposit_in_100000_won_steps(self):
        row = converted_rows(prices(), dict(deposit=6100000, rent=249100))[0]
        self.assertEqual(row["deposit"], 6100000)
        self.assertEqual(row["rent"], 249000)
        self.assertEqual(row["conversion_added"] % 100000, 0)

    def test_no_conversion_outside_official_range_or_budget(self):
        self.assertEqual(converted_rows(prices(), dict(deposit=6000000, rent=249100)), [])
        self.assertEqual(converted_rows(prices(), dict(deposit=20000000, rent=199000)), [])

    def test_never_mix_houses_or_ranks_or_guess_missing_prices(self):
        for field, value in [("row_id", 2), ("ranks", (2, 3)), ("rent", None)]:
            rows = prices()
            rows[1][field] = value
            self.assertEqual(converted_rows(rows, dict(deposit=20000000, rent=250000)), [])

    def test_basic_price_that_already_fits_needs_no_conversion(self):
        self.assertEqual(converted_rows(prices(), dict(deposit=None, rent=350000)), [])

    def test_standard_price_pair_can_also_convert(self):
        rows = prices()
        rows[0]["plan"], rows[1]["plan"] = "기본 임대조건", "최대전환"
        self.assertEqual(converted_rows(rows, dict(deposit=6100000, rent=249100))[0]["deposit"], 6100000)
