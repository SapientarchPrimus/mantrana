import asyncio
import sqlite3

import pytest

from council import engine as en
from council.config import Settings
from council.engine import Engine, Refused, on_this_laptop
from council.ledger import Ledger
from council.runner import ask_one
from council.store import Store
from council.types import NEAR_LIMIT, ConnectorError, Reply

MODELS = {"claude": "a", "gemini": "b", "local": "c"}


class Fake:
    def __init__(self, provider, play):
        self.provider, self.play = provider, play

    async def stream(self, messages, model, system=None):
        async for item in self.play(self.provider, model):
            yield item


async def forever(provider, model):
    yield "part "
    await asyncio.sleep(60)


async def stubborn(provider, model):
    yield "part "
    try:
        await asyncio.sleep(60)
    finally:
        await asyncio.sleep(1)


async def refuses_to_die(provider, model):
    yield "part "
    for _ in range(3):
        try:
            await asyncio.sleep(0.4)
        except asyncio.CancelledError:
            pass
    yield Reply(provider, model, "too late")


async def fine(provider, model):
    yield Reply(provider, model, "fine")


async def broken(provider, model):
    raise ConnectorError("temporary", "Busy.")
    yield


@pytest.fixture
async def desk(home):
    play = {"local": fine, "claude": fine, "gemini": fine}
    engine = Engine(Store(home / "c.db"), Ledger(home / "u.db"), Settings(), lambda s, p: Fake(p, play[p]), (0.01, 0.01))
    engine.play = play
    engine.chat_id = engine.store.create_chat(False, MODELS, ["local"])
    yield engine
    await engine.close()


def begin(engine, play, seat="local"):
    engine.play[seat] = play
    return engine.start(engine.store.add_question(engine.chat_id, "hi"), seat, "m")


async def follow(engine, answer):
    return [event async for event in engine.watch(answer)]


async def until(check):
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


async def test_stop_before_it_starts(desk):
    answer = begin(desk, forever)
    await desk.stop(answer)
    assert desk.store.answer(answer)["status"] == "stopped"
    assert (await follow(desk, begin(desk, fine)))[-1]["answer"]["status"] == "done"


@pytest.mark.parametrize("play", [stubborn, refuses_to_die])
async def test_stop_is_quick_and_final_even_if_the_connector_is_not(desk, monkeypatch, play):
    monkeypatch.setattr(en, "STOP_WAIT", 0.05)
    answer = begin(desk, play)
    await until(lambda: desk.live[answer].text)
    watching = asyncio.create_task(follow(desk, answer))
    await asyncio.sleep(0.01)
    task = desk.tasks[answer]
    await desk.stop(answer, wait=0.05)
    assert (await asyncio.wait_for(watching, 0.3))[-1]["answer"]["status"] == "stopped"
    assert not task.done()
    await asyncio.wait([task], timeout=5)
    row = desk.store.answer(answer)
    assert (row["status"], row["text"]) == ("stopped", "part ")


async def test_stop_while_waiting_for_the_local_turn(desk):
    first = begin(desk, forever)
    await until(lambda: desk.live[first].text)
    desk.chat_id = desk.store.create_chat(False, MODELS, ["local"])
    second = begin(desk, forever)
    await until(lambda: desk.live[second].note)
    await desk.stop(second)
    assert desk.store.answer(second)["status"] == "stopped"
    assert desk.store.answer(first)["status"] == "running"
    await desk.stop(first)
    assert not desk.local_turn.locked()


async def test_stop_during_a_retry_wait(desk):
    desk.waits = (30,)
    answer = begin(desk, broken)
    await until(lambda: desk.live[answer].phase == "retrying")
    await desk.stop(answer)
    assert desk.store.answer(answer)["status"] == "stopped" and answer not in desk.tasks


async def test_broken_characters_from_a_model_do_not_block_the_chat(desk):
    async def half_emoji(provider, model):
        yield "a\ud83d"
        yield Reply(provider, model, "a\ud83d")

    answer = begin(desk, half_emoji)
    assert (await follow(desk, answer))[-1]["answer"]["status"] == "done"
    assert desk.store.running_in(desk.chat_id) == []


