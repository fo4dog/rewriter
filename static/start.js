loadStats();
fetch("/api/visit", { method: "POST", headers: clientHeaders({}), keepalive: true }).catch(() => {});

source.addEventListener("input", () => {
  normalizeSource(true);
  updateCount();
  writeStorage(window.sessionStorage, SOURCE_KEY, sourceText());
});
const savedSource = readStorage(window.sessionStorage, SOURCE_KEY);
setSourceText(savedSource);
updateCount();
const savedResult = readSavedResult();
if (savedResult && sourceText().trim()) {
  applyMode(savedResult.mode);
  setOutput(
    savedResult.text,
    MODE[savedResult.mode].placeholder,
    savedResult.mode,
    savedResult.segments,
  );
  if (savedResult.source) result.dataset.source = savedResult.source;
  if (savedResult.elapsed) {
    elapsed.hidden = false;
    elapsed.textContent = savedResult.elapsed;
    rememberElapsed();
  }
} else {
  clearSavedResult();
  applyMode("rewrite");
}
if (modelAccessKey()) loadModels();
loadHistory();

[source, noteInput].forEach((field) => {
  if (!field) return;
  field.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey)) return;
    event.preventDefault();
    if (!requestController) form.requestSubmit(field === noteInput && noteSubmit ? noteSubmit : submitBtn);
  });
});
