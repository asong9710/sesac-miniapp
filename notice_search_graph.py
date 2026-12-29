"""공고 검색부터 공고별 자격 비교까지 잇는 LangGraph 그래프.

흐름 (검색)
  START → load_stored ─최신→ (read_move_dates) → select_candidates ─후보마다 Send→ review_notice → collect_results → END
                      └오래됨·못 읽음→ fetch_live ─공고마다 Send→ load_detail → gather_details ─┘
흐름 (재비교: 조건 수정·판단 근거 답 변경)
  START(공고 목록을 넣어 부름) → select_candidates → … 같은 길
review_notice 하위 그래프 (공고 하나)
  prepare_doc → check_source ─자동 판단 불가→ manual_result
                             └비교 가능→ type_rules

노드가 부르는 함수는 앱이 넘겨 줍니다(SearchSteps). 그래프는 순서와 갈림길만 맡고, Streamlit 은 모릅니다.
도구를 고르는 LLM 단계는 없습니다. 노드는 모두 정해진 순서대로 도는 일반 함수입니다.
"""

import operator
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send


@dataclass(frozen=True)
class SearchSteps:
    """그래프 노드가 부르는 앱 함수들."""
    load_stored: Callable[[tuple, date], tuple | None]   # (지역, 오늘) → (저장된 공고, 동기화 시각) 또는 None
    fetch_live: Callable[[list], tuple]                   # 지역 → (마이홈 공고, 안내 문구)
    load_detail: Callable[[dict], dict]                   # 공고 → 주택별 행을 붙인 공고
    keep: Callable[[dict, dict, date], bool]              # 접수 상태 조건(마감 지난 공고 빼기)
    read_move: Callable[[list, bool], None]               # 공고마다 입주 예정 연월 읽기
    select: Callable[[dict, dict, date], bool]            # 검색 조건에 맞는 공고인가
    prepare: Callable[[list, bool], None]                 # 원문·검증 준비(저장본 먼저 쓸지)
    screen: Callable[[dict], dict]                        # dict(result=자동 판단 불가) 또는 dict(rules=…)
    type_result: Callable[[dict, dict, object], dict]    # 공고 유형별 자격 규칙
    finish: Callable[[dict, dict, dict, object], dict]   # 판정에 내 조건 값 붙이기
    resolve: Callable[[dict], object] | None = None      # 선택된 승인 규칙 출처(구현 중 전환 지원)


class SearchState(TypedDict, total=False):
    regions: list[str]
    filters: dict
    today: date
    profile: dict
    notices: list[dict] | None
    issues: list[str]
    synced: object
    raw: list[dict]
    fetched: Annotated[list[tuple[int, dict]], operator.add]
    candidates: list[dict]
    completed: Annotated[list[tuple[int, str, dict]], operator.add]
    reviews: dict[str, dict]


class DetailState(TypedDict):
    index: int
    notice: dict


class ReviewState(TypedDict, total=False):
    index: int
    notice: dict
    applicant: dict
    from_store: bool
    screened: dict
    completed: Annotated[list[tuple[int, str, dict]], operator.add]


class ReviewOutput(TypedDict):
    """하위 그래프가 바깥 그래프에 돌려주는 값. 공고 번호 등 안쪽 값이 바깥으로 새지 않게 판정만 내보냅니다."""
    completed: Annotated[list[tuple[int, str, dict]], operator.add]


def build_review_graph(steps: SearchSteps):
    """공고 하나를 비교하는 하위 그래프: 원문 준비 → 가리기 → 자동 판단 불가 또는 유형 규칙."""

    def prepare_doc(state: ReviewState):
        original = state["notice"]
        steps.prepare([original], state.get("from_store", False))
        notice = dict(original)
        if steps.resolve:
            notice["_rule_source_context"] = steps.resolve(notice)
        return {"notice": notice}

    def check_source(state: ReviewState):
        return {"screened": steps.screen(state["notice"])}

    def route_source(state: ReviewState):
        return "manual_result" if "result" in state["screened"] else "type_rules"

    def done(state: ReviewState, result, rules):
        notice = state["notice"]
        review = steps.finish(notice, state["applicant"], result, rules)
        return {"completed": [(state["index"], notice["notice_id"], review)]}

    def manual_result(state: ReviewState):
        return done(state, state["screened"]["result"], None)

    def type_rules(state: ReviewState):
        rules = state["screened"].get("rules")
        return done(state, steps.type_result(state["notice"], state["applicant"], rules), rules)

    builder = StateGraph(ReviewState, output_schema=ReviewOutput)
    builder.add_node("prepare_doc", prepare_doc)
    builder.add_node("check_source", check_source)
    builder.add_node("manual_result", manual_result)
    builder.add_node("type_rules", type_rules)
    builder.add_edge(START, "prepare_doc")
    builder.add_edge("prepare_doc", "check_source")
    builder.add_conditional_edges("check_source", route_source, ["manual_result", "type_rules"])
    builder.add_edge("manual_result", END)
    builder.add_edge("type_rules", END)
    return builder.compile()


