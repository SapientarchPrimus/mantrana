import asyncio
import json

import httpx
import pytest

from council import server as srv
from council.config import Settings, load_settings
from council.engine import Engine
from council.ledger import Ledger
from council.store import Store
from council.types import ConnectorError, Reply

ALL = ["claude", "gemini", "local"]


class Scripted:
    def __init__(self, provider, script, seen):
        self.provider, self.script, self.seen = provider, script, seen

    async def stream(self, messages, model, system=None):
        self.seen.append((self.provider, model, [m.text for m in messages]))
        step = self.script.pop(0) if self.script else "ok"
        if isinstance(step, Exception):
            raise step
        if step == "slow":
            yield "part "
            await asyncio.sleep(30)
        for word in step.split()[:20]:
            await asyncio.sleep(0.02)
            yield word + " "
        yield Reply(self.provider, model, step, 3, 4, 0.5)

    async def list_models(self):
        return {"gemini": ["gemini-4-hydrogen", "gemini-4-neon", "lyria-4"], "claude": ["claude-opus-5-6"],
                "local": ["qwen3:14b", "big:120b-cloud"]}[self.provider]


@pytest.fixture
async def app(home, monkeypatch):
    monkeypatch.setattr(srv.keys, "get_key", lambda p: None)
    scripts, seen, made = {"local": [], "claude": [], "gemini": []}, [], []

    def make(settings, seat):
        made.append(seat)
        return Scripted(seat, scripts[seat], seen)

    engine = Engine(Store(home / "c.db"), Ledger(home / "u.db"), Settings(), make, (0.01, 0.01))
    api = srv.create_app(engine, "secret")
    client = httpx.AsyncClient(transport=httpx.ASGITransport(api), base_url="http://127.0.0.1:8765",
                               cookies={srv.COOKIE: "secret"})
    client.engine, client.scripts, client.seen, client.made, client.api = engine, scripts, seen, made, api
    yield client
    await engine.close()
    await client.aclose()


async def chat(app, **kw):
    return (await app.post("/api/chats", json=kw)).json()["id"]


async def ask(app, chat_id, text, seat="local"):
    response = await app.post(f"/api/chats/{chat_id}/questions", json={"text": text, "seats": [seat]})
    assert response.status_code == 200, response.text
    return response.json()["questions"][-1]["answers"][-1]["id"]


async def follow(app, answer_id):
    body = (await app.get(f"/api/answers/{answer_id}/events")).text
    return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]


async def test_answer_streams_is_saved_and_gives_context(app):
    app.scripts["local"] += ["first answer", "second answer"]
    c = await chat(app)
    events = await follow(app, await ask(app, c, "What is  a council?"))
    assert "".join(e["text"] for e in events if e["type"] == "text").strip() == "first answer"
    assert events[-1]["answer"]["status"] == "done"
    await follow(app, await ask(app, c, "And then?", "claude"))
    assert app.seen[1] == ("claude", "claude-sonnet-5-6", ["What is  a council?", "first answer", "And then?"])
    saved = (await app.get(f"/api/chats/{c}")).json()
    assert saved["chat"]["title"] == "What is a council?"
    assert [q["answers"][0]["status"] for q in saved["questions"]] == ["done", "done"]


async def test_local_only_never_builds_a_cloud_connector(app):
    c = await chat(app, local_only=True)
    for seat in ("claude", "gemini"):
        r = await app.post(f"/api/chats/{c}/questions", json={"text": "private", "seats": [seat]})
        assert r.status_code == 409
        assert (await app.patch(f"/api/chats/{c}", json={"seats": [seat]})).status_code == 409
    q = (await app.post(f"/api/chats/{c}/questions", json={"text": "private", "seats": ["local"]})).json()
    await follow(app, q["questions"][0]["answers"][0]["id"])
    r = await app.post(f"/api/questions/{q['questions'][0]['id']}/answers", json={"seat": "claude"})
    assert r.status_code == 409
    await app.patch(f"/api/chats/{c}", json={"local_model": "big:120b-cloud"})
    r = await app.post(f"/api/questions/{q['questions'][0]['id']}/answers", json={"seat": "local"})
    assert r.status_code == 409 and "online" in r.json()["detail"]
    assert set(app.made) == {"local"}


async def test_overload_is_shown_then_recovers(app):
    app.scripts["gemini"] += [ConnectorError("temporary", "Overloaded."), "fine now"]
    events = await follow(app, await ask(app, await chat(app), "hi", "gemini"))
    assert any("Overloaded." in (e.get("note") or "") for e in events)
    assert events[-1]["answer"]["text"] == "fine now"


