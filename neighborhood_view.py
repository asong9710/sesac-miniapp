"""단지 위치와 공개 생활시설을 한 화면에 표시합니다."""
from html import escape
import os
from urllib.parse import quote

import folium
from branca.element import Element
import streamlit as st

from solar import chat
from surroundings import DEMO_ADDRESS, DEMO_SOURCE, kakao_sirens, nearby_noise, nearest_railway, station_above_ground

# 지도에 핀으로 올리는 시설 순서입니다. 버스와 지하철은 따로 표시합니다.
CATEGORIES = ("편의점", "약국", "공원", "학교", "버스정류장", "전철역")
LABELS = {"버스정류장": "버스", "전철역": "지하철"}
WALK = 67  # 분당 걷는 거리(m)
NEAR_MINUTES = 5  # 시설 목록에서 "가깝다"고 보는 도보 시간(분)
MAP_HEIGHT = 500
ICONS = {
    "편의점": '<path d="M4 9h16l-1.5-5h-13zM5 9v11h14V9M10 20v-5h4v5"/>',
    "약국": '<rect x="3" y="9" width="18" height="7" rx="3.5" transform="rotate(-45 12 12.5)"/><path d="m9.5 10 5 5"/>',
    "공원": '<path d="M12 3 6 11h3l-4 6h14l-4-6h3zM12 17v4"/>',
    "학교": '<path d="m2 9 10-5 10 5-10 5zM6 11v5c3 2.5 9 2.5 12 0v-5"/>',
    "버스정류장": '<rect x="5" y="3" width="14" height="15" rx="3"/><path d="M5 11h14M8 21v-3M16 21v-3"/>',
    "전철역": '<rect x="6" y="3" width="12" height="14" rx="3"/><path d="M6 10h12M9 21l1.5-4M15 21l-1.5-4"/>',
    "단지": '<path d="M3 10.5 12 3l9 7.5V21H3z"/><path d="M9 21v-7h6v7"/>',
    "요약": '<path d="m12 3 2.2 6.8L21 12l-6.8 2.2L12 21l-2.2-6.8L3 12l6.8-2.2z"/>',
    "소음": '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/>',
    "걷기": '<circle cx="13" cy="4" r="1.6"/><path d="M9.5 21l2.2-6 2.6 2.2V21M7 11.5l3-3.2 3.3 1 2.2 3H18M11.7 15l-1-4.6"/>',
    "검색": '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
    "출근": '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2M3 13h18"/>',
    "경로": '<circle cx="6" cy="19" r="2"/><circle cx="18" cy="5" r="2"/><path d="M8 19h8.5a3.5 3.5 0 0 0 0-7h-9a3.5 3.5 0 0 1 0-7H16"/>',
    "공기": '<path d="M3 8h10a3 3 0 1 0-3-3"/><path d="M3 12h15a3 3 0 1 1-3 3"/><path d="M3 16h6"/>',
    "철도": '<rect x="6" y="3" width="12" height="13" rx="3"/><path d="M6 10h12M9 20l-2 2M15 20l2 2M9 20h6"/>',
}
MAP_STYLE = """<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css"><style>
.wheel-hint{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);z-index:1000;background:#fff;border:1px solid var(--warm-line,#EDE7D6);border-radius:8px;padding:6px 12px;font-size:12px;color:var(--warm-ink,#1A1814);pointer-events:none;opacity:0;transition:opacity .2s}
.wheel-hint.show{opacity:1}
.leaflet-container{font-family:"Pretendard Variable",Pretendard,-apple-system,"Apple SD Gothic Neo","Noto Sans KR",sans-serif}
.pin-wrap,.home-wrap{background:none;border:0}
.icon{width:14px;height:14px;flex:0 0 auto;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.home-marker{width:30px;height:30px;border-radius:50%;background:var(--ac,#FFC400);border:3px solid var(--ac-on,#1A1814);box-shadow:0 2px 8px var(--warm-shadow,rgba(26,24,20,.26));display:grid;place-items:center;color:var(--ac-on,#1A1814);box-sizing:border-box}
.home-marker .icon{width:15px;height:15px;stroke-width:2.2}
.pin{position:absolute;left:0;top:0;display:flex;align-items:center;gap:6px;transform:translateY(-50%);cursor:pointer}
.pin-dot{flex:0 0 auto;width:12px;height:12px;margin-left:-6px;border-radius:50%;background:var(--warm-body,#4A4845);border:2px solid #fff;box-shadow:0 1px 4px var(--warm-shadow,rgba(26,24,20,.26));box-sizing:border-box}
.pin-label{display:flex;align-items:center;gap:4px;background:#fff;border:1px solid var(--warm-line,#EDE7D6);border-radius:999px;padding:3px 10px;font-size:12px;font-weight:700;color:var(--warm-ink,#1A1814);white-space:nowrap;box-shadow:0 1px 5px rgba(60,44,28,.14)}
.pin-label .icon{color:var(--warm-muted,#706D67)}
.pin-time{color:var(--warm-ink,#1A1814)}
.pin.stacked .pin-label{flex-direction:column;align-items:flex-start;gap:0;border-radius:10px;padding:4px 9px;line-height:1.3}
.pin.stacked .pin-label .icon{display:none}
.pin.flip{flex-direction:row-reverse;transform:translate(-100%,-50%)}
.pin.flip .pin-dot{margin:0 -6px 0 0}
</style>"""
# 이름표를 가까운 순서로 하나씩 놓습니다. 앞서 놓은 이름표나 주택 표시와 겹치면 두 줄로 줄이고,
# 그래도 겹치면 핀 왼쪽으로 옮기고, 마지막으로 위아래로 비켜 놓습니다.
OVERLAP_SCRIPT = """
window.addEventListener('load', function(){
  const map = window['%s'];
  const overlaps = (a, b) => a.left < b.right + 2 && b.left < a.right + 2 && a.top < b.bottom + 2 && b.top < a.bottom + 2;
  function resolve(){
    const pins = [...document.querySelectorAll('.pin')];
    const placed = [...document.querySelectorAll('.home-marker')].map(e => e.getBoundingClientRect());
    for (const p of pins) {
      const label = p.querySelector('.pin-label');
      const tries = [['', 0], ['stacked', 0], ['stacked flip', 0]];
      for (const step of [1, -1, 2, -2, 3, -3]) tries.push(['stacked', step], ['stacked flip', step]);
      for (const [mode, step] of tries) {
        p.classList.remove('stacked', 'flip');
        if (mode) p.classList.add(...mode.split(' '));
        label.style.transform = step ? `translateY(${step * (label.offsetHeight + 4)}px)` : '';
        const box = label.getBoundingClientRect();
        if (!placed.some(b => overlaps(box, b))) break;
      }
      placed.push(label.getBoundingClientRect(), p.querySelector('.pin-dot').getBoundingClientRect());
    }
  }
  map.whenReady(() => setTimeout(resolve, 50));
  map.on('zoomend', resolve);
});
"""

