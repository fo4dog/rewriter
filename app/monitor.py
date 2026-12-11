"""Office monitor: visits, request times and errors. Document text is not stored."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from app.identity import describe, normalize_ip
from app.paths import data_root

_BROWSER_RE = re.compile(r"^b[a-z0-9]{8,32}$")
_KEEP_SECONDS = 90 * 24 * 3600
_VISIT_GAP = 3600.0
_KINDS = ("connect", "timeout", "empty", "queue_full", "cancelled", "error")
_MODES = ("rewrite", "proofread", "grammar")
_lock = threading.Lock()
_visits: dict[str, float] = {}
_probe: dict[str, object] | None = None
_store_problem_at = 0.0
_writes = 0


def browser_id(value: str | None) -> str:
    text = (value or "").strip().lower()
    if _BROWSER_RE.fullmatch(text):
        return text
    return ""


def enabled() -> bool:
    return os.environ.get("MONITOR", "1") != "0"


def log_path() -> Path:
    override = os.environ.get("MONITOR_FILE", "").strip()
    if override:
        return Path(override)
    return data_root() / "data" / "monitor.jsonl"


def status_path() -> Path:
    return log_path().with_name("monitor_status.json")


def record_visit(ip: str, browser: str, now: float | None = None) -> None:
    if not enabled():
        return
    mark = browser_id(browser)
    if not mark:
        return
    moment = time.time() if now is None else now
    with _lock:
        previous = _visits.get(mark, 0.0)
        if moment - previous < _VISIT_GAP:
            return
        _visits[mark] = moment
    _write(_event("visit", ip, mark, moment))


def record_job(
    *,
    ip: str,
    browser: str,
    mode: str,
    model: str,
    chars: int,
    queue_ms: int | None,
    model_ms: int | None,
    first_ms: int | None,
    ok: bool,
    kind: str,
    error: str = "",
    now: float | None = None,
) -> None:
    if not enabled():
        return
    moment = time.time() if now is None else now
    event = _event("job", ip, browser_id(browser), moment)
    event.update(
        {
            "mode": mode if mode in _MODES else "rewrite",
            "model": _short(model, 120),
            "chars": max(0, int(chars)),
            "queue_ms": _ms(queue_ms),
            "model_ms": _ms(model_ms),
            "first_ms": _ms(first_ms),
            "ok": bool(ok),
            "kind": kind if ok else (kind if kind in _KINDS else "error"),
            "error": "" if ok else _short(error, 180),
        }
    )
    _write(event)


def record_probe(ok: bool, detail: str) -> None:
    global _probe
    payload = {"ok": bool(ok), "detail": _short(detail, 180), "at": time.time()}
    with _lock:
        _probe = payload
    _write_status()


def probe_due(max_age: float = 60.0) -> bool:
    probe = _load_probe()
    if not probe:
        return True
    at = probe.get("at")
    return not isinstance(at, (int, float)) or time.time() - float(at) > max_age


def note_store_problem() -> None:
    global _store_problem_at
    with _lock:
        _store_problem_at = time.time()
    _write_status()


def failure_kind(message: str, status: int = 0) -> str:
    text = message or ""
    lowered = text.lower()
    if status == 499 or "остановлен" in lowered:
        return "cancelled"
    if "очередь заполнена" in lowered:
        return "queue_full"
    if status == 504 or "не ответила вовремя" in lowered:
        return "timeout"
    if "пустой ответ" in lowered:
        return "empty"
    if status == 503 or "не удалось подключиться" in lowered or "не ответила" in lowered:
        return "connect"
    return "error"


def summary(queue: dict[str, int], now: float | None = None) -> dict[str, object]:
    moment = time.time() if now is None else now
    events = _read()
    day = _day_start(moment)
    week = moment - 7 * 86400
    month = moment - 30 * 86400
    probe = _load_probe()
    data_ok = _data_ok(moment)
    waiting = int(queue.get("waiting", 0))
    running = int(queue.get("running", 0))
    limit = int(queue.get("limit", 8))
    full = running > 0 and waiting >= limit
    return {
        "state": _state(probe, full),
        "state_label": _state_label(probe, full),
        "probe": probe,
        "queue": {"running": running, "waiting": waiting, "limit": limit},
        "data_ok": data_ok,
        "periods": {
            "day": _period(events, day, moment),
            "week": _period(events, week, moment),
            "month": _period(events, month, moment),
        },
        "speed": _speed(events, week, moment),
        "errors": _errors(events, week, moment),
        "people": _people(events, month, moment),
        "jobs": _jobs(events, 40),
    }


def _event(kind: str, ip: str, browser: str, moment: float) -> dict[str, object]:
    host = normalize_ip(ip)
    computer, user = describe(host) if host else ("", "")
    return {
        "type": kind,
        "ts": round(moment, 3),
        "ip": host,
        "browser": browser,
        "computer": computer,
        "user": user,
    }


def _period(events: list[dict], start: float, end: float) -> dict[str, int]:
    visitors: set[str] = set()
    active: set[str] = set()
    requests = 0
    for event in events:
        if not _inside(event, start, end):
            continue
        browser = str(event.get("browser") or "")
        if event.get("type") == "visit" and browser:
            visitors.add(browser)
        if event.get("type") == "job":
            requests += 1
            if browser:
                visitors.add(browser)
                active.add(browser)
    return {"visitors": len(visitors), "active": len(active), "requests": requests}


def _speed(events: list[dict], start: float, end: float) -> dict[str, float | None]:
    spent = {mode: 0 for mode in _MODES}
    chars = {mode: 0 for mode in _MODES}
    for event in events:
        if event.get("type") != "job" or not event.get("ok") or not _inside(event, start, end):
            continue
        mode = str(event.get("mode") or "")
        if mode not in spent:
            continue
        model_ms = event.get("model_ms")
        count = event.get("chars")
        if not isinstance(model_ms, int) or not isinstance(count, int) or count <= 0 or model_ms <= 0:
            continue
        spent[mode] += model_ms
        chars[mode] += count
    return {mode: (spent[mode] / chars[mode] if chars[mode] else None) for mode in _MODES}


def _errors(events: list[dict], start: float, end: float) -> dict[str, int]:
    counts = {kind: 0 for kind in _KINDS}
    for event in events:
        if event.get("type") != "job" or event.get("ok") or not _inside(event, start, end):
            continue
        kind = str(event.get("kind") or "error")
        if kind not in counts:
            kind = "error"
        counts[kind] += 1
    return counts


def _people(events: list[dict], start: float, end: float) -> list[dict[str, object]]:
    found: dict[str, dict[str, object]] = {}
    for event in events:
        if not _inside(event, start, end):
            continue
        if event.get("type") not in {"visit", "job"}:
            continue
        browser = str(event.get("browser") or "")
        ip = str(event.get("ip") or "")
        key = browser or f"ip:{ip}"
        if key == "ip:":
            continue
        row = found.get(key)
        if row is None:
            row = {
                "browser": browser,
                "ip": ip,
                "computer": "",
                "user": "",
                "requests": 0,
                "last": 0.0,
            }
            found[key] = row
        ts = float(event.get("ts") or 0)
        if ts >= float(row["last"]):
            row["last"] = ts
            row["ip"] = ip or row["ip"]
            if event.get("computer"):
                row["computer"] = event.get("computer")
            if event.get("user"):
                row["user"] = event.get("user")
        if event.get("type") == "job":
            row["requests"] = int(row["requests"]) + 1
    rows = list(found.values())
    rows.sort(key=lambda item: float(item["last"]), reverse=True)
    return rows[:50]


def _jobs(events: list[dict], limit: int) -> list[dict[str, object]]:
    jobs = [event for event in events if event.get("type") == "job"]
    jobs.sort(key=lambda item: float(item.get("ts") or 0), reverse=True)
    visible = []
    for event in jobs[:limit]:
        visible.append(
            {
                "ts": event.get("ts"),
                "ip": event.get("ip") or "",
                "browser": event.get("browser") or "",
                "computer": event.get("computer") or "",
                "user": event.get("user") or "",
                "mode": event.get("mode") or "",
                "model": event.get("model") or "",
                "chars": event.get("chars") or 0,
                "queue_ms": event.get("queue_ms"),
                "model_ms": event.get("model_ms"),
                "first_ms": event.get("first_ms"),
                "ok": bool(event.get("ok")),
                "kind": event.get("kind") or "",
                "error": event.get("error") or "",
            }
        )
    return visible


def _state(probe: dict[str, object] | None, full: bool) -> str:
    if full:
        return "queue"
    if not probe:
        return "unknown"
    return "up" if probe.get("ok") else "down"


def _state_label(probe: dict[str, object] | None, full: bool) -> str:
    if full:
        return "Очередь заполнена"
    if not probe:
        return "Проверяю модель"
    if probe.get("ok"):
        return "Работает"
    return "Сайт работает, модель не отвечает"


def _data_ok(moment: float) -> bool:
    with _lock:
        recent = _store_problem_at and moment - _store_problem_at < 3600
    if recent:
        return False
    folder = log_path().parent
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".monitor-write"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        return False
    return True


def _day_start(moment: float) -> float:
    local = datetime.fromtimestamp(moment)
    return datetime(local.year, local.month, local.day).timestamp()


def _inside(event: dict, start: float, end: float) -> bool:
    ts = event.get("ts")
    return isinstance(ts, (int, float)) and start <= float(ts) <= end


def _write(event: dict[str, object]) -> None:
    global _writes, _store_problem_at
    if not enabled():
        return
    line = json.dumps(event, ensure_ascii=False) + "\n"
    path = log_path()
    with _lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            _store_problem_at = time.time()
            return
        _writes += 1
        if _writes % 40 == 0:
            _prune(path)


def _write_status() -> None:
    path = status_path()
    with _lock:
        payload = {"probe": _probe, "store_problem_at": _store_problem_at}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            return


def _load_probe() -> dict[str, object] | None:
    global _probe, _store_problem_at
    with _lock:
        if _probe is not None:
            return dict(_probe)
    path = status_path()
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    probe = raw.get("probe") if isinstance(raw.get("probe"), dict) else None
    problem = raw.get("store_problem_at") or 0
    with _lock:
        if _probe is None and isinstance(probe, dict):
            _probe = probe
        if not _store_problem_at and isinstance(problem, (int, float)):
            _store_problem_at = float(problem)
        current = dict(_probe) if _probe else None
    return current


def _read() -> list[dict]:
    path = log_path()
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events = []
    for line in lines:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return events


def _prune(path: Path) -> None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    cutoff = time.time() - _KEEP_SECONDS
    kept = []
    for line in lines:
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = item.get("ts") if isinstance(item, dict) else None
        if isinstance(ts, (int, float)) and float(ts) >= cutoff:
            kept.append(line)
    if len(kept) > 5000:
        kept = kept[-5000:]
    try:
        path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    except OSError:
        return


def _ms(value: int | None) -> int | None:
    if value is None:
        return None
    return max(0, int(value))


def _short(value: str, limit: int) -> str:
    text = " ".join((value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"
