"""카카오맵 JavaScript SDK로 지도, 주소 검색, 주변 시설 검색을 브라우저에서 처리합니다.

KAKAO_MAP_API_KEY 는 JavaScript 키입니다. JavaScript 키는 서버에서 로컬 REST API를 부를 수 없고,
카카오 개발자 콘솔에 등록한 사이트 도메인에서만 동작합니다. 그래서 검색은 지도 SDK의 services
라이브러리로 브라우저에서 하고, 결과만 Streamlit으로 돌려받습니다.
"""
import hashlib
import json

import streamlit as st

from neighborhood_view import CATEGORIES, LABELS, MAP_HEIGHT, NEAR_MINUTES, WALK, ICONS

CSS = """
.km-root{position:relative;width:100%}
.km-box{position:relative;width:100%;height:MAP_HEIGHTpx;background:var(--warm-paper,#F6F1E3)}
.km-ring{position:absolute;right:10px;bottom:10px;z-index:3;background:#fff;border:1px solid var(--warm-line,#EDE7D6);border-radius:999px;padding:3px 10px;font-size:12px;color:var(--warm-muted,#706D67)}
.km-pin.on .km-label{border-color:var(--ac-text,#8F6200);background:var(--ac-soft,#FFF6D6);color:var(--ac-text,#8F6200);box-shadow:0 0 0 1px var(--ac-text,#8F6200)}
.km-pin.on{z-index:4}
.km-pin.dim{opacity:.35}
.km-map{position:absolute;inset:0}
.wheel-hint{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);z-index:1000;background:#fff;border:1px solid var(--warm-line,#EDE7D6);border-radius:8px;padding:6px 12px;font-size:13px;color:var(--warm-ink,#1A1814);pointer-events:none;opacity:0;transition:opacity .2s}
.wheel-hint.show{opacity:1}
.km-loading{position:absolute;inset:0;display:grid;place-items:center;color:var(--warm-muted,#706D67);font-size:14px}
.km-home{width:30px;height:30px;border-radius:50%;background:var(--ac,#FFC400);border:3px solid var(--ac-on,#1A1814);box-shadow:0 2px 8px var(--warm-shadow,rgba(26,24,20,.26));display:grid;place-items:center;color:var(--ac-on,#1A1814);box-sizing:border-box}
.km-icon{width:14px;height:14px;flex:0 0 auto;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.km-home .km-icon{width:15px;height:15px;stroke-width:2.2}
.km-pin{position:relative;width:0;height:0;font-family:inherit}
.km-dot{position:absolute;left:-6px;top:-6px;z-index:2;width:12px;height:12px;border-radius:50%;background:var(--warm-body,#4A4845);border:2px solid #fff;box-shadow:0 1px 4px var(--warm-shadow,rgba(26,24,20,.26));box-sizing:border-box}
.km-line{position:absolute;left:0;top:-1px;height:2px;background:var(--warm-faint,#C0B9A6);transform-origin:0 50%;display:none;z-index:1}
.km-label{position:absolute;left:0;top:0;z-index:3;cursor:pointer;display:flex;align-items:center;gap:4px;background:#fff;border:1px solid var(--warm-line,#EDE7D6);border-radius:999px;padding:3px 10px;font-size:13px;font-weight:700;color:var(--warm-ink,#1A1814);white-space:nowrap;box-shadow:0 1px 5px rgba(60,44,28,.14)}
.km-label .km-icon{color:var(--warm-muted,#706D67)}
.km-time{color:var(--warm-ink,#1A1814)}
""".replace("MAP_HEIGHT", str(MAP_HEIGHT))