# 휠만 굴리면 지도 대신 페이지가 내려가게 두고, Ctrl(⌘)+휠일 때만 확대·축소합니다.
# 휠을 처음 굴리면 확대 방법을 잠깐 알려 줍니다.
WHEEL_SCRIPT = """
window.addEventListener('load', function(){
  const map = window['%s'];
  const box = map.getContainer();
  const hint = document.createElement('div');
  hint.className = 'wheel-hint';
  hint.textContent = 'Ctrl + 휠로 확대해요';
  box.appendChild(hint);
  let timer;
  box.addEventListener('wheel', function(e){
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      if (e.deltaY < 0) map.zoomIn(); else map.zoomOut();
      return;
    }
    hint.classList.add('show');
    clearTimeout(timer);
    timer = setTimeout(() => hint.classList.remove('show'), 1200);
  }, {passive: false});
});
"""

def svg_icon(name):
    """folium 지도 안처럼 <svg>를 그대로 쓸 수 있는 곳의 아이콘입니다."""
    return f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>'


def icon(name):
    """st.html은 <svg>를 지워 버리므로, 아이콘 모양을 CSS 마스크로 칠해 글자색을 그대로 따르게 합니다."""
    shape = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#000" stroke-width="1.8" '
             f'stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')
    url = "url('data:image/svg+xml," + quote(shape, safe="") + "')"
    return f'<span class="icon" aria-hidden="true" style="-webkit-mask-image:{url};mask-image:{url}"></span>'


def walk_minutes(meters):
    return max(1, round(meters / WALK))


def walking_time(meters):
    """직선거리를 분당 67m로 나눈 비교용 예상 시간입니다."""
    return f"도보 약 {walk_minutes(meters)}분"


def category_places(result, category):
    if "nearby" in result:
        return result["nearby"].get(category, [])[:3]
    place = result.get("places", {}).get(category)
    if place:
        return [dict(name=place[0], meters=place[1], point=result.get("points", {}).get(category))]
    return []


def nearest(result):
    """시설마다 가장 가까운 한 곳을 (분류, 이름, 거리, 좌표)로 돌려줍니다."""
    found = []
    for category in CATEGORIES:
        items = category_places(result, category)
        if items:
            found.append((category, items[0]["name"], items[0]["meters"], items[0].get("point")))
    return found


def josa(word, pair):
    last = word[-1]
    has_final = "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28
    return word + (pair[0] if has_final else pair[1])


