import asyncio

import pytest

from council import confer as co
from council.config import Settings
from council.engine import Engine, Refused
from council.history import budget_for, estimate_tokens
from council.ledger import Ledger
from council.store import Store
from council.types import ConnectorError, Message, Reply

MODELS = {"claude": "a", "gemini": "b", "local": "c"}


def kind(messages):
    text = messages[-1].text
    return "verdict" if "You lead a small group" in text else "note" if "Several advisers" in text else "answer"


class Fake:
    def __init__(self, seat, desk):
        self.provider, self.desk = seat, desk

    async def stream(self, messages, model, system=None):
        stage = kind(messages)
        self.desk.asked.append((self.provider, stage, messages))
        do = self.desk.script.get((self.provider, stage)) or self.desk.script.get(stage)
        if do == "hang":
            await asyncio.sleep(60)
        if isinstance(do, Exception):
            raise do
        text = do or f"{stage} by {self.provider}"
        for i in range(0, len(text), 5):
            yield text[i:i + 5]
            await asyncio.sleep(0)
        yield Reply(self.provider, model, text)


@pytest.fixture
async def desk(home):
    store = Store(home / "council.db")

    class Desk:
        asked, script = [], {}

    Desk.asked, Desk.script = [], {}
    engine = Engine(store, Ledger(home / "usage.db"), Settings(), lambda _, seat: Fake(seat, Desk), (0.0,))
    Desk.engine, Desk.store = engine, store
    yield Desk
    await engine.close()


async def answered(desk, seats=("claude", "gemini", "local"), text="Which?", local_only=False):
    chat = desk.store.create_chat(local_only, MODELS, list(seats))
    question = desk.store.add_question(chat, text, len(seats) > 1)
    for seat in seats:
        desk.engine.start(question, seat, MODELS[seat])
    await rest(desk)
    desk.asked.clear()
    return chat, question


async def rest(desk):
    while desk.engine.tasks:
        await asyncio.wait(list(desk.engine.tasks.values()))
        await asyncio.sleep(0)


async def test_others_check_then_the_judge_decides(desk):
    chat, question = await answered(desk)
    desk.script["verdict"] = "Do it.\n\n## Where they differed\n- Answer A and Answer B disagreed; Answers A, B and C agreed on cost."
    verdict = desk.engine.confer(question, "gemini")
    await rest(desk)
    assert [(s, k) for s, k, _ in desk.asked][-1] == ("gemini", "verdict")
    assert sorted((s, k) for s, k, _ in desk.asked[:-1]) == [("claude", "note"), ("local", "note")]
    got = desk.store.thread(chat)[0]
    assert got["verdict"]["id"] == verdict and got["verdict"]["seat"] == "gemini" and got["verdict"]["status"] == "done"
    assert {n["seat"] for n in got["notes"]} == {"claude", "local"} and len(got["answers"]) == 3
    assert "Answer" not in got["verdict"]["text"] and "Claude" in got["verdict"]["text"]
    assert "letters" not in got["verdict"]


async def test_the_judge_never_sees_who_wrote_what(desk):
    desk.script["answer"], desk.script["note"] = "plain text", "Answer A is weak"
    _, question = await answered(desk)
    desk.engine.confer(question, "claude")
    await rest(desk)
    prompt = desk.asked[-1][2][-1].text
    assert "Claude" not in prompt and "Gemini" not in prompt and "Answer A is weak" in prompt


async def test_follow_ups_build_on_the_combined_answer_until_another_is_chosen(desk):
    chat, question = await answered(desk)
    desk.engine.confer(question, "claude")
    await rest(desk)
    follow = desk.store.add_question(chat, "And then?")
    assert desk.store.messages_up_to(follow)[1].text == "verdict by claude"
    local = next(a for a in desk.store.thread(chat)[0]["answers"] if a["seat"] == "local")
    assert desk.store.choose(question, local["id"])
    assert desk.store.messages_up_to(follow)[1].text == "answer by local"


async def test_a_failed_check_does_not_stop_the_answer(desk):
    chat, question = await answered(desk)
    desk.script[("gemini", "note")] = ConnectorError("limit", "Out of calls.")
    desk.engine.confer(question, "claude")
    await rest(desk)
    got = desk.store.thread(chat)[0]
    assert got["verdict"]["status"] == "done"
    assert {n["seat"]: n["status"] for n in got["notes"]} == {"gemini": "failed", "local": "done"}