JS = """
const SEARCHES = [
  {cat: '편의점', code: 'CS2'}, {cat: '약국', code: 'PM9'}, {cat: '학교', code: 'SC4'}, {cat: '전철역', code: 'SW8'},
  {cat: '공원', keyword: '공원', match: r => /공원/.test(r.category_name)},
  {cat: '버스정류장', keyword: '버스정류장', match: r => /정류장|버스/.test(r.category_name + r.place_name)},
];

function svg(path) { return `<svg class="km-icon" viewBox="0 0 24 24" aria-hidden="true">${path}</svg>`; }

// 서울·경기 주소인지 확인합니다.
const inRegion = a => /^(서울|경기)/.test(a || '');

function locate(data, done, fail) {
  const S = kakao.maps.services;
  if (data.point) return done({lat: data.point[0], lng: data.point[1], address: data.label});
  new S.Geocoder().addressSearch(data.query, (res, status) => {
    const hit = status === S.Status.OK && res.find(r => inRegion((r.road_address || {}).address_name || r.address_name));
    if (hit) return done({lat: +hit.y, lng: +hit.x, address: (hit.road_address || {}).address_name || hit.address_name});
    // 주소로 못 찾으면 건물·장소 이름으로 한 번 더 찾습니다.
    new S.Places().keywordSearch(data.query, (res2, status2) => {
      const place = status2 === S.Status.OK && res2.find(r => inRegion(r.road_address_name || r.address_name));
      if (place) return done({lat: +place.y, lng: +place.x, address: `${place.road_address_name || place.address_name} (${place.place_name})`});
      fail(status === S.Status.ERROR || status2 === S.Status.ERROR ? 'error' : 'not_found');
    });
  });
}

function searchNearby(center) {
  const S = kakao.maps.services, places = new S.Places();
  const options = {location: new kakao.maps.LatLng(center.lat, center.lng), radius: 1000, sort: S.SortBy.DISTANCE};
  return Promise.all(SEARCHES.map(s => new Promise(resolve => {
    const all = [];
    const done = (res, status, pagination) => {
      if (status === S.Status.OK) {
        all.push(...res.filter(r => !s.match || s.match(r)));
        if (pagination && pagination.hasNextPage) return pagination.nextPage();
      }
      const rows = all.map(r => ({name: r.place_name, meters: Math.round(+r.distance), point: [+r.y, +r.x], url: r.place_url}))
        .filter(r => r.meters <= 1000).sort((a, b) => a.meters - b.meters);
      resolve([s.cat, rows]);
    };
    if (s.code) places.categorySearch(s.code, done, options);
    else places.keywordSearch(s.keyword, done, options);
  }))).then(entries => Object.fromEntries(entries.filter(([, rows]) => rows.length)));
}

function draw(root, data, center, nearby) {
  const K = kakao.maps;
  root.querySelector('.km-loading')?.remove();
  const el = root.querySelector('.km-map');
  const home = new K.LatLng(center.lat, center.lng);
  // 휠은 페이지를 내리는 데 쓰고, 확대는 +/− 버튼이나 Ctrl(⌘)+휠로만 합니다.
  const map = new K.Map(el, {center: home, level: 4, scrollwheel: false});
  map.addControl(new K.ZoomControl(), K.ControlPosition.RIGHT);
  const hint = document.createElement('div');
  hint.className = 'wheel-hint';
  hint.textContent = 'Ctrl + 휠로 확대해요';
  el.parentElement.appendChild(hint);
  let hintTimer;
  el.addEventListener('wheel', e => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      map.setLevel(map.getLevel() + (e.deltaY < 0 ? -1 : 1));
      return;
    }
    hint.classList.add('show');
    clearTimeout(hintTimer);
    hintTimer = setTimeout(() => hint.classList.remove('show'), 1200);
  }, {passive: false});
  const homeEl = document.createElement('div');
  homeEl.className = 'km-home';
  homeEl.setAttribute('role', 'img');
  homeEl.setAttribute('aria-label', '선택한 주택 위치');
  homeEl.innerHTML = svg(data.icons['단지']);
  new K.CustomOverlay({position: home, content: homeEl, xAnchor: 0.5, yAnchor: 0.5, zIndex: 3, map});
  // 단지에서 걸어서 10분 거리(직선)를 점선 원으로 그립니다.
  new K.Circle({center: home, radius: 10 * data.walk, strokeWeight: 1.5, strokeColor: '#8F6200', strokeOpacity: 0.9,
                strokeStyle: 'dash', fillOpacity: 0, map});
  const bounds = new K.LatLngBounds();
  bounds.extend(home);
  const pins = [];
  const nearest = Object.entries(nearby).map(([cat, rows]) => [cat, rows[0]]).sort((a, b) => a[1].meters - b[1].meters);
  for (const [cat, item] of nearest) {
    const pos = new K.LatLng(item.point[0], item.point[1]);
    const pin = document.createElement('div');
    pin.className = 'km-pin';
    const label = data.labels[cat] || cat;
    pin.title = `${label} · ${item.name} · 직선거리 ${item.meters.toLocaleString()}m`;
    pin.innerHTML = `<span class="km-line"></span><span class="km-dot"></span><span class="km-label">${svg(data.icons[cat])}<span></span> <span class="km-time"></span></span>`;
    pin.querySelector('.km-label > span').textContent = label;
    pin.querySelector('.km-time').textContent = `${Math.max(1, Math.round(item.meters / data.walk))}분`;
    pin.dataset.cat = cat;
    pin.querySelector('.km-label').addEventListener('click', () => pick(cat, true));
    new K.CustomOverlay({position: pos, content: pin, xAnchor: 0, yAnchor: 0, zIndex: 2, map});
    pins.push(pin);
    bounds.extend(pos);
  }
  // 왼쪽 위 안내 상자에 핀이 가리지 않게 위쪽 여백을 넉넉히 둡니다(위, 오른쪽, 아래, 왼쪽).
  // 지도 상자의 크기가 정해진 뒤에 맞춰야 하므로, 크기가 바뀔 때마다 다시 맞춥니다.
  // 안내 상자 높이만큼 위쪽 여백을 둡니다(주소 직접 입력이면 상자가 더 깁니다).
  const panelBox = () => document.querySelector('.st-key-area_panel')?.getBoundingClientRect();
  const fit = () => {
    if (!el.offsetWidth || !el.offsetHeight) return;
    map.relayout();
    const panel = panelBox(), top = el.getBoundingClientRect().top;
    const padTop = panel && panel.bottom > top ? Math.min(el.offsetHeight / 2, panel.bottom - top + 24) : 60;
    if (pins.length) map.setBounds(bounds, padTop, 90, 50, 70);
    else map.setCenter(home);
  };
  // 이름표를 가까운 순서로 놓습니다. 점 오른쪽(또는 왼쪽)에 놓을 자리가 없으면,
  // 단지에서 멀어지는 쪽부터 점 둘레를 돌며 빈자리를 찾아 이름표를 빼고 가는 선으로 점과 잇습니다.
  const overlaps = (a, b) => a.left < b.right + 3 && b.left < a.right + 3 && a.top < b.bottom + 3 && b.top < a.bottom + 3;
  const resolve = () => {
    const area = el.getBoundingClientRect();
    const homeBox = homeEl.getBoundingClientRect();
    const hx = homeBox.left + homeBox.width / 2, hy = homeBox.top + homeBox.height / 2;
    const placed = [homeBox, ...pins.map(pin => pin.querySelector('.km-dot').getBoundingClientRect())];
    const panel = panelBox();
    if (panel) placed.push(panel);
    const inside = r => r.left >= area.left + 4 && r.right <= area.right - 48 && r.top >= area.top + 4 && r.bottom <= area.bottom - 24;
    for (const pin of pins) {
      const label = pin.querySelector('.km-label'), line = pin.querySelector('.km-line');
      const dot = pin.querySelector('.km-dot').getBoundingClientRect();
      const cx = dot.left + dot.width / 2, cy = dot.top + dot.height / 2;
      const w = label.offsetWidth, h = label.offsetHeight;
      const away = Math.hypot(cx - hx, cy - hy) > 2 ? Math.atan2(cy - hy, cx - hx) : -Math.PI / 2;
      const tries = [{dx: 10, dy: -h / 2}, {dx: -10 - w, dy: -h / 2}];
      for (const r of [46, 70, 96, 124, 156])
        for (const k of [0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6]) {
          const a = away + k * Math.PI / 6;
          tries.push({dx: r * Math.cos(a) - w / 2, dy: r * Math.sin(a) - h / 2, r, a});
        }
      const box = t => ({left: cx + t.dx, right: cx + t.dx + w, top: cy + t.dy, bottom: cy + t.dy + h});
      const pick = tries.find(t => inside(box(t)) && !placed.some(b => overlaps(box(t), b))) || tries[0];
      label.style.transform = `translate(${pick.dx}px, ${pick.dy}px)`;
      line.style.display = pick.r ? 'block' : 'none';
      if (pick.r) {
        line.style.width = `${pick.r}px`;
        line.style.transform = `rotate(${pick.a}rad)`;
      }
      placed.push(box(pick));
    }
  };
  K.event.addListener(map, 'idle', resolve);
  const ring = document.createElement('div');
  ring.className = 'km-ring';
  ring.textContent = '점선 원 = 도보 10분';
  el.parentElement.appendChild(ring);
  const list = buildList(data, nearby, cat => pick(cat, false));
  root.appendChild(list);
  // 목록 줄과 지도 핀을 서로 강조합니다. 펼친 줄이 있으면 그 시설을 계속 강조합니다.
  const rowOf = cat => list.querySelector(`.fl-row[data-cat="${cat}"]`);
  const opened = () => list.querySelector('.fl-row.open')?.dataset.cat || null;
  const mark = cat => {
    for (const pin of pins) {
      pin.classList.toggle('on', pin.dataset.cat === cat);
      pin.classList.toggle('dim', Boolean(cat) && pin.dataset.cat !== cat);
    }
    list.querySelectorAll('.fl-row').forEach(row => row.classList.toggle('on', row.dataset.cat === cat));
  };
  function pick(cat, fromMap) {
    const row = rowOf(cat);
    if (!row) return;
    const was = row.classList.contains('open');
    list.querySelectorAll('.fl-row.open').forEach(r => r.classList.remove('open'));
    if (!was || fromMap) row.classList.add('open');
    if (fromMap) row.scrollIntoView({block: 'nearest', behavior: 'smooth'});
    mark(opened());
  }
  list.querySelectorAll('.fl-row[data-cat]').forEach(row => {
    row.addEventListener('mouseenter', () => mark(row.dataset.cat));
    row.addEventListener('mouseleave', () => mark(opened()));
  });
  let width = 0;
  new ResizeObserver(() => { if (el.offsetWidth !== width) { width = el.offsetWidth; fit(); } }).observe(el);
  requestAnimationFrame(fit);
}

const esc = text => String(text).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]);

// 지도 아래 시설 목록: 도보 5분 요약, 시설 종류마다 가장 가까운 곳 한 줄, 누르면 다음 두 곳과 카카오맵 링크.
function buildList(data, nearby, onPick) {
  const minutes = m => Math.max(1, Math.round(m / data.walk));
  const link = item => item.url || 'https://map.kakao.com/link/search/' + encodeURIComponent(item.name);
  const groups = data.categories.map(cat => [cat, (nearby[cat] || []).filter(i => i.meters <= 1000).sort((a, b) => a.meters - b.meters)]);
  groups.sort((a, b) => (a[1][0] ? a[1][0].meters : 1e9) - (b[1][0] ? b[1][0].meters : 1e9));
  const near = groups.filter(([, items]) => items[0] && minutes(items[0].meters) <= data.near).length;
  const bars = groups.map(([, items]) => `<i class="${!items[0] ? 'none' : minutes(items[0].meters) <= data.near ? '' : 'far'}"></i>`).join('');
  const rows = groups.map(([cat, items]) => {
    const label = esc(data.labels[cat] || cat), first = items[0];
    if (!first) return `<div class="fl-row none"><div class="fl-head"><span class="fl-ic">${svg(data.icons[cat])}</span>`
      + `<span class="fl-nm"><small>${label}</small><b>1km 안에서 찾지 못했어요</b></span></div></div>`;
    const far = minutes(first.meters) > data.near ? ' far' : '';
    const more = items.slice(1, 3).map(i => `<a class="fl-next" href="${esc(link(i))}" target="_blank" rel="noopener noreferrer">`
      + `<span>${esc(i.name)}</span><span>${minutes(i.meters)}분</span></a>`).join('');
    return `<div class="fl-row${far}" data-cat="${esc(cat)}"><div class="fl-head" role="button" tabindex="0" aria-expanded="false">`
      + `<span class="fl-ic">${svg(data.icons[cat])}</span><span class="fl-nm"><small>${label}</small><b>${esc(first.name)}</b></span>`
      + `<span class="fl-mn"><b>${minutes(first.meters)}분</b><small>${first.meters.toLocaleString()}m</small></span>`
      + `<span class="fl-chev" aria-hidden="true">⌄</span></div>`
      + `<div class="fl-more">${more || '<span class="fl-empty">1km 안에 다른 곳은 없어요</span>'}`
      + `<a class="fl-map" href="${esc(link(first))}" target="_blank" rel="noopener noreferrer">카카오맵에서 보기 ↗</a></div></div>`;
  }).join('');
  const list = document.createElement('div');
  list.className = 'fl';
  list.innerHTML = `<div class="fl-sum"><b>가까운 시설</b><span>도보 ${data.near}분 안에 <em>${groups.length}종 중 ${near}종</em></span>`
    + `<span class="fl-bar" aria-hidden="true">${bars}</span><span class="fl-note">반경 1km · 직선거리를 분당 ${data.walk}m로 걸은 시간</span></div>`
    + `<div class="fl-grid">${rows}</div>`;
  list.querySelectorAll('.fl-row[data-cat] .fl-head').forEach(head => {
    const go = () => { onPick(head.parentElement.dataset.cat); };
    head.addEventListener('click', go);
    head.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
  });
  new MutationObserver(() => list.querySelectorAll('.fl-row[data-cat]').forEach(row =>
    row.querySelector('.fl-head').setAttribute('aria-expanded', row.classList.contains('open')))).observe(list, {subtree: true, attributeFilter: ['class']});
  return list;
}

function loadSdk(appkey, ready, fail) {
  if (window.kakao && window.kakao.maps && window.kakao.maps.load) return window.kakao.maps.load(ready);
  let script = document.getElementById('kakao-map-sdk');
  if (script && script.dataset.failed) return fail();
  if (!script) {
    script = document.createElement('script');
    script.id = 'kakao-map-sdk';
    script.src = 'https://dapi.kakao.com/v2/maps/sdk.js?autoload=false&libraries=services&appkey=' + encodeURIComponent(appkey);
    script.addEventListener('error', () => { script.dataset.failed = '1'; }, {once: true});
    document.head.appendChild(script);
  }
  script.addEventListener('load', () => window.kakao.maps.load(ready), {once: true});
  script.addEventListener('error', fail, {once: true});
}

export default function(component) {
  const {data, setStateValue, parentElement} = component;
  let root = parentElement.querySelector('.km-root');
  if (!root) {
    root = document.createElement('div');
    root.className = 'km-root';
    parentElement.appendChild(root);
  }
  const signature = JSON.stringify([data.query, data.point, Boolean(data.nearby)]);
  if (root.dataset.signature === signature) return;
  root.dataset.signature = signature;
  root.innerHTML = '<div class="km-box"><div class="km-map"></div><div class="km-loading">카카오맵에서 주변 시설을 찾고 있어요…</div></div>';
  const report = value => setStateValue('result', {query: data.query, ...value});
  loadSdk(data.appkey, () => {
    locate(data, center => {
      if (data.nearby) return draw(root, data, center, data.nearby);
      searchNearby(center).then(nearby => {
        draw(root, data, center, nearby);
        report({status: 'ok', point: [center.lat, center.lng], address: center.address, nearby});
      });
    }, status => {
      root.querySelector('.km-loading').textContent = '카카오맵에서 위치를 찾지 못했어요.';
      report({status});
    });
  }, () => report({status: 'sdk_error'}));
}
"""