# 환경부 예보 등급 기준(㎍/㎥): 좋음·보통·나쁨 상한값입니다.
AIR_LIMITS = {"pm10": (30, 80, 150), "pm2_5": (15, 35, 75)}
AIR_NAMES = {"pm10": "미세먼지", "pm2_5": "초미세먼지"}
AIR_GRADES = ("좋음", "보통", "나쁨", "매우 나쁨")


def air_grade(key, value):
    """대기질 수치를 등급 이름으로 바꿉니다. 수치가 없으면 None입니다."""
    if not isinstance(value, (int, float)):
        return None
    return AIR_GRADES[sum(value > limit for limit in AIR_LIMITS[key])]


def air_facts(result):
    """[(이름, 수치, 등급)]: 확인된 대기질만 돌려줍니다."""
    air = result.get("air") or {}
    return [(AIR_NAMES[key], air[key], air_grade(key, air.get(key)))
            for key in AIR_LIMITS if air_grade(key, air.get(key))]


def monthly(result):
    return (result.get("air") or {}).get("period") == "month"


def railway(result):
    """가장 가까운 지상 철도(1km 안)입니다. None이면 없음, {}이면 자료 파일이 없어 확인할 수 없음입니다."""
    if "railway" not in result and result.get("point"):
        result["railway"] = nearest_railway(tuple(result["point"]))
    return result.get("railway", {})


def noise(result):
    """가까운 한국환경공단 소음 측정지점 값입니다. 자료 파일이 없으면 빈 dict입니다."""
    if "noise" not in result and result.get("point"):
        result["noise"] = nearby_noise(tuple(result["point"]))
    return result.get("noise") or {}


def sirens(result):
    """500m 안 소방서·응급실입니다. 카카오 키가 없으면 빈 dict입니다."""
    if "sirens" not in result and result.get("point"):
        result["sirens"] = kakao_sirens(tuple(result["point"]))
    return result.get("sirens") or {}


def station(result):
    """가장 가까운 지하철역과 지상·고가역 여부(True/False/None)입니다. 역이 없으면 None입니다."""
    found = next((item for item in nearest(result) if item[0] == "전철역"), None)
    if not found:
        return None
    if "station_above" not in result:
        result["station_above"] = station_above_ground(found[1])
    return dict(name=found[1], meters=found[2], above=result["station_above"])


def length(meters):
    return f"{meters / 1000:.1f}km" if meters >= 1000 else f"{meters}m"


def noise_facts(result):
    """[(종류, 화면 글, AI에 줄 사실)]: 반경 안 측정지점 값과 지상·고가역 정보입니다."""
    facts = []
    data = noise(result)
    if data.get("environment"):
        e = data["environment"]
        kind = "도로변 소음" if e["kind"] == "도로" else "생활 소음"
        facts.append(("environment", f"{kind} 연평균 {e['level']:g}dB · {e['name']} {length(e['meters'])}",
                      f"{length(e['meters'])} 떨어진 환경소음 측정지점({e['kind']}, {e['zone']}) 연평균 {e['level']:g}dB"))
    if data.get("aircraft"):
        a = data["aircraft"]
        facts.append(("aircraft", f"항공기 소음 Lden {a['lden']:g}dB · {a['airport']} {a['name']} {length(a['meters'])}",
                      f"{length(a['meters'])} 떨어진 {a['airport']} 항공기 소음 측정지점 연평균 Lden {a['lden']:g}dB"))
    if data.get("railway"):
        r = data["railway"]
        facts.append(("railway", f"철도 소음 낮 {r['day']:g}·밤 {r['night']:g}dB · {r['name']} {length(r['meters'])}",
                      f"{length(r['meters'])} 떨어진 철도({r['track']}) 소음 측정지점 낮 평균 {r['day']:g}dB, 밤 {r['night']:g}dB"))
    for kind, label in (("fire", "소방서"), ("emergency", "응급실")):
        place = sirens(result).get(kind)
        if place:
            facts.append((kind, f"{place['name']} {place['meters']}m · 사이렌 소음 {'주의' if place['meters'] <= 200 else '보통'}",
                          f"{place['meters']}m 거리에 {label}({place['name']})가 있어 사이렌 소리가 날 수 있음"))
    stop = station(result)
    if stop and stop["above"] and stop["meters"] <= 1000:
        facts.append(("station", f"{stop['name']}은 지상·고가역",
                      f"가장 가까운 {stop['name']}({stop['meters']}m)은 지상·고가역이라 열차 소리가 날 수 있음"))
    return facts


def railway_level(meters):
    """철도까지 거리로 본 소음 참고 등급(0 적음, 1 보통, 2 주의)입니다. 측정값이 아닙니다."""
    return 2 if meters <= 100 else 1 if meters <= 300 else 0


