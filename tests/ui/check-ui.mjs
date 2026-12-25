// Browser checks of the main page: node tests/ui/check-ui.mjs
// Needs Edge or Chrome and the project .venv. The model is a stub, nothing is sent to Ollama or vLLM.
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const SITE_PORT = 8191;
const DEBUG_PORT = 9333;
const site = `http://127.0.0.1:${SITE_PORT}/`;

function findBrowser() {
  const bases = [process.env["PROGRAMFILES(X86)"], process.env.PROGRAMFILES, process.env.LOCALAPPDATA].filter(Boolean);
  const names = [
    ["Microsoft", "Edge", "Application", "msedge.exe"],
    ["Google", "Chrome", "Application", "chrome.exe"],
  ];
  for (const base of bases) {
    for (const parts of names) {
      const path = join(base, ...parts);
      if (existsSync(path)) return path;
    }
  }
  throw new Error("Не найден Edge или Chrome.");
}

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

async function waitFor(url) {
  for (let i = 0; i < 100; i += 1) {
    try {
      const response = await fetch(url);
      if (response.ok) return response;
    } catch {
      /* ещё не поднялся */
    }
    await sleep(200);
  }
  throw new Error(`Не дождался ${url}`);
}

class Page {
  constructor(socket) {
    this.socket = socket;
    this.next = 1;
    this.waiting = new Map();
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      const pending = this.waiting.get(message.id);
      if (!pending) return;
      this.waiting.delete(message.id);
      if (message.error) pending.reject(new Error(message.error.message));
      else pending.resolve(message.result);
    });
  }

  send(method, params = {}) {
    const id = this.next++;
    this.socket.send(JSON.stringify({ id, method, params }));
    return new Promise((resolveCall, reject) => this.waiting.set(id, { resolve: resolveCall, reject }));
  }

  async run(expression) {
    const reply = await this.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (reply.exceptionDetails) {
      throw new Error(reply.exceptionDetails.exception?.description || reply.exceptionDetails.text);
    }
    return reply.result.value;
  }

  async open(url) {
    await this.send("Page.navigate", { url });
    for (let i = 0; i < 100; i += 1) {
      await sleep(100);
      const ready = await this.run("document.readyState === 'complete' && typeof undoStep === 'function'").catch(() => false);
      if (ready) return;
    }
    throw new Error("Страница не загрузилась.");
  }
}

const HELPERS = `
  window.__wait = (ms) => new Promise((done) => setTimeout(done, ms));
  window.__until = async (check) => {
    for (let i = 0; i < 100; i += 1) { if (check()) return true; await __wait(100); }
    return false;
  };
  window.confirm = () => true;
  window.__submit = async () => {
    const before = document.querySelector("#result").dataset.text || "";
    document.querySelector("#rewrite-btn").click();
    await __until(() => (document.querySelector("#result").dataset.text || "") !== before);
    await __until(() => !document.querySelector("#undo-btn").disabled);
  };
  true;
`;