async def test_a_save_that_fails_does_not_block_the_chat(desk, monkeypatch):
    def full(*_):
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as patch:
        patch.setattr(desk.store, "finish", full)
        patch.setattr(desk.store, "end", full)
        answer = begin(desk, fine)
        assert (await follow(desk, answer))[-1]["answer"]["status"] == "interrupted"
    await until(lambda: answer not in desk.tasks)
    assert (await follow(desk, begin(desk, fine)))[-1]["answer"]["status"] == "done"


async def test_an_answer_without_a_task_is_released(desk):
    question = desk.store.add_question(desk.chat_id, "hi")
    lost = desk.store.add_answer(question, "local", "m")
    begin(desk, fine)
    assert desk.store.answer(lost)["status"] == "interrupted"


@pytest.mark.parametrize("play,status,words", [
    ("silent", "failed", "without an answer"), ("odd", "failed", "council.log"),
])
async def test_odd_connectors_end_as_failures(desk, play, status, words):
    async def silent(provider, model):
        return
        yield

    async def odd(provider, model):
        yield "x"
        raise KeyError("x")

    end = (await follow(desk, begin(desk, locals()[play])))[-1]["answer"]
    assert end["status"] == status and words in end["error"]


async def test_claude_limit_follows_the_latest_answer(desk):
    async def limited(provider, model):
        raise ConnectorError("limit", "Reached.")
        yield

    async def near(provider, model):
        yield Reply(provider, model, "x", warning=NEAR_LIMIT)

    async def cut(provider, model):
        yield Reply(provider, model, "x", warning="The answer hit the length limit.")

    for play, wanted in ((limited, "reached"), (near, "near"), (cut, "normal")):
        await follow(desk, begin(desk, play, "claude"))
        assert desk.claude_limit == wanted


async def test_watchers_early_late_and_gone(desk):
    async def words(provider, model):
        for word in ("a ", "b ", "c"):
            await asyncio.sleep(0.03)
            yield word
        yield Reply(provider, model, "a b c")

    answer = begin(desk, words)
    gone = asyncio.create_task(follow(desk, answer))
    early = asyncio.create_task(follow(desk, answer))
    await asyncio.sleep(0.05)
    gone.cancel()
    late = await follow(desk, answer)
    for events in (await early, late):
        assert "".join(e["text"] for e in events if e["type"] == "text") == "a b c"
        assert events[-1]["answer"]["text"] == "a b c"
    await until(lambda: answer not in desk.tasks)
    after = await follow(desk, answer)
    assert [e["type"] for e in after] == ["end"]


async def test_a_slow_watcher_never_mixes_two_attempts(desk):
    live = desk.live[999] = en.Live(text="old text", phase="writing")
    events = desk.watch(999)
    assert [(await anext(events))["type"], (await anext(events))["text"]] == ["phase", "old text"]
    live.phase = "retrying"
    live.touch()
    assert (await anext(events))["phase"] == "retrying"
    live.text, live.round, live.phase = "a new and longer text", 1, "writing"
    live.touch()
    assert (await anext(events))["type"] == "reset"
    await anext(events)
    assert (await anext(events))["text"] == "a new and longer text"
    del desk.live[999]


async def test_closing_stops_everything_together(desk):
    answers = []
    for _ in range(3):
        answers.append(begin(desk, forever, "claude"))
        desk.chat_id = desk.store.create_chat(False, MODELS, ["claude"])
    await asyncio.sleep(0.05)
    await desk.close()
    assert {desk.store.answer(a)["status"] for a in answers} == {"stopped"}
    with pytest.raises(Refused):
        begin(desk, fine)


async def test_a_long_answer_that_keeps_arriving_is_not_cut_off(home):
    async def steady(provider, model):
        for _ in range(8):
            await asyncio.sleep(0.1)
            yield "x"
        yield Reply(provider, model, "x" * 8)

    outcome = await ask_one(Fake("local", steady), "q", "m", Ledger(home / "u.db"), 0.5)
    assert isinstance(outcome, Reply)


@pytest.mark.parametrize("url,safe", [
    ("http://127.0.0.1:11434", True), ("http://localhost", True), ("http://LOCALHOST:1", True), ("http://[::1]:11434", True),
    ("http://127.0.0.1:x@evil.example/", False), ("http://localhost:1@evil.example", False),
    ("http://127.0.0.1.evil.example:1", False), ("http://192.168.1.5:11434", False), ("http://127.0.0.1:abc", False), ("", False),
])
def test_local_only_means_this_laptop(url, safe):
    assert on_this_laptop(url) is safe
