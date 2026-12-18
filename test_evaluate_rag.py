from unittest import TestCase, mock

import evaluate_rag
from evaluate_rag import METRICS, averages, evaluate_golden, report
from notice_rag import NO_ANSWER, answer


def fake_search(question, k, notice_id=None, store=None):
    return [dict(notice_id=notice_id, chunk_id=7, path="2. 입주자격 > 소득 기준", page_start=3, similarity=0.61,
                 text="2순위 | 1인 | 4,576,036원")][:k]


class FakeChat:
    def __init__(self):
        self.messages = None

    def __call__(self, messages, model=None, **settings):
        self.messages = messages
        return {"choices": [{"message": {"content": " 4,576,036원 이하입니다. "}}]}


class RagTests(TestCase):
    def test_answers_from_retrieved_chunks_only(self):
        chat = FakeChat()
        reply = answer("2순위 1인 소득 기준은?", notice_id="A", search=fake_search, chat=chat)
        self.assertEqual(reply["answer"], "4,576,036원 이하입니다.")
        self.assertEqual(reply["contexts"], ["2순위 | 1인 | 4,576,036원"])
        self.assertEqual(reply["sources"][0]["chunk_id"], 7)
        self.assertIn("[근거 1]\n2순위 | 1인 | 4,576,036원", chat.messages[-1]["content"])
        self.assertIn("근거", chat.messages[0]["content"])

    def test_no_chunks_means_no_answer_without_calling_solar(self):
        chat = FakeChat()
        reply = answer("질문", search=lambda *a, **kw: [], chat=chat)
        self.assertEqual(reply["answer"], NO_ANSWER)
        self.assertIsNone(chat.messages)


class FakeMetric:
    def __init__(self, score, fail=False):
        self.score_value, self.fail = score, fail

    def measure(self, case):
        if self.fail:
            raise ValueError("심판 응답을 읽지 못함")
        self.case, self.score, self.success, self.reason = case, self.score_value, self.score_value >= 0.5, "근거와 맞음"


GOLDEN = dict(question_type="금액·수치", input="2순위 1인 소득 기준은?", expected_output="4,576,036원입니다.",
              notice_id="A", context=["원문"], answerable=True)


def rag(question, notice_id):
    return dict(answer="4,576,036원 이하입니다.", contexts=["근거 글"], sources=[dict(chunk_id=7, path="경로", similarity=0.6)])


class EvaluateRagTests(TestCase):
    def run_one(self, **scores):
        metrics = {name: FakeMetric(scores.get(name, 0.8)) for name in METRICS}
        if "broken" in scores:
            metrics[scores["broken"]] = FakeMetric(0, fail=True)
        with mock.patch.object(evaluate_rag, "make_metrics", return_value=metrics):
            return evaluate_golden(GOLDEN, rag, model=None), metrics

    def test_six_scores_reasons_and_test_case(self):
        result, metrics = self.run_one(context_recall=0.25)
        self.assertEqual(set(result["scores"]), set(METRICS))
        self.assertEqual(result["scores"]["context_recall"], dict(score=0.25, passed=False, reason="근거와 맞음"))
        case = metrics["faithfulness"].case
        self.assertEqual((case.actual_output, case.retrieval_context, case.expected_output),
                         ("4,576,036원 이하입니다.", ["근거 글"], "4,576,036원입니다."))

    def test_failed_metric_is_kept_out_of_average(self):
        first, _ = self.run_one(broken="faithfulness")
        second, _ = self.run_one(faithfulness=0.6, answer_relevancy=0.4)
        self.assertIsNone(first["scores"]["faithfulness"]["score"])
        self.assertIn("측정 실패", first["scores"]["faithfulness"]["reason"])
        means = averages([first, second])
        self.assertEqual(means["faithfulness"], dict(mean=0.6, n=1, passed=1))
        self.assertEqual(means["answer_relevancy"], dict(mean=0.6, n=2, passed=1))
        text = report([first, second], "심판")
        self.assertIn("| 충실도 | Faithfulness | 0.6 | 1/2 |", text)
        self.assertIn("- **충실도 -**: 측정 실패", text)


class OptionTests(TestCase):
    def test_saved_answer_replaces_rag_answer(self):
        metrics = {name: FakeMetric(0.9) for name in METRICS}
        with mock.patch.object(evaluate_rag, "make_metrics", return_value=metrics):
            result = evaluate_golden(GOLDEN, rag, model=None, saved_answer="저장된 답")
        self.assertEqual(result["answer"], "저장된 답")
        self.assertEqual(metrics["faithfulness"].case.actual_output, "저장된 답")
        self.assertEqual(result["contexts"], ["근거 글"])

    def test_other_judge_writes_separate_files(self):
        from evaluate_rag import REPORT, RESULT_PATH, output_paths
        self.assertEqual(output_paths("solar-mini-4-5"), (RESULT_PATH, REPORT))
        self.assertEqual(output_paths("jev", "hybrid")[0].name, "rag_eval_jev_hybrid.json")
        self.assertEqual(output_paths("solar-pro-4", "rerank")[0].name, "rag_eval_solar-pro-4_rerank.json")
        self.assertEqual(output_paths("solar-mini-4-5", "hybrid")[1].name, "rag-evaluation-hybrid.md")
        result, report_path = output_paths("solar-pro-4")
        self.assertEqual((result.name, report_path.name), ("rag_eval_solar-pro-4.json", "rag-evaluation-solar-pro-4.md"))