async def test_failure_then_another_seat_answers_the_same_question(app):
    app.scripts["gemini"] += [ConnectorError("temporary", "Overloaded.")] * 3
    c = await chat(app)
    end = (await follow(app, await ask(app, c, "hi", "gemini")))[-1]["answer"]
    assert (end["status"], end["error"]) == ("failed", "Overloaded.")
    r = await app.post(f"/api/questions/{end['question_id']}/answers", json={"seat": "claude"})
    answers = r.json()["questions"][0]["answers"]
    assert [a["seat"] for a in answers] == ["gemini", "claude"]


async def test_stop_keeps_the_partial_answer_out_of_context(app):
    app.scripts["local"] += ["slow", "next"]
    c = await chat(app)
    a = await ask(app, c, "long one")
    await asyncio.sleep(0.05)
    blocked = await app.post(f"/api/chats/{c}/questions", json={"text": "x", "seats": ["local"]})
    assert blocked.status_code == 409
    await app.post(f"/api/answers/{a}/stop")
    row = app.engine.store.answer(a)
    assert (row["status"], row["text"]) == ("stopped", "part ")
    await follow(app, await ask(app, c, "again"))
    assert app.seen[-1][2] == ["again"]


async def test_restart_marks_unfinished_answers(app):
    store = app.engine.store
    c = await chat(app)
    a = store.add_answer(store.add_question(c, "hi"), "local", "m")
    async with app.api.router.lifespan_context(app.api):
        assert store.answer(a)["status"] == "interrupted"


async def test_claude_limit_is_reported(app):
    app.scripts["claude"] += [ConnectorError("limit", "Reached.")]
    events = await follow(app, await ask(app, await chat(app), "hi", "claude"))
    assert events[-1]["status"]["claude_limit"] == "reached"


async def test_model_choice_is_per_chat_until_made_default(app):
    c = await chat(app)
    await app.patch(f"/api/chats/{c}", json={"claude_model": "claude-opus-5-6"})
    await follow(app, await ask(app, c, "hi", "claude"))
    assert app.seen[-1][1] == "claude-opus-5-6"
    fresh = (await app.post("/api/chats", json={})).json()
    assert fresh["claude_model"] == "claude-sonnet-5-6"
    await app.put("/api/defaults", json={"seat": "claude", "model": "claude-opus-5-6"})
    assert (await app.post("/api/chats", json={})).json()["claude_model"] == "claude-opus-5-6"
    assert load_settings().claude_model == "claude-opus-5-6"


async def test_model_list_drops_non_chat_and_marks_paid(app):
    models = (await app.get("/api/models/gemini")).json()["models"]
    assert models == [{"name": "gemini-4-hydrogen", "note": None}, {"name": "gemini-4-neon", "note": "needs a paid key"}]


async def test_delete_chat(app):
    c = await chat(app)
    await follow(app, await ask(app, c, "hi"))
    assert (await app.delete(f"/api/chats/{c}")).status_code == 200
    assert (await app.get(f"/api/chats/{c}")).status_code == 404


@pytest.mark.parametrize("change", [
    {"cookies": {srv.COOKIE: "wrong"}}, {"cookies": {}},
    {"headers": {"origin": "https://evil.example"}}, {"headers": {"host": "evil.example"}},
])
async def test_other_websites_are_refused(app, change):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app.api), base_url="http://127.0.0.1:8765",
                                 cookies=change.get("cookies", {srv.COOKIE: "secret"})) as other:
        r = await other.get("/api/state", headers=change.get("headers"))
    assert r.status_code in (401, 403)


async def test_long_history_is_trimmed_for_the_local_model(app):
    app.scripts["local"] += ["a " * 12000, "b"]
    c = await chat(app)
    await follow(app, await ask(app, c, "one"))
    a = await ask(app, c, "two")
    end = (await follow(app, a))[-1]["answer"]
    assert app.seen[-1][2] == ["two"] and end["left_out"] == 1


