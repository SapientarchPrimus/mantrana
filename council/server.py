import asyncio
import json
import logging
import mimetypes
import secrets
import socket
import sqlite3
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel, Field, model_validator

from council import keys
from council.config import save_setting
from council.connectors.gemini import GeminiConnector
from council.engine import Engine, Refused
from council.files import BIGGEST, Unreadable, read_file
from council.ledger import Ledger
from council.seats import SEATS, describe, model_for
from council.store import Store
from council.types import INSIDE, ConnectorError, clean

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("font/woff2", ".woff2")
log = logging.getLogger("council")

PORT = 8765
COOKIE = "council_session"
LONGEST = 400_000
SHOW_HEADER = "x-council-show"
WEB = Path(__file__).parent / "web"
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self';"
        " img-src 'self' data: blob:; connect-src 'self'; base-uri 'none'; form-action 'none';"
        " frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}

Seat = Literal["claude", "gemini", "local"]
Seats = Annotated[list[Seat], Field(min_length=1, max_length=3), AfterValidator(lambda s: list(dict.fromkeys(s)))]
ModelName = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[^\s\x00-\x1f\x7f]+$")]


class Body(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def whole_characters(cls, data):
        if not isinstance(data, dict):
            return data
        return {k: clean(v) if isinstance(v, str) else v for k, v in data.items()}


class NewChat(Body):
    local_only: bool = False
    seats: Seats = ["local"]
    models: dict[Seat, ModelName | Literal[""]] = {}


class ChatChange(Body):
    title: str | None = Field(None, min_length=1, max_length=120)
    seats: Seats | None = None
    claude_model: ModelName | None = None
    gemini_model: ModelName | None = None
    local_model: ModelName | None = None


class NewQuestion(Body):
    text: str = Field(max_length=LONGEST)
    seats: Seats
    files: list[int] = Field([], max_length=10)


class NewAnswer(Body):
    seat: Seat


class Judge(Body):
    judge: Literal["turns", "claude", "gemini", "local"]


class Default(Body):
    seat: Seat
    model: ModelName


class Choice(Body):
    answer: int


class Theme(Body):
    theme: Literal["system", "light", "dark"]


class Key(Body):
    key: str = Field(max_length=500)



def visible(text: str) -> bool:
    return any(c.isprintable() and not c.isspace() for c in text)


def create_app(
    engine: Engine, token: str, port: int = PORT, on_show: Callable[[], None] = lambda: None,
    on_theme: Callable[[str], None] = lambda theme: None,
) -> FastAPI:
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}
    store = engine.store
    known_models: dict[str, dict] = {}

    @asynccontextmanager
    async def lifespan(_):
        store.mark_interrupted()
        store.drop_unsent_files()
        yield
        await engine.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        def refuse(status, message):
            return JSONResponse({"detail": message}, status, headers=HEADERS)

        if request.headers.get("host") not in hosts:
            return refuse(403, "Mantrana only answers on this laptop.")
        origin = request.headers.get("origin")
        if origin and origin not in origins:
            return refuse(403, "Another website tried to use Mantrana.")
        if request.url.path == "/show" and request.method == "POST" and request.headers.get(SHOW_HEADER):
            try:
                await asyncio.to_thread(on_show)
            except Exception:
                log.exception("Couldn't bring the window forward")
                return refuse(503, "Mantrana is closing.")
            return JSONResponse({"ok": True, "app": "Mantrana"}, headers=HEADERS)
        given = request.query_params.get("token", "")
        if request.url.path == "/" and secrets.compare_digest(given.encode(), token.encode()):
            response = RedirectResponse("/", 303, headers=HEADERS)
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict")
            return response
        cookie = request.cookies.get(COOKIE, "")
        if not secrets.compare_digest(cookie.encode(), token.encode()):
            return refuse(401, "Open Mantrana from its desktop icon.")
        response = await call_next(request)
        response.headers.update(HEADERS)
        if request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "max-age=31536000, immutable"
        return response

    @app.exception_handler(RequestValidationError)
    async def unreadable(_, exc: RequestValidationError):
        message = "Mantrana couldn't use that request."
        for problem in exc.errors():
            if problem["type"] == "string_too_long":
                message = f"That's too long. The limit is {problem['ctx']['max_length']:,} characters."
        return JSONResponse({"detail": message}, 422)

    @app.exception_handler(OverflowError)
    async def no_such_number(*_):
        return JSONResponse({"detail": "That no longer exists."}, 404)

    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    async def not_saved(_, exc: Exception):
        log.error("Mantrana's data folder failed", exc_info=exc)
        return JSONResponse({"detail": f"Mantrana couldn't use its data folder: {exc}"}, 500)

    @app.exception_handler(ValueError)
    async def confused(_, exc: ValueError):
        log.error("A request failed", exc_info=exc)
        return JSONResponse({"detail": INSIDE}, 500)

    def has_key() -> bool:
        try:
            return bool(keys.get_key("gemini"))
        except ConnectorError as exc:
            log.warning("%s", exc)
            return False

    def need_chat(chat_id: int) -> dict:
        chat = store.chat(chat_id)
        if not chat:
            raise HTTPException(404, "That chat no longer exists.")
        return chat

    def begin(chat: dict, question_id: int, seat: str) -> int:
        try:
            return engine.start(question_id, seat, chat[f"{seat}_model"])
        except Refused as exc:
            raise HTTPException(409, str(exc)) from exc

    def status() -> dict:
        return {
            "claude_limit": engine.claude_limit,
            "gemini_today": engine.ledger.gemini_calls_today(),
            "gemini_tier": engine.settings.gemini_tier,
        }

    @app.get("/api/state")
    def state():
        return {
            "chats": store.chats(),
            "defaults": {s: model_for(engine.settings, s) for s in SEATS},
            "has_gemini_key": has_key(),
            "status": status(),
            "theme": engine.settings.theme,
            "decider": engine.settings.decider,
        }

    @app.put("/api/theme")
    def set_theme(body: Theme):
        save_setting("theme", body.theme)
        engine.settings.theme = body.theme
        on_theme(body.theme)
        return {"theme": body.theme}

    @app.put("/api/decider")
    def set_decider(body: Judge):
        save_setting("decider", body.judge)
        engine.settings.decider = body.judge
        return {"decider": body.judge}

    @app.get("/api/models/{seat}")
    async def models(seat: Seat, refresh: bool = False):
        if refresh or seat not in known_models or known_models[seat]["error"]:
            try:
                names = await asyncio.wait_for(engine.make(engine.settings, seat).list_models(), 60)
                known_models[seat] = {"models": describe(seat, names, engine.settings.gemini_tier), "error": None}
            except TimeoutError:
                known_models[seat] = {"models": [], "error": "No reply within 60 seconds."}
            except ConnectorError as exc:
                known_models[seat] = {"models": [], "error": str(exc)}
            except Exception as exc:
                log.exception("Couldn't list models")
                known_models[seat] = {"models": [], "error": INSIDE}
        return known_models[seat]

    @app.post("/api/files")
    async def add_file(request: Request, name: str = Query("file", max_length=1000)):
        data = bytearray()
        async for piece in request.stream():
            data += piece
            if len(data) > BIGGEST:
                raise HTTPException(413, f"{name[-80:]} is larger than 25 MB.")
        try:
            return store.add_file(await asyncio.to_thread(read_file, name, bytes(data)))
        except Unreadable as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.delete("/api/files/{file_id}")
    def drop_file(file_id: int):
        store.drop_file(file_id)
        return {"ok": True}

    @app.get("/api/files/{file_id}/picture")
    def picture(file_id: int):
        found = store.picture_of(file_id)
        if not found:
            raise HTTPException(404, "That picture no longer exists.")
        return Response(found[1], media_type=found[0])

    @app.post("/api/chats")
    def new_chat(body: NewChat):
        if body.local_only and body.seats != ["local"]:
            raise HTTPException(409, "This chat is Local only, so it can't use Claude or Gemini.")
        models = {s: body.models.get(s) or model_for(engine.settings, s) for s in SEATS}
        chat_id = store.create_chat(body.local_only, models, body.seats)
        return store.chat(chat_id)

    @app.get("/api/chats/{chat_id}")
    def open_chat(chat_id: int):
        return {"chat": need_chat(chat_id), "questions": store.thread(chat_id)}

    @app.patch("/api/chats/{chat_id}")
    def change_chat(chat_id: int, body: ChatChange):
        chat = need_chat(chat_id)
        if chat["local_only"] and body.seats not in (None, ["local"]):
            raise HTTPException(409, "This chat is Local only, so it can't use Claude or Gemini.")
        if body.title is not None:
            body.title = " ".join(body.title.split())
            if not visible(body.title):
                raise HTTPException(422, "Give the chat a name.")
        store.update_chat(chat_id, **body.model_dump(exclude_none=True))
        return store.chat(chat_id)

    @app.delete("/api/chats/{chat_id}")
    async def delete_chat(chat_id: int):
        need_chat(chat_id)
        await engine.stop_chat(chat_id)
        store.delete_chat(chat_id)
        return {"ok": True}

    @app.post("/api/chats/{chat_id}/questions")
    async def ask(chat_id: int, body: NewQuestion):
        chat = need_chat(chat_id)
        text = body.text.strip()
        if not visible(text):
            if not body.files:
                raise HTTPException(422, "Write a message first.")
            text = "What's in this?" if len(body.files) == 1 else "What's in these?"
        if not store.waiting_files(body.files):
            raise HTTPException(409, "One of the attachments is no longer here. Remove it and add it again.")
        if chat["local_only"] and body.seats != ["local"]:
            raise HTTPException(409, "This chat is Local only, so it can't use Claude or Gemini.")
        if engine.closing:
            raise HTTPException(409, "Mantrana is closing.")
        if engine.running_in(chat_id):
            raise HTTPException(409, "An answer is still being written in this chat. Wait for it or press Stop.")
        seats = body.seats
        try:
            for seat in seats:
                engine.check(chat, seat, chat[f"{seat}_model"])
        except Refused as exc:
            raise HTTPException(409, str(exc)) from exc
        question_id = store.add_question(chat_id, text, len(seats) > 1, body.files)
        store.update_chat(chat_id, seats=seats)
        for seat in seats:
            begin(chat, question_id, seat)
        return open_chat(chat_id)

    @app.post("/api/chats/{chat_id}/stop")
    async def stop_chat(chat_id: int):
        need_chat(chat_id)
        await engine.stop_chat(chat_id)
        return {"ok": True}

    @app.put("/api/questions/{question_id}/chosen")
    def choose(question_id: int, body: Choice):
        chat = need_chat(store.question_chat(question_id) or 0)
        if not store.choose(question_id, body.answer):
            raise HTTPException(409, "Only a finished answer can be used.")
        return open_chat(chat["id"])

    @app.post("/api/questions/{question_id}/answers")
    async def answer_again(question_id: int, body: NewAnswer):
        chat = need_chat(store.question_chat(question_id) or 0)
        begin(chat, question_id, body.seat)
        return open_chat(chat["id"])

    @app.post("/api/questions/{question_id}/confer")
    async def confer(question_id: int, body: Judge):
        chat = need_chat(store.question_chat(question_id) or 0)
        try:
            engine.confer(question_id, body.judge)
        except Refused as exc:
            raise HTTPException(409, str(exc)) from exc
        return open_chat(chat["id"])

    @app.get("/api/answers/{answer_id}/events")
    async def events(answer_id: int):
        if not store.answer(answer_id):
            raise HTTPException(404, "That answer no longer exists.")

        async def lines():
            async for event in engine.watch(answer_id):
                if event["type"] == "end":
                    event["status"] = status()
                yield f"data: {json.dumps(event)}\n\n"

        return StreamingResponse(lines(), media_type="text/event-stream")

    @app.post("/api/answers/{answer_id}/stop")
    async def stop(answer_id: int):
        await engine.stop(answer_id)
        return {"ok": True}

    @app.put("/api/defaults")
    def set_default(body: Default):
        save_setting(f"{body.seat}_model", body.model)
        setattr(engine.settings, f"{body.seat}_model", body.model)
        return {s: model_for(engine.settings, s) for s in SEATS}

    @app.post("/api/key/gemini")
    async def save_key(body: Key):
        key = keys.clean_key(body.key)
        if problem := keys.problem_with(key):
            raise HTTPException(422, problem)
        try:
            await asyncio.wait_for(GeminiConnector(key).list_models(), 30)
            checked = True
        except (ConnectorError, TimeoutError) as exc:
            if isinstance(exc, ConnectorError) and exc.kind == "signin":
                raise HTTPException(422, "Google rejected this key. Copy it again from AI Studio.") from exc
            checked = False
        try:
            keys.set_key("gemini", key)
        except ConnectorError as exc:
            raise HTTPException(500, str(exc)) from exc
        known_models.pop("gemini", None)
        return {"checked": checked, "ending": key[-4:]}

    if WEB.exists():
        app.mount("/", StaticFiles(directory=WEB, html=True))
    return app


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


class Running:
    def __init__(self, engine: Engine):
        self.engine = engine
        self.loop: asyncio.AbstractEventLoop | None = None
        self.token = secrets.token_urlsafe(32)
        self.address = f"http://127.0.0.1:{PORT}/?token={self.token}"
        self.ready = threading.Event()
        self.failed = False
        self.on_show = lambda: None
        self.on_theme = lambda theme: None
        app = create_app(engine, self.token, PORT, on_show=lambda: self.on_show(),
                         on_theme=lambda theme: self.on_theme(theme))
        self.server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=PORT, log_config=None, access_log=False,
            timeout_graceful_shutdown=3,
        ))

    async def serve(self) -> None:
        self.loop = asyncio.get_running_loop()
        task = asyncio.create_task(self._serve())
        while not self.server.started and not task.done():
            await asyncio.sleep(0.02)
        self.failed = not self.server.started
        self.ready.set()
        await task

    async def _serve(self) -> None:
        try:
            await self.server.serve()
        except SystemExit:
            log.error("The local server couldn't start")

    def stop(self) -> None:
        self.server.should_exit = True
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self.engine.close(), self.loop)
