"""공고 Document 에서 질문 유형별로 한국어 질문과 정답 답변 골든셋을 DeepEval 로 만듭니다.

흐름
1. Document(notice_store.chunks_to_documents 나 Chroma 에서 꺼낸 것)를 질문 유형마다 고릅니다.
   유형마다 맞는 청크(제목 경로·글·청크 종류)를 정해 두고, 비교 유형은 같은 절의 청크 두 개를 묶습니다.
2. DeepEval Synthesizer.generate_goldens_from_contexts 로 질문(input)과 정답(expected_output)을 만듭니다.
   유형마다 질문 진화(Evolution)와 한국어 지시(StylingConfig)를 다르게 줍니다.
3. 골든마다 질문 유형·공고·청크 번호·쪽을 붙여 JSON 으로 저장합니다.

모델 호출은 AGENTS.md 규칙대로 solar.py 의 chat 함수를 씁니다(SolarModel). DeepEval 사용 통계 전송은 끕니다.
실행: uv run python notice_golden.py --per-type 2
"""
import argparse
import asyncio
import json
import os
import random
import re
from pathlib import Path

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")
# deepeval 은 import 할 때 .env 를 스스로 읽어 환경 변수에 넣습니다. 그러면 이 모듈을 불러온 테스트나 앱에도 키가 퍼지므로 끄고,
# 필요한 곳(main)에서만 .env 를 읽습니다.
os.environ.setdefault("DEEPEVAL_DISABLE_DOTENV", "1")

from deepeval.dataset import Golden  # noqa: E402
from deepeval.models import DeepEvalBaseLLM  # noqa: E402
from deepeval.synthesizer import Evolution, Synthesizer  # noqa: E402
from deepeval.synthesizer.config import EvolutionConfig, FiltrationConfig, StylingConfig  # noqa: E402

import requests  # noqa: E402

import solar  # noqa: E402

ROOT = Path(__file__).resolve().parent
GOLDEN_PATH = ROOT / "data" / "goldens" / "notice_goldens.json"

SCENARIO = "서울·경기에서 공공임대주택을 알아보는 1인 가구가 공고문 내용을 묻습니다."
KOREAN = "질문은 공고문을 처음 읽는 신청자가 쓰듯 자연스러운 한국어 한 문장으로 씁니다."
ANSWER = ("정답은 주어진 공고문 내용만으로 한국어 1~3문장으로 씁니다. 금액·비율·날짜·쪽 번호는 원문 표기 그대로 옮기고, "
          "공고문에 없는 내용은 지어내지 않습니다.")