async def test_a_failed_judge_leaves_the_answers_and_can_be_retried_with_another(desk):
    chat, question = await answered(desk)
    desk.script[("claude", "verdict")] = ConnectorError("limit", "Limit reached.")
    desk.engine.confer(question, "claude")
    await rest(desk)
    got = desk.store.thread(chat)[0]
    assert got["verdict"]["status"] == "failed"
    assert next(a for a in got["answers"] if a["id"] == got["carried"])["seat"] == "claude"
    desk.engine.confer(question, "gemini")
    await rest(desk)
    got = desk.store.thread(chat)[0]
    assert got["verdict"]["status"] == "done" and got["carried"] == got["verdict"]["id"]
    assert {n["seat"] for n in got["notes"]} == {"claude", "local"}


@pytest.mark.parametrize("stage", ["note", "verdict"])
async def test_stopping_the_combined_answer_stops_everyone(desk, stage):
    chat, question = await answered(desk)
    desk.script[stage] = "hang"
    verdict = desk.engine.confer(question, "claude")
    await asyncio.sleep(0.05)
    with pytest.raises(Refused):
        desk.engine.start(question, "local", "c")
    with pytest.raises(Refused):
        desk.engine.confer(question, "gemini")
    await desk.engine.stop(verdict)
    await rest(desk)
    got = desk.store.thread(chat)[0]
    assert got["verdict"]["status"] == "stopped" and all(n["status"] != "running" for n in got["notes"])


async def test_needs_two_answers_and_never_runs_in_a_local_only_chat(desk):
    _, one = await answered(desk, ("local",))
    with pytest.raises(Refused, match="two"):
        desk.engine.confer(one, "claude")
    _, private = await answered(desk, ("local",), local_only=True)
    with pytest.raises(Refused, match="Local only"):
        desk.engine.confer(private, "claude")
    assert desk.asked == []


async def test_a_judge_who_did_not_answer_can_decide(desk):
    chat, question = await answered(desk, ("claude", "gemini"))
    desk.engine.confer(question, "local")
    await rest(desk)
    got = desk.store.thread(chat)[0]
    assert got["verdict"]["seat"] == "local" and len(got["notes"]) == 2


async def test_live_text_uses_real_names(desk):
    _, question = await answered(desk, ("claude", "gemini"))
    desk.script["verdict"] = "Answer A was right and Answer B was not. " * 4
    verdict = desk.engine.confer(question, "claude")
    text = ""
    async for event in desk.engine.watch(verdict):
        text = "" if event["type"] == "reset" else text + event.get("text", "")
        end = event
    assert end["answer"]["text"] == text or end["answer"]["text"].startswith(text)
    assert "Answer" not in end["answer"]["text"]


def test_long_answers_still_fit_a_small_local_model():
    budget = budget_for("local", 8192)
    answers = {s: "ಉತ್ತರ words " * 9000 for s in MODELS}
    history = [Message("user", "why " * 20000)]
    for request in (
        co.note_request(history, list(MODELS), answers, "local", budget),
        co.verdict_request(history, list(MODELS), answers, {"claude": "x " * 9000, "gemini": "y"}, budget),
    ):
        assert estimate_tokens(request[-1].text) <= budget
        assert "[The rest was cut to fit.]" in request[-1].text


def test_names_replace_letters_only_where_meant():
    order = ["local", "claude"]
    assert co.named("Answer A beat Answer B's plan; Answers A and B agree. A plan. Answer C?", order) == (
        "Local beat Claude's plan; Local and Claude agree. A plan. Answer C?")


async def test_claude_and_gemini_take_turns_and_skip_a_used_up_claude(desk):
    chat, question = await answered(desk)
    seen = []
    for _ in range(3):
        desk.engine.confer(question, "turns")
        await rest(desk)
        seen.append(desk.store.thread(chat)[0]["verdict"]["seat"])
    assert seen == ["claude", "gemini", "claude"]
    desk.engine.claude_limit = "reached"
    for _ in range(2):
        desk.engine.confer(question, "turns")
        desk.engine.claude_limit = "reached"
        await asyncio.wait(list(desk.engine.tasks.values()))
        await rest(desk)
        desk.engine.claude_limit = "reached"
        assert desk.store.thread(chat)[0]["verdict"]["seat"] == "gemini"


async def test_turns_use_whoever_answered(desk):
    chat, question = await answered(desk, ("gemini", "local"))
    for _ in range(2):
        desk.engine.confer(question, "turns")
        await rest(desk)
        assert desk.store.thread(chat)[0]["verdict"]["seat"] == "gemini"