class JevModeTests(TestCase):
    def test_jev_metrics_use_system_one_for_all_six(self):
        from deepeval.models import DeepEvalBaseSystemOneModel
        from evaluate_rag import jev_metrics

        class FakeJev(DeepEvalBaseSystemOneModel):
            def load_model(self):
                return self
            def decide(self, state, questions):
                raise AssertionError("시험에서는 부르지 않음")
            async def a_decide(self, state, questions):
                raise AssertionError
            def get_model_name(self):
                return "jev"

        metrics = jev_metrics(FakeJev("jev"))
        self.assertEqual(set(metrics), set(METRICS))
        self.assertEqual(type(metrics["answer_correctness"]).__name__, "JevEval")

    def test_jev_report_says_method_and_names_jeveval(self):
        result, _ = EvaluateRagTests().run_one()
        text = report([result], "jev (TypeSafe AI)", method="jev")
        self.assertIn("평가 방식: Jev(System One)", text)
        self.assertIn("JevEval(답 정확도)", text)
        self.assertIn("견주지 않는다", text)


class DefaultSearchTests(TestCase):
    def test_answer_uses_reranked_search_by_default(self):
        from unittest.mock import patch
        found = [dict(text="근거", notice_id="A", chunk_id=1, path="p", page_start=1, similarity=0.5,
                      rerank_score=0.9, search_rank=3)]
        chat = lambda messages, **settings: {"choices": [{"message": {"content": "답"}}]}
        with patch("notice_rerank.reranked_search", return_value=found) as search:
            reply = answer("질문", notice_id="A", chat=chat)
        search.assert_called_once()
        self.assertEqual(reply["sources"][0]["rerank_score"], 0.9)
        self.assertEqual(reply["sources"][0]["search_rank"], 3)


class PromptAndRepeatTests(TestCase):
    def test_prompt_v2_is_sent(self):
        from notice_rag import SYSTEM, SYSTEM_V2
        chat = FakeChat()
        answer("질문", search=fake_search, chat=chat, prompt="v2")
        self.assertEqual(chat.messages[0]["content"], SYSTEM_V2)
        answer("질문", search=fake_search, chat=chat)
        self.assertEqual(chat.messages[0]["content"], SYSTEM)

    def test_answer_metrics_only_copies_context_scores_and_averages_repeats(self):
        scores = iter([0.6, 1.0])
        made = []

        def metrics(model, jev=None):
            made.append(1)
            value = next(scores)
            return {name: FakeMetric(value) for name in METRICS}

        copied = {name: dict(score=0.3, passed=False, reason="이전") for name in METRICS}
        with mock.patch.object(evaluate_rag, "make_metrics", metrics):
            result = evaluate_golden(GOLDEN, rag, model=None, only=evaluate_rag.ANSWER_METRICS, copied=copied, repeat=2)
        self.assertEqual(len(made), 2)
        self.assertEqual(result["scores"]["answer_correctness"]["score"], 0.8)
        self.assertEqual(result["scores"]["answer_correctness"]["runs"], [0.6, 1.0])
        self.assertEqual(result["scores"]["context_recall"]["score"], 0.3)
        self.assertTrue(result["scores"]["context_recall"]["copied"])

    def test_prompt_suffix_in_output_paths(self):
        from evaluate_rag import output_paths
        self.assertEqual(output_paths("jev", "rerank", "v2")[0].name, "rag_eval_jev_rerank_v2.json")
        self.assertEqual(output_paths("jev", "semantic", "v2")[0].name, "rag_eval_jev_v2.json")


class FactCheckTests(TestCase):
    def test_ignores_spaces_commas_and_accepts_alternatives(self):
        from evaluate_prompt import fact_check
        found, missing = fact_check("1인 가구 4317797원, 73.5% 초과~75% 이하 10%",
                                    ["4,317,797", "73.5% 초과 75% 이하", "판단할 수 없|확인할 수 없", "50% 이하"])
        self.assertEqual(found, ["4,317,797", "73.5% 초과 75% 이하"])
        self.assertEqual(missing, ["판단할 수 없|확인할 수 없", "50% 이하"])

    def test_summary_recall(self):
        from evaluate_prompt import summarize
        results = [dict(input="q", answer="가 나", scores={n: dict(score=0.5) for n in METRICS})]
        row = summarize(results, {"q": ["가", "다"]})
        self.assertEqual(row["fact_recall"], 0.5)
        self.assertEqual(row["missing"], [["다"]])
        self.assertEqual(row["length"], 3)

    def test_v3_prompt_has_footnote_and_length_rules(self):
        from notice_rag import PROMPTS
        self.assertIn("주석", PROMPTS["v3"])
        self.assertIn("400자", PROMPTS["v3"])

    def test_v4_prompt_fixes_documents_and_no_answer_wording(self):
        from notice_rag import PROMPTS
        self.assertIn("질문한 경우", PROMPTS["v4"])
        self.assertIn("주신 정보만으로는 판단할 수 없습니다.", PROMPTS["v4"])
        self.assertIn("억지로 줄이지 않습니다", PROMPTS["v4"])

    def test_v5b_repeats_principle_after_question(self):
        from notice_rag import SYSTEM_V5
        chat = FakeChat()
        answer("질문", search=fake_search, chat=chat, prompt="v5b")
        self.assertEqual(chat.messages[0]["content"], SYSTEM_V5)
        self.assertTrue(chat.messages[-1]["content"].endswith("위 질문이 묻는 것에만 답하세요."))
        answer("질문", search=fake_search, chat=chat, prompt="v5")
        self.assertNotIn("묻는 것에만 답하세요", chat.messages[-1]["content"])

    def test_v6_changes_only_two_sentences_of_v5(self):
        from notice_rag import SYSTEM_V5, SYSTEM_V6
        self.assertIn("※·* 주석", SYSTEM_V6)
        self.assertIn("맞춰 볼 수 없을 때만", SYSTEM_V6)
        self.assertEqual(len(SYSTEM_V5.splitlines()), len(SYSTEM_V6.splitlines()))
