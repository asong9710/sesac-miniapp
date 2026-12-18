import json
import tempfile
from unittest import TestCase

# notice_golden 을 deepeval 보다 먼저 불러와야 deepeval 이 .env 를 스스로 읽지 않습니다(다른 테스트에 키가 새지 않게).
from notice_golden import (SolarModel, answerable, build_goldens, load_goldens, pick_contexts, reviewed_count,
                           save_goldens)

from deepeval.synthesizer.schema import InputFeedback
from langchain_core.documents import Document


def doc(notice, n, kind, path, text):
    return Document(page_content=f"{path}\n{text}", metadata=dict(
        notice_id=notice, title=f"{notice} 공고", chunk_id=n, kind=kind, path=path, page_start=n, page_end=n,
        source_url=f"https://example.test/{notice}.pdf#page={n}"))


DOCS = [doc("A", 1, "table", "3. 신청자격 > 3-1. 청년 > 소득·자산 기준", "2순위 | 1인 | 4,576,036원 | 100%"),
        doc("A", 2, "table", "3. 신청자격 > 3-1. 청년 > 자산 기준", "3순위 | 총자산 | 251,000,000원"),
        doc("A", 3, "text", "4. 공급일정 > 청약 접수", "청약 접수 2027.01.05. ~ 01.07. 당첨자 발표 02.10."),
        doc("A", 4, "text", "5. 제출서류", "주민등록표등본, 가족관계증명서를 제출합니다."),
        doc("B", 1, "table", "3. 신청자격 > 3-2. 신혼부부 > 소득 기준", "2인 | 6,452,897원 | 110%"),
        doc("B", 2, "text", "1. 공급안내", "단지 위치와 주택형을 안내합니다.")]


class FakeChat:
    """프롬프트에 붙은 스키마 이름을 보고 그 모양의 JSON 을 돌려주는 가짜 Solar 입니다."""

    def __init__(self, broken=0, answer="월평균소득 4,576,036원 이하(100%)입니다."):
        self.calls, self.broken, self.answer = 0, broken, answer

    def __call__(self, messages, model=None, **settings):
        self.calls += 1
        prompt = messages[-1]["content"]
        if self.broken:
            self.broken -= 1
            content = "JSON 을 못 만들었어요"
        elif '"title": "SyntheticDataList"' in prompt:
            content = '```json\n{"data": [{"input": "2순위 1인 가구 소득 기준은 얼마인가요?"}]}\n```'
        elif '"title": "InputFeedback"' in prompt:
            content = '{"score": 0.9, "feedback": "명확합니다"}'
        elif '"title": "SyntheticData"' in prompt:
            content = '{"input": "2순위 1인 가구의 월평균소득 기준은 얼마인가요?"}'
        elif '"title": "Response"' in prompt:
            content = json.dumps({"response": self.answer}, ensure_ascii=False)
        else:
            content = "평문 답"
        return {"choices": [{"message": {"content": content}}]}


class PickTests(TestCase):
    def test_types_pick_matching_chunks(self):
        money = pick_contexts(DOCS, "금액·수치", 10)
        self.assertEqual({(g[0].metadata["notice_id"], g[0].metadata["chunk_id"]) for _, g in money},
                         {("A", 1), ("A", 2), ("B", 1)})
        self.assertEqual([g[0].metadata["chunk_id"] for _, g in pick_contexts(DOCS, "제출서류", 5)], [4])
        self.assertEqual([g[0].metadata["chunk_id"] for _, g in pick_contexts(DOCS, "일정·절차", 5)], [3])
        # 글에 '자격'이 없어도 제목 경로로 고르고, 경로가 안 맞는 공급안내 청크는 어느 유형에도 들지 않습니다.
        self.assertEqual({g[0].metadata["chunk_id"] for _, g in pick_contexts(DOCS, "자격 조건", 5)}, {1, 2})
        everything = {(g[0].metadata["notice_id"], g[0].metadata["chunk_id"])
                      for t in ("금액·수치", "자격 조건", "일정·절차", "제출서류") for _, g in pick_contexts(DOCS, t, 9)}
        self.assertNotIn(("B", 2), everything)

    def test_notices_take_turns_and_seed_repeats(self):
        first_two = [g[0].metadata["notice_id"] for _, g in pick_contexts(DOCS, "금액·수치", 2)]
        self.assertEqual(sorted(first_two), ["A", "B"])
        self.assertEqual(pick_contexts(DOCS, "금액·수치", 3, seed=7), pick_contexts(DOCS, "금액·수치", 3, seed=7))

    def test_compare_pairs_two_chunks_of_one_section(self):
        [(context, group)] = pick_contexts(DOCS, "비교", 5)
        self.assertEqual([d.metadata["chunk_id"] for d in group], [1, 2])
        self.assertEqual(len(context), 2)


