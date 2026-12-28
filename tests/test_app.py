import asyncio

import pytest

from council import cli
from council.config import Settings, load_settings, save_settings
from council.ledger import Ledger
from council.runner import ask_one
from council.types import ConnectorError, Reply


class Fake:
    def __init__(self, provider, *outcomes):
        self.provider, self.outcomes = provider, list(outcomes)

    async def stream(self, messages, model, system=None):
        outcome = self.outcomes.pop(0)
        if outcome == "hang":
            await asyncio.sleep(60)
        if isinstance(outcome, Exception):
            raise outcome
        yield Reply(self.provider, model, outcome, 1, 2)


async def test_retries_a_temporary_failure_once(home):
    ledger = Ledger(home / "u.db")
    fake = Fake("local", ConnectorError("temporary", "x"), "fine")
    assert (await ask_one(fake, "q", "m", ledger, waits=(0, 0))).text == "fine"
    assert ledger.totals() == [("local", "m", 1, 1, 1, 2)]


async def test_never_retries_a_limit(home):
    fake = Fake("gemini", ConnectorError("limit", "x"), "unused")
    assert (await ask_one(fake, "q", "m", Ledger(home / "u.db"))).kind == "limit"
    assert fake.outcomes == ["unused"]


async def test_timeout(home):
    outcome = await ask_one(Fake("local", "hang", "hang"), "q", "m", Ledger(home / "u.db"), 0.05)
    assert outcome.kind == "timeout"


def test_one_failure_does_not_hide_the_others(monkeypatch, capsys):
    monkeypatch.setattr(cli, "build", lambda s, seats: {
        "claude": Fake("claude", "from claude"),
        "gemini": Fake("gemini", ConnectorError("limit", "no allowance")),
        "local": Fake("local", "from qwen")})
    assert cli.main(["ask", "hi", "--claude", "claude-opus-5-6"]) == 1
    out = capsys.readouterr().out
    for expected in ("from claude", "from qwen", "no allowance", "claude-opus-5-6", "2 of 3 models answered"):
        assert expected in out
    assert load_settings().claude_model == "claude-sonnet-5-6"


def test_use_saves_choices():
    assert cli.main(["use", "--gemini", "gemini-3.8-flash", "--gemini-tier", "paid"]) == 0
    assert (load_settings().gemini_model, load_settings().gemini_tier) == ("gemini-3.8-flash", "paid")


def test_broken_settings_file_is_explained(home, capsys):
    save_settings(Settings())
    (home / "settings.json").write_text("{oops")
    assert cli.main(["use"]) == 1
    assert "not valid JSON" in capsys.readouterr().out
