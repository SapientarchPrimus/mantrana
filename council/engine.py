import asyncio
import logging
import sqlite3
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing, suppress
from dataclasses import dataclass, field, replace

import httpx

from council.confer import named, note_request, shuffled, verdict_request
from council.config import Settings
from council.history import budget_for, fit, with_files
from council.ledger import Ledger
from council.runner import RETRY_WAITS, run
from council.seats import build_one, runs_on_ollama_cloud
from council.store import Store
from council.types import INSIDE, NEAR_LIMIT, Connector, ConnectorError, Message, Reply, Retrying

SAVE_EVERY = 2.0
STOP_WAIT = 2.0
CLOSE_WAIT = 6.0
LOOPBACK = ("127.0.0.1", "localhost", "::1")
log = logging.getLogger("council")


def on_this_laptop(url: str) -> bool:
    try:
        return httpx.URL(url).host in LOOPBACK
    except httpx.InvalidURL:
        return False


class Refused(Exception):
    pass


@dataclass
class Live:
    text: str = ""
    phase: str = "waiting"
    note: str | None = None
    finished: bool = False
    order: list[str] = field(default_factory=list)
    short: list[str] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)

    def touch(self) -> None:
        self.changed.set()
        self.changed = asyncio.Event()


class Engine:
    def __init__(
        self,
        store: Store,
        ledger: Ledger,
        settings: Settings,
        make: Callable[[Settings, str], Connector] = build_one,
        waits: tuple[float, ...] = RETRY_WAITS,
    ):
        self.store, self.ledger, self.settings = store, ledger, settings
        self.make, self.waits = make, waits
        self.live: dict[int, Live] = {}
        self.tasks: dict[int, asyncio.Task] = {}
        self.local_turn = asyncio.Lock()
        self.claude_limit = "normal"
        self.closing = False
        self.helpers: dict[int, list[int]] = {}

    def check(self, chat: dict, seat: str, model: str) -> None:
        if chat["local_only"]:
            if seat != "local":
                raise Refused("This chat is Local only, so it can't use Claude or Gemini.")
            if runs_on_ollama_cloud(model):
                raise Refused(f"{model} runs online, so a Local only chat can't use it.")
            if not on_this_laptop(self.settings.ollama_url):
                raise Refused("Ollama is set to another computer, so Local only is unavailable.")

    def start(self, question_id: int, seat: str, model: str) -> int:
        chat = self.store.chat(self.store.question_chat(question_id))
        self.check(chat, seat, model)
        if self.closing:
            raise Refused("Mantrana is closing.")
        for running in self.running_in(chat["id"]):
            other = self.store.answer(running)
            if other["question_id"] != question_id or other["seat"] == seat or other["role"] != "answer":
                raise Refused("An answer is still being written in this chat. Wait for it or press Stop.")

        async def conversation() -> list[Message]:
            return self.store.messages_up_to(question_id)

        return self._launch(question_id, seat, model, conversation, chat["local_only"])

    def confer(self, question_id: int, judge: str) -> int:
        chat = self.store.chat(self.store.question_chat(question_id))
        if chat["local_only"]:
            raise Refused("A Local only chat has one member, so there's nobody to confer with.")
        if self.closing:
            raise Refused("Mantrana is closing.")
        if self.running_in(chat["id"]):
            raise Refused("An answer is still being written in this chat. Wait for it or press Stop.")
        question = next(q for q in self.store.thread(chat["id"]) if q["id"] == question_id)
        latest = {a["seat"]: a for a in question["answers"]}
        answers = {s: a["text"] for s, a in latest.items() if a["status"] == "done" and a["text"].strip()}
        if len(answers) < 2:
            raise Refused("At least two finished answers are needed to work it out together.")
        if judge == "turns":
            able = [s for s in ("claude", "gemini") if s in answers]
            rested = [s for s in able if s != self.store.last_decider() and (s, self.claude_limit) != ("claude", "reached")]
            unlimited = [s for s in able if (s, self.claude_limit) != ("claude", "reached")]
            judge = (rested or unlimited or able)[0]
        order = shuffled(list(answers))
        context = self.settings.ollama_context
        notes: list[int] = []

        async def decide() -> list[Message]:
            waiting = [self.tasks[i] for i in notes if i in self.tasks]
            if waiting:
                await asyncio.wait(waiting)
            history, _ = with_files(self.store.messages_up_to(question_id), budget_for(judge, context) // 2)
            return verdict_request(
                history, order, answers,
                self.store.finished_texts(notes), budget_for(judge, context),
            )

        verdict = self._launch(question_id, judge, chat[f"{judge}_model"], decide, False, "verdict", order)
        self.live[verdict].note = "Waiting while they check each other's answers."
        for critic in answers:
            if critic != judge:
                async def check(critic=critic) -> list[Message]:
                    history, _ = with_files(self.store.messages_up_to(question_id), budget_for(critic, context) // 2)
                    return note_request(history, order, answers, critic, budget_for(critic, context))

                notes.append(self._launch(question_id, critic, chat[f"{critic}_model"], check, False, "note", order))
        self.helpers[verdict] = notes
        self.tasks[verdict].add_done_callback(lambda _: self.helpers.pop(verdict, None))
        return verdict

    def _launch(
        self, question_id: int, seat: str, model: str, prepare: Callable[[], Awaitable[list[Message]]],
        local_only: bool, role: str = "answer", order: list[str] | None = None,
    ) -> int:
        answer_id = self.store.add_answer(question_id, seat, model, role, ",".join(order or []))
        live = self.live[answer_id] = Live(order=order or [])
        task = asyncio.create_task(self._work(answer_id, prepare, seat, model, live, local_only))
        self.tasks[answer_id] = task

        def over(_):
            self.tasks.pop(answer_id, None)
            self.live.pop(answer_id, None)

        task.add_done_callback(over)
        return answer_id

    async def _work(
        self, answer_id: int, prepare: Callable[[], Awaitable[list[Message]]], seat: str, model: str,
        live: Live, local_only: bool,
    ) -> None:
        try:
            budget = budget_for(seat, self.settings.ollama_context)
            messages, short = with_files(await prepare(), budget)
            messages, left_out = fit(messages, budget)
            live.short = short
            live.note = None
            if left_out:
                self.store.set_left_out(answer_id, left_out)
            connector = self.make(self.settings, seat)
            if local_only:
                connector.local_only = True
            if seat == "local":
                if self.local_turn.locked():
                    live.note = "Waiting for another local answer to finish."
                    live.touch()
                async with self.local_turn:
                    live.note = None
                    await self._stream(answer_id, connector, messages, model, live)
            else:
                await self._stream(answer_id, connector, messages, model, live)
        except asyncio.CancelledError:
            self._end(answer_id, live, "stopped")
        except ConnectorError as exc:
            if seat == "claude" and exc.kind == "limit":
                self.claude_limit = "reached"
            self._end(answer_id, live, "failed", str(exc), exc.kind)
        except Exception as exc:
            log.exception("An answer failed")
            self._end(answer_id, live, "failed", INSIDE, "other")

    def _end(self, answer_id: int, live: Live, status: str, error: str | None = None, kind: str | None = None) -> None:
        if live.finished:
            return
        live.finished = True
        try:
            self.store.end(answer_id, status, live.text, error, kind)
        except sqlite3.Error:
            log.exception("An answer couldn't be saved")
        live.touch()

    def running_in(self, chat_id: int) -> list[int]:
        running = self.store.running_in(chat_id)
        for lost in [i for i in running if i not in self.live]:
            self.store.mark_interrupted(lost)
        return [i for i in running if i in self.live]

    async def _stream(self, answer_id, connector, messages, model, live: Live) -> None:
        saved = time.monotonic()
        live.phase = "waiting"
        live.touch()
        async with aclosing(
            run(connector, messages, model, self.ledger, self.settings.timeout_seconds, self.waits)
        ) as items:
            async for item in items:
                if live.finished:
                    return
                if isinstance(item, Reply):
                    if live.short:
                        item = replace(item, warning=" ".join(filter(None, (item.warning, *live.short))))
                    self.store.finish(answer_id, item)
                    if item.provider == "claude":
                        self.claude_limit = "near" if NEAR_LIMIT in (item.warning or "") else "normal"
                    live.finished = True
                    live.touch()
                    return
                if isinstance(item, Retrying):
                    live.text = ""
                    live.phase = "retrying"
                    live.note = f"{item.reason} Trying again in {item.wait:g} seconds."
                else:
                    live.text += item
                    live.phase, live.note = "writing", None
                    if time.monotonic() - saved > SAVE_EVERY:
                        with suppress(sqlite3.Error):
                            self.store.save_text(answer_id, live.text)
                        saved = time.monotonic()
                live.touch()

    async def stop(self, *answer_ids: int, wait: float = STOP_WAIT) -> None:
        tasks = []
        helpers = [h for i in answer_ids for h in self.helpers.get(i, [])]
        for answer_id in dict.fromkeys((*answer_ids, *helpers)):
            if task := self.tasks.get(answer_id):
                self._end(answer_id, self.live[answer_id], "stopped")
                task.cancel()
                tasks.append(task)
        if tasks:
            await asyncio.wait(tasks, timeout=wait)

    async def stop_chat(self, chat_id: int) -> None:
        await self.stop(*self.running_in(chat_id))

    async def close(self) -> None:
        self.closing = True
        await self.stop(*self.tasks, wait=CLOSE_WAIT)

    async def watch(self, answer_id: int) -> AsyncIterator[dict]:
        live = self.live.get(answer_id)
        if live:
            sent, told = "", None
            while True:
                changed = live.changed
                shown = named(live.text, live.order) if live.order else live.text
                if not shown.startswith(sent):
                    sent = ""
                    yield {"type": "reset"}
                if (live.phase, live.note) != told:
                    told = (live.phase, live.note)
                    yield {"type": "phase", "phase": live.phase, "note": live.note}
                if len(shown) > len(sent):
                    piece, sent = shown[len(sent):], shown
                    yield {"type": "text", "text": piece}
                if live.finished:
                    break
                await changed.wait()
        answer = self.store.answer(answer_id)
        if answer and answer["status"] == "running":
            self.store.mark_interrupted(answer_id)
            answer["status"] = "interrupted"
        yield {"type": "end", "answer": answer}