const checks = [
  [
    "Верхняя кнопка не переносит результат в исходный текст",
    `(async () => {
      setSourceText("Первый текст."); source.dispatchEvent(new Event("input"));
      await __submit();
      return sourceText() === "Первый текст." && result.dataset.text === "Первый текст. Шаг 1."
        && result.querySelectorAll("mark").length > 0;
    })()`,
  ],
  [
    "Кнопка у комментария переносит результат, отмена идёт по шагам",
    `(async () => {
      noteInput.value = "ещё";
      noteSubmit.click();
      await __until(() => (result.dataset.text || "").includes("Шаг 2"));
      await __until(() => !undoBtn.disabled);
      await __wait(400);
      const carried = sourceText() === "Первый текст. Шаг 2." && noteInput.value === "";
      undoBtn.click(); await __wait(700);
      const one = sourceText() === "Первый текст. Шаг 1." && result.dataset.text === "Первый текст. Шаг 1.";
      undoBtn.click(); await __wait(700);
      const start = sourceText() === "Первый текст." && !result.dataset.text && undoBtn.disabled;
      return carried && one && start;
    })()`,
  ],
  [
    "История возвращает любой шаг",
    `(async () => {
      noteHistoryBtn.click(); await __wait(600);
      const items = noteHistoryList.querySelectorAll(".note-history__item");
      items[0].querySelector("button").click(); await __wait(700);
      return items.length === 2 && sourceText() === "Первый текст. Шаг 2."
        && noteHistoryList.querySelector(".note-history__item.is-current") !== null && !undoBtn.disabled;
    })()`,
  ],
  [
    "Ctrl+Enter запускает обработку, комментарий возвращается из истории",
    `(async () => {
      noteInput.value = "Добавь шаг.";
      const before = result.dataset.text;
      noteInput.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", ctrlKey: true, bubbles: true }));
      await __until(() => result.dataset.text !== before);
      await __until(() => !undoBtn.disabled);
      await __wait(600);
      const sent = sourceText().endsWith("Шаг 3.") && noteInput.value === "";
      const back = [...noteHistoryList.querySelectorAll("button")].find((button) => button.textContent === "Комментарий в поле");
      if (back) back.click();
      return sent && Boolean(back) && noteInput.value === "Добавь шаг.";
    })()`,
  ],
  [
    "Размер окон меняется вместе и сбрасывается",
    `(async () => {
      applyPaneSize(500, 300);
      const main = document.querySelector(".main");
      const mainBox = main.getBoundingClientRect();
      const pad = parseFloat(getComputedStyle(main).paddingLeft);
      const box = comparePanes.getBoundingClientRect();
      const leftGap = box.left - mainBox.left - pad;
      const rightGap = mainBox.right - pad - box.right;
      const centered = Math.abs(leftGap - rightGap) < 4;
      const sized = getComputedStyle(source).height === "300px" && getComputedStyle(result).height === "300px"
        && source.closest(".editor").getBoundingClientRect().width === result.closest(".editor").getBoundingClientRect().width;
      applyPaneSize(5000, 5000);
      const huge = comparePanes.getBoundingClientRect();
      const capped = huge.right <= mainBox.right - pad + 2 && huge.left >= mainBox.left + pad - 2
        && parseFloat(getComputedStyle(source).height) <= window.innerHeight;
      document.querySelector(".pane-resize").dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
      return sized && centered && capped && !comparePanes.classList.contains("is-sized") && !localStorage.getItem(PANE_SIZE_KEY);
    })()`,
  ],
];

const NARROW = [
  "На узком экране окна идут в одну колонку",
  `(async () => {
    applyPaneSize(700, 300); await __wait(200);
    const columns = getComputedStyle(comparePanes).gridTemplateColumns.trim().split(/\\s+/).length;
    const handle = getComputedStyle(document.querySelector(".pane-resize")).display;
    resetPaneSize();
    return columns === 1 && handle === "none";
  })()`,
];

async function main() {
  const python = join(root, ".venv", "Scripts", "python.exe");
  const server = spawn(existsSync(python) ? python : "python", [join("tests", "ui", "fake_server.py"), String(SITE_PORT)], {
    cwd: root,
    env: { ...process.env, PYTHONPATH: root, HISTORY_HOURS: "6" },
    stdio: "ignore",
  });
  const profile = mkdtempSync(join(tmpdir(), "rewriter-ui-"));
  const browser = spawn(
    findBrowser(),
    ["--headless=new", `--remote-debugging-port=${DEBUG_PORT}`, `--user-data-dir=${profile}`, "--no-first-run", "--window-size=1400,1000", "about:blank"],
    { stdio: "ignore" },
  );
  let failed = 0;
  try {
    await waitFor(`${site}health`);
    await waitFor(`http://127.0.0.1:${DEBUG_PORT}/json/version`);
    const targets = await (await fetch(`http://127.0.0.1:${DEBUG_PORT}/json/list`)).json();
    const target = targets.find((item) => item.type === "page");
    const socket = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((ready, reject) => {
      socket.addEventListener("open", ready, { once: true });
      socket.addEventListener("error", reject, { once: true });
    });
    const page = new Page(socket);
    await page.send("Page.enable");
    await page.open(site);
    await page.run(HELPERS);
    const report = async ([name, code]) => {
      let ok = false;
      try {
        ok = Boolean(await page.run(code));
      } catch (error) {
        console.log(`  ${error.message}`);
      }
      if (!ok) failed += 1;
      console.log(`${ok ? "OK  " : "FAIL"} ${name}`);
    };
    for (const check of checks) await report(check);
    await page.send("Emulation.setDeviceMetricsOverride", { width: 600, height: 900, deviceScaleFactor: 1, mobile: false });
    await report(NARROW);
    socket.close();
  } finally {
    browser.kill();
    server.kill();
    await sleep(500);
    rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
  console.log(failed ? `Не прошло: ${failed}` : "Все проверки прошли.");
  process.exit(failed ? 1 : 0);
}

main().catch((error) => {
  console.error(error.message);
  process.exit(1);
});
