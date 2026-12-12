"""단지 위치와 공개 생활시설을 한 화면에 표시합니다."""
from html import escape
from math import ceil
from urllib.parse import quote

import folium
import streamlit as st

from surroundings import DEMO, DEMO_ADDRESS, DEMO_SOURCE

GROUPS = {"생활시설": ("공원", "편의점", "약국"), "대중교통": ("버스정류장", "전철역")}
COLORS = {"단지": "#123e42", "공원": "#358254", "편의점": "#ae611c",
          "약국": "#ad4a63", "버스정류장": "#327690", "전철역": "#635ca5"}


def walking_time(meters):
    """직선거리로 계산한 비교용 예상 범위. 분당 50~80m를 사용합니다."""
    if meters < 50:
        return "도보 1분 내외"
    low = max(1, ceil(meters / 80))
    high = max(low, ceil(meters / 50))
    return f"도보 약 {low}분" if low == high else f"도보 약 {low}~{high}분"


def category_places(result, category):
    if "nearby" in result:
        return result["nearby"].get(category, [])[:3]
    place = result.get("places", {}).get(category)
    if place:
        return [dict(name=place[0], meters=place[1], point=result.get("points", {}).get(category))]
    return []


def neighborhood_map(address, result, categories):
    point = result["point"]
    map_view = folium.Map(location=point, zoom_start=16, tiles="OpenStreetMap",
                          control_scale=True, height="100%", zoom_control=True)
    folium.Marker(point, tooltip=escape(address),
                  icon=folium.Icon(color="darkgreen", icon="home")).add_to(map_view)
    bounds = [list(point)]
    for category in categories:
        for rank, item in enumerate(category_places(result, category), 1):
            location = item.get("point")
            if not location:
                continue
            name, meters = item["name"], item["meters"]
            description = f"{category} {rank} · {name} · {walking_time(meters)} (거리 기반)"
            folium.CircleMarker(location, radius=9, color="white", weight=2,
                                fill=True, fill_color=COLORS[category], fill_opacity=1,
                                tooltip=escape(description), popup=escape(description)).add_to(map_view)
            bounds.append(list(location))
    if len(bounds) > 1:
        map_view.fit_bounds(bounds, padding=(35, 35), max_zoom=17)
    st.iframe(map_view.get_root().render(), height=360, alt="선택한 단지와 가까운 생활시설 지도")
    st.caption("집 모양이 선택한 단지입니다. 원을 누르면 시설과 예상 도보 시간을 확인할 수 있어요.")



def render_environment(address, result):
    if result.get("error"):
        st.warning(result["error"])
        return
    street = result.get("address") or (DEMO_ADDRESS if result["demo"] else address)
    st.subheader(DEMO if result["demo"] else address)
    if result["demo"]:
        st.caption(street + " · 시연 단지")
    group = st.segmented_control("시설 종류", list(GROUPS), default="생활시설", required=True,
                                 label_visibility="collapsed", key="environment_group")
    categories = GROUPS[group]
    left, right = st.columns([1.55, 1])
    with left:
        neighborhood_map(street, result, categories)
    with right:
        st.markdown(f"**조회된 {group} 중 가까운 곳**")
        if result.get("facilities_failed"):
            st.caption("시설 검색 서비스 응답이 지연되어 일부 정보가 누락됐습니다. 다시 조회할 수 있어요.")
        st.caption("분당 50~80m로 계산한 예상 도보 시간")
        st.caption("직선거리 가까운 순 · 시설별 최대 3곳")
        for category in categories:
            items = category_places(result, category)
            st.markdown(f"**{category}**")
            for rank, item in enumerate(items, 1):
                name, meters = item["name"], item["meters"]
                query = quote(" ".join(street.split()[:3]) + " " + name, safe="")
                url = "https://map.kakao.com/link/search/" + query
                detail = f'<a href="{url}" target="_blank" rel="noopener noreferrer">{escape(name)} ↗</a>'
                detail += f'<small class="near-distance">직선거리 {meters:,}m</small>'
                st.html(f'<div class="near-place"><div><small style="color:{COLORS[category]}">{rank}번째로 가까운 곳</small>'
                        f'<div>{detail}</div></div><strong>{walking_time(meters)}</strong></div>')
            if len(items) < 3:
                st.caption(f"검색 결과 {len(items)}곳 · 반경 1.5km 내 확인된 시설만 표시합니다.")
            if not items:
                query = quote(street + " " + category, safe="")
                st.link_button(f"주변 {category} 지도 검색", "https://map.kakao.com/link/search/" + query)
        st.link_button("단지 지도 크게 보기", "https://map.kakao.com/link/map/" + quote(street, safe="") +
                       f",{result['point'][0]},{result['point'][1]}")
    st.caption("직선거리 기반 예상치입니다. 횡단보도·우회로·신호 대기에 따라 실제 소요 시간이 늘어날 수 있습니다. 시설 이름을 누르면 지도 앱에서 경로를 확인할 수 있어요.")
    if result["demo"]:
        st.caption(f"시연 거리 출처 · [클러스테드 단지 정보]({DEMO_SOURCE}) · 약국은 공개 거리만 표시합니다.")
    else:
        st.caption("시설 자료 · 반경 1.5km 내 공개 검색 결과 · [OpenStreetMap 기여자](https://www.openstreetmap.org/copyright)")
    st.divider()
    st.subheader("단지 주변 대기질")
    air = result.get("air") or {}
    if any(air.get(key) is not None for key in ("pm10","pm2_5")):
        for col, key, label in zip(st.columns(2), ("pm10","pm2_5"), ("미세먼지","초미세먼지")):
            value = air.get(key)
            col.metric(label, f"{value:g} ㎍/㎥" if isinstance(value,(int,float)) else "자료 미확인")
        stamp = str(air.get("time") or "시각 미제공").replace("T", " ")
        st.caption(f"{stamp} (한국 시각) · 주변 격자의 대기질 모델 추정치")
    else:
        st.info("대기질 자료를 가져오지 못했습니다. 다시 조회하면 최신 자료를 확인할 수 있습니다.")
    st.caption("대기질 자료 · [Open-Meteo · CAMS](https://open-meteo.com/en/docs/air-quality-api)")
