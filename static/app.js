const result = document.querySelector("#result");
const resultTitle = document.querySelector("#result-title");
const resultLegend = document.querySelector("#result-legend");
const errorBox = document.querySelector("#form-error");
const submitBtn = document.querySelector("#rewrite-btn");
const noteSubmit = document.querySelector("#note-submit");
const copyBtn = document.querySelector("#copy-btn");
const charCount = document.querySelector("#char-count");
const styleBlock = document.querySelector("#style-block");
const noteBlock = document.querySelector("#note-block");
const noteInput = document.querySelector("#note");
const noteHistoryBtn = document.querySelector("#note-history-btn");
const noteHistory = document.querySelector("#note-history");
const noteHistoryList = document.querySelector("#note-history-list");
const noteHistoryEmpty = document.querySelector("#note-history-empty");
const historyTerm = document.querySelector("#history-term");
const historyClear = document.querySelector("#history-clear");
const undoBtn = document.querySelector("#undo-btn");
const resultStatus = document.querySelector("#result-status");
const modeInput = document.querySelector("#mode-input");
const modeButtons = document.querySelectorAll(".mode-btn");
const modelSelect = document.querySelector("#model-select");
const modelField = document.querySelector("#model-field");
const modelUnlock = document.querySelector("#model-unlock");
const wordBtn = document.querySelector("#word-btn");
const wordFile = document.querySelector("#word-file");
const wordDoc = document.querySelector("#word-doc");
const wordHead = document.querySelector("#word-head");
const wordTail = document.querySelector("#word-tail");
const wordHeadLess = document.querySelector("#word-head-less");
const wordHeadMore = document.querySelector("#word-head-more");
const wordTailLess = document.querySelector("#word-tail-less");
const wordTailMore = document.querySelector("#word-tail-more");
const wordDownload = document.querySelector("#word-download");
const wordClear = document.querySelector("#word-clear");
let wordBytes = null;
let wordName = "";
let wordBlocks = [];
let wordStart = 0;
let wordEnd = 0;
let wordShownText = "";
const progress = document.querySelector("#progress");
const progressBar = document.querySelector("#progress-bar");
const progressLabel = document.querySelector("#progress-label");
const modelHint = document.querySelector("#model-hint");
const stopBtn = document.querySelector("#stop-btn");
const termsLink = document.querySelector("#terms-link");
const ideasLink = document.querySelector("#ideas-link");
const rewriteCount = document.querySelector("#rewrite-count");
const appLike = document.querySelector("#app-like");
const appLikeHeart = document.querySelector("#app-like-heart");
const appLikeCount = document.querySelector("#app-like-count");
const appLikeHint = document.querySelector("#app-like-hint");
const APP_LIKE_KEY = "rewriter-app-liked";
const elapsed = document.querySelector("#elapsed");
const queueNote = document.querySelector("#queue-note");
const resultStats = document.querySelector("#result-stats");
const statsSpacer = document.querySelector("#stats-spacer");
const MODEL_KEY = "rewriter-model";
const MODEL_ACCESS_KEY = "rewriter-model-access";
const SOURCE_KEY = "rewriter-source";
const RESULT_KEY = "rewriter-result";
const HISTORY_KEY = "rewriter-history";
const STEP_KEY = "rewriter-step";
const RESULT_KINDS = new Set(["change", "spelling", "punctuation", "grammar", "uncertain"]);
let requestController = null;
let streamBaseline = "";
let timerId = null;
let timerStarted = 0;

function readStorage(storage, key) {
  try {
    return storage.getItem(key) || "";
  } catch {
    return "";
  }
}

function writeStorage(storage, key, value) {
  try {
    storage.setItem(key, value);
  } catch {
    /* приватный режим браузера может запретить хранилище */
  }
}

function modelAccessKey() {
  return readStorage(window.sessionStorage, MODEL_ACCESS_KEY);
}

const BROWSER_KEY = "rewriter-browser";

function browserId() {
  const saved = readStorage(window.localStorage, BROWSER_KEY);
  if (saved && /^b[a-z0-9]{8,32}$/.test(saved)) return saved;
  const created = `b${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`.slice(0, 33);
  writeStorage(window.localStorage, BROWSER_KEY, created);
  return created;
}