# 질문 유형: 무엇을 묻는지(task), 어떤 청크에서 묻는지(path·text·kind), 질문을 어떻게 키울지(evolutions)를 정합니다.
# path 는 청크의 제목 경로에서, text 는 청크 글에서 찾는 정규식입니다. 글에만 낱말이 스친 청크를 고르면
# "공고문에 없다"는 답이 나오므로 제목 경로를 먼저 봅니다. kind 를 주면 그 종류 청크만, pair=True 면 같은 절 청크 두 개를 묶습니다.
QUESTION_TYPES = {
    "금액·수치": dict(
        task="소득·자산·자동차가액 상한, 임대료·보증금처럼 공고문에 적힌 숫자 하나를 정확히 묻는 질문을 만듭니다.",
        input_format="청크에 실제로 나오는 대상(순위·계층·가구원 수·주택형)을 밝히고 금액이나 비율 하나를 묻는 질문. 청크에서 어느 행·열의 값인지 분명한 것만 묻습니다",
        expected_output_format="금액이나 비율을 원문 표기 그대로 먼저 쓰고, 대상과 기준(예: 도시근로자 월평균소득 100%)을 덧붙인 답",
        path=r"소득|자산|임대|보증금|기준", text=r"\d[\d,]{3,}\s*원", kind="table",
        evolutions={Evolution.CONCRETIZING: 1.0}),
    "자격 조건": dict(
        task="누가 신청할 수 있는지, 무주택·나이·혼인·거주지 같은 신청 자격 조건을 묻는 질문을 만듭니다.",
        input_format="청크에 적힌 자격 조건 하나를 신청자 상황(나이·혼인·주택 소유·거주지 등)으로 바꿔 신청할 수 있는지 묻는 질문",
        expected_output_format="신청할 수 있는지(가능/불가/조건부)를 먼저 말하고, 근거가 된 공고문 조건을 덧붙인 답",
        path=r"신청자격|입주자격|자격|무주택", text=None, kind=None,
        evolutions={Evolution.HYPOTHETICAL: 0.5, Evolution.CONSTRAINED: 0.5}),
    "일정·절차": dict(
        task="청약 접수, 서류 제출, 당첨자 발표, 계약 같은 일정과 신청 절차를 묻는 질문을 만듭니다.",
        input_format="청크에 적힌 일정이나 절차 하나의 날짜·시간·방법을 묻는 질문",
        expected_output_format="날짜·시간·장소나 방법을 원문 그대로 쓴 답",
        path=r"일정|접수|발표|계약|절차|신청방법|청약", text=r"\d{4}\.\s*\d{1,2}\.|\d{1,2}\.\s*\d{1,2}\.\s*\(", kind=None,
        evolutions={Evolution.CONCRETIZING: 0.5, Evolution.IN_BREADTH: 0.5}),
    "제출서류": dict(
        task="신청자나 서류제출 대상자가 내야 하는 서류와 발급처, 제출 방법을 묻는 질문을 만듭니다.",
        input_format="청크에 나오는 대상과 제출 서류를 짝지어, 그 대상이 내야 하는 서류를 묻는 질문",
        expected_output_format="서류 이름을 나열하고 필요한 경우 발급처나 제출 시기를 덧붙인 답",
        path=r"서류", text=r"증명서|등본|확인서|서류", kind=None,
        evolutions={Evolution.CONSTRAINED: 1.0}),
    "비교": dict(
        task="두 공급 대상·순위·계층의 기준이나 조건이 어떻게 다른지 비교하는 질문을 만듭니다.",
        input_format="두 청크에 각각 나오는 대상이나 기준 두 가지를 함께 묻고 차이를 묻는 질문",
        expected_output_format="두 대상의 기준을 각각 밝히고 차이를 한 문장으로 정리한 답",
        path=r"자격|소득|자산|기준|순위|계층", text=r"\d[\d,]{3,}\s*원|\d+\s*%", kind=None, pair=True,
        evolutions={Evolution.COMPARATIVE: 1.0}),
}


REASON_ALWAYS = " reason 칸이 있는 항목은 verdict 가 'yes' 여도 모두 한국어 reason 을 한 문장씩 씁니다."


def _has_reason(schema):
    """스키마 안 어느 객체에든 reason 칸이 있는지."""
    return any("reason" in d.get("properties", {}) for d in [schema, *schema.get("$defs", {}).values()])


def _reason_required(schema):
    """구조화 출력에 보낼 스키마: reason 칸이 있는 객체는 reason 을 꼭 채우게 합니다(원본 스키마는 그대로 둠)."""
    schema = json.loads(json.dumps(schema))
    for d in [schema, *schema.get("$defs", {}).values()]:
        if "reason" in d.get("properties", {}):
            d["required"] = sorted(set(d.get("required", [])) | {"reason"})
    return schema


