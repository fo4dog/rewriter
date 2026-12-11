import asyncio
import base64
import binascii
import contextvars
import json
import os
import secrets
import threading
import time
import traceback
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.gzip import GZipMiddleware

from app.docx_text import apply_docx_middle, describe_docx, text_to_docx
from app.feedback import add_idea, delete_idea, load_ideas, set_like
from app.highlight import highlight_proofread, highlight_rewrite
from app.llm import (
    CancelToken,
    LLMError,
    LLMSettings,
    bind_cancel_token,
    list_installed_models,
    model_report,
    proofread_text,
    reset_cancel_token,
    rewrite_text,
)
from app import history, monitor
from app.stats import add_rewrite, load_stats, set_app_like
from app.store import StoreError
from app.styles import get_style, list_styles
from app.paths import bundle_root
from app.terms import add_term, load_terms, remove_term, update_term

BASE_DIR = bundle_root()


def _run_probe() -> None:
    try:
        models = list_installed_models()
    except LLMError as exc:
        monitor.record_probe(False, exc.message)
        return
    except Exception as exc:
        monitor.record_probe(False, _unexpected_failure(exc))
        return
    report = model_report()
    if report["ok"] == "yes":
        detail = report["detail"]
    else:
        detail = f"Модель на связи, в списке {len(models)}. {report['detail']}"
    monitor.record_probe(True, detail)


def _prune_history() -> None:
    try:
        history.prune()
    except OSError:
        return


def _history_owner(request: Request) -> str:
    return history.owner_id(request.headers.get("x-history"))


def _save_step(owner: str, **step) -> int | None:
    try:
        return history.add_step(owner, **step)
    except OSError:
        monitor.note_store_problem()
        return None


