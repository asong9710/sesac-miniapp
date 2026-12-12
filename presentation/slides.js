"use strict";
(() => {
  const slides = [...document.querySelectorAll(".slide")];
  const tabs = [...document.querySelectorAll("[data-slide]")];
  const settingsDialog = document.querySelector("#settings-dialog");
  const names = ["핵심 가치", "해결할 문제", "후보 좁히기", "구현과 근거", "주변 환경과 시연"];
  const storeKey = "salpyeojip-presentation-app-url";
  let current = 0;

  function resize() {
    document.documentElement.style.setProperty("--scale", Math.min(innerWidth / 1440, innerHeight / 810));
  }

  function show(index) {
    const next = Math.max(0, Math.min(slides.length - 1, index));
    slides.forEach((slide, i) => {
      slide.hidden = i !== next;
      slide.classList.toggle("is-active", i === next);
    });
    current = next;
    tabs.forEach((tab, i) => {
      if (i === current) tab.setAttribute("aria-current", "step");
      else tab.removeAttribute("aria-current");
    });
    document.querySelector("#page-counter").replaceChildren(
      document.createTextNode(String(current + 1).padStart(2, "0") + " "),
      Object.assign(document.createElement("span"), { textContent: "/ 05" })
    );
    document.querySelector("#section-name").textContent = names[current];
    document.querySelector('[data-action="prev"]').disabled = current === 0;
    document.querySelector('[data-action="next"]').disabled = current === slides.length - 1;
    document.querySelector("#slide-announcement").textContent = `${current + 1}장, ${names[current]}`;
    try { history.replaceState(null, "", `#${current + 1}`); } catch (_) { /* 파일 직접 열기에서도 이동을 유지합니다. */ }
  }

  function fromHash() {
    const match = location.hash.match(/^#([1-5])$/);
    show(match ? Number(match[1]) - 1 : 0);
  }

  function setAppUrl(raw) {
    const url = new URL(raw);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) {
      throw new Error("사용할 수 없는 앱 주소");
    }
    const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
    document.querySelector("#demo-link").href = url.href;
    document.querySelector("#app-address").textContent = local ? `${url.host} · 발표 컴퓨터에서 실행` : url.host;
    document.querySelector("#app-url").value = url.href;
    return url.href;
  }

  async function fullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch (_) {
      document.querySelector('[data-action="fullscreen"]').title = "브라우저의 전체 화면 메뉴를 사용해 주세요.";
    }
  }

  function action(name) {
    if (name === "prev") show(current - 1);
    if (name === "next") show(current + 1);
    if (name === "fullscreen") fullscreen();
    if (name === "settings" && !settingsDialog.open) {
      document.querySelector("#url-error").textContent = "";
      settingsDialog.showModal();
    }
  }

  document.addEventListener("click", event => {
    const control = event.target.closest("[data-action],[data-slide],[data-close],[data-filter]");
    if (control) {
      if (control.disabled) return;
      if (control.hasAttribute("data-action")) action(control.dataset.action);
      if (control.hasAttribute("data-slide")) show(Number(control.dataset.slide));
      if (control.hasAttribute("data-close")) settingsDialog.close();
      if (control.hasAttribute("data-filter")) {
        const budget = control.dataset.filter === "budget";
        document.querySelector(".filter-layout").dataset.focus = budget ? "budget" : "eligibility";
        document.querySelectorAll("[data-filter]").forEach(button => button.setAttribute("aria-pressed", String(button === control)));
        document.querySelector("#filter-explanation").textContent = budget
          ? "같은 주택·순위·전환 조건의 보증금과 월세를 함께 비교합니다."
          : "지원하는 공고의 원문에서 확인한 기준만 비교합니다.";
      }
      return;
    }
    if (event.target.closest("a,input,label,dialog") || settingsDialog.open || window.getSelection()?.toString()) return;
    if (event.target.closest(".slide")) show(current + 1);
  });

  document.addEventListener("keydown", event => {
    if (event.altKey || event.ctrlKey || event.metaKey || settingsDialog.open || event.target.closest("input,textarea,select,[contenteditable]")) return;
    if (event.target.closest("button,a") && ["Enter", " "].includes(event.key)) return;
    if (["ArrowRight", "ArrowDown", "PageDown", " "].includes(event.key)) { event.preventDefault(); show(current + 1); }
    if (["ArrowLeft", "ArrowUp", "PageUp"].includes(event.key)) { event.preventDefault(); show(current - 1); }
    if (event.key === "Home") { event.preventDefault(); show(0); }
    if (event.key === "End") { event.preventDefault(); show(slides.length - 1); }
    if (event.key.toLowerCase() === "f") fullscreen();
  });

  document.querySelector("#settings-form").addEventListener("submit", event => {
    event.preventDefault();
    try {
      const url = setAppUrl(document.querySelector("#app-url").value.trim());
      try { localStorage.setItem(storeKey, url); } catch (_) { /* 저장을 막는 브라우저에서도 현재 주소는 적용합니다. */ }
      settingsDialog.close();
    } catch (_) {
      document.querySelector("#url-error").textContent = "http 또는 https로 시작하며 로그인 정보가 없는 앱 주소를 입력해 주세요.";
    }
  });

  settingsDialog.addEventListener("click", event => {
    if (event.target !== settingsDialog) return;
    const box = settingsDialog.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) settingsDialog.close();
  });
  let saved = "";
  try { saved = localStorage.getItem(storeKey) || ""; } catch (_) {}
  try { setAppUrl(saved || "http://localhost:8501/"); } catch (_) { setAppUrl("http://localhost:8501/"); }
  addEventListener("resize", resize);
  addEventListener("hashchange", fromHash);
  resize();
  fromHash();
})();
