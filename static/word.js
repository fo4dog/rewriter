function wordZoneText(blocks) {
  return blocks
    .map((block) => (block.kind === "tbl" ? "Таблица" : String(block.text || "").trim()))
    .filter(Boolean)
    .join("\n");
}

const docxBtn = document.querySelector("#docx-btn");

function updateWordDownload() {
  const ready = Boolean((result.dataset.text || "").trim());
  if (wordDownload) wordDownload.hidden = !(wordBytes && ready);
  if (docxBtn) docxBtn.hidden = !(ready && !wordBytes && wordBtn && !wordBtn.hidden);
}

function saveBlob(blob, name) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(link.href);
}

if (docxBtn) {
  docxBtn.addEventListener("click", async () => {
    const text = result.dataset.text || "";
    if (!text.trim() || docxBtn.disabled || form.classList.contains("is-busy")) return;
    docxBtn.disabled = true;
    setError("");
    try {
      const response = await fetch("/api/docx/new", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Model-Key": modelAccessKey() },
        body: JSON.stringify({ text }),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(errorMessage(payload, "Не удалось собрать документ."));
      }
      saveBlob(await response.blob(), "Рерайтер — результат.docx");
    } catch (error) {
      setError(error.message || "Не удалось собрать документ.");
    } finally {
      docxBtn.disabled = false;
    }
  });
}

function updateWordControls() {
  if (!wordDoc) return;
  const busy = form.classList.contains("is-busy");
  if (wordHeadLess) wordHeadLess.disabled = busy || wordStart <= 0;
  if (wordHeadMore) wordHeadMore.disabled = busy || wordStart >= wordEnd;
  if (wordTailMore) wordTailMore.disabled = busy || wordEnd <= wordStart;
  if (wordTailLess) wordTailLess.disabled = busy || wordEnd >= wordBlocks.length;
  if (wordClear) wordClear.disabled = busy;
  updateWordDownload();
  if (wordDownload && busy) wordDownload.disabled = true;
}

function renderWordDocument() {
  if (!wordDoc) return;
  wordDoc.hidden = false;
  if (wordHead) {
    const head = wordZoneText(wordBlocks.slice(0, wordStart));
    wordHead.textContent = head || "Шапки нет.";
  }
  if (wordTail) {
    const tail = wordZoneText(wordBlocks.slice(wordEnd));
    wordTail.textContent = tail || "Конца нет.";
  }
  const middle = wordBlocks
    .slice(wordStart, wordEnd)
    .map((block) => String(block.text || "").trim())
    .filter(Boolean)
    .join("\n\n");
  setSourceText(prepareIncoming(middle));
  wordShownText = sourceText().trim();
  updateCount();
  writeStorage(window.sessionStorage, SOURCE_KEY, sourceText());
  updateWordControls();
}

function clearWordDocument() {
  wordBytes = null;
  wordName = "";
  wordBlocks = [];
  wordStart = 0;
  wordEnd = 0;
  if (wordDoc) wordDoc.hidden = true;
  updateWordDownload();
}

function moveWordCut(nextStart, nextEnd) {
  const edited = sourceText().trim() && sourceText().trim() !== wordShownText;
  if (
    edited &&
    !window.confirm(
      "Текст в левом окне уже обработан или изменён. Если сдвинуть границу, туда снова попадёт середина из файла. Готовый вариант останется в «Истории». Продолжить?",
    )
  ) {
    return;
  }
  wordStart = nextStart;
  wordEnd = nextEnd;
  const mode = currentMode();
  setOutput("", MODE[mode].placeholder, mode);
  renderWordDocument();
  if (!sourceText().trim()) setError("В середине нет текста. Уберите лишнее из шапки или конца.");
  else setError("");
}

function bytesToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const size = 0x8000;
  for (let index = 0; index < bytes.length; index += size) {
    binary += String.fromCharCode(...bytes.subarray(index, index + size));
  }
  return btoa(binary);
}

if (wordBtn && wordFile) {
  wordBtn.addEventListener("click", () => {
    if (wordBtn.disabled) return;
    wordFile.click();
  });
  wordFile.addEventListener("change", async () => {
    const file = wordFile.files && wordFile.files[0];
    wordFile.value = "";
    if (!file || form.classList.contains("is-busy")) return;
    if (!file.name.toLowerCase().endsWith(".docx")) {
      setError("Нужен файл Word в формате .docx.");
      return;
    }
    setError("");
    wordBtn.disabled = true;
    try {
      const bytes = await file.arrayBuffer();
      const response = await fetch("/api/docx", {
        method: "POST",
        headers: {
          "X-Model-Key": modelAccessKey(),
          "X-Filename": encodeURIComponent(file.name),
          "Content-Type": "application/octet-stream",
        },
        body: bytes,
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(errorMessage(payload, "Не удалось прочитать документ."));
      wordBytes = bytes;
      wordName = file.name;
      wordBlocks = Array.isArray(payload.blocks) ? payload.blocks : [];
      wordStart = Number(payload.body_start) || 0;
      wordEnd = Number(payload.body_end) || 0;
      const mode = currentMode();
      setOutput("", MODE[mode].placeholder, mode);
      renderWordDocument();
      if (!sourceText().trim()) setError("В середине нет текста. Уберите лишнее из шапки или конца.");
    } catch (error) {
      setError(error.message || "Не удалось прочитать документ.");
    } finally {
      wordBtn.disabled = form.classList.contains("is-busy");
    }
  });
}

if (wordHeadLess) {
  wordHeadLess.addEventListener("click", () => {
    if (wordHeadLess.disabled) return;
    moveWordCut(wordStart - 1, wordEnd);
  });
}
if (wordHeadMore) {
  wordHeadMore.addEventListener("click", () => {
    if (wordHeadMore.disabled) return;
    moveWordCut(wordStart + 1, wordEnd);
  });
}
if (wordTailLess) {
  wordTailLess.addEventListener("click", () => {
    if (wordTailLess.disabled) return;
    moveWordCut(wordStart, wordEnd + 1);
  });
}
if (wordTailMore) {
  wordTailMore.addEventListener("click", () => {
    if (wordTailMore.disabled) return;
    moveWordCut(wordStart, wordEnd - 1);
  });
}
if (wordClear) {
  wordClear.addEventListener("click", () => {
    if (wordClear.disabled) return;
    clearWordDocument();
  });
}
if (wordDownload) {
  wordDownload.addEventListener("click", async () => {
    const text = result.dataset.text || "";
    if (!wordBytes || !text.trim() || wordDownload.disabled) return;
    wordDownload.disabled = true;
    try {
      const response = await fetch("/api/docx/file", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Model-Key": modelAccessKey(),
        },
        body: JSON.stringify({
          content: bytesToBase64(wordBytes),
          body_start: wordStart,
          body_end: wordEnd,
          text,
        }),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(errorMessage(payload, "Не удалось собрать документ."));
      }
      const base = wordName.replace(/\.docx$/i, "") || "документ";
      saveBlob(await response.blob(), `${base} — результат.docx`);
    } catch (error) {
      setError(error.message || "Не удалось собрать документ.");
    } finally {
      updateWordControls();
    }
  });
}
