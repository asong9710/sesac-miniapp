"""동기화 때 공고 주소별 입지를 미리 만들고, 카드가 저장된 값을 읽는 동작을 검사합니다."""
from datetime import date, datetime, timezone
from unittest import TestCase

from notice_areas import notice_address, refresh_areas

NOW = date(2026, 12, 20)


class FakeStore:
    def __init__(self, times=None):
        self.times, self.saved, self.kept = dict(times or {}), {}, None

    def area_times(self):
        return self.times

    def save_area(self, address, area):
        self.saved[address] = area

    def keep_areas(self, addresses):
        self.kept = set(addresses)


def notice(address, source="마이홈", extra=()):
    return dict(terms_source=source, rows=[dict(address=address), *[dict(address=a) for a in extra]])


class NoticeAreaTests(TestCase):
    def test_only_single_real_address_gets_an_area(self):
        self.assertEqual(notice_address(notice("경기도 하남시 신우실로 15(감일동)")), "경기도 하남시 신우실로 15")
        self.assertEqual(notice_address(notice("확인 필요")), "")
        self.assertEqual(notice_address(notice("서울 어딘가 1", source="전세임대")), "")
        self.assertEqual(notice_address(notice("A로 1", extra=["B로 2"])), "")

    def test_refresh_builds_missing_or_old_and_drops_gone(self):
        old = datetime(2026, 10, 1, tzinfo=timezone.utc)
        fresh = datetime(2026, 12, 18, tzinfo=timezone.utc)
        store = FakeStore({"A로 1": fresh, "B로 2": old, "사라진 주소": fresh})
        built = []
        made, failed = refresh_areas(store, [notice("A로 1"), notice("B로 2"), notice("C로 3")], NOW,
                                     build=lambda a: built.append(a) or (None if a == "C로 3" else dict(analysis=["평", True])))
        self.assertEqual(built, ["B로 2", "C로 3"])  # 이틀 전에 만든 A로 1 은 다시 조회하지 않아요.
        self.assertEqual((made, failed), (1, 1))
        self.assertEqual(set(store.saved), {"B로 2"})
        self.assertEqual(store.kept, {"A로 1", "B로 2", "C로 3"})

    def test_sync_skips_areas_without_kakao_key(self):
        import os
        from unittest import mock
        from notice_sync import areas
        result = {}
        with mock.patch.dict(os.environ, {}, clear=True):
            areas(FakeStore(), NOW, result)
        self.assertEqual(result["areas"], "카카오 키 없음")


class VerdictTests(TestCase):
    def test_split_and_rule_verdict(self):
        from neighborhood_view import rule_verdict, split_verdict
        self.assertEqual(split_verdict("고민 필요 · 철길 옆이라 밤에 시끄러울 수 있어요"), ("고민 필요", "철길 옆이라 밤에 시끄러울 수 있어요"))
        self.assertEqual(split_verdict("추천: 생활이 편해요"), ("추천", "생활이 편해요"))
        self.assertEqual(split_verdict("생활이 편해요"), ("", "생활이 편해요"))
        self.assertEqual(rule_verdict([("생활 편의", "좋음", 0), ("소음", "주의", 2)]), "고민 필요")
        self.assertEqual(rule_verdict([("생활 편의", "좋음", 0), ("소음", "적음", 0)]), "추천")
        self.assertEqual(rule_verdict([("생활 편의", "보통", 1)]), "무난")

    def test_ai_reply_without_verdict_gets_rule_verdict(self):
        import os
        from unittest import mock
        import neighborhood_view as nv
        result = dict(nearby={"편의점": [dict(name="편의점", meters=60)]}, air={})
        reply = {"choices": [{"message": {"content": "걸어서 장 보기 편해요"}}]}
        with mock.patch.dict(os.environ, {"UPSTAGE_API_KEY": "시험"}), mock.patch.object(nv, "chat", return_value=reply):
            text, ai = nv.area_comment(result)
        self.assertTrue(ai)
        self.assertIn(nv.split_verdict(text)[0], nv.VERDICTS)
        self.assertTrue(text.endswith("걸어서 장 보기 편해요"))


class PersonalCommentTests(TestCase):
    def test_household_opinion_is_made_once_per_household(self):
        import os
        from unittest import mock
        import neighborhood_view as nv
        result = dict(nearby={"학교": [dict(name="학교", meters=200)], "공원": [dict(name="공원", meters=300)]}, air={})
        reply = {"choices": [{"message": {"content": "아이가 있는 집이라면 학교·공원이 가까워 잘 맞아요"}}]}
        with mock.patch.dict(os.environ, {"UPSTAGE_API_KEY": "시험"}), mock.patch.object(nv, "chat", return_value=reply) as chat:
            first = nv.personal_comment(result, "가구원 3인, 미성년 자녀 1명")
            again = nv.personal_comment(result, "가구원 3인, 미성년 자녀 1명")
        self.assertEqual(first, again)
        self.assertEqual(chat.call_count, 1)
        sent = chat.call_args.args[0][1]["content"]
        self.assertIn("가구 조건: 가구원 3인, 미성년 자녀 1명", sent)
        # 가구를 고르지 않으면 이 집의 강점을 따로 한 번 만들어요(가구 조건은 보내지 않음).
        with mock.patch.dict(os.environ, {"UPSTAGE_API_KEY": "시험"}), mock.patch.object(nv, "chat", return_value=reply) as chat:
            strength = nv.personal_comment(result, "")
        self.assertTrue(strength)
        self.assertNotIn("가구 조건", chat.call_args.args[0][1]["content"])
        self.assertIn("강점", chat.call_args.args[0][0]["content"])

    def test_household_text_uses_only_chosen_categories(self):
        from types import SimpleNamespace
        from test_match_presentation import MatchPresentationTests
        MatchPresentationTests.setUpClass()
        scope = MatchPresentationTests.scope
        class S(dict):
            __getattr__ = dict.get
        scope["state"] = S(household_choice="2인", marriage_choice="7년 이내", children_choice="없음",
                           newborn_check=True, birth="1997-03-15", income_range="월 250만 원 이하")
        text = scope["household_text"]()
        self.assertEqual(text, "가구원 2인, 혼인 7년 이내, 미성년 자녀 없음, 2년 안 출생·임신 자녀 있음")
        self.assertNotIn("1997", text)


class AgeBandTests(TestCase):
    def test_age_band_from_birth_only(self):
        from test_match_presentation import MatchPresentationTests
        MatchPresentationTests.setUpClass()
        scope = MatchPresentationTests.scope
        class S(dict):
            __getattr__ = dict.get
        scope["state"] = S(birth=date(1997, 3, 15))
        with __import__("unittest").mock.patch.dict(scope, today=lambda: date(2026, 12, 20)):
            self.assertEqual(scope["age_band"](), "20대")
        scope["state"] = S()
        self.assertEqual(scope["age_band"](), "")
