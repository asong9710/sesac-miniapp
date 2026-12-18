from unittest import TestCase

from evaluate_quote_source import app_prompt, fact_coverage, quotes_for, search_source


class QuoteSourceTests(TestCase):
    def test_search_source_groups_chunks_by_page_and_hides_phone(self):
        def search(query, k, notice_id=None, store=None):
            return [dict(text="소득 기준 100% 이하", page_start=3), dict(text="문의 02-123-4567", page_start=3),
                    dict(text="무주택세대구성원", page_start=1)][:k]
        source = search_source(10, "A", None, search, k=3)
        self.assertEqual(source, {"3": "소득 기준 100% 이하\n문의 [생략]", "1": "무주택세대구성원"})

    def test_fact_coverage_ignores_spacing_and_accepts_alternatives(self):
        found, missing = fact_coverage({"2": "(1인) 4317797원 수급자증명서"}, ["4,317,797", "수급자 증명서|수급자증명서", "20%p"])
        self.assertEqual(found, ["4,317,797", "수급자 증명서|수급자증명서"])
        self.assertEqual(missing, ["20%p"])

    def test_quotes_keep_only_text_in_source(self):
        def chat(messages, **settings):
            content = '{"items":[{"page":2,"quote":"월평균소득 100% 이하인 자"},{"page":2,"quote":"원문에 없는 지어낸 문장"}]}'
            return {"choices": [{"message": {"content": content}}]}
        self.assertEqual(quotes_for({"2": "본인과 부모의 월평균소득 100% 이하인 자"}, "p", chat), ["월평균소득 100% 이하인 자"])

    def test_reads_app_prompt_without_running_app(self):
        self.assertIn("인용", app_prompt())