async def _probe_loop() -> None:
    try:
        await asyncio.sleep(20)
        while True:
            await asyncio.to_thread(_run_probe)
            await asyncio.to_thread(_prune_history)
            await asyncio.sleep(120)
    except asyncio.CancelledError:
        return


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    task = asyncio.create_task(_probe_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Рерайтер", lifespan=_lifespan)
_STREAM_API = {"/api/rewrite", "/api/proofread"}


class _PlainStream:
    """NDJSON progress must not sit in a gzip buffer."""

    def __init__(self, asgi):
        self.asgi = asgi

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") in _STREAM_API:
            headers = [
                (key, value)
                for key, value in scope.get("headers", [])
                if key.lower() != b"accept-encoding"
            ]
            scope = {**scope, "headers": headers}
        await self.asgi(scope, receive, send)


class _MonitorCors:
    """Let another site read GET /api/monitor. The admin key is still required."""

    def __init__(self, asgi):
        self.asgi = asgi

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("path") != "/api/monitor":
            await self.asgi(scope, receive, send)
            return

        async def send_cors(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                headers.extend(
                    [
                        (b"access-control-allow-origin", b"*"),
                        (b"access-control-allow-methods", b"GET, OPTIONS"),
                        (b"access-control-allow-headers", b"X-Model-Key, Content-Type"),
                    ]
                )
                message = {**message, "headers": headers}
            await send(message)

        if scope.get("method") == "OPTIONS":
            await send_cors({"type": "http.response.start", "status": 204, "headers": []})
            await send_cors({"type": "http.response.body", "body": b""})
            return
        await self.asgi(scope, receive, send_cors)


app.add_middleware(GZipMiddleware, minimum_size=512)
app.add_middleware(_PlainStream)
app.add_middleware(_MonitorCors)
_llm_lock = asyncio.Lock()
_QUEUE_LIMIT = 8
_QUEUE_FULL = "Очередь заполнена. Попробуйте через несколько минут."
_seconds_per_1k = 45.0
_waiting: list["_Ticket"] = []
_running: "_Ticket | None" = None
_jobs: dict[str, CancelToken] = {}
_jobs_guard = threading.Lock()
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _clean_input(value: str, empty: str) -> str:
    cleaned = value.encode("utf-8", "replace").decode("utf-8").strip()
    if not cleaned:
        raise ValueError(empty)
    return cleaned


def _unexpected_failure(exc: Exception) -> str:
    detail = " ".join(str(exc).split()) or exc.__class__.__name__
    if len(detail) > 180:
        detail = detail[:180] + "…"
    return f"Не удалось обработать текст. {detail}"


class Segment(BaseModel):
    text: str
    kind: str | None = None


class RewriteRequest(BaseModel):
    text: str = Field(..., min_length=1)
    style: str
    model: str | None = None
    request_id: str | None = None
    note: str = ""
    revision: str = ""

    @field_validator("text", mode="before")
    @classmethod
    def text_not_blank(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Введите текст для переписывания.")
        return _clean_input(value, "Введите текст для переписывания.")

    @field_validator("note", "revision", mode="before")
    @classmethod
    def optional_text(cls, value: object) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("Комментарий должен быть текстом.")
        return value.encode("utf-8", "replace").decode("utf-8").strip()

    @field_validator("note")
    @classmethod
    def note_limit(cls, value: str) -> str:
        if len(value) > 2000:
            raise ValueError("Комментарий длиннее 2000 знаков.")
        return value


class RewriteResponse(BaseModel):
    result: str
    segments: list[Segment]
    rewrites: int = 0


class ProofreadRequest(BaseModel):
    text: str = Field(..., min_length=1)
    grammar: bool = False
    model: str | None = None
    request_id: str | None = None
    note: str = ""

    @field_validator("text", mode="before")
    @classmethod
    def text_not_blank(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Введите текст для проверки.")
        return _clean_input(value, "Введите текст для проверки.")

    @field_validator("note", mode="before")
    @classmethod
    def optional_note(cls, value: object) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("Комментарий должен быть текстом.")
        return value.encode("utf-8", "replace").decode("utf-8").strip()

    @field_validator("note")
    @classmethod
    def note_limit(cls, value: str) -> str:
        if len(value) > 2000:
            raise ValueError("Комментарий длиннее 2000 знаков.")
        return value


class StopRequest(BaseModel):
    id: str = Field(..., min_length=1, max_length=80)


class DocxBlock(BaseModel):
    kind: str
    text: str


class DocxReadResponse(BaseModel):
    text: str
    blocks: list[DocxBlock]
    body_start: int
    body_end: int


class DocxWriteRequest(BaseModel):
    content: str
    body_start: int = Field(..., ge=0)
    body_end: int = Field(..., ge=0)
    text: str


class ProofreadResponse(BaseModel):
    result: str
    segments: list[Segment]


class ModelOption(BaseModel):
    name: str
    size: int = 0


class ModelsResponse(BaseModel):
    models: list[ModelOption]
    default: str
    warning: str | None = None


class TermsResponse(BaseModel):
    terms: list[str]


class TermRequest(BaseModel):
    term: str = Field(..., min_length=1)

    @field_validator("term")
    @classmethod
    def term_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split()).strip()
        if not cleaned:
            raise ValueError("Введите термин.")
        return cleaned


class IdeaRequest(BaseModel):
    name: str = ""
    text: str = ""

    @field_validator("name", "text")
    @classmethod
    def idea_not_blank(cls, value: str) -> str:
        return " ".join(value.split()).strip()

    @field_validator("text")
    @classmethod
    def idea_has_text(cls, value: str) -> str:
        if not value:
            raise ValueError("Напишите идею.")
        return value


class LikeRequest(BaseModel):
    liked: bool


class TermUpdateRequest(BaseModel):
    old: str = Field(..., min_length=1)
    term: str = Field(..., min_length=1)

    @field_validator("old", "term")
    @classmethod
    def fields_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split()).strip()
        if not cleaned:
            raise ValueError("Введите термин.")
        return cleaned


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def _admin_key() -> str:
    return os.getenv("MODEL_ADMIN_KEY", "").strip()


def _key_matches(provided: str) -> bool:
    expected = _admin_key()
    provided = provided.strip()
    if not expected or not provided or len(provided) != len(expected):
        return False
    return secrets.compare_digest(provided, expected)


def _model_key_ok(request: Request) -> bool:
    return _key_matches(request.headers.get("x-model-key") or "")


def _configured_models() -> set[str]:
    settings = LLMSettings.from_env()
    return {settings.model, settings.rewrite_model, settings.proofread_model}


def _clean_model(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


async def _resolve_model(value: str | None) -> str | None:
    chosen = _clean_model(value)
    if chosen is None:
        return None
    try:
        installed = {item["name"] for item in await asyncio.to_thread(list_installed_models)}
    except LLMError:
        if chosen not in _configured_models():
            raise HTTPException(status_code=422, detail="Этой модели нет в списке.") from None
        return chosen
    if chosen not in installed:
        where = {"llama": "llama.cpp", "vlm": "VLM"}.get(LLMSettings.from_env().backend, "Ollama")
        raise HTTPException(status_code=422, detail=f"Этой модели нет в {where}.")
    return chosen


def _job_id(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 80 or any(char.isspace() for char in cleaned):
        raise HTTPException(status_code=422, detail="Некорректный идентификатор запроса.")
    return cleaned


def _remember_job(job_id: str | None, token: CancelToken) -> None:
    if not job_id:
        return
    with _jobs_guard:
        _jobs[job_id] = token


def _forget_job(job_id: str | None, token: CancelToken) -> None:
    if not job_id:
        return
    with _jobs_guard:
        if _jobs.get(job_id) is token:
            _jobs.pop(job_id, None)


class _Ticket:
    def __init__(self, chars: int, token: CancelToken) -> None:
        self.chars = max(1, chars)
        self.token = token
        self.turn = asyncio.Event()
        self.started_at = 0.0
        self.acquired = False


def _reset_model_queue() -> None:
    global _running, _seconds_per_1k
    _waiting.clear()
    _running = None
    _seconds_per_1k = 45.0


def _queue_full() -> bool:
    return _running is not None and len(_waiting) >= _QUEUE_LIMIT


def _job_seconds(chars: int) -> float:
    return min(20 * 60, max(12.0, _seconds_per_1k * max(chars, 200) / 1000))


def _remaining(ticket: _Ticket) -> float:
    total = _job_seconds(ticket.chars)
    if not ticket.started_at:
        return total
    left = total - (time.monotonic() - ticket.started_at)
    if left >= 10:
        return left
    return max(20.0, total * 0.35)


def _remember_rate(ticket: _Ticket) -> None:
    global _seconds_per_1k
    if not ticket.acquired or ticket.token.cancelled() or not ticket.started_at:
        return
    elapsed = time.monotonic() - ticket.started_at
    if elapsed < 3:
        return
    sample = min(180.0, max(8.0, elapsed / max(ticket.chars, 200) * 1000))
    _seconds_per_1k = _seconds_per_1k * 0.65 + sample * 0.35


def _enqueue(ticket: _Ticket) -> bool:
    global _running
    if _running is None and not _waiting:
        _running = ticket
        ticket.started_at = time.monotonic()
        ticket.turn.set()
        return True
    if len(_waiting) >= _QUEUE_LIMIT:
        return False
    _waiting.append(ticket)
    return True


def _handoff(ticket: _Ticket) -> None:
    global _running
    if _running is ticket:
        _remember_rate(ticket)
        _running = _waiting.pop(0) if _waiting else None
        if _running is not None:
            _running.started_at = time.monotonic()
            _running.turn.set()
        return
    try:
        _waiting.remove(ticket)
    except ValueError:
        return


def _queue_snapshot(ticket: _Ticket) -> dict[str, int]:
    if ticket.turn.is_set():
        return {"ahead": 0, "wait": 0}
    try:
        index = _waiting.index(ticket)
    except ValueError:
        return {"ahead": 0, "wait": 0}
    ahead: list[_Ticket] = []
    if _running is not None:
        ahead.append(_running)
    ahead.extend(_waiting[:index])
    return {"ahead": len(ahead), "wait": max(0, int(round(sum(_remaining(item) for item in ahead))))}


def _release_model() -> None:
    if _llm_lock.locked():
        _llm_lock.release()


def _client(request: Request) -> tuple[str, str]:
    host = request.client.host if request.client else ""
    return host, monitor.browser_id(request.headers.get("x-browser"))


def _queue_now() -> dict[str, int]:
    return {
        "running": 1 if _running is not None else 0,
        "waiting": len(_waiting),
        "limit": _QUEUE_LIMIT,
    }


def _note_queue_full(request: Request, mode: str, model: str, chars: int) -> None:
    ip, browser = _client(request)
    monitor.record_job(
        ip=ip,
        browser=browser,
        mode=mode,
        model=model,
        chars=chars,
        queue_ms=0,
        model_ms=None,
        first_ms=None,
        ok=False,
        kind="queue_full",
        error=_QUEUE_FULL,
    )


def _stream_job(
    request: Request,
    produce,
    request_id: str | None = None,
    chars: int = 0,
    mode: str = "rewrite",
    model: str = "",
) -> StreamingResponse:
    token = CancelToken()
    _remember_job(request_id, token)
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    ip, browser = _client(request)
    outcome = {"ok": False, "kind": "error", "error": ""}
    queued_at = 0.0
    model_started = 0.0
    first_at = 0.0

    def on_progress(done: int, total: int, text: str | None = None) -> None:
        nonlocal first_at
        if text and not first_at:
            first_at = time.monotonic()
        event: dict[str, int | str] = {"type": "progress", "done": done, "total": total}
        if text:
            event["text"] = text
        loop.call_soon_threadsafe(queue.put_nowait, event)

    async def watch() -> None:
        try:
            while not token.cancelled():
                if await request.is_disconnected():
                    token.cancel()
                    return
                await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            return

    watcher = asyncio.create_task(watch())

    async def worker() -> None:
        nonlocal queued_at, model_started, outcome
        reset = bind_cancel_token(token)
        context = contextvars.copy_context()
        ticket = _Ticket(chars, token)
        acquired = False
        try:
            queued_at = time.monotonic()
            if token.cancelled():
                raise LLMError("Запрос остановлен.", status_code=499)
            if not _enqueue(ticket):
                outcome = {"ok": False, "kind": "queue_full", "error": _QUEUE_FULL}
                await queue.put({"type": "error", "detail": _QUEUE_FULL})
                return
            while not ticket.turn.is_set():
                if token.cancelled():
                    raise LLMError("Запрос остановлен.", status_code=499)
                await queue.put({"type": "queue", **_queue_snapshot(ticket)})
                try:
                    await asyncio.wait_for(ticket.turn.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
            if token.cancelled():
                raise LLMError("Запрос остановлен.", status_code=499)
            await queue.put({"type": "queue", "ahead": 0, "wait": 0})
            await _llm_lock.acquire()
            acquired = True
            ticket.acquired = True
            if token.cancelled():
                raise LLMError("Запрос остановлен.", status_code=499)
            model_started = time.monotonic()
            value = await asyncio.to_thread(context.run, produce, on_progress)
            outcome = {"ok": True, "kind": "ok", "error": ""}
            await queue.put({"type": "result", **value})
        except LLMError as exc:
            outcome = {
                "ok": False,
                "kind": monitor.failure_kind(exc.message, exc.status_code),
                "error": exc.message,
            }
            await queue.put({"type": "error", "detail": exc.message})
        except Exception as exc:
            traceback.print_exc()
            message = _unexpected_failure(exc)
            outcome = {"ok": False, "kind": "error", "error": message}
            await queue.put({"type": "error", "detail": message})
        finally:
            finished = time.monotonic()
            if queued_at and model_started:
                queue_ms = int((model_started - queued_at) * 1000)
            elif queued_at:
                queue_ms = int((finished - queued_at) * 1000)
            else:
                queue_ms = None
            model_ms = int((finished - model_started) * 1000) if model_started else None
            first_ms = int((first_at - queued_at) * 1000) if queued_at and first_at else None
            monitor.record_job(
                ip=ip,
                browser=browser,
                mode=mode,
                model=model,
                chars=chars,
                queue_ms=queue_ms,
                model_ms=model_ms,
                first_ms=first_ms,
                ok=bool(outcome["ok"]),
                kind=str(outcome["kind"]),
                error=str(outcome["error"]),
            )
            if acquired:
                _release_model()
            _handoff(ticket)
            token.cancel()
            _forget_job(request_id, token)
            watcher.cancel()
            try:
                reset_cancel_token(reset)
            finally:
                await queue.put(None)

    asyncio.create_task(worker())

    async def generate():
        while True:
            item = await queue.get()
            if item is None:
                break
            yield json.dumps(item, ensure_ascii=False).encode() + b"\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@app.post("/api/stop")
async def stop_request(payload: StopRequest) -> dict[str, bool]:
    with _jobs_guard:
        token = _jobs.get(payload.id.strip())
    if token is not None:
        token.cancel()
    return {"stopped": True}


@app.get("/api/history")
async def get_history(request: Request) -> dict[str, object]:
    owner = _history_owner(request)
    steps = await asyncio.to_thread(history.list_steps, owner)
    return {"hours": history.hours(), "steps": steps}


@app.get("/api/history/{step_id}")
async def get_history_step(step_id: int, request: Request) -> dict[str, object]:
    step = await asyncio.to_thread(history.get_step, _history_owner(request), step_id)
    if step is None:
        raise HTTPException(status_code=404, detail="Этого шага уже нет в истории.")
    return step


@app.delete("/api/history")
async def clear_history(request: Request) -> dict[str, bool]:
    await asyncio.to_thread(history.clear, _history_owner(request))
    return {"cleared": True}


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "index.html",
        {"styles": list_styles(), "model_choice": bool(_admin_key())},
    )


@app.get("/terms", response_class=HTMLResponse)
async def terms_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "terms.html", {})


@app.get("/api/terms", response_model=TermsResponse)
async def get_terms() -> TermsResponse:
    return TermsResponse(terms=load_terms())


@app.post("/api/terms", response_model=TermsResponse)
async def create_term(payload: TermRequest) -> TermsResponse:
    try:
        terms = add_term(payload.term)
    except StoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return TermsResponse(terms=terms)


@app.patch("/api/terms", response_model=TermsResponse)
async def patch_term(payload: TermUpdateRequest) -> TermsResponse:
    try:
        terms = update_term(payload.old, payload.term)
    except StoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return TermsResponse(terms=terms)


@app.delete("/api/terms", response_model=TermsResponse)
async def delete_term(term: str) -> TermsResponse:
    try:
        terms = remove_term(term)
    except StoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return TermsResponse(terms=terms)


@app.get("/api/models", response_model=ModelsResponse)
async def models(request: Request) -> ModelsResponse:
    if not _model_key_ok(request):
        raise HTTPException(status_code=403, detail="Выбор модели недоступен.")
    settings = LLMSettings.from_env()
    default = settings.rewrite_model
    try:
        installed = await asyncio.to_thread(list_installed_models)
    except LLMError as exc:
        fallback = [name for name in (settings.rewrite_model, settings.proofread_model, settings.model) if name]
        unique: list[ModelOption] = []
        seen: set[str] = set()
        for name in fallback:
            if name not in seen:
                seen.add(name)
                unique.append(ModelOption(name=name))
        return ModelsResponse(models=unique, default=default, warning=exc.message)
    names = [item["name"] for item in installed]
    if default not in names and names:
        default = names[0]
    return ModelsResponse(
        models=[ModelOption(name=item["name"], size=item["size"]) for item in installed],
        default=default,
    )


@app.post("/api/docx", response_model=DocxReadResponse)
async def upload_docx(request: Request) -> DocxReadResponse:
    if not _model_key_ok(request):
        raise HTTPException(status_code=403, detail="Загрузка Word доступна только администратору.")
    # The browser rejects a raw Cyrillic name in a header, so the client sends it encoded.
    name = unquote(request.headers.get("x-filename") or "").strip().lower()
    if not name.endswith(".docx"):
        raise HTTPException(status_code=422, detail="Нужен файл Word в формате .docx.")
    data = await request.body()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=422, detail="Файл больше 20 МБ.")
    try:
        described = describe_docx(data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return DocxReadResponse.model_validate(described)


@app.post("/api/docx/file")
async def download_docx(payload: DocxWriteRequest, request: Request) -> Response:
    if not _model_key_ok(request):
        raise HTTPException(status_code=403, detail="Загрузка Word доступна только администратору.")
    if payload.body_end < payload.body_start:
        raise HTTPException(status_code=422, detail="Граница шапки или конца выходит за документ.")
    try:
        data = base64.b64decode(payload.content, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Файл Word повреждён.") from exc
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=422, detail="Файл больше 20 МБ.")
    try:
        updated = apply_docx_middle(data, payload.body_start, payload.body_end, payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=updated,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": 'attachment; filename="rewriter.docx"'},
    )


class DocxNewRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2_000_000)


@app.post("/api/docx/new")
async def new_docx(payload: DocxNewRequest, request: Request) -> Response:
    if not _model_key_ok(request):
        raise HTTPException(status_code=403, detail="Загрузка Word доступна только администратору.")
    try:
        data = text_to_docx(payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": 'attachment; filename="rewriter.docx"'},
    )


@app.post("/api/rewrite")
async def rewrite(payload: RewriteRequest, request: Request) -> StreamingResponse:
    style = get_style(payload.style)
    if style is None:
        raise HTTPException(status_code=422, detail="Неизвестный стиль.")

    chars = len(payload.revision if payload.note and payload.revision else payload.text)
    if _queue_full():
        _note_queue_full(request, "rewrite", LLMSettings.from_env().rewrite_model, chars)
        raise HTTPException(status_code=429, detail=_QUEUE_FULL)
    model = await _resolve_model(payload.model) if _model_key_ok(request) else None
    terms = load_terms()
    owner = _history_owner(request)

    def produce(on_progress) -> dict:
        result = rewrite_text(
            payload.text,
            style,
            terms,
            model,
            on_progress=on_progress,
            note=payload.note,
            revision=payload.revision,
        )
        try:
            rewrites = add_rewrite()["rewrites"]
        except (StoreError, OSError):
            monitor.note_store_problem()
            try:
                rewrites = load_stats()["rewrites"]
            except OSError:
                rewrites = 0
        before = payload.revision if payload.note.strip() and payload.revision.strip() else payload.text
        segments = highlight_rewrite(before, result)
        step = _save_step(
            owner,
            mode="rewrite",
            style=style.name,
            note=payload.note,
            before=before,
            after=result,
            segments=segments,
        )
        return {"result": result, "segments": segments, "rewrites": rewrites, "step": step}

    return _stream_job(
        request,
        produce,
        request_id=_job_id(payload.request_id),
        chars=chars,
        mode="rewrite",
        model=model or LLMSettings.from_env().rewrite_model,
    )


@app.post("/api/proofread")
async def proofread(payload: ProofreadRequest, request: Request) -> StreamingResponse:
    if _queue_full():
        _note_queue_full(request, "grammar" if payload.grammar else "proofread", LLMSettings.from_env().proofread_model, len(payload.text))
        raise HTTPException(status_code=429, detail=_QUEUE_FULL)
    model = await _resolve_model(payload.model) if _model_key_ok(request) else None
    terms = load_terms()
    owner = _history_owner(request)

    def produce(on_progress) -> dict:
        result = proofread_text(
            payload.text,
            terms,
            grammar=payload.grammar,
            model=model,
            on_progress=on_progress,
            note=payload.note,
        )
        segments = highlight_proofread(
            payload.text,
            result.text,
            result.uncertain,
            grammar=payload.grammar,
        )
        step = _save_step(
            owner,
            mode="grammar" if payload.grammar else "proofread",
            style="",
            note=payload.note,
            before=payload.text,
            after=result.text,
            segments=segments,
        )
        return {"result": result.text, "segments": segments, "step": step}

    return _stream_job(
        request,
        produce,
        request_id=_job_id(payload.request_id),
        chars=len(payload.text),
        mode="grammar" if payload.grammar else "proofread",
        model=model or LLMSettings.from_env().proofread_model,
    )


@app.post("/api/visit")
async def visit(request: Request) -> dict[str, bool]:
    ip, browser = _client(request)
    await asyncio.to_thread(monitor.record_visit, ip, browser)
    return {"ok": True}


@app.get("/monitor", response_class=HTMLResponse)
async def monitor_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "monitor.html", {})


@app.get("/api/monitor")
async def monitor_api(request: Request) -> dict[str, object]:
    if not _model_key_ok(request):
        raise HTTPException(status_code=403, detail="Наблюдение доступно только администратору.")
    if monitor.probe_due():
        asyncio.create_task(asyncio.to_thread(_run_probe))
    payload = monitor.summary(_queue_now())
    payload["model"] = model_report()
    return payload


@app.get("/api/stats")
async def get_stats() -> dict[str, int]:
    return load_stats()


@app.post("/api/stats/like")
async def like_app(payload: LikeRequest) -> dict[str, int]:
    try:
        return set_app_like(payload.liked)
    except StoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/feedback", response_class=HTMLResponse)
async def feedback_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "feedback.html",
        {"model_choice": bool(_admin_key())},
    )


@app.get("/api/feedback")
async def get_feedback() -> dict:
    return {"ideas": load_ideas()}


@app.post("/api/feedback")
async def create_feedback(payload: IdeaRequest) -> dict:
    try:
        idea = add_idea(payload.name, payload.text)
    except StoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return idea


@app.post("/api/feedback/{idea_id}/like")
async def like_feedback(idea_id: str, payload: LikeRequest) -> dict:
    try:
        return set_like(idea_id, payload.liked)
    except StoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/feedback/admin")
async def feedback_admin(request: Request) -> dict[str, bool]:
    if not _model_key_ok(request):
        raise HTTPException(status_code=403, detail="Недостаточно прав.")
    return {"ok": True}


@app.delete("/api/feedback/{idea_id}")
async def remove_feedback(idea_id: str, request: Request) -> dict[str, bool]:
    if not _model_key_ok(request):
        raise HTTPException(status_code=403, detail="Недостаточно прав.")
    try:
        delete_idea(idea_id)
    except StoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}


app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
