import asyncio
import socket
import subprocess
import sys
import threading
import types
import urllib.request

import pytest

from council import cli, server, window
from council.config import Settings
from council.engine import Engine
from council.ledger import Ledger
from council.store import Store


class Closed:
    def __init__(self):
        self.calls, self.done = [], False

    def __iadd__(self, call):
        self.calls.append(call)
        return self

    def is_set(self):
        return self.done

    def close(self):
        self.done = True
        for call in self.calls:
            call()


@pytest.fixture(autouse=True)
def port(monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as spare:
        number = spare.getsockname()[1]
    monkeypatch.setattr(window, "PORT", number)
    monkeypatch.setattr(server, "PORT", number)
    return number


@pytest.fixture
def said(monkeypatch):
    messages = []
    monkeypatch.setattr(window, "tell", messages.append)
    return messages


@pytest.fixture
def desktop(monkeypatch):
    seen = types.SimpleNamespace(shown=0, made=[], used=None)

    class Window:
        native = None

        def __init__(self):
            self.events = types.SimpleNamespace(closed=Closed(), loaded=Closed())

        def show(self):
            seen.shown += 1

    def create_window(title, url, **kw):
        seen.url, seen.options = url, kw
        seen.made.append(Window())
        return seen.made[-1]

    def start(func, **kw):
        func()
        seen.used()

    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(create_window=create_window, start=start))
    return seen


def test_window_opens_once_and_closes_the_server(desktop, said, port):
    def used():
        jar = urllib.request.HTTPCookieProcessor()
        with urllib.request.build_opener(urllib.request.ProxyHandler({}), jar).open(desktop.url) as page:
            assert '<div id="root">' in page.read().decode()
        assert window.open_window() == 0

    desktop.used = used
    assert window.open_window() == 0
    assert desktop.options["text_select"] is True
    assert (len(desktop.made), desktop.shown, said) == (1, 1, [])
    assert window.port_is_free(port)
    assert not [t for t in threading.enumerate() if "serve" in t.name]


def test_opening_again_while_it_closes_gives_a_new_window(desktop, said):
    def used():
        if len(desktop.made) == 1:
            desktop.made[0].events.closed.close()
            assert window.open_window() == 0

    desktop.used = used
    assert window.open_window() == 0
    assert (len(desktop.made), desktop.shown, said) == (2, 0, [])


def test_starts_without_a_terminal(home, port):
    code = (
        "import sys, types, unittest.mock; sys.stdout = sys.stderr = None\n"
        "from council import server, window\n"
        f"server.PORT = window.PORT = {port}\n"
        "sys.modules['webview'] = types.SimpleNamespace(\n"
        "    create_window=lambda *a, **k: unittest.mock.MagicMock(native=None), start=lambda *a, **k: None)\n"
        "from council.cli import main; raise SystemExit(main([]))"
    )
    assert subprocess.run([sys.executable, "-c", code], timeout=60).returncode == 0


@pytest.fixture
def other_program(port):
    listeners = []

    def run(answer):
        listener = socket.create_server(("127.0.0.1", port))
        listeners.append(listener)

        def serve():
            while True:
                try:
                    connection = listener.accept()[0]
                except OSError:
                    return
                with connection:
                    connection.settimeout(2)
                    try:
                        if connection.recv(4096):
                            connection.sendall(answer)
                    except OSError:
                        pass

        threading.Thread(target=serve, daemon=True).start()

    yield run
    for listener in listeners:
        listener.close()


@pytest.mark.parametrize("answer", [
    b"not http at all\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello",
    b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
])
def test_another_program_on_the_port_is_named(other_program, said, answer):
    other_program(answer)
    assert window.open_window() == 1
    assert "Another program is using port" in said[0]


def test_a_broken_settings_file_is_shown_in_a_box(home, desktop, said):
    (home / "settings.json").write_text("{oops")
    assert cli.main([]) == 1
    assert "settings.json is not valid JSON" in said[0]


def test_an_unusable_data_folder_is_shown_in_a_box(home, desktop, said, monkeypatch):
    (home / "file").write_text("x")
    monkeypatch.setenv("COUNCIL_HOME", str(home / "file" / "inside"))
    assert cli.main([]) == 1
    assert "couldn't open its window" in said[0]


def test_a_port_that_cannot_be_used_fails_at_once(home):
    with socket.create_server(("127.0.0.1", 0)) as taken:
        running = server.Running(Engine(Store(home / "c.db"), Ledger(home / "u.db"), Settings()))
        running.server.config.port = taken.getsockname()[1]
        thread = threading.Thread(target=lambda: asyncio.run(running.serve()), daemon=True)
        thread.start()
        assert running.ready.wait(10) and running.failed
        thread.join(5)


def test_shortcut_paths_survive_quotes():
    assert window.quoted("Adi\u2019s 'files'") == "'Adi\u2019\u2019s ''files'''"
