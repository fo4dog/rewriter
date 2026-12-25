const PANE_SIZE_KEY = "rewriter-pane-size";
const comparePanes = document.querySelector(".compare");

function readPaneSize() {
  const raw = readStorage(window.localStorage, PANE_SIZE_KEY);
  if (!raw) return null;
  try {
    const data = JSON.parse(raw);
    if (!data || typeof data.width !== "number" || typeof data.height !== "number") return null;
    return data;
  } catch {
    return null;
  }
}

function paneLimits() {
  const main = document.querySelector(".main");
  const mainStyle = main ? getComputedStyle(main) : null;
  const pad = mainStyle ? parseFloat(mainStyle.paddingLeft) + parseFloat(mainStyle.paddingRight) : 0;
  const inner = main ? main.clientWidth - pad : window.innerWidth;
  const gap = comparePanes ? parseFloat(getComputedStyle(comparePanes).columnGap) || 0 : 0;
  return {
    maxWidth: Math.max(220, Math.floor((inner - gap) / 2)),
    maxHeight: Math.max(160, Math.floor(window.innerHeight - 80)),
  };
}

function applyPaneSize(width, height) {
  if (!comparePanes || !source || !result) return;
  const limits = paneLimits();
  const paneWidth = Math.round(Math.max(220, Math.min(width, limits.maxWidth)));
  const paneHeight = Math.round(Math.max(160, Math.min(height, limits.maxHeight)));
  comparePanes.classList.add("is-sized");
  comparePanes.style.setProperty("--pane-width", `${paneWidth}px`);
  comparePanes.style.setProperty("--pane-height", `${paneHeight}px`);
  writeStorage(
    window.localStorage,
    PANE_SIZE_KEY,
    JSON.stringify({ width: paneWidth, height: paneHeight }),
  );
}

function resetPaneSize() {
  if (!comparePanes) return;
  comparePanes.classList.remove("is-sized");
  comparePanes.style.removeProperty("--pane-width");
  comparePanes.style.removeProperty("--pane-height");
  try {
    window.localStorage.removeItem(PANE_SIZE_KEY);
  } catch {
    /* приватный режим браузера может запретить хранилище */
  }
}

document.querySelectorAll(".pane-resize").forEach((handle) => {
  handle.addEventListener("dblclick", resetPaneSize);
  handle.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const startX = event.clientX;
    const startY = event.clientY;
    const startWidth = source.closest(".editor").getBoundingClientRect().width;
    const startHeight = source.getBoundingClientRect().height;
    const move = (ev) => {
      const dx = ev.clientX - startX;
      const dy = ev.clientY - startY;
      applyPaneSize(startWidth + dx, startHeight + dy);
    };
    const end = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", end);
      handle.removeEventListener("pointercancel", end);
    };
    handle.setPointerCapture(event.pointerId);
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", end);
    handle.addEventListener("pointercancel", end);
  });
});

const savedPaneSize = readPaneSize();
if (savedPaneSize) applyPaneSize(savedPaneSize.width, savedPaneSize.height);
window.addEventListener("resize", () => {
  const saved = readPaneSize();
  if (saved) applyPaneSize(saved.width, saved.height);
});
