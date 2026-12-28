import json
import sqlite3
import threading

import pytest

from council import store as st
from council.config import Settings, load_settings, save_setting, save_settings
from council.ledger import Ledger
from council.store import Store
from council.types import Message, Reply, clean

MODELS = {"claude": "a", "gemini": "b", "local": "c"}


@pytest.fixture
def store(home):
    return Store(home / "c.db")


def ask(store, chat, text="hi", seat="local"):
    question = store.add_question(chat, text)
    return question, store.add_answer(question, seat, "m")


@pytest.mark.parametrize("raw,wanted", [
    ("ಕನ್ನಡ 👍", "ಕನ್ನಡ 👍"), ("\ud83d\ude00", "😀"), ("a\ud83d", "a\ufffd"), ("a\ud83dbc", "a\ufffdbc"), ("\ude00x", "\ufffdx"),
])
def test_broken_characters_are_repaired(raw, wanted):
    assert clean(raw) == wanted


def test_broken_characters_can_be_saved(store):
    chat = store.create_chat(False, MODELS, ["local"])
    _, answer = ask(store, chat)
    store.save_text(answer, "a\ud83d")
    store.finish(answer, Reply("local", "m", "b\ud83d"))
    assert store.answer(answer)["text"] == "b\ufffd"
    store.end(answer, "failed", "c\ud83d", "d\ud83d", "other")
    assert store.answer(answer)["error"] == "d\ufffd"


@pytest.mark.parametrize("text,title", [
    ("one\n\n  two\tthree", "one two three"), ("👍", "👍"), ("a\x00b\x1b[0m", "a b [0m"), ("ಕ್‍ಷ", "ಕ್‍ಷ"), ("\u200b", "New chat"),
])
def test_titles(store, text, title):
    chat = store.create_chat(False, MODELS, ["local"])
    store.add_question(chat, text)
    assert store.chat(chat)["title"] == title


@pytest.mark.parametrize("version", [1, 2])
def test_old_seat_values_still_open(home, version):
    old = sqlite3.connect(home / "old.db")
    for script in st.SCHEMA[:version]:
        old.executescript(script)
    for number, seat in enumerate(("all", "claude", "claude,gemini", "", "retired"), 1):
        old.execute("INSERT INTO chats VALUES (?, 't', 0, ?, 'a', 'b', 'c', ?, ?)", (number, seat, "x", str(9 - number)))
        old.execute("INSERT INTO questions (chat_id, text, created) VALUES (?, 'q', 'x')", (number,))
    old.execute(f"PRAGMA user_version = {version}")
    old.commit()
    old.close()
    assert [c["seats"] for c in Store(home / "old.db").chats()] == [
        ["claude", "gemini", "local"], ["claude"], ["claude", "gemini"], ["local"], ["local"]]


def test_damaged_chats_are_explained_and_kept(home):
    (home / "c.db").write_bytes(b"this is not a database" * 100)
    with pytest.raises(ValueError, match="c.db.*damaged"):
        Store(home / "c.db")
    assert (home / "c.db").read_bytes().startswith(b"this is not")


def test_damaged_usage_does_not_stop_mantrana(home):
    (home / "u.db").write_bytes(b"this is not a database" * 100)
    ledger = Ledger(home / "u.db")
    ledger.record(Reply("gemini", "m", "x"))
    assert ledger.gemini_calls_today() == {"m": 1}
    assert (home / "u.db.damaged").exists()


def test_a_usage_problem_never_costs_an_answer(home):
    ledger = Ledger(home / "u.db")
    with sqlite3.connect(home / "u.db") as db:
        db.execute("DROP TABLE calls")
    db.close()
    ledger.record(Reply("gemini", "m", "x"))
    assert ledger.gemini_calls_today() == {}


def test_many_threads_share_the_store(store):
    chat = store.create_chat(False, MODELS, ["local"])
    problems = []

    def work():
        try:
            for _ in range(8):
                _, answer = ask(store, chat)
                store.save_text(answer, "x")
                store.thread(chat)
                store.finish(answer, Reply("local", "m", "done"))
        except Exception as exc:
            problems.append(exc)

    threads = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not problems and len(store.thread(chat)) == 48


def test_only_finished_answers_become_context(store):
    chat = store.create_chat(False, MODELS, ["local"])
    for status in ("failed", "stopped", "interrupted"):
        store.end(ask(store, chat, status)[1], status, "partial")
    question, first = ask(store, chat, "kept")
    second = store.add_answer(question, "claude", "m")
    store.finish(first, Reply("local", "m", "one"))
    store.finish(second, Reply("claude", "m", "two"))
    assert store.choose(question, first)
    last = store.add_question(chat, "now")
    assert store.messages_up_to(last) == [Message("user", "kept"), Message("assistant", "one"), Message("user", "now")]


@pytest.mark.parametrize("raw", [
    {"ollama_context": "8192"}, {"ollama_context": -1}, {"ollama_context": True}, {"timeout_seconds": None},
    {"theme": "blue"}, {"local_model": " "}, {"claude_billing": "free"}, {"ollama_url": 5}, {"unknown": 1},
])
def test_unusable_settings_fall_back(home, raw):
    (home / "settings.json").write_text(json.dumps(raw))
    assert load_settings() == Settings()


def test_settings_saved_by_notepad_are_read(home):
    (home / "settings.json").write_text('{"theme": "dark"}', encoding="utf-8-sig")
    assert load_settings().theme == "dark"


def test_settings_that_are_not_an_object_are_explained(home):
    (home / "settings.json").write_text("[]")
    with pytest.raises(ValueError, match="settings.json"):
        load_settings()


def test_saving_one_setting_keeps_the_others(home):
    save_settings(Settings(claude_billing="api"))
    threads = [threading.Thread(target=save_setting, args=a) for a in [("theme", "dark"), ("local_model", "x")] * 10]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert load_settings() == Settings(claude_billing="api", theme="dark", local_model="x")
    assert not list(home.glob("*.tmp"))
