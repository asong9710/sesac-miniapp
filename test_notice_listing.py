from datetime import date, datetime, timezone
from unittest import TestCase

from notice_listing import fresh, in_regions, previous_weekday, stored_listings
from notice_pg import PgStore


def notice(*provinces):
    return dict(notice_id="LH:1", title="전세임대", region="여러 지역",
                locations=[dict(province=p, region=p, end_date="20261230") for p in provinces],
                rows=[dict(local_government=p) for p in provinces] + [dict(local_government="")])


class FakeStore:
    def __init__(self, finished, listings):
        self.finished, self.listings = finished, listings

    def last_finished(self, name):
        return self.finished

    def load_listings(self):
        return self.listings


class FreshnessTests(TestCase):
    def test_previous_weekday_skips_weekend(self):
        self.assertEqual(previous_weekday(date(2026, 12, 21)), date(2026, 12, 18))  # 월 → 금
        self.assertEqual(previous_weekday(date(2026, 12, 19)), date(2026, 12, 18))  # 토 → 금
        self.assertEqual(previous_weekday(date(2026, 12, 17)), date(2026, 12, 16))

    def test_uses_store_until_more_than_one_weekday_missed(self):
        friday_afternoon = datetime(2026, 12, 18, 4, 30, tzinfo=timezone.utc)  # 한국 13:30
        self.assertTrue(fresh(friday_afternoon, date(2026, 12, 21)))  # 월요일 오전 실행 전
        self.assertTrue(fresh(friday_afternoon, date(2026, 12, 19)))
        self.assertFalse(fresh(friday_afternoon, date(2026, 12, 22)))  # 월요일 실행도 실패
        self.assertFalse(fresh(None, date(2026, 12, 21)))

    def test_seoul_date_is_used_for_late_utc_times(self):
        # UTC 12/17 16:00 = 한국 12/18 01:00
        self.assertTrue(fresh(datetime(2026, 12, 17, 16, 0, tzinfo=timezone.utc), date(2026, 12, 21)))


class RegionTests(TestCase):
    def test_keeps_only_chosen_region(self):
        trimmed = in_regions(notice("서울특별시", "경기도"), ["경기"])
        self.assertEqual([l["province"] for l in trimmed["locations"]], ["경기도"])
        self.assertEqual(trimmed["region"], "경기도")
        self.assertEqual([r["local_government"] for r in trimmed["rows"]], ["경기도", ""])

    def test_drops_notice_outside_regions_and_keeps_unknown(self):
        self.assertIsNone(in_regions(notice("서울특별시"), ["경기"]))
        whole = notice("서울특별시", "경기도")
        self.assertIs(in_regions(whole, ["서울", "경기"]), whole)
        self.assertIsNotNone(in_regions(notice(""), ["경기"]))


class StoredListingTests(TestCase):
    def test_returns_listings_with_sync_time(self):
        finished = datetime(2026, 12, 18, 0, 20, tzinfo=timezone.utc)
        store = FakeStore(finished, [notice("서울특별시"), dict(notice("경기도"), notice_id="LH:2")])
        listings, when = stored_listings(store, ["서울"], date(2026, 12, 18))
        self.assertEqual(([n["notice_id"] for n in listings], when), (["LH:1"], finished))

    def test_none_when_stale_or_empty(self):
        old = datetime(2026, 12, 10, 0, 20, tzinfo=timezone.utc)
        self.assertIsNone(stored_listings(FakeStore(old, [notice("서울특별시")]), ["서울"], date(2026, 12, 18)))
        now = datetime(2026, 12, 18, 0, 20, tzinfo=timezone.utc)
        self.assertIsNone(stored_listings(FakeStore(now, [notice("경기도")]), ["서울"], date(2026, 12, 18)))

    def test_reading_listings_does_not_load_embedding_model(self):
        store = PgStore(url="postgresql://example.invalid/db")
        self.assertIsNone(store._embedding)
