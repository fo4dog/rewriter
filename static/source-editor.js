const form = document.querySelector("#rewrite-form");
const source = document.querySelector("#source-text");

function parseDocument(text) {
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  const parts = [];
  let index = 0;
  while (index < lines.length) {
    if (lines[index] === "§§TABLE") {
      const rows = [];
      index += 1;
      while (index < lines.length && lines[index] !== "§§ENDTABLE") {
        rows.push(lines[index].split("\t"));
        index += 1;
      }
      if (lines[index] === "§§ENDTABLE") index += 1;
      if (rows.length) parts.push({ table: true, rows });
      continue;
    }
    parts.push({ table: false, text: lines[index] });
    index += 1;
  }
  return parts;
}

function cleanCell(value) {
  return String(value || "")
    .replace(/\u200b/g, "")
    .replace(/\t/g, " ")
    .replace(/\r\n?/g, "\n")
    .replace(/\n/g, "\u2028");
}

function formatTable(rows) {
  const width = rows.reduce((max, row) => Math.max(max, row.length), 0);
  if (!width) return "";
  const body = rows
    .map((row) => {
      const cells = row.map(cleanCell);
      while (cells.length < width) cells.push("");
      return cells.slice(0, width).join("\t");
    })
    .join("\n");
  return `§§TABLE\n${body}\n§§ENDTABLE`;
}

function fillCell(cell, value) {
  const parts = String(value || "").split("\u2028");
  parts.forEach((part, index) => {
    if (index) cell.append(document.createElement("br"));
    if (part) cell.append(document.createTextNode(part));
  });
  if (!cell.childNodes.length) cell.append(document.createElement("br"));
}

function buildTable(rows) {
  const table = document.createElement("table");
  table.className = "sheet";
  rows.forEach((row) => {
    const line = document.createElement("tr");
    row.forEach((value) => {
      const cell = document.createElement("td");
      fillCell(cell, value);
      line.append(cell);
    });
    table.append(line);
  });
  return table;
}

function cellPlain(cell) {
  let raw = "";
  const appendBreak = () => {
    if (raw && !raw.endsWith("\u2028")) raw += "\u2028";
  };
  cell.childNodes.forEach((child) => {
    if (child.nodeType === 3) {
      raw += child.textContent.replace(/\u200b/g, "");
      return;
    }
    if (child.nodeType !== 1) return;
    if (child.tagName === "BR") {
      raw += "\u2028";
      return;
    }
    if (child.tagName === "P" || child.tagName === "DIV") {
      appendBreak();
      raw += child.textContent.replace(/\u200b/g, "").replace(/\n/g, "\u2028");
      return;
    }
    if (child.tagName === "TABLE") {
      appendBreak();
      raw += [...child.rows]
        .map((row) => [...row.cells].map((item) => cellPlain(item).replace(/\u2028/g, " ")).join(" | "))
        .join("\u2028");
    }
  });
  const cleaned = raw.replace(/\t/g, " ").replace(/\u200b/g, "");
  if (!cleaned.replace(/\u2028/g, "").trim()) return "";
  return cleaned;
}

function tableToBlock(table) {
  const rows = [...table.rows].map((row) => [...row.cells].map((cell) => cellPlain(cell)));
  return formatTable(rows);
}

function blockText(node) {
  if (!node || node.nodeType !== 1) return "";
  if (node.tagName === "TABLE") return tableToBlock(node);
  if (node.tagName === "P") return node.textContent.replace(/\u200b/g, "");
  return "";
}

function sourceText() {
  const blocks = [...source.children].filter((node) => node.tagName === "P" || node.tagName === "TABLE");
  if (!blocks.length) return (source.textContent || "").replace(/\u200b/g, "").replace(/\n$/, "");
  return blocks
    .map((block) => blockText(block))
    .join("\n")
    .replace(/\n$/, "");
}

function setSourceText(value) {
  source.replaceChildren();
  parseDocument(value).forEach((part) => {
    if (part.table) {
      source.append(buildTable(part.rows));
      return;
    }
    const paragraph = document.createElement("p");
    paragraph.className = part.text ? "para" : "para para-empty";
    if (part.text) paragraph.textContent = part.text;
    else paragraph.append(document.createElement("br"));
    source.append(paragraph);
  });
  source.dataset.empty = sourceText().trim() ? "false" : "true";
}