class SolarModel(DeepEvalBaseLLM):
    """DeepEval 이 Solar 를 쓰도록 solar.chat 을 감쌉니다.

    DeepEval 은 generate(prompt, schema=...) 로 JSON 모양(pydantic 모델)을 요구합니다.
    프롬프트 뒤에 JSON 스키마를 붙여 보내고, 받은 글에서 JSON 을 꺼내 스키마로 검사해 돌려줍니다.
    """
    SYSTEM = ("당신은 한국 공공임대주택 공고문으로 평가 데이터를 만드는 도우미입니다. "
              "질문, 답, 피드백 같은 자연어 값은 모두 한국어로 씁니다. JSON 을 요구받으면 JSON 만 출력하고, "
              "키 이름은 지시받은 영어 그대로 둡니다.")

    def __init__(self, model="solar-mini-4-5", chat=None, retries=2):
        self.model_id, self.chat, self.retries = model, chat or solar.chat, retries
        self.fallbacks = 0  # 구조화 출력이 거절(400)되어 프롬프트 방식으로 다시 물은 횟수
        super().__init__(model)

    def load_model(self):
        return self

    def get_model_name(self):
        return f"Upstage {self.model_id}"

    # solar-pro 는 reason 없이 {"verdict": "yes"} 만 되풀이하면 JSON 을 중간에 끝내 버립니다(finish 'stop', 43토큰).
    # 'yes' 를 포함한 모든 항목에 reason 을 쓰게 하면 끊기지 않습니다. 점수는 verdict 만 세므로 바뀌지 않습니다.
    def _ask(self, prompt, schema=None):
        settings = dict(model=self.model_id, temperature=0.3)
        if schema is not None:
            # Upstage 구조화 출력: API 가 JSON 모양을 지켜 줍니다. solar-pro 는 이것 없이 JSON 을 중간에 끊기도 합니다.
            settings["response_format"] = {"type": "json_schema", "json_schema": {
                "name": schema.__name__, "schema": _reason_required(schema.model_json_schema()), "strict": True}}
        messages = [{"role": "system", "content": self.SYSTEM}, {"role": "user", "content": prompt}]
        try:
            result = self.chat(messages, **settings)
        except requests.HTTPError as problem:
            if "response_format" not in settings or problem.response is None or problem.response.status_code != 400:
                raise
            # 구조화 출력이 거절(400)되면 이번 호출만 프롬프트에 붙인 스키마로 다시 묻습니다. 거절을 기억해 끄면
            # 여러 지표가 같은 이름('Verdicts')의 스키마를 써서 다른 지표의 JSON 까지 다시 끊기므로 기억하지 않습니다.
            self.fallbacks += 1
            settings.pop("response_format")
            result = self.chat(messages, **settings)
        return result["choices"][0]["message"]["content"]

    def generate(self, prompt, schema=None):
        if schema is None:
            return self._ask(prompt)
        ask = (f"{prompt}\n\n다음 JSON 스키마에 맞는 JSON 객체 하나만 출력하세요. 코드 블록이나 설명은 쓰지 않습니다. "
               "JSON 안의 이유(reason)·설명·피드백 문장은 위 지시문이 영어여도 반드시 한국어로 씁니다(원문 인용은 그대로)."
               f"{REASON_ALWAYS if _has_reason(schema.model_json_schema()) else ''}"
               "JSON 은 줄바꿈과 들여쓰기 없이 한 줄로 출력합니다.\n"
               f"{json.dumps(schema.model_json_schema(), ensure_ascii=False)}")
        error = None
        for _ in range(self.retries + 1):
            text = self._ask(ask, schema)
            try:
                return schema.model_validate(json.loads(_json_part(text)))
            except ValueError as problem:  # JSON 이 깨졌거나 스키마와 다르면 한 번 더 묻습니다.
                error = problem
        raise ValueError(f"Solar 응답을 {schema.__name__} 형식으로 읽지 못했습니다: {error}")

    async def a_generate(self, prompt, schema=None):
        return await asyncio.to_thread(self.generate, prompt, schema)


