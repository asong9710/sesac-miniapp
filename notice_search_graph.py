"""검색 후보 선별, 공고별 자격 비교, 결과 수집을 잇는 그래프."""

import operator
from datetime import date
from typing import Annotated, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send


class SearchState(TypedDict, total=False):
    notices: list[dict]
    filters: dict
    today: date
    profile: dict
    candidates: list[dict]
    completed: Annotated[list[tuple[int, str, dict]], operator.add]
    reviews: dict[str, dict]


class NoticeState(TypedDict):
    index: int
    notice: dict
    profile: dict


def build_search_graph(
    select: Callable[[dict, dict, date], bool],
    prepare: Callable[[list[dict]], None],
    compare: Callable[[dict, dict], dict],
):
    """앱의 기존 선별·원문 준비·비교 함수를 그래프 노드에 연결합니다."""

    def select_candidates(state: SearchState):
        return {"candidates": [notice for notice in state["notices"]
                               if select(notice, state["filters"], state["today"])]}

    def prepare_candidates(state: SearchState):
        if state["candidates"]:
            prepare(state["candidates"])
        return {}

    def dispatch(state: SearchState):
        if not state["candidates"]:
            return "collect_results"
        return [Send("process_notice", {"index": index, "notice": notice,
                                        "profile": state["profile"]})
                for index, notice in enumerate(state["candidates"])]

    def process_notice(state: NoticeState):
        notice = state["notice"]
        return {"completed": [(state["index"], notice["notice_id"],
                               compare(notice, state["profile"]))]}

    def collect_results(state: SearchState):
        ordered = sorted(state.get("completed", []), key=lambda item: item[0])
        return {"reviews": {notice_id: review for _, notice_id, review in ordered}}

    builder = StateGraph(SearchState)
    builder.add_node("select_candidates", select_candidates)
    builder.add_node("prepare_candidates", prepare_candidates)
    builder.add_node("process_notice", process_notice)
    builder.add_node("collect_results", collect_results)
    builder.add_edge(START, "select_candidates")
    builder.add_edge("select_candidates", "prepare_candidates")
    builder.add_conditional_edges("prepare_candidates", dispatch)
    builder.add_edge("process_notice", "collect_results")
    builder.add_edge("collect_results", END)
    return builder.compile()
