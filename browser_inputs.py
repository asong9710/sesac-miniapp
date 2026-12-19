"""신청·희망 조건만 사용자 브라우저에 보관합니다. 공고·인증 정보는 저장하지 않습니다."""
from datetime import date
from math import isfinite
from pathlib import Path

from search import DISTRICTS

INPUT_KEYS = ("birth", "income_range", "household_choice", "home_choice", "priority_choice",
              "marriage_choice", "children_choice", "newborn_check", "home_province", "home_district",
              "car_choice", "regions", "districts", "deposit", "rent", "area", "move_ym")


def clean_inputs(values, choices=None):
    if not isinstance(values, dict):
        return {}
    cleaned = {}
    for key in INPUT_KEYS:
        if key not in values:
            continue
        value = values[key]
        if value is None:
            cleaned[key] = 0 if key == "area" else None
        elif key == "birth":
            try:
                born = date.fromisoformat(value)
                if date(1930, 1, 1) <= born <= date.today():
                    cleaned[key] = born
            except (TypeError, ValueError):
                pass
        elif key in ("deposit", "rent", "area"):
            if type(value) in (int, float) and isfinite(value) and 0 <= value <= (85 if key == "area" else 10**9):
                cleaned[key] = int(value) if key in ("deposit", "area") else float(value)
        elif key == "newborn_check":
            if isinstance(value, bool):
                cleaned[key] = value
        elif key == "move_ym" and isinstance(value, str) and len(value) <= 7:
            cleaned[key] = value.replace("-", ".")
        elif key in ("regions", "districts"):
            allowed = ["서울", "경기"] if key == "regions" else [*DISTRICTS["서울"], *DISTRICTS["경기"]]
            if isinstance(value, list):
                cleaned[key] = list(dict.fromkeys(v for v in value if isinstance(v, str) and v in allowed))
        elif choices and key in choices and type(value) in (str, int) and value in choices[key]:
            cleaned[key] = value
        elif not choices and key in ("home_province", "home_district"):
            allowed = ["서울", "경기", "서울·경기 밖"] if key == "home_province" else [*DISTRICTS["서울"], *DISTRICTS["경기"]]
            if isinstance(value, str) and value in allowed:
                cleaned[key] = value
    return cleaned


def browser_inputs(state, choices):
    import streamlit as st
    from streamlit.components.v2 import component

    storage = component("saved_search_inputs", js=Path(__file__).with_name("browser_inputs.js").read_text())
    values = {k: state[k].isoformat() if isinstance(state[k], date) else state[k] for k in INPUT_KEYS if k in state}
    result = storage(key="saved_search_inputs", height=0,
                     data=dict(hydrated=state.get("inputs_hydrated", False), values=values),
                     default={"loaded": None}, on_loaded_change=lambda: None)
    loaded = result.loaded
    if isinstance(loaded, dict) and not state.get("inputs_hydrated"):
        state.update(clean_inputs(loaded.get("values"), choices))
        state.inputs_hydrated = True
        state.inputs_storage_available = loaded.get("available", False)
        st.rerun()
    if not state.get("inputs_hydrated"):
        st.stop()
