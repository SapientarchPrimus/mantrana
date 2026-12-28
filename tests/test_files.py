import io
import json

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from reportlab.pdfgen import canvas

from council.config import Settings
from council.connectors.claude import prompt_for
from council.connectors.ollama import OllamaConnector
from council.engine import Engine
from council.files import Unreadable, read_file
from council.history import budget_for, cost_of, with_files
from council.ledger import Ledger
from council.server import create_app
from council.store import Store
from council.types import ConnectorError, Message, Picture, Reply


def image(size=(40, 30), mode="RGB", form="PNG", **more):
    out = io.BytesIO()
    Image.new(mode, size, "red" if mode == "RGB" else (255, 0, 0, 0)).save(out, form, **more)
    return out.getvalue()


def pdf(pages, picture=False):
    out = io.BytesIO()
    page = canvas.Canvas(out)
    for text in pages:
        if picture:
            page.rect(50, 50, 200, 200, fill=1)
        page.drawString(50, 700, text)
        page.showPage()
    page.save()
    return out.getvalue()


def saved(thing):
    out = io.BytesIO()
    thing.save(out)
    return out.getvalue()


def test_reads_the_common_kinds():
    word = Document()
    word.add_paragraph("Dear ನಮಸ್ಕಾರ")
    table = word.add_table(1, 2)
    table.cell(0, 0).text, table.cell(0, 1).text = "left", "right"
    slides = Presentation()
    slides.slides.add_slide(slides.slide_layouts[0]).shapes.title.text = "Big title"
    book = Workbook()
    book.active.append(["name", 3, None])
    assert "Dear ನಮಸ್ಕಾರ" in (got := read_file("a.docx", saved(word)).text) and "left | right" in got
    assert "[Slide 1]\nBig title" in read_file("a.pptx", saved(slides)).text
    assert "name,3" in read_file("a.xlsx", saved(book)).text
    long = "A sentence long enough to count as real text."
    assert f"[Page 2]\n{long}" in read_file("a.pdf", pdf([long, long])).text
    assert read_file("C:\\x\\a.py", b"print(1)\r\n") .name == "a.py"
    assert read_file("n.txt", "é".encode("utf-16")).text == "é"
    assert read_file("n.txt", "caf\xe9".encode("cp1252")).text == "café"


def test_a_scanned_pdf_becomes_pictures():
    got = read_file("scan.pdf", pdf([""] * 10, picture=True))
    assert got.kind == "picture" and len(got.pictures) == 8 and "8 of its 10" in got.note


def test_photos_are_shrunk_turned_and_stripped():
    tilted = Image.Exif()
    tilted[0x0112], tilted[0x010E] = 6, "secret place"
    got = read_file("p.jpg", image((4000, 2000), form="JPEG", exif=tilted)).pictures[0]
    seen = Image.open(io.BytesIO(got.data))
    assert seen.size == (784, 1568) and b"secret place" not in got.data
    clear = Image.open(io.BytesIO(read_file("c.png", image(mode="RGBA")).pictures[0].data)).convert("RGB")
    assert min(clear.getpixel((0, 0))) > 240


@pytest.mark.parametrize("name,data,words", [
    ("a.txt", b"", "empty"), ("a.txt", b"  \n", "no text"), ("a.exe", bytes(range(256)) * 9, "can't read .exe"),
    ("a.doc", b"\xd0\xcf\x11", "Save it as .docx"), ("a.zip", b"PK\x03\x04junk", "damaged"),
    ("a.pdf", b"%PDF-1.4 nope", "couldn't be opened"), ("a.heic", b"\0\0\0\x18ftypheic" + b"0" * 50, "JPG or PNG"),
    ("a.png", image()[:60], "couldn't be read"),
])
def test_unreadable_files_say_why(name, data, words):
    with pytest.raises(Unreadable, match=words):
        read_file(name, data)


def test_files_are_shared_out_to_fit_a_small_model():
    budget = budget_for("local", 8192)
    ask = Message("user", "Compare", files=(("long.txt", "word " * 50_000), ("short.txt", "tiny")))
    (got,), notes = with_files([ask], budget)
    assert cost_of(got) < budget and "tiny" in got.text and got.text.endswith("Compare")
    assert len(notes) == 1 and "long.txt" in notes[0]


async def test_claude_gets_picture_blocks():
    prompt = prompt_for([Message("user", "What?", (Picture("p.png", "image/png", b"abc"),))])
    (sent,) = [m async for m in prompt]
    assert sent["message"]["content"][1]["source"] == {"type": "base64", "media_type": "image/png", "data": "YWJj"}
    assert prompt_for([Message("user", "plain")]) == "plain"


class Ollama:
    def __init__(self, sees):
        self.sees, self.chats = sees, []

    def handler(self, request):
        import httpx

        body = json.loads(request.content or b"{}")
        if request.url.path == "/api/show":
            name = body["model"]
            return httpx.Response(200, json={"capabilities": ["completion"] + ["vision"] * (name in self.sees)}
                                  | ({"remote_host": "x"} if "cloud" in name else {}))
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [
                {"name": n, "size": s} for n, s in (("qwen3:14b", 9e9), ("big-cloud", 1), ("huge:32b", 20e9), ("gemma4:12b", 8e9))
            ]})
        self.chats.append(body)
        return httpx.Response(200, json={"message": {"content": "seen"}, "done": True})

    def connector(self):
        import httpx

        made = OllamaConnector()
        made._client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(self.handler), base_url="http://127.0.0.1")
        return made


