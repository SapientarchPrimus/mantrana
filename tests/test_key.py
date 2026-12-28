import pytest

from council import cli
from council.types import ConnectorError

KEY = "AbCd-efgh_1234567890-ijklmnop"


@pytest.fixture
def vault(monkeypatch):
    saved = {}
    monkeypatch.setattr(cli.keys, "set_key", saved.__setitem__)
    monkeypatch.setattr(cli.keys, "get_key", saved.get)
    return saved


def setup(monkeypatch, typed="", clipboard="", error=None):
    async def list_models(self):
        if error:
            raise error
        return ["gemini-4-hydrogen"]

    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: typed)
    monkeypatch.setattr(cli, "read_clipboard", lambda: clipboard)
    monkeypatch.setattr(cli.GeminiConnector, "list_models", list_models)


@pytest.mark.parametrize("typed,clipboard", [
    (KEY, ""), ("", KEY + "\r\n"), ("\x16", KEY), ("\x16" + KEY, "other"),
])
def test_key_arrives_however_it_is_pasted(monkeypatch, vault, capsys, typed, clipboard):
    setup(monkeypatch, typed, clipboard)
    assert cli.main(["key"]) == 0
    assert vault == {"gemini": KEY}
    assert KEY not in capsys.readouterr().out


@pytest.mark.parametrize("clipboard", ["", "short", "this is a sentence I copied by mistake"])
def test_wrong_clipboard_is_not_saved(monkeypatch, vault, clipboard):
    setup(monkeypatch, clipboard=clipboard)
    assert cli.main(["key"]) == 1
    assert vault == {}


def test_rejected_key_is_not_saved(monkeypatch, vault):
    setup(monkeypatch, KEY, error=ConnectorError("signin", "no"))
    assert cli.main(["key"]) == 1
    assert vault == {}


def test_offline_key_is_saved_untested(monkeypatch, vault):
    setup(monkeypatch, KEY, error=ConnectorError("temporary", "offline"))
    assert cli.main(["key"]) == 0
    assert vault == {"gemini": KEY}