async def test_all_three_answer_side_by_side_and_one_carries_on(app):
    app.scripts["claude"].append("from claude")
    app.scripts["local"] += ["from local", "ok"]
    app.scripts["gemini"].append(ConnectorError("limit", "Used up."))
    c = await chat(app, seats=ALL)
    r = (await app.post(f"/api/chats/{c}/questions", json={"text": "hi", "seats": ALL})).json()
    q = r["questions"][0]
    assert q["side_by_side"] == 1 and {a["seat"] for a in q["answers"]} == {"claude", "gemini", "local"}
    ends = {a["seat"]: (await follow(app, a["id"]))[-1]["answer"] for a in q["answers"]}
    assert (ends["gemini"]["status"], ends["local"]["status"]) == ("failed", "done")
    assert app.engine.store.thread(c)[0]["carried"] == ends["claude"]["id"]
    bad = await app.put(f"/api/questions/{q['id']}/chosen", json={"answer": ends["gemini"]["id"]})
    assert bad.status_code == 409
    await app.put(f"/api/questions/{q['id']}/chosen", json={"answer": ends["local"]["id"]})
    await follow(app, await ask(app, c, "next"))
    assert app.seen[-1][2] == ["hi", "from local", "next"]


async def test_a_failed_pane_can_be_retried_while_another_is_writing(app):
    app.scripts["local"].append("slow")
    app.scripts["gemini"].append(ConnectorError("limit", "Used up."))
    c = await chat(app)
    q = (await app.post(f"/api/chats/{c}/questions", json={"text": "hi", "seats": ALL})).json()["questions"][0]
    await follow(app, next(a["id"] for a in q["answers"] if a["seat"] == "gemini"))
    assert (await app.post(f"/api/questions/{q['id']}/answers", json={"seat": "gemini"})).status_code == 200
    assert (await app.post(f"/api/questions/{q['id']}/answers", json={"seat": "local"})).status_code == 409
    await app.post(f"/api/chats/{c}/stop")
    assert not app.engine.store.running_in(c)


async def test_local_only_refuses_all_three(app):
    assert (await app.post("/api/chats", json={"local_only": True, "seats": ALL})).status_code == 409
    c = await chat(app, local_only=True)
    r = await app.post(f"/api/chats/{c}/questions", json={"text": "x", "seats": ALL})
    assert r.status_code == 409 and app.made == []


def test_existing_chats_survive_the_update(home):
    import sqlite3

    from council import store as st

    old = sqlite3.connect(home / "old.db")
    old.executescript(st.SCHEMA[0] + "PRAGMA user_version = 1;")
    row = "'local','a','b','c','x','x'"
    old.executescript(f"INSERT INTO chats VALUES (1,'Kept',0,{row}); INSERT INTO chats VALUES (2,'New chat',0,{row});"
                      "INSERT INTO questions VALUES (1,1,'hello','x');")
    old.close()
    new = Store(home / "old.db")
    assert [c["title"] for c in new.chats()] == ["Kept"]
    assert new.thread(1)[0]["text"] == "hello"


async def test_any_two_can_answer_and_the_chat_remembers(app):
    c = await chat(app)
    r = await app.post(f"/api/chats/{c}/questions", json={"text": "hi", "seats": ["local", "claude", "local"]})
    assert {a["seat"] for a in r.json()["questions"][0]["answers"]} == {"local", "claude"}
    assert r.json()["chat"]["seats"] == ["claude", "local"]
    assert (await app.post(f"/api/chats/{c}/questions", json={"text": "hi", "seats": []})).status_code == 422


JSON = {"content-type": "application/json"}


async def test_broken_characters_in_a_message_are_repaired(app):
    c = await chat(app)
    r = await app.post(f"/api/chats/{c}/questions", content=rb'{"text":"a\ud83d \ud83d\ude00","seats":["local"]}', headers=JSON)
    assert r.status_code == 200 and r.json()["questions"][0]["text"] == "a\ufffd 😀"
    r = await app.patch(f"/api/chats/{c}", content=rb'{"title":"b\ud83d"}', headers=JSON)
    assert r.json()["title"] == "b\ufffd"


@pytest.mark.parametrize("text", ["", "  \n ", "\x00", "\u200b"])
async def test_a_message_with_nothing_to_see_is_refused(app, text):
    c = await chat(app)
    r = await app.post(f"/api/chats/{c}/questions", json={"text": text, "seats": ["local"]})
    assert r.status_code == 422 and app.engine.store.thread(c) == []


