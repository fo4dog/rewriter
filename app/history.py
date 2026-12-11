from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from app.paths import data_root

HISTORY_DIR = data_root() / "data" / "history"
_ID_RE = re.compile(r"h[0-9a-f]{32}")
_MAX_STEPS = 40
_MAX_OWNER_BYTES = 8 * 1024 * 1024
_MAX_TOTAL_BYTES = 300 * 1024 * 1024
_PREVIEW = 160
_lock = threading.Lock()


def hours() -> float:
    try:
        value = float(os.environ.get("HISTORY_HOURS", "6"))
    except ValueError:
        return 6.0
    return min(max(value, 0.0), 72.0)


def enabled() -> bool:
    return hours() > 0


def owner_id(value: str | None) -> str:
    text = (value or "").strip().lower()
    return text if _ID_RE.fullmatch(text) else ""


def _path(owner: str) -> Path:
    clean = owner_id(owner)
    if not clean:
        raise ValueError("bad history owner")
    return HISTORY_DIR / f"{clean}.json"


def _fresh(steps: list[dict], now: float) -> list[dict]:
    border = now - hours() * 3600
    return [step for step in steps if isinstance(step, dict) and step.get("at", 0) >= border]


def _read(owner: str, now: float) -> dict:
    try:
        raw = json.loads(_path(owner).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"next": 1, "steps": []}
    if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list):
        return {"next": 1, "steps": []}
    next_id = raw.get("next")
    return {
        "next": next_id if isinstance(next_id, int) and next_id > 0 else 1,
        "steps": _fresh(raw["steps"], now),
    }


def _write(owner: str, book: dict) -> None:
    path = _path(owner)
    if not book["steps"]:
        path.unlink(missing_ok=True)
        return
    while True:
        payload = json.dumps(book, ensure_ascii=False)
        if len(payload.encode("utf-8")) <= _MAX_OWNER_BYTES or len(book["steps"]) <= 1:
            break
        book["steps"].pop(0)
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(payload, encoding="utf-8")
    temporary.replace(path)


def _preview(text: str) -> str:
    line = " ".join(text.replace("§§TABLE", " ").split())
    return line if len(line) <= _PREVIEW else line[:_PREVIEW].rstrip() + "…"


def _summary(step: dict) -> dict:
    return {
        "id": step["id"],
        "at": step["at"],
        "mode": step["mode"],
        "style": step.get("style", ""),
        "note": step.get("note", ""),
        "chars": len(step.get("after", "")),
        "preview": _preview(step.get("after", "")),
        "joined": step.get("joined", False),
    }


def add_step(
    owner: str,
    *,
    mode: str,
    style: str,
    note: str,
    before: str,
    after: str,
    segments: list[dict],
) -> int | None:
    if not owner_id(owner) or not enabled():
        return None
    now = time.time()
    with _lock:
        book = _read(owner, now)
        last = book["steps"][-1] if book["steps"] else None
        step = {
            "id": book["next"],
            "at": now,
            "mode": mode,
            "style": style,
            "note": note,
            "before": before,
            "after": after,
            "segments": segments,
            "joined": bool(last) and last.get("after", "").strip() == before.strip(),
        }
        book["next"] += 1
        book["steps"] = (book["steps"] + [step])[-_MAX_STEPS:]
        _write(owner, book)
    return step["id"]


def list_steps(owner: str) -> list[dict]:
    if not owner_id(owner):
        return []
    with _lock:
        book = _read(owner, time.time())
    return [_summary(step) for step in book["steps"]]


def get_step(owner: str, step_id: int) -> dict | None:
    if not owner_id(owner):
        return None
    with _lock:
        book = _read(owner, time.time())
    for step in book["steps"]:
        if step["id"] == step_id:
            return {
                **_summary(step),
                "before": step.get("before", ""),
                "after": step.get("after", ""),
                "segments": step.get("segments", []),
            }
    return None


def clear(owner: str) -> None:
    if not owner_id(owner):
        return
    with _lock:
        _path(owner).unlink(missing_ok=True)


def prune(now: float | None = None) -> None:
    """Drop histories past their hours, then the oldest ones while the folder is too big."""
    if not HISTORY_DIR.exists():
        return
    now = time.time() if now is None else now
    border = now - hours() * 3600
    with _lock:
        alive: list[tuple[float, int, Path]] = []
        for path in HISTORY_DIR.glob("*.json*"):
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_mtime < border or path.name.endswith(".tmp") and stat.st_mtime < now - 600:
                path.unlink(missing_ok=True)
                continue
            if path.suffix == ".json":
                alive.append((stat.st_mtime, stat.st_size, path))
        total = sum(size for _, size, _ in alive)
        for _, size, path in sorted(alive):
            if total <= _MAX_TOTAL_BYTES:
                break
            path.unlink(missing_ok=True)
            total -= size