function placeCaretAtEnd() {
  const selection = window.getSelection();
  if (!selection) return;
  const range = document.createRange();
  range.selectNodeContents(source);
  range.collapse(false);
  selection.removeAllRanges();
  selection.addRange(range);
}

function paragraphsAreReady() {
  const nodes = [...source.childNodes];
  return nodes.length > 0 && nodes.every((node) => node.nodeType === 1 && node.tagName === "P");
}

const INDENT_RE = /^[ \t\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]+/;
const BLOCK_TAGS = new Set(["P", "DIV", "LI", "H1", "H2", "H3", "H4", "H5", "H6", "BLOCKQUOTE", "TR", "PRE"]);
let composing = false;

function stripLineIndent(line) {
  return String(line || "").replace(/\u200b/g, "").replace(/\u00a0/g, " ").replace(INDENT_RE, "");
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function indentedHtml(text) {
  return String(text || "")
    .split("\n")
    .map((line) =>
      line
        ? `<p style="margin:0;padding:0;text-indent:1.5em;text-align:justify">${escapeHtml(line)}</p>`
        : '<p style="margin:0;padding:0;text-indent:0"><br></p>',
    )
    .join("");
}

function tableHtml(rows) {
  const body = rows
    .map((row) => `<tr>${row.map((cell) => `<td>${escapeHtml(cell).replace(/\u2028/g, "<br>")}</td>`).join("")}</tr>`)
    .join("");
  return `<table class="sheet">${body}</table>`;
}

function documentHtml(text) {
  return parseDocument(text)
    .map((part) => {
      if (part.table) return tableHtml(part.rows);
      if (!part.text) return '<p style="margin:0;padding:0;text-indent:0"><br></p>';
      return `<p style="margin:0;padding:0;text-indent:1.5em;text-align:justify">${escapeHtml(part.text)}</p>`;
    })
    .join("");
}

function readBlocks(root, point) {
  const lines = [];
  let index = 0;
  let found = !point;

  function pushLine(raw, pointAt) {
    const normalized = stripLineIndent(raw);
    const indent = raw.replace(/\u200b/g, "").replace(/\u00a0/g, " ").length - normalized.length;
    if (!found && pointAt != null) {
      index += Math.max(0, Math.min(normalized.length, pointAt - indent));
      found = true;
    } else if (!found) {
      index += normalized.length;
    }
    lines.push(normalized);
  }

  function addRaw(raw, pointAt, hasMore) {
    const parts = raw.split("\n");
    let cursor = 0;
    parts.forEach((part, partIndex) => {
      const localPoint =
        pointAt != null && pointAt >= cursor && pointAt <= cursor + part.length ? pointAt - cursor : null;
      pushLine(part, localPoint);
      cursor += part.length + 1;
      if (!found && (partIndex < parts.length - 1 || hasMore)) index += 1;
    });
  }

  function inlineRaw(el) {
    let raw = "";
    let pointAt = null;
    const append = (node) => {
      if (node.nodeType === 3) {
        const value = node.textContent.replace(/\u200b/g, "");
        if (point && node === point.node) pointAt = raw.length + Math.min(point.offset, value.length);
        raw += value;
        return;
      }
      if (node.nodeType !== 1 || BLOCK_TAGS.has(node.tagName)) return;
      if (node.tagName === "BR") {
        if (point && node === point.node) pointAt = raw.length;
        raw += "\n";
        return;
      }
      const kids = [...node.childNodes];
      kids.forEach((child, childIndex) => {
        if (point && point.node === node && point.offset === childIndex && pointAt == null) pointAt = raw.length;
        append(child);
      });
      if (point && point.node === node && point.offset >= kids.length && pointAt == null) pointAt = raw.length;
    };
    const kids = [...el.childNodes];
    kids.forEach((child, childIndex) => {
      if (point && point.node === el && point.offset === childIndex && pointAt == null) pointAt = raw.length;
      append(child);
    });
    if (point && point.node === el && point.offset >= kids.length && pointAt == null) pointAt = raw.length;
    return { raw, pointAt };
  }

  const children = [...root.childNodes].filter((node) => {
    if (node.nodeType === 3) return node.textContent.replace(/\u200b/g, "").trim() !== "";
    return node.nodeType === 1;
  });
  const hasBlock = children.some((node) => node.nodeType === 1 && BLOCK_TAGS.has(node.tagName));
  if (!hasBlock) {
    const { raw, pointAt } = inlineRaw(root);
    addRaw(raw, pointAt, false);
  } else {
    const blocks = children.filter((node) => node.nodeType !== 1 || BLOCK_TAGS.has(node.tagName));
    blocks.forEach((child, childIndex) => {
      const hasMore = childIndex < blocks.length - 1;
      if (child.nodeType === 3) {
        const value = child.textContent.replace(/\u200b/g, "");
        const pointAt = point && child === point.node ? Math.min(point.offset, value.length) : null;
        addRaw(value, pointAt, hasMore);
        return;
      }
      const { raw, pointAt } = inlineRaw(child);
      addRaw(raw, pointAt, hasMore);
    });
  }
  return { lines, index: found ? index : lines.join("\n").length };
}

function collectLines(root) {
  return readBlocks(root, null).lines;
}

function sourceDocument() {
  return sourceText();
}

function pointIndex(node, offset) {
  if (!node) return sourceText().length;
  const children = [...source.children];
  let index = 0;
  for (let i = 0; i < children.length; i += 1) {
    const child = children[i];
    const serialized = blockText(child);
    const gap = i < children.length - 1 ? 1 : 0;
    if (child === node || child.contains(node)) {
      if (child.tagName === "TABLE") return index + serialized.length;
      const local = offsetWithin(child, node, offset);
      return index + Math.min(serialized.length, local);
    }
    index += serialized.length + gap;
  }
  return index;
}

function offsetWithin(root, node, offset) {
  if (node === root) return offset;
  let count = 0;
  const walk = (current) => {
    for (const child of current.childNodes) {
      if (child === node) {
        count += node.nodeType === 3 ? offset : 0;
        return true;
      }
      if (child.nodeType === 3) count += child.textContent.length;
      else if (walk(child)) return true;
    }
    return false;
  };
  walk(root);
  return count;
}

function isCanonical() {
  const nodes = [...source.childNodes].filter((node) => node.nodeType !== 3 || node.textContent.trim());
  if (!nodes.length) return false;
  return nodes.every((node) => {
    if (node.nodeType !== 1) return false;
    if (node.tagName === "TABLE") return node.classList.contains("sheet");
    if (node.tagName !== "P") return false;
    if (node.getAttribute("style")) return false;
    if (node.className !== "para" && node.className !== "para para-empty") return false;
    const kids = [...node.childNodes];
    if (kids.length === 1 && kids[0].nodeType === 1 && kids[0].tagName === "BR") return true;
    if (kids.some((kid) => kid.nodeType !== 3)) return false;
    const text = kids.map((kid) => kid.textContent).join("");
    return !text.includes("\n") && !text.includes("\u00a0") && !INDENT_RE.test(text);
  });
}

function placeCaret(index) {
  const selection = window.getSelection();
  if (!selection) return;
  let remaining = Math.max(0, index);
  const children = [...source.children];
  const place = (container, offset) => {
    const range = document.createRange();
    range.setStart(container, offset);
    range.collapse(true);
    selection.removeAllRanges();
    selection.addRange(range);
  };
  for (let i = 0; i < children.length; i += 1) {
    const child = children[i];
    const serialized = blockText(child);
    const gap = i < children.length - 1 ? 1 : 0;
    if (child.tagName === "P") {
      const textNode = [...child.childNodes].find((node) => node.nodeType === 3);
      const length = textNode ? textNode.textContent.length : 0;
      if (remaining <= length || i === children.length - 1) {
        if (textNode) place(textNode, Math.min(remaining, length));
        else place(child, 0);
        return;
      }
    } else if (remaining <= serialized.length) {
      place(source, [...source.childNodes].indexOf(child) + 1);
      return;
    }
    remaining -= serialized.length + gap;
  }
  placeCaretAtEnd();
}

function caretPoint() {
  const selection = window.getSelection();
  if (!selection || !selection.rangeCount) return null;
  const range = selection.getRangeAt(0);
  if (!source.contains(range.startContainer)) return null;
  return { node: range.startContainer, offset: range.startOffset, endNode: range.endContainer, endOffset: range.endOffset };
}

function normalizeSource(keepCaret) {
  if (composing || isCanonical()) {
    source.dataset.empty = sourceText().trim() ? "false" : "true";
    return;
  }
  const point = keepCaret ? caretPoint() : null;
  const start = point ? pointIndex(point.node, point.offset) : null;
  const end = point ? pointIndex(point.endNode, point.endOffset) : null;
  setSourceText(sourceDocument());
  if (start == null) return;
  placeCaret(start);
  if (end != null && end !== start) {
    const selection = window.getSelection();
    if (!selection || !selection.rangeCount) return;
    const anchor = selection.getRangeAt(0).startContainer;
    const anchorOffset = selection.getRangeAt(0).startOffset;
    placeCaret(end);
    const focus = selection.getRangeAt(0).startContainer;
    const focusOffset = selection.getRangeAt(0).startOffset;
    selection.setBaseAndExtent(anchor, anchorOffset, focus, focusOffset);
  }
}

function selectionPlain(root) {
  const selection = window.getSelection();
  if (!selection || !selection.rangeCount || selection.isCollapsed) return null;
  if (!root.contains(selection.anchorNode) || !root.contains(selection.focusNode)) return null;
  const box = document.createElement("div");
  box.append(selection.getRangeAt(0).cloneContents());
  return fragmentToText(box);
}

function writeClipboardData(clipboard, text) {
  const plain = String(text || "").replace(/\n$/, "");
  clipboard.setData("text/plain", plain);
  clipboard.setData("text/html", documentHtml(plain));
}

function copyRich(text) {
  const plain = String(text || "").replace(/\n$/, "");
  if (!plain) return Promise.resolve();
  if (navigator.clipboard && window.isSecureContext && window.ClipboardItem) {
    return navigator.clipboard.write([
      new ClipboardItem({
        "text/plain": new Blob([plain], { type: "text/plain" }),
        "text/html": new Blob([documentHtml(plain)], { type: "text/html" }),
      }),
    ]);
  }
  return new Promise((resolve, reject) => {
    const holder = document.createElement("div");
    holder.contentEditable = "true";
    holder.style.position = "fixed";
    holder.style.left = "-9999px";
    holder.innerHTML = documentHtml(plain);
    document.body.append(holder);
    const range = document.createRange();
    range.selectNodeContents(holder);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    const copied = document.execCommand("copy");
    holder.remove();
    if (copied) resolve();
    else reject(new Error("Не удалось скопировать текст."));
  });
}

function endsSentence(line) {
  return /[.!?…]["»”')\]]*$/.test(line);
}

function isListItem(line) {
  return /^(?:[-*•–—]|\d+[.)])\s+\S/.test(line);
}

function mapOutsideTables(text, transform) {
  const parts = parseDocument(text);
  if (!parts.some((part) => part.table)) return transform(text);
  const chunks = [];
  let prose = [];
  const flush = () => {
    if (!prose.length) return;
    chunks.push(transform(prose.join("\n")));
    prose = [];
  };
  parts.forEach((part) => {
    if (part.table) {
      flush();
      chunks.push(formatTable(part.rows));
      return;
    }
    prose.push(part.text);
  });
  flush();
  return chunks.join("\n").replace(/\n{3,}/g, "\n\n");
}

function tableColumnCount(line) {
  if (!String(line).includes("\t")) return 0;
  const cells = String(line).split("\t");
  // A tab at the start of a Word line is an indent. A row needs text in two cells.
  if (cells.filter((cell) => cell.trim()).length < 2) return 0;
  return cells.length;
}

function promoteTabTables(text) {
  return mapOutsideTables(text, (chunk) => {
    const lines = String(chunk || "").replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let index = 0;
    while (index < lines.length) {
      const columns = tableColumnCount(lines[index]);
      if (!columns) {
        out.push(lines[index]);
        index += 1;
        continue;
      }
      let end = index + 1;
      while (end < lines.length && tableColumnCount(lines[end]) === columns) end += 1;
      if (end - index >= 2 || columns >= 3) {
        out.push(formatTable(lines.slice(index, end).map((line) => line.split("\t"))));
        index = end;
        continue;
      }
      out.push(lines[index]);
      index += 1;
    }
    return out.join("\n");
  });
}

function prepareIncoming(text) {
  return unwrapWrappedLines(promoteTabTables(text));
}

function fragmentToText(root) {
  const lines = [];
  const pushText = (raw) => {
    String(raw || "")
      .replace(/\u200b/g, "")
      .split("\n")
      .forEach((line) => lines.push(stripLineIndent(line)));
  };
  const visit = (node) => {
    if (node.nodeType === 3) {
      if (node.textContent.replace(/\u200b/g, "").trim()) pushText(node.textContent);
      return;
    }
    if (node.nodeType !== 1) return;
    if (node.tagName === "TABLE") {
      const block = tableToBlock(node);
      if (block) lines.push(block);
      return;
    }
    if (node.querySelector && node.querySelector("table")) {
      node.childNodes.forEach(visit);
      return;
    }
    if (BLOCK_TAGS.has(node.tagName)) {
      pushText(node.textContent || "");
      return;
    }
    node.childNodes.forEach(visit);
  };
  root.childNodes.forEach(visit);
  return lines.join("\n");
}

function insideCell(node) {
  let current = node && node.nodeType === 3 ? node.parentElement : node;
  while (current && current !== source) {
    if (current.tagName === "TD" || current.tagName === "TH") return current;
    current = current.parentElement;
  }
  return null;
}

function unwrapWrappedLines(text) {
  return mapOutsideTables(text, unwrapChunk);
}

function unwrapChunk(text) {
  const lines = String(text || "")
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map(stripLineIndent);
  const content = lines.filter(Boolean);
  if (content.length < 4) return lines.join("\n");
  const lengths = content.map((line) => line.length).sort((a, b) => a - b);
  const median = lengths[Math.floor((lengths.length - 1) / 2)];
  const wrapped = content.some((line) => !endsSentence(line) && !isListItem(line));
  if (!wrapped || median >= 90) return lines.join("\n");
  const merged = [];
  let buffer = "";
  const flush = () => {
    if (buffer) merged.push(buffer);
    buffer = "";
  };
  lines.forEach((line) => {
    if (!line) {
      flush();
      merged.push("");
      return;
    }
    if (!buffer) {
      buffer = line;
      return;
    }
    if (isListItem(line) || isListItem(buffer)) {
      flush();
      buffer = line;
      return;
    }
    const leftover = buffer.length < Math.max(48, median * 0.85);
    const continuesLower = /^[a-zа-яё«"(]/.test(line);
    if (continuesLower || leftover || !endsSentence(buffer)) {
      if (/[-\u00ad]$/.test(buffer)) buffer = `${buffer.replace(/\u00ad$/, "")}${line}`;
      else buffer = `${buffer} ${line}`;
      return;
    }
    flush();
    buffer = line;
  });
  flush();
  return merged.join("\n").replace(/\n{3,}/g, "\n\n").replace(/^\n+|\n+$/g, "");
}

function insertPlain(text) {
  const point = caretPoint();
  const current = sourceDocument();
  const start = point ? pointIndex(point.node, point.offset) : current.length;
  const end = point ? pointIndex(point.endNode, point.endOffset) : current.length;
  const from = Math.min(start, end);
  const to = Math.max(start, end);
  const incoming = prepareIncoming(text);
  const next = `${current.slice(0, from)}${incoming}${current.slice(to)}`.replace(/\n{3,}/g, "\n\n");
  setSourceText(next.replace(/\n$/, ""));
  placeCaret(from + incoming.length);
  source.dataset.empty = sourceText().trim() ? "false" : "true";
}