function historyId() {
  const saved = readStorage(window.localStorage, HISTORY_KEY);
  if (/^h[0-9a-f]{32}$/.test(saved)) return saved;
  const bytes = new Uint8Array(16);
  if (window.crypto && window.crypto.getRandomValues) {
    window.crypto.getRandomValues(bytes);
  } else {
    bytes.forEach((_, index) => {
      bytes[index] = Math.floor(Math.random() * 256);
    });
  }
  const created = `h${Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
  writeStorage(window.localStorage, HISTORY_KEY, created);
  return created;
}

function clientHeaders(headers) {
  const id = browserId();
  if (id) headers["X-Browser"] = id;
  headers["X-History"] = historyId();
  return headers;
}

function newRequestId() {
  const time = Date.now().toString(36);
  const rand = Math.random().toString(36).slice(2, 10);
  return `r${time}${rand}`;
}

const MODE = {
  rewrite: {
    button: "Переписать",
    pending: "Переписываю…",
    title: "Переписанный текст",
    placeholder: "Здесь появится переписанный текст.",
    working: "Модель переписывает текст…",
    empty: "Введите текст для переписывания.",
    legend:
      '<span class="legend-item"><span class="legend-swatch hl-change"></span>изменённые фрагменты</span>',
  },
  proofread: {
    button: "Проверить",
    pending: "Проверяю…",
    title: "Орфография и грамматика",
    placeholder: "Здесь появится текст с исправленной орфографией и пунктуацией.",
    working: "Проверяю орфографию и пунктуацию…",
    empty: "Введите текст для проверки.",
    legend:
      '<span class="legend-item"><span class="legend-swatch hl-spelling"></span>орфография</span>' +
      '<span class="legend-item"><span class="legend-swatch hl-punctuation"></span>пунктуация, в том числе убранная запятая</span>' +
      '<span class="legend-item"><span class="legend-swatch hl-uncertain"></span>неуверенно</span>',
  },
  grammar: {
    button: "Проверить",
    pending: "Проверяю…",
    title: "Падежи и согласование",
    placeholder: "Здесь появится текст с исправленными падежами и согласованием.",
    working: "Проверяю падежи и согласование…",
    empty: "Введите текст для проверки.",
    legend:
      '<span class="legend-item"><span class="legend-swatch hl-spelling"></span>орфография</span>' +
      '<span class="legend-item"><span class="legend-swatch hl-grammar"></span>падеж / согласование</span>' +
      '<span class="legend-item"><span class="legend-swatch hl-punctuation"></span>пунктуация, в том числе убранная запятая</span>',
  },
};

function currentMode() {
  const value = modeInput.value;
  return MODE[value] ? value : "rewrite";
}

const BORODINO = [
  "— Скажи-ка, дядя, ведь не даром",
  "Москва, спалённая пожаром,",
  "Французу отдана?",
  "Ведь были ж схватки боевые,",
  "Да, говорят, ещё какие!",
  "Недаром помнит вся Россия",
  "Про день Бородина!",
].join("\n");

let militaryStyle = false;

function selectedStyle() {
  const input = form.querySelector('input[name="style"]:checked');
  if (militaryStyle && input && input.value === "simple") return "military";
  return input ? input.value : "";
}

function setMilitary(on) {
  militaryStyle = on;
  const label = document.querySelector("#style-simple-label");
  if (label) label.textContent = on ? "Военный" : "Простой";
}

function lockNav(link, busy) {
  if (!link) return;
  link.classList.toggle("is-disabled", busy);
  link.tabIndex = busy ? -1 : 0;
  if (busy) link.setAttribute("aria-disabled", "true");
  else link.removeAttribute("aria-disabled");
}

function setError(message) {
  if (!message) {
    errorBox.hidden = true;
    errorBox.textContent = "";
    return;
  }
  errorBox.hidden = false;
  errorBox.textContent = message;
}

function updateCount() {
  const count = sourceText().length;
  charCount.textContent = `${count} ${pluralize(count, "знак", "знака", "знаков")}`;
}

function pluralize(count, one, few, many) {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
  return many;
}

function errorMessage(payload, fallback) {
  const detail = payload.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((item) => item.msg || item).join(" ");
  return fallback;
}

function formatSize(bytes) {
  const gb = bytes / 1024 ** 3;
  if (gb >= 1) {
    const rounded = gb >= 10 ? gb.toFixed(0) : gb.toFixed(1);
    return `${rounded.replace(".0", "")} ГБ`;
  }
  return `${Math.max(1, Math.round(bytes / 1024 ** 2))} МБ`;
}

function showWordButton(open) {
  if (!wordBtn) return;
  wordBtn.hidden = !open;
  updateWordDownload();
}

function showModelField(open) {
  modelField.hidden = !open;
  modelField.classList.toggle("is-open", open);
}

function selectedModel() {
  return modelSelect.value || "";
}

function setSubmitLabel(text) {
  if (submitBtn) submitBtn.textContent = text;
  if (noteSubmit) noteSubmit.textContent = text;
}

function setBusy(busy) {
  form.classList.toggle("is-busy", busy);
  source.contentEditable = busy ? "false" : "true";
  source.classList.toggle("is-locked", busy);
  source.setAttribute("aria-disabled", busy ? "true" : "false");
  submitBtn.disabled = busy;
  if (noteSubmit) noteSubmit.disabled = busy;
  stopBtn.hidden = !busy;
  updateUndo();
  if (noteHistoryList) {
    noteHistoryList.querySelectorAll("button").forEach((button) => {
      button.disabled = busy;
    });
  }
  if (historyClear) historyClear.disabled = busy;
  modelSelect.disabled = busy || !modelField.classList.contains("is-open") || modelSelect.options.length === 0;
  if (modelUnlock) modelUnlock.disabled = busy;
  if (wordBtn) wordBtn.disabled = busy;
  if (wordFile) wordFile.disabled = busy;
  [wordHeadLess, wordHeadMore, wordTailLess, wordTailMore, wordDownload, wordClear].forEach((button) => {
    if (button) button.disabled = busy;
  });
  if (!busy) updateWordControls();
  lockNav(termsLink, busy);
  lockNav(ideasLink, busy);
  modeButtons.forEach((button) => {
    button.disabled = busy;
  });
  const stylesActive = currentMode() === "rewrite";
  form.querySelectorAll('input[name="style"]').forEach((input) => {
    input.disabled = busy || !stylesActive;
  });
  if (noteInput) noteInput.disabled = busy;
  form.querySelectorAll(".style-card").forEach((card) => {
    card.classList.toggle("is-disabled", busy);
  });
}

async function loadModels() {
  const accessKey = modelAccessKey();
  if (!accessKey) return;
  modelHint.textContent = "";
  showModelField(false);
  modelSelect.replaceChildren();
  const loading = document.createElement("option");
  loading.value = "";
  loading.textContent = "Загружаю модели…";
  modelSelect.append(loading);
  modelSelect.disabled = true;
  try {
    const response = await fetch("/api/models", { headers: { "X-Model-Key": accessKey } });
    const payload = await response.json().catch(() => ({}));
    if (response.status === 403) {
      try {
        window.sessionStorage.removeItem(MODEL_ACCESS_KEY);
      } catch {
        /* хранилище недоступно */
      }
      showModelField(false);
      showWordButton(false);
      if (modelUnlock) modelUnlock.hidden = false;
      modelHint.textContent = "Ключ не подошёл.";
      return;
    }
    showWordButton(true);
    const names = (Array.isArray(payload.models) ? payload.models : [])
      .map((item) => (typeof item === "string" ? { name: item, size: 0 } : item))
      .filter((item) => item && item.name);
    modelSelect.replaceChildren();
    if (!names.length) {
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = "Нет доступных моделей";
      modelSelect.append(empty);
      modelHint.textContent = payload.warning || "Сервер не вернул ни одной модели.";
      return;
    }
    showModelField(true);
    if (modelUnlock) modelUnlock.hidden = true;
    const saved = readStorage(window.localStorage, MODEL_KEY);
    const available = names.map((item) => item.name);
    names.forEach((item) => {
      const option = document.createElement("option");
      option.value = item.name;
      option.textContent = item.size ? `${item.name} · ${formatSize(item.size)}` : item.name;
      modelSelect.append(option);
    });
    const preferred = available.includes(saved) ? saved : payload.default;
    if (available.includes(preferred)) modelSelect.value = preferred;
    modelHint.textContent = payload.warning || "";
  } catch {
    showModelField(false);
    showWordButton(false);
    if (modelUnlock) modelUnlock.hidden = false;
    modelHint.textContent = "Не удалось загрузить список моделей.";
  } finally {
    if (!form.classList.contains("is-busy") && modelField.classList.contains("is-open")) {
      modelSelect.disabled = false;
    }
  }
}

async function postJson(url, body, signal) {
  const headers = { "Content-Type": "application/json" };
  const accessKey = modelAccessKey();
  if (accessKey) headers["X-Model-Key"] = accessKey;
  const response = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(errorMessage(payload, "Не удалось обработать текст."));
  }
  return payload;
}

function runsOf(parts) {
  const groups = [];
  let prose = [];
  const flush = () => {
    if (!prose.length) return;
    groups.push({ table: false, text: prose.join("\n") });
    prose = [];
  };
  parts.forEach((part) => {
    if (part.table) {
      flush();
      groups.push(part);
      return;
    }
    prose.push(part.text);
  });
  flush();
  return groups;
}

function renderDocument(mode, sourceValue, output) {
  const sourceRuns = runsOf(parseDocument(sourceValue));
  const outputRuns = runsOf(parseDocument(output));
  const paired =
    sourceRuns.length === outputRuns.length &&
    sourceRuns.every((part, index) => Boolean(part.table) === Boolean(outputRuns[index].table));
  const segments = [];
  const html = outputRuns
    .map((part, index) => {
      if (part.table) return tableHtml(part.rows);
      const original = paired && !sourceRuns[index].table ? sourceRuns[index].text : "";
      const resolved = highlightSegments(mode, original.trim(), part.text);
      segments.push(...resolved);
      return window.RewriterHighlight
        ? window.RewriterHighlight.renderSegments(resolved)
        : escapeHtml(part.text);
    })
    .join("");
  return { html, segments };
}

function showPartial(text) {
  if (!text || !result) return;
  clearResultPending();
  holdScroll(() => {
    result.dataset.text = text;
    const original = streamBaseline || sourceText();
    const rendered = text.includes("§§TABLE")
      ? renderDocument(currentMode(), original, text)
      : null;
    result.innerHTML = rendered
      ? rendered.html
      : window.RewriterHighlight
        ? window.RewriterHighlight.renderSegments(
            highlightSegments(currentMode(), original, text),
          )
        : escapeHtml(text);
    copyBtn.hidden = false;
  });
}

function queueText(ahead, wait) {
  const count = Number(ahead) || 0;
  if (count < 1) return "";
  const texts = `${count} ${pluralize(count, "текст", "текста", "текстов")}`;
  const seconds = Number(wait) || 0;
  let time = "около 1 мин";
  if (seconds < 45) time = "меньше минуты";
  else if (seconds >= 90) time = `около ${Math.max(2, Math.round(seconds / 60))} мин`;
  return `Перед вами ${texts}. Ожидание ${time}.`;
}

function hideQueue() {
  if (!queueNote) return;
  queueNote.hidden = true;
  queueNote.textContent = "";
}

function showQueue(ahead, wait) {
  const line = queueText(ahead, wait);
  if (!line) {
    hideQueue();
    const placeholder = result.querySelector(".placeholder");
    if (placeholder) placeholder.textContent = MODE[currentMode()].working;
    return;
  }
  if (queueNote) {
    queueNote.hidden = false;
    queueNote.textContent = line;
  }
  if (!result.dataset.text) {
    const placeholder = result.querySelector(".placeholder");
    if (placeholder) placeholder.textContent = line;
  }
}

function showProgress(done, total, text) {
  if (text) showPartial(text);
  if (!progress || !total || total < 2) {
    if (progress) progress.hidden = true;
    return;
  }
  progress.hidden = false;
  const value = Math.max(0, Math.min(done, total));
  if (progressBar) progressBar.style.width = `${Math.round((value / total) * 100)}%`;
  if (progressLabel) progressLabel.textContent = `Обработано ${value} из ${total}`;
}

function hideProgress() {
  if (!progress) return;
  progress.hidden = true;
  if (progressBar) progressBar.style.width = "0";
  if (progressLabel) progressLabel.textContent = "";
}

async function postStream(url, body, signal, onProgress) {
  const headers = clientHeaders({ "Content-Type": "application/json" });
  const accessKey = modelAccessKey();
  if (accessKey) headers["X-Model-Key"] = accessKey;
  const response = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(
      errorMessage(
        payload,
        `Программа не приняла запрос, код ${response.status}. Если на компьютере включён прокси, закройте окно и снова откройте Rewriter.exe.`,
      ),
    );
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result = null;
  while (true) {
    const step = await reader.read();
    if (step.done) break;
    buffer += decoder.decode(step.value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    lines.forEach((line) => {
      if (!line.trim()) return;
      let event;
      try {
        event = JSON.parse(line);
      } catch {
        throw new Error(
          "Ответ программы оборвался. Если на компьютере включён прокси, закройте окно и снова откройте Rewriter.exe.",
        );
      }
      if (event.type === "queue") showQueue(event.ahead, event.wait);
      if (event.type === "progress" && onProgress) onProgress(event.done, event.total, event.text);
      if (event.type === "error") throw new Error(event.detail || "Не удалось обработать текст.");
      if (event.type === "result") result = event;
    });
  }
  if (!result) throw new Error("Связь с сайтом прервалась. Попробуйте ещё раз.");
  return result;
}

function highlightSegments(mode, original, output) {
  const api = window.RewriterHighlight;
  if (!api) return [{ text: output, kind: null }];
  if (mode === "proofread" || mode === "grammar") {
    return api.highlightProofread(original, output);
  }
  return api.highlightRewrite(original, output);
}

const STAT_LABELS = {
  spelling: "Орфография",
  punctuation: "Пунктуация",
  grammar: "Падеж и согласование",
  uncertain: "Неуверенно",
  change: "Изменено",
};

function changedShare(segments) {
  let total = 0;
  let changed = 0;
  (segments || []).forEach((segment) => {
    const size = (segment.text || "").replace(/\s+/g, "").length;
    total += size;
    if (segment.kind) changed += size;
  });
  if (!total || !changed) return 0;
  return Math.max(1, Math.round((changed / total) * 100));
}

function renderStats(segments) {
  const counts = {};
  (segments || []).forEach((segment) => {
    if (!segment.kind || !(segment.text || "").trim()) return;
    counts[segment.kind] = (counts[segment.kind] || 0) + 1;
  });
  const parts = Object.keys(STAT_LABELS)
    .filter((kind) => counts[kind])
    .map((kind) => `${STAT_LABELS[kind]}: ${counts[kind]}`);
  resultStats.replaceChildren();
  const visible = Object.keys(STAT_LABELS).filter((kind) => counts[kind]);
  visible.forEach((kind, index) => {
    if (index) resultStats.append(document.createTextNode("   "));
    const item = document.createElement("span");
    item.className = `stat stat-${kind}`;
    item.textContent = `${STAT_LABELS[kind]}: ${counts[kind]}`;
    resultStats.append(item);
  });
  const share = changedShare(segments);
  if (visible.length && share > 0) {
    resultStats.append(document.createTextNode("   "));
    const item = document.createElement("span");
    item.className = "stat stat-share";
    item.textContent = `Затронуто ${share}% текста`;
    resultStats.append(item);
  }
  resultStats.hidden = visible.length === 0;
  if (statsSpacer) statsSpacer.hidden = resultStats.hidden;
}

function holdScroll(action) {
  const x = window.scrollX;
  const y = window.scrollY;
  action();
  const restore = () => window.scrollTo(x, y);
  restore();
  window.requestAnimationFrame(restore);
  window.setTimeout(restore, 0);
}

function cleanSegments(segments) {
  if (!Array.isArray(segments)) return [];
  return segments
    .filter((segment) => segment && typeof segment.text === "string")
    .map((segment) => ({
      text: segment.text,
      kind: RESULT_KINDS.has(segment.kind) ? segment.kind : null,
    }));
}

function clearSavedResult() {
  try {
    window.sessionStorage.removeItem(RESULT_KEY);
  } catch {
    /* приватный режим браузера может запретить хранилище */
  }
}

function saveResult(text, mode, segments) {
  writeStorage(
    window.sessionStorage,
    RESULT_KEY,
    JSON.stringify({
      text,
      source: sourceText().trim(),
      mode: MODE[mode] ? mode : currentMode(),
      segments: cleanSegments(segments),
      elapsed: elapsed && !elapsed.hidden ? elapsed.textContent : "",
    }),
  );
}

function readSavedResult() {
  const raw = readStorage(window.sessionStorage, RESULT_KEY);
  if (!raw) return null;
  try {
    const data = JSON.parse(raw);
    if (!data || typeof data.text !== "string" || !data.text.trim()) return null;
    return {
      text: data.text,
      source: typeof data.source === "string" ? data.source : "",
      mode: MODE[data.mode] ? data.mode : "rewrite",
      segments: cleanSegments(data.segments),
      elapsed: typeof data.elapsed === "string" ? data.elapsed : "",
    };
  } catch {
    return null;
  }
}

function rememberElapsed() {
  const saved = readSavedResult();
  if (!saved || saved.text !== (result.dataset.text || "")) return;
  saved.elapsed = elapsed && !elapsed.hidden ? elapsed.textContent : "";
  writeStorage(window.sessionStorage, RESULT_KEY, JSON.stringify(saved));
}

function markResultPending(message) {
  result.classList.add("is-pending");
  if (!resultStatus) return;
  resultStatus.hidden = false;
  resultStatus.textContent = message;
}

function clearResultPending() {
  result.classList.remove("is-pending");
  if (!resultStatus) return;
  resultStatus.hidden = true;
  resultStatus.textContent = "";
}

function carryResultToSource(nextText) {
  setSourceText(nextText);
  updateCount();
  writeStorage(window.sessionStorage, SOURCE_KEY, sourceText());
  const carried = sourceText().trim();
  result.dataset.source = carried;
  const saved = readSavedResult();
  if (saved) {
    saved.source = carried;
    writeStorage(window.sessionStorage, RESULT_KEY, JSON.stringify(saved));
  }
}

function setOutput(text, placeholder, mode, segments, options) {
  clearResultPending();
  const keepSaved = Boolean(options && options.keepSaved);
  if (!text) {
    result.dataset.text = "";
    if (!keepSaved) result.dataset.source = "";
    updateWordDownload();
    result.innerHTML = `<p class="placeholder">${placeholder}</p>`;
    copyBtn.hidden = true;
    renderStats([]);
    if (!keepSaved) {
      clearSavedResult();
      stopTimer(false);
    }
    return;
  }
  const sourceNow = sourceText().trim();
  const original = options && typeof options.baseline === "string" ? options.baseline : sourceNow;
  const mixed = text.includes("§§TABLE") || original.includes("§§TABLE");
  const rendered = mixed ? renderDocument(mode || currentMode(), original, text) : null;
  const resolved = rendered
    ? rendered.segments
    : Array.isArray(segments) && segments.length
      ? segments
      : highlightSegments(mode || currentMode(), original, text);
  result.dataset.text = text;
  result.dataset.source = sourceNow;
  updateWordDownload();
  result.innerHTML = rendered
    ? rendered.html
    : window.RewriterHighlight
      ? window.RewriterHighlight.renderSegments(resolved)
      : text;
  copyBtn.hidden = false;
  renderStats(resolved);
  saveResult(text, mode || currentMode(), resolved);
}

function formatElapsed(ms) {
  const total = Math.max(0, ms) / 1000;
  const minutes = Math.floor(total / 60);
  const seconds = Math.floor(total % 60);
  const tenths = Math.floor((total - Math.floor(total)) * 10);
  if (minutes > 0) return `${minutes}:${String(seconds).padStart(2, "0")}`;
  return `${seconds},${tenths} с`;
}

function startTimer() {
  stopTimer(false);
  timerStarted = Date.now();
  elapsed.hidden = false;
  elapsed.textContent = formatElapsed(0);
  timerId = window.setInterval(() => {
    elapsed.textContent = formatElapsed(Date.now() - timerStarted);
  }, 100);
}

function stopTimer(keepValue) {
  if (timerId) {
    window.clearInterval(timerId);
    timerId = null;
  }
  if (!keepValue) {
    elapsed.hidden = true;
    elapsed.textContent = "";
    timerStarted = 0;
    return;
  }
  if (timerStarted) elapsed.textContent = formatElapsed(Date.now() - timerStarted);
}

function applyMode(mode) {
  holdScroll(() => applyModeNow(mode));
}

function applyModeNow(mode) {
  const next = MODE[mode] ? mode : "rewrite";
  modeInput.value = next;
  modeButtons.forEach((button) => {
    button.classList.toggle("is-active", button.dataset.mode === next);
  });
  const copy = MODE[next];
  const stylesActive = next === "rewrite";
  styleBlock.hidden = false;
  styleBlock.classList.toggle("is-inactive", !stylesActive);
  styleBlock.querySelectorAll('input[name="style"]').forEach((input) => {
    input.disabled = !stylesActive;
  });
  if (noteBlock) noteBlock.hidden = false;
  if (noteInput) {
    noteInput.disabled = false;
    noteInput.setAttribute("aria-disabled", "false");
  }
  if (!submitBtn.disabled) setSubmitLabel(copy.button);
  resultTitle.textContent = copy.title;
  if (!result.dataset.text) {
    resultLegend.innerHTML = copy.legend;
    setOutput("", copy.placeholder, next);
  }
  setError("");
}

async function copyResult() {
  const text = result.dataset.text || "";
  if (!text) return;
  const lines = collectLines(result);
  const plain = lines.length ? lines.join("\n") : text;
  await copyRich(plain);

  const original = "Копировать";
  copyBtn.textContent = "Скопировано";
  window.setTimeout(() => {
    copyBtn.textContent = original;
  }, 1500);
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (requestController) return;
  setError("");

  const mode = currentMode();
  const copy = MODE[mode];
  const text = sourceText().trim();
  if (!text) {
    setError(copy.empty);
    return;
  }
  if (modelField.classList.contains("is-open") && !selectedModel()) {
    setError("Выберите модель.");
    return;
  }

  const previousText = result.dataset.text || "";
  const previousSource = result.dataset.source || "";
  const sameSource = previousSource === text;
  const note = noteInput ? noteInput.value.trim() : "";
  const revising = mode === "rewrite" && Boolean(note) && Boolean(previousText) && sameSource;
  const previousHtml = result.innerHTML;
  const previousCopyHidden = copyBtn.hidden;
  const controller = new AbortController();
  const requestId = newRequestId();
  requestController = controller;
  form.dataset.requestId = requestId;
  setSubmitLabel(copy.pending);
  streamBaseline = revising ? previousText : text;
  holdScroll(() => {
    setBusy(true);
    resultLegend.innerHTML = copy.legend;
    if (previousText) {
      markResultPending(
        revising
          ? "Переписывается этот текст"
          : "Этот результат на экране, пока готовится новый. Сейчас обрабатывается исходный текст.",
      );
    } else {
      setOutput("", copy.working, mode, null, { keepSaved: true });
    }
    startTimer();
  });

  const body = { text, request_id: requestId };
  if (modelField.classList.contains("is-open") && selectedModel()) body.model = selectedModel();
  try {
    const rewriteBody = { ...body, style: selectedStyle() };
    if (note) rewriteBody.note = note;
    if (note && previousText && sameSource) rewriteBody.revision = previousText;
    const payload =
      mode === "rewrite"
        ? await postStream("/api/rewrite", rewriteBody, controller.signal, showProgress)
        : await postStream(
            "/api/proofread",
            { ...body, grammar: mode === "grammar", ...(note ? { note } : {}) },
            controller.signal,
            showProgress,
          );
    holdScroll(() => {
      const baseline = streamBaseline || text;
      streamBaseline = "";
      setOutput(payload.result, copy.placeholder, mode, payload.segments, { baseline });
      carryResultToSource(payload.result);
      if (note && noteInput) noteInput.value = "";
      if (Number.isInteger(payload.step)) {
        setCurrentStep(payload.step);
        loadHistory();
      }
      if (mode === "rewrite" && Number.isInteger(payload.rewrites)) renderRewriteCount(payload.rewrites);
    });
  } catch (error) {
    const stopped = error.name === "AbortError" || error.message === "Запрос остановлен.";
    holdScroll(() => {
      clearResultPending();
      streamBaseline = "";
      if (previousText) {
        result.dataset.text = previousText;
        result.dataset.source = previousSource;
        result.innerHTML = previousHtml;
        copyBtn.hidden = previousCopyHidden;
        const saved = readSavedResult();
        if (saved && saved.text === previousText) renderStats(saved.segments);
      } else {
        setOutput("", copy.placeholder, mode);
      }
      setError(stopped ? "Запрос остановлен." : error.message || "Не удалось обработать текст.");
    });
  } finally {
    requestController = null;
    delete form.dataset.requestId;
    holdScroll(() => {
      stopTimer(true);
      rememberElapsed();
      hideQueue();
      streamBaseline = "";
      setBusy(false);
      hideProgress();
      setSubmitLabel(MODE[currentMode()].button);
    });
  }
});

stopBtn.addEventListener("click", () => {
  const requestId = form.dataset.requestId;
  if (requestId) {
    fetch("/api/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: requestId }),
      keepalive: true,
    }).catch(() => {});
  }
  if (requestController) requestController.abort();
});

modelSelect.addEventListener("change", () => {
  if (modelSelect.value) writeStorage(window.localStorage, MODEL_KEY, modelSelect.value);
});

if (modelUnlock) {
  modelUnlock.addEventListener("click", () => {
    const key = window.prompt("Ключ для выбора модели");
    if (!key || !key.trim()) return;
    writeStorage(window.sessionStorage, MODEL_ACCESS_KEY, key.trim());
    loadModels();
  });
}

source.addEventListener("beforeinput", (event) => {
  if (source.contentEditable === "false") {
    event.preventDefault();
    return;
  }
  const cell = insideCell(window.getSelection() && window.getSelection().anchorNode);
  if (cell && (event.inputType === "insertParagraph" || event.inputType === "insertLineBreak")) {
    event.preventDefault();
    document.execCommand("insertLineBreak");
  }
});
source.addEventListener("focus", () => {
  try {
    document.execCommand("defaultParagraphSeparator", false, "p");
  } catch {
    /* старые браузеры могут не поддерживать команду */
  }
});
source.addEventListener("compositionstart", () => {
  composing = true;
});
source.addEventListener("compositionend", () => {
  composing = false;
  normalizeSource(true);
  updateCount();
  writeStorage(window.sessionStorage, SOURCE_KEY, sourceText());
});
source.addEventListener("paste", (event) => {
  if (source.contentEditable === "false") {
    event.preventDefault();
    return;
  }
  event.preventDefault();
  const html = event.clipboardData ? event.clipboardData.getData("text/html") : "";
  const plain = event.clipboardData ? event.clipboardData.getData("text/plain") : "";
  if (insideCell(window.getSelection() && window.getSelection().anchorNode)) {
    document.execCommand("insertText", false, String(plain || "").replace(/\t/g, " ").replace(/\r?\n/g, " "));
    updateCount();
    writeStorage(window.sessionStorage, SOURCE_KEY, sourceText());
    return;
  }
  let incoming = plain;
  if (html && /<(p|div|li|br|h[1-6]|table)\b/i.test(html)) {
    const parsed = new DOMParser().parseFromString(html, "text/html");
    parsed.querySelectorAll("script,style,meta,link").forEach((node) => node.remove());
    incoming = fragmentToText(parsed.body);
  }
  insertPlain(incoming);
  updateCount();
  writeStorage(window.sessionStorage, SOURCE_KEY, sourceText());
});
document.addEventListener("copy", (event) => {
  const selection = window.getSelection();
  if (!selection || !selection.rangeCount || selection.isCollapsed || !event.clipboardData) return;
  const root = source.contains(selection.anchorNode)
    ? source
    : result.contains(selection.anchorNode)
      ? result
      : null;
  if (!root || (root === result && !(result.dataset.text || "").trim())) return;
  const selected = selectionPlain(root);
  const fallback = root === source ? sourceDocument() : result.dataset.text || fragmentToText(result);
  const text = selected != null ? selected : fallback;
  if (!text.trim()) return;
  event.preventDefault();
  writeClipboardData(event.clipboardData, text);
});

modeButtons.forEach((button) => {
  button.addEventListener("click", () => applyMode(button.dataset.mode));
});

copyBtn.addEventListener("click", () => {
  copyResult().catch(() => setError("Не удалось скопировать текст."));
});

if (termsLink) {
  termsLink.addEventListener("click", (event) => {
    if (form.classList.contains("is-busy")) event.preventDefault();
  });
}
if (ideasLink) {
  ideasLink.addEventListener("click", (event) => {
    if (form.classList.contains("is-busy")) event.preventDefault();
  });
}

function renderRewriteCount(count) {
  const value = Number.isInteger(count) && count > 0 ? count : 0;
  if (rewriteCount) rewriteCount.textContent = String(value);
}

function appLiked() {
  try {
    return window.localStorage.getItem(APP_LIKE_KEY) === "1";
  } catch {
    return false;
  }
}

function storeAppLiked(liked) {
  try {
    if (liked) window.localStorage.setItem(APP_LIKE_KEY, "1");
    else window.localStorage.removeItem(APP_LIKE_KEY);
  } catch {
    /* приватный режим может запретить хранилище */
  }
}

function renderAppLike(count) {
  const liked = appLiked();
  const value = Number.isInteger(count) && count > 0 ? count : 0;
  if (appLikeHeart) appLikeHeart.textContent = liked ? "♥" : "♡";
  if (appLikeCount) appLikeCount.textContent = String(value);
  if (appLikeHint) appLikeHint.textContent = liked ? "Вам нравится" : "Нажмите, если нравится";
  if (appLike) {
    appLike.setAttribute("aria-pressed", liked ? "true" : "false");
    appLike.setAttribute(
      "aria-label",
      liked ? `Оценка приложения: ${value}. Вам нравится` : `Оценка приложения: ${value}. Нажмите, если нравится`,
    );
  }
}

async function loadStats() {
  const response = await fetch("/api/stats");
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) return;
  renderRewriteCount(payload.rewrites);
  renderAppLike(payload.likes);
}

const simpleInput = form.querySelector('input[name="style"][value="simple"]');
const simpleCard = simpleInput ? simpleInput.closest(".style-card") : null;
if (simpleCard) {
  simpleCard.addEventListener("pointerdown", () => {
    if (form.classList.contains("is-busy")) return;
    simpleCard.dataset.wasChecked = simpleInput.checked ? "1" : "0";
  });
  simpleCard.addEventListener("click", (event) => {
    if (event.target === simpleInput) return;
    if (form.classList.contains("is-busy") || simpleCard.classList.contains("is-disabled")) {
      event.preventDefault();
      return;
    }
    if (simpleCard.dataset.wasChecked !== "1") {
      setMilitary(false);
      return;
    }
    const next = !militaryStyle;
    setMilitary(next);
    if (!next || sourceText().trim()) return;
    setSourceText(BORODINO);
    updateCount();
    writeStorage(window.sessionStorage, SOURCE_KEY, sourceText());
  });
}
form.querySelectorAll('input[name="style"]').forEach((input) => {
  input.addEventListener("change", () => {
    if (input.value !== "simple") setMilitary(false);
  });
});

if (appLike) {
  appLike.addEventListener("click", async () => {
    const next = !appLiked();
    appLike.disabled = true;
    try {
      const response = await fetch("/api/stats/like", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ liked: next }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(errorMessage(payload, "Не удалось отметить приложение."));
      storeAppLiked(next);
      renderAppLike(payload.likes);
    } catch (error) {
      setError(error.message || "Не удалось отметить приложение.");
    } finally {
      appLike.disabled = false;
    }
  });
}