def build_search_graph(steps: SearchSteps):
    """검색(공고 목록 없이 부름)과 재비교(공고 목록을 넣어 부름)를 함께 맡는 그래프."""

    def route_start(state: SearchState):
        return "load_stored" if state.get("notices") is None else "select_candidates"

    def load_stored(state: SearchState):
        found = steps.load_stored(tuple(state["regions"]), state["today"])
        if not found:
            return {"synced": None}
        notices, synced = found
        return {"notices": [n for n in notices if steps.keep(n, state["filters"], state["today"])],
                "synced": synced, "issues": []}

    def after_stored(state: SearchState):
        return "fetch_live" if state.get("notices") is None else route_move(state)

    def fetch_live(state: SearchState):
        notices, issues = steps.fetch_live(list(state["regions"]))
        return {"raw": [n for n in notices if steps.keep(n, state["filters"], state["today"])],
                "issues": issues}

    def dispatch_details(state: SearchState):
        if not state["raw"]:
            return "gather_details"
        return [Send("load_detail", {"index": index, "notice": notice})
                for index, notice in enumerate(state["raw"])]

    def load_detail(state: DetailState):
        return {"fetched": [(state["index"], steps.load_detail(state["notice"]))]}

    def gather_details(state: SearchState):
        return {"notices": [notice for _, notice in sorted(state.get("fetched", []), key=lambda item: item[0])]}

    def route_move(state: SearchState):
        return "read_move_dates" if state["filters"].get("move") is not None else "select_candidates"

    def read_move_dates(state: SearchState):
        steps.read_move(state["notices"], bool(state.get("synced")))
        return {}

    def select_candidates(state: SearchState):
        return {"candidates": [notice for notice in state["notices"]
                               if steps.select(notice, state["filters"], state["today"])]}

    def dispatch_reviews(state: SearchState):
        if not state["candidates"]:
            return "collect_results"
        from_store = bool(state.get("synced"))
        return [Send("review_notice", {"index": index, "notice": notice, "applicant": state["profile"],
                                       "from_store": from_store})
                for index, notice in enumerate(state["candidates"])]

    def collect_results(state: SearchState):
        ordered = sorted(state.get("completed", []), key=lambda item: item[0])
        return {"reviews": {notice_id: review for _, notice_id, review in ordered}}

    builder = StateGraph(SearchState)
    builder.add_node("load_stored", load_stored)
    builder.add_node("fetch_live", fetch_live)
    builder.add_node("load_detail", load_detail)
    builder.add_node("gather_details", gather_details)
    builder.add_node("read_move_dates", read_move_dates)
    builder.add_node("select_candidates", select_candidates)
    builder.add_node("review_notice", build_review_graph(steps))
    builder.add_node("collect_results", collect_results)
    builder.add_conditional_edges(START, route_start, ["load_stored", "select_candidates"])
    builder.add_conditional_edges("load_stored", after_stored,
                                  ["fetch_live", "read_move_dates", "select_candidates"])
    builder.add_conditional_edges("fetch_live", dispatch_details, ["load_detail", "gather_details"])
    builder.add_edge("load_detail", "gather_details")
    builder.add_conditional_edges("gather_details", route_move, ["read_move_dates", "select_candidates"])
    builder.add_edge("read_move_dates", "select_candidates")
    builder.add_conditional_edges("select_candidates", dispatch_reviews, ["review_notice", "collect_results"])
    builder.add_edge("review_notice", "collect_results")
    builder.add_edge("collect_results", END)
    return builder.compile()