_component = st.components.v2.component("salpyeojip_kakao_map", css=CSS, js=JS, isolate_styles=False)


def kakao_map(appkey, query, point=None, label=None, nearby=None):
    """카카오맵을 그리고, 새로 검색했으면 그 결과(dict)를 돌려줍니다. 아직이면 None입니다."""
    key = "kakao_" + hashlib.sha256(json.dumps([query, point]).encode()).hexdigest()[:12]
    result = _component(key=key, data=dict(appkey=appkey, query=query, point=point, label=label or query, nearby=nearby,
                                           walk=WALK, near=NEAR_MINUTES, categories=list(CATEGORIES), labels=LABELS, icons=ICONS),
                        on_result_change=lambda: None)
    value = result.get("result") if hasattr(result, "get") else getattr(result, "result", None)
    return value if value and value.get("query") == query else None


def to_geo(value, demo=False):
    """카카오맵 검색 결과를 입지 분석 결과 형식으로 바꿉니다."""
    nearby = {category: [dict(name=i["name"], meters=int(i["meters"]), point=tuple(i["point"]), url=i.get("url"))
                         for i in value.get("nearby", {}).get(category, [])]
              for category in CATEGORIES if value.get("nearby", {}).get(category)}
    return dict(demo=demo, source="kakao", point=tuple(value["point"]), address=value.get("address"),
                nearby=nearby, places={c: (items[0]["name"], items[0]["meters"]) for c, items in nearby.items()},
                points={c: items[0]["point"] for c, items in nearby.items()}, facilities_failed=False,
                facility_radius=1000)