def area_grades(result):
    """분석 카드 위 태그 3개: [(이름, 등급 글, 수준 0 좋음·1 보통·2 주의)]입니다. 자료가 없는 항목은 뺍니다."""
    grades = []
    places = nearest(result)
    if places:
        near = sum(1 for _, _, m, _ in places if walk_minutes(m) <= NEAR_MINUTES)
        grades.append(("생활 편의", *(("좋음", 0) if near >= 5 else ("보통", 1) if near >= 3 else ("아쉬움", 2))))
    air = [AIR_GRADES.index(grade) for _, _, grade in air_facts(result)]
    if air:
        worst = max(air)
        grades.append(("공기", *(("좋음", 0) if worst == 0 else ("대체로 좋음", 0) if worst == 1 and min(air) == 0
                              else ("보통", 1) if worst == 1 else ("나쁨", 2))))
    rail, data, siren = railway(result), noise(result), sirens(result)
    siren_m = min((p["meters"] for p in siren.values() if p), default=None)
    if (rail and rail["meters"] <= 100) or (siren_m is not None and siren_m <= 200):
        level = 2
    elif (rail and rail["meters"] <= 300) or siren_m is not None or any(data.get(k) for k in ("environment", "aircraft", "railway")):
        level = 1
    else:
        level = 0
    grades.append(("소음", ("적음", "보통", "주의")[level], level))
    return grades


def rule_headline(result, grades):
    """AI가 없을 때 쓰는 한 줄 평가입니다."""
    level = {name: lvl for name, _, lvl in grades}
    places = {c: m for c, _, m, _ in nearest(result)}
    if level.get("생활 편의") == 0:
        base = "걸어서 다 되는 역세권" if walk_minutes(places.get("전철역", 10**6)) <= NEAR_MINUTES else "걸어서 다 되는 동네"
    elif level.get("생활 편의") == 1:
        base = "생활 시설이 무난한 동네"
    else:
        base = "걸어서 닿는 시설이 적은 동네"
    rail = railway(result)
    if level.get("소음") == 2:
        source = "지상 철도" if rail and rail["meters"] <= 100 else "사이렌"
        return f"{base}, 다만 {source} 소음은 각오해야 해요"
    if level.get("공기") == 2:
        return f"{base}, 다만 공기는 아쉬워요"
    if level.get("소음") == 1:
        return f"{base}, 소음은 조금 신경 써야 해요"
    return josa(base, ("이에요", "예요"))


VERDICTS = ("추천", "무난", "고민 필요")


def rule_verdict(grades):
    """규칙으로 정하는 입지 판정: 소음·공기가 주의면 고민 필요, 생활 편의가 좋으면 추천, 나머지는 무난."""
    level = {name: lvl for name, _, lvl in grades}
    if level.get("소음") == 2 or level.get("공기") == 2:
        return "고민 필요"
    return "추천" if level.get("생활 편의") == 0 else "무난"


def split_verdict(text):
    """'추천 · 이유' → ('추천', '이유'). 판정이 없으면 ('', 글)."""
    for verdict in VERDICTS:
        for mark in (" · ", "·", ":", " - ", " "):
            if text.startswith(verdict + mark):
                return verdict, text[len(verdict + mark):].strip()
    return "", text


