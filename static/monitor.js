const ACCESS_KEY = "rewriter-model-access";
const lockPanel = document.querySelector("#monitor-lock");
const bodyPanel = document.querySelector("#monitor-body");
const errorBox = document.querySelector("#monitor-error");
const keyButton = document.querySelector("#monitor-key");
const refreshButton = document.querySelector("#monitor-refresh");
let unknownTries = 0;

const MODE = {
  rewrite: "Переписать",
  proofread: "Орфография",
  grammar: "Падежи",
};

const KIND = {
  ok: "Готово",
  connect: "Нет связи",
  timeout: "Время вышло",
  empty: "Пустой ответ",
  queue_full: "Очередь заполнена",
  cancelled: "Остановлен",
  error: "Ошибка",
};

function accessKey() {
  try {
    return window.sessionStorage.getItem(ACCESS_KEY) || "";
  } catch {
    return "";
  }
}

function saveKey(value) {
  try {
    window.sessionStorage.setItem(ACCESS_KEY, value);
  } catch {
    /* приватный режим может запретить хранилище */
  }
}

function showError(message) {
  errorBox.hidden = !message;
  errorBox.textContent = message || "";
}

function seconds(ms) {
  if (typeof ms !== "number") return "—";
  const value = ms / 1000;
  const text = value < 10 ? value.toFixed(1) : String(Math.round(value));
  return `${text.replace(".", ",")} с`;
}

function perThousand(ms, chars) {
  if (typeof ms !== "number" || !chars) return "—";
  return seconds((ms / chars) * 1000);
}

function speedText(value) {
  if (typeof value !== "number") return "—";
  const text = value < 10 ? value.toFixed(1) : String(Math.round(value));
  return `${text.replace(".", ",")} с`;
}

function when(ts) {
  if (typeof ts !== "number") return "—";
  return new Date(ts * 1000).toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function who(row) {
  const computer = row.computer || "";
  const user = row.user || "";
  if (computer && user) return `${user} · ${computer}`;
  if (computer) return computer;
  if (user) return user;
  return row.ip || "неизвестно";
}

function cell(text, numeric) {
  const item = document.createElement("td");
  item.textContent = text;
  if (numeric) item.className = "is-num";
  return item;
}

function fillPeople(rows) {
  const body = document.querySelector("#monitor-people tbody");
  body.replaceChildren();
  if (!rows.length) {
    const row = document.createElement("tr");
    const item = cell("Пока никого нет");
    item.colSpan = 4;
    row.append(item);
    body.append(row);
    return;
  }
  rows.forEach((person) => {
    const row = document.createElement("tr");
    row.append(
      cell(who(person)),
      cell(person.ip || "—"),
      cell(String(person.requests || 0), true),
      cell(when(person.last), true),
    );
    body.append(row);
  });
}

function fillJobs(rows) {
  const body = document.querySelector("#monitor-jobs tbody");
  body.replaceChildren();
  if (!rows.length) {
    const row = document.createElement("tr");
    const item = cell("Запросов пока нет");
    item.colSpan = 8;
    row.append(item);
    body.append(row);
    return;
  }
  rows.forEach((job) => {
    const row = document.createElement("tr");
    const result = job.ok ? "Готово" : KIND[job.kind] || "Ошибка";
    row.append(
      cell(when(job.ts), true),
      cell(who(job)),
      cell(MODE[job.mode] || job.mode || "—"),
      cell(String(job.chars || 0), true),
      cell(seconds(job.queue_ms), true),
      cell(seconds(job.model_ms), true),
      cell(job.ok ? perThousand(job.model_ms, job.chars) : "—", true),
      cell(result),
    );
    body.append(row);
  });
}

function fillPeriod(id, period) {
  document.querySelector(`#${id}-visitors`).textContent = String(period.visitors || 0);
  const active = period.active || 0;
  const requests = period.requests || 0;
  document.querySelector(`#${id}-detail`).textContent =
    `заходили, обрабатывали ${active}, запросов ${requests}`;
}

function fillSpeed(speed) {
  const root = document.querySelector("#monitor-speed");
  root.replaceChildren();
  [
    ["rewrite", "Переписать"],
    ["proofread", "Орфография"],
    ["grammar", "Падежи"],
  ].forEach(([key, label]) => {
    const item = document.createElement("p");
    item.className = "monitor-speed__item";
    const name = document.createElement("span");
    name.textContent = label;
    const value = document.createElement("strong");
    value.textContent = speedText(speed[key]);
    item.append(name, value);
    root.append(item);
  });
}

function fillErrors(errors) {
  const names = [
    ["connect", "нет связи"],
    ["timeout", "время вышло"],
    ["empty", "пустой ответ"],
    ["queue_full", "очередь заполнена"],
    ["cancelled", "остановлены"],
    ["error", "другие ошибки"],
  ];
  const parts = names
    .filter(([key]) => errors[key])
    .map(([key, label]) => `${label} ${errors[key]}`);
  document.querySelector("#monitor-errors").textContent = parts.length
    ? `За 7 дней: ${parts.join(", ")}.`
    : "За 7 дней ошибок нет.";
}

function showReport(payload) {
  lockPanel.hidden = true;
  bodyPanel.hidden = false;
  showError("");
  const state = document.querySelector("#monitor-state");
  state.textContent = payload.state_label || "Проверяю модель";
  state.className = `monitor-state is-${payload.state || "unknown"}`;
  const probe = payload.probe;
  document.querySelector("#monitor-probe").textContent = probe && probe.detail ? probe.detail : "";
  const model = payload.model || {};
  const modelLine = document.querySelector("#monitor-model");
  if (modelLine) {
    modelLine.textContent = model.detail || "";
  }
  const queue = payload.queue || {};
  const running = queue.running ? "модель занята" : "модель свободна";
  document.querySelector("#monitor-queue").textContent =
    `Сейчас ждут: ${queue.waiting || 0} из ${queue.limit || 8}. ${running}.`;
  document.querySelector("#monitor-data").hidden = payload.data_ok !== false;
  fillPeriod("day", payload.periods.day || {});
  fillPeriod("week", payload.periods.week || {});
  fillPeriod("month", payload.periods.month || {});
  fillSpeed(payload.speed || {});
  fillErrors(payload.errors || {});
  fillPeople(Array.isArray(payload.people) ? payload.people : []);
  fillJobs(Array.isArray(payload.jobs) ? payload.jobs : []);
  if (payload.state === "unknown" && unknownTries < 3) {
    unknownTries += 1;
    window.setTimeout(() => loadReport(false), 3000);
  }
}

async function loadReport(announce) {
  const key = accessKey();
  if (!key) {
    lockPanel.hidden = false;
    bodyPanel.hidden = true;
    return;
  }
  if (announce) refreshButton.disabled = true;
  try {
    const response = await fetch("/api/monitor", { headers: { "X-Model-Key": key } });
    const payload = await response.json().catch(() => ({}));
    if (response.status === 403) {
      lockPanel.hidden = false;
      bodyPanel.hidden = true;
      showError("Ключ не подошёл.");
      return;
    }
    if (!response.ok) {
      showError(payload.detail || "Не удалось открыть наблюдение.");
      return;
    }
    showReport(payload);
  } catch {
    showError("Не удалось открыть наблюдение.");
  } finally {
    refreshButton.disabled = false;
  }
}

keyButton.addEventListener("click", () => {
  const key = window.prompt("Ключ администратора");
  if (!key || !key.trim()) return;
  saveKey(key.trim());
  loadReport(true);
});

refreshButton.addEventListener("click", () => loadReport(true));

if (accessKey()) loadReport(false);