PHOTO = (Picture("p.png", "image/png", b"abc"),)


async def test_a_local_model_that_cannot_see_hands_over_to_one_that_can():
    ollama = Ollama({"gemma4:12b", "huge:32b", "big-cloud"})
    reply = [r async for r in ollama.connector().stream([Message("user", "?", PHOTO)], "qwen3:14b")][-1]
    assert isinstance(reply, Reply) and reply.model == "gemma4:12b" and "can't see pictures" in reply.warning
    assert ollama.chats[0]["model"] == "gemma4:12b" and ollama.chats[0]["messages"][0]["images"] == ["YWJj"]
    with pytest.raises(ConnectorError, match="ollama pull"):
        [r async for r in Ollama({"big-cloud"}).connector().stream([Message("user", "?", PHOTO)], "qwen3:14b")]


async def test_an_earlier_picture_does_not_change_the_local_model():
    ollama = Ollama({"gemma4:12b"})
    talk = [Message("user", "?", PHOTO), Message("assistant", "a cat"), Message("user", "thanks")]
    reply = [r async for r in ollama.connector().stream(talk, "qwen3:14b")][-1]
    assert reply.model == "qwen3:14b" and "images" not in ollama.chats[0]["messages"][0]


class Listener:
    heard: list = []

    def __init__(self, seat):
        self.provider = seat

    async def stream(self, messages, model, system=None):
        Listener.heard.append((self.provider, messages))
        yield Reply(self.provider, model, f"{self.provider} answer")


@pytest.fixture
def app(home):
    Listener.heard = []
    engine = Engine(Store(home / "council.db"), Ledger(home / "usage.db"), Settings(), lambda _, seat: Listener(seat), (0.0,))
    with TestClient(create_app(engine, "t", 80), base_url="http://127.0.0.1:80", headers={"host": "127.0.0.1:80"}) as client:
        client.cookies.set("council_session", "t")
        yield client, engine


def settle(client, chat):
    for _ in range(200):
        thread = client.get(f"/api/chats/{chat}").json()
        rows = [a for q in thread["questions"] for a in (*q["answers"], *q["notes"], *([q["verdict"]] if q["verdict"] else []))]
        if rows and all(a["status"] != "running" for a in rows):
            return thread
        __import__("time").sleep(0.02)
    raise AssertionError("still running")


def test_files_reach_every_model_follow_ups_and_the_group(app):
    client, _ = app
    photo = client.post("/api/files?name=cat.png", content=image()).json()
    notes = client.post("/api/files?name=n.txt", content=b"the secret is 42").json()
    chat = client.post("/api/chats", json={"seats": ["claude", "gemini"]}).json()["id"]
    asked = client.post(f"/api/chats/{chat}/questions", json={"text": "", "seats": ["claude", "gemini"], "files": [photo["id"], notes["id"]]})
    question = asked.json()["questions"][0]
    assert question["text"] == "What's in these?" and [f["name"] for f in question["files"]] == ["cat.png", "n.txt"]
    settle(client, chat)
    for _, messages in Listener.heard:
        assert "the secret is 42" in messages[-1].text and messages[-1].pictures[0].name == "cat.png"
    Listener.heard = []
    client.post(f"/api/questions/{question['id']}/confer", json={"judge": "claude"})
    settle(client, chat)
    assert len(Listener.heard) == 2 and all("42" in m[-1].text and m[-1].pictures for _, m in Listener.heard)
    Listener.heard = []
    client.post(f"/api/chats/{chat}/questions", json={"text": "and?", "seats": ["gemini"]})
    settle(client, chat)
    first = Listener.heard[0][1][0]
    assert "42" in first.text and first.pictures
    assert client.get(f"/api/files/{photo['id']}/picture").headers["content-type"] == "image/png"
    client.delete(f"/api/chats/{chat}")
    assert client.get(f"/api/files/{photo['id']}/picture").status_code == 404


def test_attachments_cannot_be_reused_or_stolen(app):
    client, _ = app
    file = client.post("/api/files?name=n.txt", content=b"hi").json()["id"]
    chat = client.post("/api/chats", json={"seats": ["local"]}).json()["id"]
    ask = {"text": "x", "seats": ["local"], "files": [file]}
    assert client.post(f"/api/chats/{chat}/questions", json=ask).status_code == 200
    settle(client, chat)
    assert client.post(f"/api/chats/{chat}/questions", json=ask).status_code == 409
    client.delete(f"/api/files/{file}")
    assert client.get(f"/api/chats/{chat}").json()["questions"][0]["files"]
    assert client.post("/api/files?name=a.exe", content=bytes(range(256)) * 9).status_code == 422
    assert client.post("/api/files?name=big", content=b"a" * (25 * 1024 * 1024 + 1)).status_code == 413


@pytest.mark.parametrize("module, name, data", [
    ("PIL", "image.png", b"\x89PNG\r\n\x1a\n"),
    ("pypdfium2", "notes.pdf", b"%PDF-1.7"),
])
def test_a_missing_reader_points_to_setup_and_does_not_blame_the_file(monkeypatch, module, name, data):
    import sys

    monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(Unreadable, match="setup.cmd") as error:
        read_file(name, data)
    assert "damaged" not in str(error.value)