def area_comment(result):
    """Solar로 한 줄 평가를 만들고, 키가 없거나 실패하면 규칙으로 만듭니다. (평가, AI 여부)를 돌려줍니다.
    주소와 개인정보는 보내지 않습니다."""
    if "analysis" in result and result.get("analysis_version") == 4:
        return result["analysis"]
    result.pop("analysis", None)
    places = nearest(result)
    air = air_facts(result)
    rail = railway(result)
    grades = area_grades(result)
    verdict = rule_verdict(grades)
    comment = (f"{verdict} · {rule_headline(result, grades)}", False)
    if places and os.getenv("UPSTAGE_API_KEY"):
        facts = ", ".join(f"{LABELS.get(c, c)} 도보 {walk_minutes(m)}분({m}m)" for c, _, m, _ in places)
        missing = [LABELS.get(c, c) for c in CATEGORIES if c not in {p[0] for p in places}]
        air_text = ", ".join(f"{name} {value:g}㎍/㎥({grade})" for name, value, grade in air)
        prompt = ("너는 공공임대 주택을 고르는 사람에게 생활 입지에 대한 의견을 주는 도우미야. 주어진 시설 도보 시간, 대기질, 지상 철도 거리, "
                  "주변 소음 측정지점 값, 소방서·응급실 거리만 근거로 이 집에서 살기 어떨지 판단해. "
                  "첫 단어는 판정 '추천', '무난', '고민 필요' 중 하나로 쓰고, ' · ' 뒤에 왜 그렇게 보는지 너의 의견을 "
                  "'생활은 편한데 소음 걱정이 적어 오래 살기 좋아요'처럼 35자 안팎 한 문장으로 '~요'로 끝나게 써. "
                  "예) '고민 필요 · 역세권이지만 철길 바로 옆이라 밤에 시끄러울 수 있어요'. "
                  "판정은 입지만 보고 정하고 신청 자격이나 당첨 가능성은 말하지 마. 숫자는 쓰지 말고, 집값·치안·학군처럼 주어지지 않은 사실은 추측하지 마. "
                  "'꼭 신청하세요' 같은 단정은 하지 마.")
        user = f"가장 가까운 시설: {facts}."
        if missing:
            user += f" 반경 1km에서 확인되지 않은 시설: {', '.join(missing)}."
        if air_text:
            user += f" {'최근 한 달 평균' if monthly(result) else '지금'} 대기질: {air_text}."
        if rail:
            user += f" 가장 가까운 지상 철도: {rail['name'] or '이름 없는 선로'} 직선 {rail['meters']}m."
        elif rail is None:
            user += " 반경 1km 안에 지상 철도 없음."
        measured = [fact for _, _, fact in noise_facts(result)]
        if measured:
            user += " 주변 소음 참고(단지에서 잰 값 아님): " + "; ".join(measured) + "."
        try:
            reply = chat([{"role": "system", "content": prompt}, {"role": "user", "content": user}], temperature=0.3)
            lines = [line.strip().removeprefix("한 줄 평가:").strip().strip('"') for line in
                     reply["choices"][0]["message"]["content"].strip().splitlines() if line.strip()]
            if lines:
                said, reason = split_verdict(lines[0])
                # 판정을 빼먹으면 규칙 판정을 붙여 카드에서 늘 같은 모양으로 보여요.
                comment = (f"{said or verdict} · {reason}", True)
        except Exception:
            pass
    result["analysis"] = comment
    result["analysis_version"] = 4
    return comment


def personal_comment(result, household):
    """A안: 입력한 가구 조건(가구원 수·혼인·자녀 같은 고른 값만, 이름·연락처 없음)으로 이 입지가 누구에게 맞는지 한 줄.
    주소·가구 조합마다 한 번만 만들고, Solar 키가 없거나 실패하면 None 이에요."""
    if not os.getenv("UPSTAGE_API_KEY"):
        return None
    places = nearest(result)
    if not places:
        return None
    cache = result.setdefault("personal", {})
    slot = household or "강점"
    if slot in cache:
        return cache[slot]
    facts = ", ".join(f"{LABELS.get(c, c)} 도보 {walk_minutes(m)}분" for c, _, m, _ in places)
    grades = ", ".join(f"{name} {grade}" for name, grade, _ in area_grades(result))
    prompt = ("너는 공공임대 주택을 고르는 사람에게 입지 의견을 주는 도우미야. 주어진 시설 도보 시간과 입지 등급, 사용자의 가구 조건만 근거로 "
              "이 집이 이 가구에게 어떤지 '아이가 있는 집이라면 학교·공원이 가까워 잘 맞아요'처럼 40자 안팎 한 문장으로 '~요'로 끝나게 말해. "
              "가구 조건에 비춰 가장 중요한 장점이나 걱정 하나를 골라. 모른다고 한 조건(가구원 수·혼인·자녀)은 지어내지 말고 아는 조건만 써. 연령대만 알면 「혼자 사는」, 「아이가 있는」처럼 가구 형태를 단정하지 말고 「20대라면」처럼 나이대로만 말해. 숫자는 쓰지 말고, 주어지지 않은 사실(집값·치안·학군 수준)은 추측하지 마. "
              "신청 자격이나 당첨 가능성은 말하지 마.")
    if not household:
        # 가구를 고르지 않았으면 맞춤 대신 이 집에서 가장 두드러진 강점 하나와 그 강점이 맞는 생활을 말해요.
        prompt = ("너는 공공임대 주택을 고르는 사람에게 입지 의견을 주는 도우미야. 주어진 시설 도보 시간과 입지 등급만 근거로 "
                  "이 집 입지에서 가장 두드러진 강점 하나를 골라 '학교와 공원이 가까워 아이 키우는 집에 잘 맞아요'처럼 "
                  "40자 안팎 한 문장으로 '~요'로 끝나게 말해. 숫자는 쓰지 말고, 주어지지 않은 사실(집값·치안·학군 수준)은 추측하지 마. "
                  "신청 자격이나 당첨 가능성은 말하지 마.")
    user = (f"가구 조건: {household}. " if household else "") + f"가까운 시설: {facts}. 입지 등급: {grades}."
    try:
        reply = chat([{"role": "system", "content": prompt}, {"role": "user", "content": user}], temperature=0.3)
        lines = [line.strip().strip('"') for line in reply["choices"][0]["message"]["content"].strip().splitlines() if line.strip()]
    except Exception:
        return None
    cache[slot] = lines[0] if lines else None
    return cache[slot]


