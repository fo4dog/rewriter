let historySteps = [];

function currentStep() {
  const id = Number(readStorage(window.sessionStorage, STEP_KEY));
  return Number.isInteger(id) && id > 0 && historySteps.some((step) => step.id === id) ? id : 0;
}

function setCurrentStep(id) {
  if (Number.isInteger(id) && id > 0) writeStorage(window.sessionStorage, STEP_KEY, String(id));
  else {
    try {
      window.sessionStorage.removeItem(STEP_KEY);
    } catch {
      /* приватный режим браузера может запретить хранилище */
    }
  }
  renderHistory();
}

function updateUndo() {
  if (!undoBtn) return;
  undoBtn.hidden = historySteps.length === 0;
  undoBtn.disabled = form.classList.contains("is-busy") || !currentStep();
}

function stepModeLabel(step) {
  if (step.mode === "proofread") return "Орфография";
  if (step.mode === "grammar") return "Падежи";
  return step.style ? `Переписать · ${step.style}` : "Переписать";
}

function stepClock(at) {
  const when = new Date(at * 1000);
  return Number.isNaN(when.getTime())
    ? ""
    : when.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
}

function historyButton(label, action) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "ghost";
  button.textContent = label;
  button.disabled = form.classList.contains("is-busy");
  button.addEventListener("click", action);
  return button;
}

function renderHistory() {
  updateUndo();
  if (!noteHistoryBtn || !noteHistoryList || !noteHistoryEmpty) return;
  noteHistoryBtn.textContent = historySteps.length ? `История · ${historySteps.length}` : "История";
  noteHistoryList.replaceChildren();
  noteHistoryEmpty.hidden = historySteps.length > 0;
  const current = currentStep();
  historySteps
    .slice()
    .reverse()
    .forEach((step, index, list) => {
      const row = document.createElement("li");
      row.className = "note-history__item";
      row.classList.toggle("is-current", step.id === current);
      const meta = document.createElement("p");
      meta.className = "note-history__meta";
      const number = historySteps.length - index;
      const clock = stepClock(step.at);
      meta.textContent = [`Шаг ${number}`, stepModeLabel(step), clock, step.id === current ? "сейчас" : ""]
        .filter(Boolean)
        .join(" · ");
      row.append(meta);
      if (step.note) {
        const note = document.createElement("p");
        note.className = "note-history__text";
        note.textContent = `Комментарий: ${step.note}`;
        row.append(note);
      }
      const preview = document.createElement("p");
      preview.className = "note-history__preview";
      preview.textContent = step.preview;
      row.append(preview);
      const bar = document.createElement("div");
      bar.className = "note-history__bar";
      bar.append(historyButton("Вернуть этот результат", () => openStep(step.id)));
      if (!step.joined) {
        bar.append(historyButton("Вернуть текст до этого шага", () => openBefore(step.id)));
      }
      if (step.note && noteInput) {
        bar.append(
          historyButton("Комментарий в поле", () => {
            noteInput.value = step.note;
            noteInput.focus();
          }),
        );
      }
      row.append(bar);
      noteHistoryList.append(row);
      const older = list[index + 1];
      if (!step.joined && older) {
        const gap = document.createElement("li");
        gap.className = "note-history__gap";
        gap.textContent = "Другой текст";
        noteHistoryList.append(gap);
      }
    });
}

async function loadHistory() {
  try {
    const response = await fetch("/api/history", { headers: clientHeaders({}) });
    if (!response.ok) return;
    const payload = await response.json();
    historySteps = Array.isArray(payload.steps) ? payload.steps : [];
    if (historyTerm && typeof payload.hours === "number") {
      historyTerm.textContent = `Шаги хранятся на сервере ${payload.hours} ч, потом удаляются.`;
    }
  } catch {
    return;
  }
  renderHistory();
}

async function fetchStep(id) {
  const response = await fetch(`/api/history/${id}`, { headers: clientHeaders({}) });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(errorMessage(payload, "Этого шага уже нет в истории."));
  }
  return response.json();
}

function sourceChangedSince(step) {
  return sourceText().trim() !== (step.after || "").trim();
}

function confirmLoss(step) {
  if (!sourceText().trim() || !sourceChangedSince(step)) return true;
  return window.confirm("Текст в левом окне менялся после этого шага. Заменить его? Правки пропадут.");
}

function showStep(step) {
  applyMode(step.mode);
  resultLegend.innerHTML = MODE[currentMode()].legend;
  setOutput(step.after, MODE[currentMode()].placeholder, step.mode, step.segments, { baseline: step.before });
  carryResultToSource(step.after);
  stopTimer(false);
}

function showBefore(text) {
  setSourceText(text);
  updateCount();
  writeStorage(window.sessionStorage, SOURCE_KEY, sourceText());
  setOutput("", MODE[currentMode()].placeholder, currentMode());
}

async function openStep(id) {
  if (requestController) return;
  setError("");
  try {
    const step = await fetchStep(id);
    const latest = historySteps.find((item) => item.id === currentStep());
    if (latest && !confirmLoss(await fetchStep(latest.id))) return;
    holdScroll(() => showStep(step));
    setCurrentStep(step.id);
  } catch (error) {
    setError(error.message);
    loadHistory();
  }
}

async function openBefore(id) {
  if (requestController) return;
  setError("");
  try {
    const step = await fetchStep(id);
    const latest = historySteps.find((item) => item.id === currentStep());
    if (latest && !confirmLoss(await fetchStep(latest.id))) return;
    holdScroll(() => showBefore(step.before));
    setCurrentStep(0);
  } catch (error) {
    setError(error.message);
    loadHistory();
  }
}

async function undoStep() {
  const id = currentStep();
  if (!id || requestController) return;
  setError("");
  try {
    const step = await fetchStep(id);
    if (!confirmLoss(step)) return;
    const index = historySteps.findIndex((item) => item.id === id);
    const meta = historySteps[index];
    const previous = meta && meta.joined && index > 0 ? await fetchStep(historySteps[index - 1].id) : null;
    holdScroll(() => {
      if (previous && previous.after.trim() === step.before.trim()) {
        showStep(previous);
        setCurrentStep(previous.id);
      } else {
        showBefore(step.before);
        setCurrentStep(0);
      }
    });
  } catch (error) {
    setError(error.message);
    loadHistory();
  }
}

if (noteHistoryBtn && noteHistory) {
  noteHistoryBtn.addEventListener("click", () => {
    const open = noteHistory.hidden;
    noteHistory.hidden = !open;
    noteHistoryBtn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) loadHistory();
  });
}
if (undoBtn) undoBtn.addEventListener("click", undoStep);

if (historyClear) {
  historyClear.addEventListener("click", async () => {
    if (requestController) return;
    if (!window.confirm("Удалить все шаги из истории? Вернуться к ним будет нельзя.")) return;
    await fetch("/api/history", { method: "DELETE", headers: clientHeaders({}) }).catch(() => {});
    setCurrentStep(0);
    loadHistory();
  });
}
