export default function ({data, setStateValue}) {
  const key = data.key;
  if (!data.hydrated) {
    let items = [], available = true;
    try {
      const saved = JSON.parse(localStorage.getItem(key) || "[]");
      if (Array.isArray(saved)) items = saved;
    } catch (_) { available = false; }
    setStateValue("loaded", {items, available});
    return;
  }
  try {
    if (data.items.length) localStorage.setItem(key, JSON.stringify(data.items));
    else localStorage.removeItem(key);
  } catch (_) { /* 저장이 막혀도 지금 화면의 비교 목록은 그대로 둡니다. */ }
}