def neighborhood_map(address, result):
    point = result["point"]
    # 휠은 페이지를 내리는 데 쓰고, 확대는 +/− 버튼이나 Ctrl(⌘)+휠로만 합니다(WHEEL_SCRIPT).
    map_view = folium.Map(location=point, zoom_start=16, tiles="OpenStreetMap",
                          control_scale=True, height="100%", zoom_control=True, scroll_wheel_zoom=False)
    map_view.get_root().header.add_child(Element(MAP_STYLE))
    folium.Marker(point, tooltip=escape(address),
                  icon=folium.DivIcon(html=f'<div class="home-marker" role="img" aria-label="선택한 주택 위치">{svg_icon("단지")}</div>',
                                      icon_size=(30, 30), icon_anchor=(15, 15), class_name="home-wrap")).add_to(map_view)
    bounds = [list(point)]
    # 가까운 곳부터 놓아야 겹칠 때 가까운 시설 이름표가 제자리에 남습니다.
    for category, name, meters, location in sorted(nearest(result), key=lambda p: p[2]):
        if not location:
            continue
        label = LABELS.get(category, category)
        html = (f'<div class="pin"><span class="pin-dot"></span><span class="pin-label">{svg_icon(category)}'
                f'<span>{escape(label)}</span> <span class="pin-time">{walk_minutes(meters)}분</span></span></div>')
        folium.Marker(location, icon=folium.DivIcon(html=html, icon_size=(0, 0), icon_anchor=(0, 0), class_name="pin-wrap"),
                      popup=folium.Popup(f"{escape(label)} · {escape(name)}<br>직선거리 {meters:,}m · {walking_time(meters)}", max_width=260)
                      ).add_to(map_view)
        bounds.append(list(location))
    if len(bounds) > 1:
        # 왼쪽 위 안내 상자에 핀이 가리지 않도록 그쪽 여백을 넉넉히 둡니다.
        map_view.fit_bounds(bounds, padding_top_left=(40, 210), padding_bottom_right=(110, 40), max_zoom=17)
    map_view.get_root().script.add_child(Element(OVERLAP_SCRIPT % map_view.get_name()))
    map_view.get_root().script.add_child(Element(WHEEL_SCRIPT % map_view.get_name()))
    st.iframe(map_view.get_root().render(), height=MAP_HEIGHT, alt="선택한 주택과 가까운 생활시설 지도")


def air_chips(result):
    """공기 태그를 눌렀을 때 보이는 미세먼지·초미세먼지 칩입니다."""
    period = "한 달 평균 " if monthly(result) else ""
    chips = "".join(f'<span class="air-chip grade-{AIR_GRADES.index(grade)}">{icon("공기")}{name} {period}{grade} {value:g}㎍/㎥</span>'
                    for name, value, grade in air_facts(result))
    return chips or f'<span class="air-chip">{icon("공기")}대기질 자료를 가져오지 못했어요</span>'


def noise_chips(result):
    """소음 태그를 눌렀을 때 보이는 철도·측정지점·소방서·응급실 칩입니다."""
    chips = ""
    rail = railway(result)
    if rail:
        level = railway_level(rail["meters"])
        label = ("철도 소음 적음", "철도 소음 보통", "철도 소음 주의")[level]
        chips += f'<span class="air-chip noise-{level}">{icon("철도")}{escape(rail["name"] or "철도")}에서 {rail["meters"]}m · {label}</span>'
    elif rail is None:
        chips += f'<span class="air-chip noise-0">{icon("철도")}1km 안 지상 철도 없음</span>'
    for kind, label, _ in noise_facts(result):
        # 지상·고가역 여부는 AI 분석 근거로만 쓰고 칩으로는 보이지 않습니다.
        if kind == "station":
            continue
        level = 2 if kind in ("fire", "emergency") and label.endswith("주의") else 1
        chips += f'<span class="air-chip noise-{level}">{icon("철도" if kind == "railway" else "소음")}{escape(label)}</span>'
    return chips or f'<span class="air-chip noise-0">{icon("소음")}주변에서 큰 소음원을 찾지 못했어요</span>'