async def test_other_scripts_and_long_messages(app):
    c = await chat(app)
    for text in ("ಕನ್ನಡದಲ್ಲಿ ಉತ್ತರಿಸಿ", "हिन्दी में", "👩‍💻🇮🇳"):
        await follow(app, await ask(app, c, text))
        assert app.seen[-1][2][-1] == text
    end = (await follow(app, await ask(app, c, "a" * 400_000, "claude")))[-1]["answer"]
    assert end["error_kind"] == "length" and "ask Claude" not in end["error"]
    r = await app.post(f"/api/chats/{c}/questions", json={"text": "a" * 400_001, "seats": ["local"]})
    assert r.status_code == 422 and "400,000" in r.json()["detail"]


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/chats/99999999999999999999999", None), ("DELETE", "/api/chats/-1", None),
    ("GET", "/api/answers/99999999999999999999999/events", None), ("GET", "/api/chats/abc", None),
    ("PUT", "/api/questions/1/chosen", b'{"answer":NaN}'), ("PUT", "/api/questions/1/chosen", b'{"answer":1' + b"0" * 30 + b"}"),
    ("POST", "/api/chats", b"{"), ("POST", "/api/chats", b"[]"), ("POST", "/api/chats", b'{"models":{"claude":" "}}'),
    ("PUT", "/api/defaults", b'{"seat":"claude","model":"a\\u0000b"}'),
    ("PATCH", "/api/chats/1", b'{"title":"   "}'),
])
async def test_wrong_requests_get_a_plain_answer(app, method, path, body):
    c = await chat(app)
    await follow(app, await ask(app, c, "hi"))
    r = await app.request(method, path, content=body, headers=JSON)
    assert r.status_code in (404, 422) and isinstance(r.json()["detail"], str)


@pytest.mark.parametrize("path", ["/..%2f..%2fserver.py", "/%2e%2e/server.py", "/assets/..%5c..%5c..%5cserver.py", "/C:%5cWindows%5cwin.ini"])
async def test_only_the_interface_is_served(app, path):
    assert (await app.get(path)).status_code == 404


async def test_scripts_have_the_right_type_whatever_windows_says(home):
    import importlib
    import mimetypes

    mimetypes.add_type("text/plain", ".js")
    importlib.reload(srv)
    assert mimetypes.guess_type("app.js")[0] == "text/javascript"


async def test_only_one_of_two_quick_sends_is_taken(app):
    app.scripts["local"] += ["slow"]
    c = await chat(app)
    body = {"text": "hi", "seats": ["local"]}
    both = await asyncio.gather(*(app.post(f"/api/chats/{c}/questions", json=body) for _ in range(2)))
    assert sorted(r.status_code for r in both) == [200, 409]
    assert len(app.engine.store.thread(c)) == 1


async def test_delete_and_rename_while_answers_are_streaming(app):
    for seat in ALL:
        app.scripts[seat].append("slow")
    c = await chat(app)
    q = (await app.post(f"/api/chats/{c}/questions", json={"text": "hi", "seats": ALL})).json()["questions"][0]
    watching = asyncio.create_task(follow(app, q["answers"][0]["id"]))
    await asyncio.sleep(0.05)
    assert (await app.patch(f"/api/chats/{c}", json={"title": " new  name "})).json()["title"] == "new name"
    assert (await app.delete(f"/api/chats/{c}")).status_code == 200
    assert (await watching)[-1]["type"] == "end"
    assert not app.engine.tasks and (await app.get("/api/state")).json()["chats"] == []


async def test_a_broken_key_store_does_not_stop_the_app(app, monkeypatch):
    from council import keys

    def broken(*_):
        raise RuntimeError("no vault")

    async def works(self):
        return []

    monkeypatch.undo()
    monkeypatch.setattr(keys.keyring, "get_password", broken)
    monkeypatch.setattr(keys.keyring, "set_password", broken)
    monkeypatch.setattr(srv.GeminiConnector, "list_models", works)
    assert (await app.get("/api/state")).json()["has_gemini_key"] is False
    r = await app.post("/api/key/gemini", json={"key": "AbCd-efgh_1234567890-ijklmnop"})
    assert r.status_code == 500 and "Credential Manager" in r.json()["detail"]


async def test_a_theme_that_cannot_be_saved_is_explained(app, monkeypatch):
    def full(*_):
        raise OSError("No space left")

    monkeypatch.setattr(srv, "save_setting", full)
    r = await app.put("/api/theme", json={"theme": "dark"})
    assert r.status_code == 500 and "No space left" in r.json()["detail"]
    assert app.engine.settings.theme == "system"


async def test_a_model_list_that_breaks_is_an_error_not_a_crash(app, monkeypatch):
    async def odd(self):
        raise KeyError("name")

    monkeypatch.setattr(Scripted, "list_models", odd)
    r = await app.get("/api/models/local")
    assert r.status_code == 200 and r.json()["error"]


async def test_app_keeps_settings_changed_from_the_terminal(app):
    from council.cli import main

    assert main(["use", "--claude-billing", "api"]) == 0
    await app.put("/api/theme", json={"theme": "dark"})
    assert (load_settings().claude_billing, load_settings().theme) == ("api", "dark")
