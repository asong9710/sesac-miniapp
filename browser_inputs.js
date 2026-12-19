export default function ({data, setStateValue}) {
  const key = "salpyeojip.search-inputs.v1";
  if (!data.hydrated) {
    let values = {}, available = true;
    try {
      const saved = JSON.parse(localStorage.getItem(key) || "{}");
      if (saved && typeof saved === "object" && !Array.isArray(saved)) values = saved;
    } catch (_) { available = false; }
    setStateValue("loaded", {values, available});
    return;
  }
  try { localStorage.setItem(key, JSON.stringify(data.values)); }
  catch (_) { /* 저장이 차단되어도 현재 화면 입력은 유지합니다. */ }
}