def source_notes(result):
    """화면 맨 아래 출처 문단에 넣을 대기질·소음 출처입니다."""
    air = result.get("air") or {}
    span = f"{air['start'][5:10].replace('-', '/')}–{air['end'][5:10].replace('-', '/')} 평균" if monthly(result) and air.get("start") and air.get("end") else ""
    stamp = str(air.get("time") or "").replace("T", " ")
    when = span or (f"{stamp} 기준" if stamp else "")
    notes = [f"대기질 {when + ', ' if when else ''}주변 격자의 모델 추정치 · "
             '<a href="https://open-meteo.com/en/docs/air-quality-api" target="_blank">Open-Meteo · CAMS</a>']
    rail = railway(result)
    measured = noise_facts(result)
    if rail is None or rail:
        notes.append('철도 소음은 측정값이 아니라 지상 선로까지 직선거리로 본 참고 정보 '
                     '(<a href="https://www.openstreetmap.org/copyright" target="_blank">© OpenStreetMap</a>)')
    if any(kind in ("environment", "aircraft", "railway") for kind, _, _ in measured):
        notes.append("소음 측정값은 한국환경공단 측정지점의 평균(환경소음 2025년, 항공기·철도 2024년)으로 단지에서 잰 값이 아님")
    if any(kind == "station" for kind, _, _ in measured):
        notes.append("역 정보 서울교통공사")
    if any(kind in ("fire", "emergency") for kind, _, _ in measured):
        notes.append("소방서·응급실 카카오맵 장소 검색(반경 500m)")
    return notes


TAG_ICONS = {"생활 편의": "걷기", "공기": "공기", "소음": "소음", "출근": "출근"}
# style.css의 상태 색 토큰(좋음·보통·주의)을 그대로 씁니다.
LEVEL_COLORS = {0: ("var(--good-bg)", "var(--good)"), 1: ("var(--neutral-bg)", "var(--neutral)"), 2: ("var(--warn-bg)", "var(--warn)")}


def render_summary(result, commute=None, add_place=None, household=None, basis=None):
    """한 줄 평가와 태그 줄입니다. 공기·소음·출퇴근 태그를 누르면 그 내용만 아래에 펼치고, 고른 태그를 돌려줍니다.

    commute는 dict(kind, minutes, level), add_place는 태그 줄 끝에 '＋ 회사·학교'를 그리는 함수입니다.
    """
    headline, by_ai = area_comment(result)
    verdict, reason = split_verdict(headline)
    grades = area_grades(result)
    badge = f'<span class="verdict v{VERDICTS.index(verdict)}">{verdict}</span> ' if verdict else ""
    st.html(f'<span class="as-label">{"AI 입지 의견 · 참고용" if by_ai else "입지 분석"}</span>'
            f'<div class="as-head">{badge}{escape(reason)}</div>')
    # 저장된 판정 한 줄(B안) 아래에, 입력한 가구 조건으로 그 자리에서 만든 맞춤 의견(A안)을 덧붙여요.
    # 가구를 고르지 않았으면 같은 자리에 이 집의 강점을 보여 줘요.
    with st.spinner("내 가구에 맞는지 살펴보고 있어요." if household else "이 집의 강점을 살펴보고 있어요."):
        mine = personal_comment(result, household)
    if mine:
        label = basis or ("내 가구 기준" if household else "이 집의 강점")
        st.html(f'<p class="as-personal"><b>{escape(label)}</b> · {escape(mine)}</p>')
    labels, levels = {}, []
    for name, grade, level in grades:
        if name != "생활 편의":
            labels[name] = f"{name} {grade}"
            levels.append(level)
    if commute:
        minutes = commute.get("minutes")
        labels["출근"] = f"{commute['kind']}까지 {minutes}분" if minutes else f"{commute['kind']}까지 경로 없음"
        levels.append(commute["level"])
    state = st.session_state
    if "area_pick_next" in state:
        state.area_pick = state.pop("area_pick_next")
    if state.get("area_pick") not in labels:
        state.pop("area_pick", None)
    row = st.container(horizontal=True, vertical_alignment="center", key="area_tags")
    life = next(((grade, level) for name, grade, level in grades if name == "생활 편의"), None)
    if life:
        row.html(f'<span class="as-tag lv-{life[1]}">{icon("걷기")}생활 편의 {life[0]}</span>')
    # 태그마다 등급 색을 칠합니다(선택지 순서대로).
    colors = "".join(f'.st-key-area_pick button:nth-of-type({i}){{background:{LEVEL_COLORS[lv][0]};color:{LEVEL_COLORS[lv][1]}}}'
                     for i, lv in enumerate(levels, 1))
    st.html(f"<style>{colors}</style>")
    pick = row.pills("자세히 볼 항목", list(labels), key="area_pick", format_func=labels.get, label_visibility="collapsed")
    if add_place:
        with row:
            add_place()
    if pick == "공기":
        st.html(f'<div class="as-box"><div class="air-chips">{air_chips(result)}</div></div>')
    elif pick == "소음":
        st.html(f'<div class="as-box"><div class="air-chips">{noise_chips(result)}</div></div>')
    return pick