def _json_part(text):
    """코드 블록이나 앞뒤 설명이 붙은 응답에서 JSON 객체 부분만 꺼냅니다."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if start >= 0 and end > start else text


def _section(path):
    """'3. 신청자격 > 3-1. 청년 > 소득' 에서 앞 두 단계('3. 신청자격 > 3-1. 청년')를 같은 절로 봅니다."""
    return " > ".join((path or "").split(" > ")[:2])


def pick_contexts(documents, question_type, limit, seed=0):
    """질문 유형에 맞는 Document 를 골라 [(context 글 목록, 쓴 Document 목록)] 으로 돌려줍니다.

    같은 seed 면 같은 청크를 고릅니다. 공고가 여러 개면 한 공고에 몰리지 않게 공고를 돌아가며 고릅니다.
    """
    spec = QUESTION_TYPES[question_type]
    fits = [d for d in documents
            if (spec.get("kind") is None or d.metadata.get("kind") == spec["kind"])
            and re.search(spec["path"], d.metadata.get("path") or "")
            and (not spec.get("text") or re.search(spec["text"], d.page_content))]
    random.Random(f"{seed}:{question_type}").shuffle(fits)
    groups = []
    if spec.get("pair"):
        by_section = {}
        for d in fits:
            by_section.setdefault((d.metadata.get("notice_id"), _section(d.metadata.get("path"))), []).append(d)
        groups = [sorted(ds[:2], key=lambda d: d.metadata.get("chunk_id", 0))
                  for ds in by_section.values() if len(ds) >= 2]
    else:
        groups = [[d] for d in fits]
    # 공고별로 줄을 세운 뒤 한 개씩 번갈아 꺼냅니다.
    queues = {}
    for group in groups:
        queues.setdefault(group[0].metadata.get("notice_id"), []).append(group)
    picked = []
    while len(picked) < limit and any(queues.values()):
        for queue in queues.values():
            if queue and len(picked) < limit:
                picked.append(queue.pop(0))
    return [([d.page_content for d in group], group) for group in picked]


# 정답이 "공고문에 없다"는 뜻이면 이 청크로 답할 수 없는 질문입니다. 골든셋에 그대로 두고 answerable=False 로 표시해,
# 검색·답변이 "없다"고 바르게 말하는지 볼 때 쓰거나 나중에 따로 거를 수 있게 합니다.
NO_ANSWER = re.compile(r"(제시|나와|명시|언급|기재)되어 있지 않|(나와|적혀) 있지 않|확인할 수 없|알 수 없|판단할 수 없"
                       r"|(내용|언급|정보|규정|기준)(이|은|에 대한 내용이) 없")


def answerable(record):
    return bool(record["expected_output"]) and not NO_ANSWER.search(record["expected_output"])


def _golden_record(golden, question_type, group):
    first = group[0].metadata
    record = dict(
        question_type=question_type, input=golden.input, expected_output=golden.expected_output,
        context=golden.context, notice_id=first.get("notice_id"), title=first.get("title"),
        chunk_ids=[d.metadata.get("chunk_id") for d in group], paths=[d.metadata.get("path") for d in group],
        pages=[[d.metadata.get("page_start"), d.metadata.get("page_end")] for d in group],
        source_url=first.get("source_url"),
        evolutions=(golden.additional_metadata or {}).get("evolutions"),
        input_quality=(golden.additional_metadata or {}).get("synthetic_input_quality"),
        review="검토 전")  # 사람이 원문과 맞춰 본 뒤 '맞음'이나 '고침'으로 바꿉니다.
    record["answerable"] = answerable(record)
    return record


def build_goldens(documents, per_type=2, types=None, model=None, seed=0, quality_threshold=0.5):
    """질문 유형마다 per_type 개의 골든을 만듭니다. 청크 하나(비교 유형은 같은 절 청크 두 개)에서 골든 하나를 만듭니다.

    정답이 '공고문에 없다'인 골든도 빼지 않고 answerable=False 로 표시해 남깁니다.
    돌려주는 값은 저장용 dict 목록입니다. 맞는 청크가 모자란 유형은 있는 만큼만 만듭니다.
    """
    model = model or SolarModel()
    records = []
    for question_type in types or QUESTION_TYPES:
        spec = QUESTION_TYPES[question_type]
        picked = pick_contexts(documents, question_type, per_type, seed)
        if not picked:
            continue
        synthesizer = Synthesizer(
            model=model, async_mode=False,
            filtration_config=FiltrationConfig(critic_model=model, max_quality_retries=1,
                                               synthetic_input_quality_threshold=quality_threshold),
            evolution_config=EvolutionConfig(num_evolutions=1, evolutions=spec["evolutions"]),
            styling_config=StylingConfig(scenario=SCENARIO, task=spec["task"],
                                         input_format=f"{spec['input_format']}. {KOREAN}",
                                         expected_output_format=f"{spec['expected_output_format']}. {ANSWER}"))
        goldens = synthesizer.generate_goldens_from_contexts(
            contexts=[context for context, _ in picked], max_goldens_per_context=1, include_expected_output=True,
            _send_data=False)
        # 생성기는 context 순서대로 골든을 만듭니다. 같은 context 글로 원래 Document 묶음을 찾아 붙입니다.
        groups = {tuple(context): group for context, group in picked}
        records += [_golden_record(g, question_type, groups.get(tuple(g.context), picked[0][1])) for g in goldens]
    return records


def save_goldens(records, path=GOLDEN_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def reviewed_count(path=GOLDEN_PATH):
    """저장된 골든셋에서 사람이 검토한(검토 칸이 '검토 전'이 아닌) 골든 수를 셉니다. 파일이 없으면 0입니다."""
    path = Path(path)
    if not path.exists():
        return 0
    return sum(r.get("review", "검토 전") != "검토 전" for r in json.loads(path.read_text(encoding="utf-8")))


def load_goldens(path=GOLDEN_PATH, question_type=None):
    """저장한 골든셋을 DeepEval Golden 목록으로 읽습니다. 질문 유형과 출처는 additional_metadata 에 담깁니다."""
    records = json.loads(Path(path).read_text(encoding="utf-8"))
    keep = ("question_type", "notice_id", "title", "chunk_ids", "paths", "pages", "source_url", "review", "answerable")
    return [Golden(input=r["input"], expected_output=r["expected_output"], context=r["context"],
                   additional_metadata={k: r.get(k) for k in keep})
            for r in records if question_type in (None, r["question_type"])]


def stored_documents():
    """data/notice_sources 에 저장한 공고 PDF 를 청크로 나눠 Document 로 만듭니다. 공고 ID 는 파일 이름 앞 12자입니다."""
    from notice_chunks import chunk_pdf
    from notice_store import chunks_to_documents
    documents = []
    for pdf in sorted((ROOT / "data" / "notice_sources").glob("*.pdf")):
        chunks = chunk_pdf(pdf.read_bytes())
        documents += chunks_to_documents(chunks, dict(notice_id=pdf.stem[:12], title=pdf.stem[:12]))
    return documents


def main():
    parser = argparse.ArgumentParser(description="공고 Document 로 질문 유형별 한국어 골든셋을 만듭니다.")
    parser.add_argument("--per-type", type=int, default=2, help="질문 유형마다 만들 골든 수")
    parser.add_argument("--types", nargs="*", choices=list(QUESTION_TYPES), help="만들 질문 유형(기본: 전부)")
    parser.add_argument("--from-store", action="store_true", help="저장한 PDF 대신 Chroma 에 적재한 Document 를 씁니다")
    parser.add_argument("--out", default=str(GOLDEN_PATH))
    parser.add_argument("--overwrite", action="store_true", help="사람이 검토한 골든이 있어도 새로 만들어 덮어씁니다")
    args = parser.parse_args()
    reviewed = reviewed_count(args.out)
    if reviewed and not args.overwrite:
        parser.exit(1, f"{args.out} 에 사람이 검토한 골든이 {reviewed}개 있어 덮어쓰지 않습니다. "
                       "다른 --out 을 주거나 --overwrite 를 붙이세요.\n")

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    if args.from_store:
        from langchain_core.documents import Document
        from notice_store import open_store
        stored = open_store().get(include=["documents", "metadatas"])
        documents = [Document(page_content=t, metadata=m) for t, m in zip(stored["documents"], stored["metadatas"])]
    else:
        documents = stored_documents()
    records = build_goldens(documents, per_type=args.per_type, types=args.types)
    path = save_goldens(records, args.out)
    counts = {t: sum(r["question_type"] == t for r in records) for t in QUESTION_TYPES}
    print(f"골든 {len(records)}개를 저장했습니다: {path}")
    print(" · ".join(f"{t} {n}개" for t, n in counts.items()))


if __name__ == "__main__":
    main()