class SolarModelTests(TestCase):
    def test_schema_answer_is_parsed_and_retried(self):
        chat = FakeChat(broken=1)
        result = SolarModel(chat=chat).generate('"title": "InputFeedback"', schema=InputFeedback)
        self.assertEqual((result.score, chat.calls), (0.9, 2))

    def test_gives_up_after_retries(self):
        with self.assertRaises(ValueError):
            SolarModel(chat=FakeChat(broken=5), retries=1).generate("질문", schema=InputFeedback)


class BuildTests(TestCase):
    def test_goldens_per_type_with_sources_and_round_trip(self):
        model = SolarModel(chat=FakeChat())
        records = build_goldens(DOCS, per_type=1, types=["금액·수치", "비교"], model=model)
        self.assertEqual([r["question_type"] for r in records], ["금액·수치", "비교"])
        money, compare = records
        self.assertTrue(money["input"].endswith("?"))
        self.assertIn("4,576,036원", money["expected_output"])
        self.assertEqual(compare["chunk_ids"], [1, 2])
        self.assertEqual(compare["context"], [DOCS[0].page_content, DOCS[1].page_content])
        self.assertEqual(money["evolutions"], ["Concretizing"])
        with tempfile.TemporaryDirectory() as folder:
            path = save_goldens(records, f"{folder}/g.json")
            goldens = load_goldens(path, question_type="비교")
            self.assertEqual(len(goldens), 1)
            self.assertEqual(goldens[0].additional_metadata["chunk_ids"], [1, 2])
            self.assertEqual(goldens[0].expected_output, compare["expected_output"])
            self.assertEqual(goldens[0].additional_metadata["review"], "검토 전")
            self.assertTrue(goldens[0].additional_metadata["answerable"])

    def test_unanswerable_goldens_are_kept_and_marked(self):
        model = SolarModel(chat=FakeChat(answer="공고문에는 해당 기준이 제시되어 있지 않습니다."))
        [record] = build_goldens(DOCS, per_type=1, types=["금액·수치"], model=model)
        self.assertFalse(record["answerable"])
        self.assertTrue(answerable(dict(expected_output="4,576,036원 이하입니다.")))
        self.assertFalse(answerable(dict(expected_output="주어진 내용만으로는 알 수 없습니다.")))
        self.assertFalse(answerable(dict(expected_output="공고문에는 변경 신청 서류에 대한 내용이 없습니다.")))

    def test_reviewed_goldens_are_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(reviewed_count(f"{folder}/none.json"), 0)
            path = save_goldens([dict(review="검토 전"), dict(review="고침"), dict(review="맞음")], f"{folder}/g.json")
            self.assertEqual(reviewed_count(path), 2)


class StructuredOutputTests(TestCase):
    def test_schema_is_sent_as_response_format(self):
        chat = FakeChat()
        sent = []
        def recording(messages, **settings):
            sent.append(settings)
            return chat(messages, **settings)
        SolarModel(chat=recording).generate('"title": "InputFeedback"', schema=InputFeedback)
        self.assertEqual(sent[0]["response_format"]["json_schema"]["name"], "InputFeedback")

    def test_rejected_schema_falls_back_to_prompt(self):
        import requests
        chat = FakeChat()
        def picky(messages, **settings):
            if "response_format" in settings:
                response = requests.Response()
                response.status_code = 400
                raise requests.HTTPError(response=response)
            return chat(messages, **settings)
        model = SolarModel(chat=picky)
        self.assertEqual(model.generate('"title": "InputFeedback"', schema=InputFeedback).score, 0.9)
        self.assertEqual(model.fallbacks, 1)
        # 다음 호출은 다시 구조화 출력을 먼저 시도합니다(거절을 기억하지 않음).
        model.generate('"title": "InputFeedback"', schema=InputFeedback)
        self.assertEqual(model.fallbacks, 2)


class ReasonAlwaysTests(TestCase):
    def test_reason_is_required_and_asked_for_verdict_schemas(self):
        from deepeval.metrics.answer_relevancy.schema import Verdicts
        from notice_golden import _reason_required
        schema = Verdicts.model_json_schema()
        sent = _reason_required(schema)
        self.assertIn("reason", sent["$defs"]["AnswerRelevancyVerdict"]["required"])
        self.assertNotIn("reason", schema["$defs"]["AnswerRelevancyVerdict"]["required"])  # 원본은 그대로
        seen = []
        def chat(messages, **settings):
            seen.append((messages[-1]["content"], settings))
            return {"choices": [{"message": {"content": '{"verdicts": [{"verdict": "yes", "reason": "관련 있음"}]}'}}]}
        result = SolarModel(chat=chat).generate("판정", schema=Verdicts)
        self.assertEqual(result.verdicts[0].verdict, "yes")
        self.assertIn("'yes' 여도", seen[0][0])
        self.assertIn("reason", seen[0][1]["response_format"]["json_schema"]["schema"]["$defs"]["AnswerRelevancyVerdict"]["required"])