def facility_groups(result):
    """시설 종류마다 반경 1km 안의 곳을 가까운 순으로 모아, 가장 가까운 곳이 가까운 종류부터 돌려줍니다."""
    groups = []
    for category in CATEGORIES:
        places = result.get("nearby", {}).get(category, [])
        if isinstance(places, tuple):  # 이전 세션에 저장된 한 곳짜리 결과
            places = [dict(name=places[0], meters=places[1], point=result.get("points", {}).get(category))]
        groups.append((category, sorted((i for i in places if i.get("meters", 1001) <= 1000), key=lambda i: i["meters"])))
    return sorted(groups, key=lambda group: group[1][0]["meters"] if group[1] else 10**9)


def render_facility_list(address, result):
    """지도 바로 아래 시설 목록입니다(카카오맵을 못 쓸 때). 카카오맵은 kakao_view가 같은 모양으로 그립니다."""
    street = result.get("address") or (DEMO_ADDRESS if result["demo"] else address)

    def link(item):
        return item.get("url") or ("https://map.kakao.com/link/search/" +
                                   quote(" ".join(street.split()[:3]) + " " + item["name"], safe=""))

    groups = facility_groups(result)
    near = sum(1 for _, items in groups if items and walk_minutes(items[0]["meters"]) <= NEAR_MINUTES)
    bars = "".join(f'<i class="{"none" if not items else "" if walk_minutes(items[0]["meters"]) <= NEAR_MINUTES else "far"}"></i>'
                   for _, items in groups)
    rows = []
    for category, items in groups:
        label = escape(LABELS.get(category, category))
        if not items:
            rows.append(f'<div class="fl-row none"><div class="fl-head"><span class="fl-ic">{icon(category)}</span>'
                        f'<span class="fl-nm"><small>{label}</small><b>1km 안에서 찾지 못했어요</b></span></div></div>')
            continue
        first = items[0]
        far = " far" if walk_minutes(first["meters"]) > NEAR_MINUTES else ""
        more = "".join(f'<a class="fl-next" href="{link(i)}" target="_blank" rel="noopener noreferrer">'
                       f'<span>{escape(i["name"])}</span><span>{walk_minutes(i["meters"])}분</span></a>' for i in items[1:3])
        rows.append(f'<details class="fl-row{far}"><summary class="fl-head"><span class="fl-ic">{icon(category)}</span>'
                    f'<span class="fl-nm"><small>{label}</small><b>{escape(first["name"])}</b></span>'
                    f'<span class="fl-mn"><b>{walk_minutes(first["meters"])}분</b><small>{first["meters"]:,}m</small></span>'
                    f'<span class="fl-chev" aria-hidden="true">⌄</span></summary><div class="fl-more">'
                    f'{more or "<span class=fl-empty>1km 안에 다른 곳은 없어요</span>"}'
                    f'<a class="fl-map" href="{link(first)}" target="_blank" rel="noopener noreferrer">카카오맵에서 보기 ↗</a></div></details>')
    st.html(f'<div class="fl"><div class="fl-sum"><b>가까운 시설</b><span>도보 {NEAR_MINUTES}분 안에 <em>{len(groups)}종 중 {near}종</em></span>'
            f'<span class="fl-bar" aria-hidden="true">{bars}</span><span class="fl-note">반경 1km · 직선거리를 분당 {WALK}m로 걸은 시간</span></div>'
            f'<div class="fl-grid">{"".join(rows)}</div></div>')


def render_details(address, result, notes=()):
    """화면 맨 아래 출처 문단: 시설·대기질·소음 자료와 notes(대중교통 등)의 출처를 한데 모읍니다."""
    if result.get("facilities_failed"):
        st.caption("시설 검색 서비스 응답이 지연되어 일부 정보가 누락됐습니다. 잠시 후 다시 확인해 주세요.")
    if result.get("source") == "kakao":
        facility = "시설 카카오맵 장소 검색(반경 1km, 공원은 검색어로 찾아 일부 빠질 수 있음) · 버스정류장 국토교통부 전국 버스정류장 위치정보"
    elif result["demo"]:
        facility = f'시연 거리 <a href="{DEMO_SOURCE}" target="_blank">클러스테드 단지 정보</a>(자료에 없는 시설은 표시하지 않음)'
    else:
        facility = '시설 반경 1km 내 공개 검색 결과 · <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap 기여자</a>'
    st.html('<p class="area-src"><b>출처</b> ' + " · ".join([facility, *source_notes(result), *notes]) + "</p>")