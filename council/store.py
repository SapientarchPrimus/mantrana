import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from council.confer import named
from council.types import Message, Picture, Reply, clean

SCHEMA = [
    """
    CREATE TABLE chats (
      id INTEGER PRIMARY KEY, title TEXT NOT NULL, local_only INTEGER NOT NULL,
      seat TEXT NOT NULL, claude_model TEXT NOT NULL, gemini_model TEXT NOT NULL,
      local_model TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL
    );
    CREATE TABLE questions (
      id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
      text TEXT NOT NULL, created TEXT NOT NULL
    );
    CREATE TABLE answers (
      id INTEGER PRIMARY KEY, question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
      seat TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
      error TEXT, error_kind TEXT, warning TEXT, left_out INTEGER NOT NULL DEFAULT 0,
      input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
      seconds REAL NOT NULL DEFAULT 0, created TEXT NOT NULL
    );
    CREATE INDEX questions_by_chat ON questions(chat_id);
    CREATE INDEX answers_by_question ON answers(question_id);
    """,
    """
    ALTER TABLE questions ADD COLUMN side_by_side INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE questions ADD COLUMN chosen INTEGER;
    DELETE FROM chats WHERE id NOT IN (SELECT chat_id FROM questions);
    """,
    """
    ALTER TABLE answers ADD COLUMN role TEXT NOT NULL DEFAULT 'answer';
    ALTER TABLE answers ADD COLUMN letters TEXT NOT NULL DEFAULT '';
    """,
    """
    CREATE TABLE files (
      id INTEGER PRIMARY KEY, question_id INTEGER REFERENCES questions(id) ON DELETE CASCADE,
      name TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, note TEXT NOT NULL, created TEXT NOT NULL
    );
    CREATE TABLE pictures (
      id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
      name TEXT NOT NULL, mime TEXT NOT NULL, data BLOB NOT NULL
    );
    CREATE INDEX files_by_question ON files(question_id);
    CREATE INDEX pictures_by_file ON pictures(file_id);
    """,
]
PREFERENCE = ("claude", "gemini", "local")
CHAT_FIELDS = {"title", "seats", "claude_model", "gemini_model", "local_model"}


def seats_of(stored: str) -> list[str]:
    return list(PREFERENCE) if stored == "all" else [s for s in PREFERENCE if s in stored.split(",")] or ["local"]


def with_seats(row: sqlite3.Row) -> dict:
    chat = dict(row)
    return chat | {"seats": seats_of(chat.pop("seat"))}


def carried(question: dict) -> dict | None:
    good = [a for a in question["answers"] if a["status"] == "done"]
    verdict = question.get("verdict")
    for answer in [*good, *([verdict] if verdict and verdict["status"] == "done" else [])]:
        if answer["id"] == question["chosen"]:
            return answer
    if question["side_by_side"]:
        good.sort(key=lambda a: (PREFERENCE.index(a["seat"]), a["id"]))
        return good[0] if good else None
    return good[-1] if good else None


def readable(row: sqlite3.Row) -> dict:
    answer = dict(row)
    if order := answer.pop("letters"):
        answer["text"] = named(answer["text"], order.split(","))
    return answer


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        try:
            self._upgrade()
        except sqlite3.OperationalError as exc:
            raise ValueError(f"{path}, where your chats are saved, can't be used right now: {exc}.") from exc
        except sqlite3.DatabaseError as exc:
            raise ValueError(
                f"{path}, where your chats are saved, is damaged. Move it to another folder to start with no chats."
            ) from exc

    def _upgrade(self) -> None:
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(SCHEMA):
                raise ValueError(f"{self.path} was made by a newer version of Mantrana.")
            for number, script in enumerate(SCHEMA[version:], version + 1):
                db.executescript(f"BEGIN; {script} PRAGMA user_version = {number}; COMMIT;")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def mark_interrupted(self, answer_id: int | None = None) -> int:
        with self._db() as db:
            return db.execute(
                "UPDATE answers SET status = 'interrupted' WHERE status = 'running' AND (?1 IS NULL OR id = ?1)",
                (answer_id,),
            ).rowcount

    def create_chat(self, local_only: bool, models: dict[str, str], seats: list[str]) -> int:
        with self._db() as db:
            return db.execute(
                "INSERT INTO chats (title, local_only, seat, claude_model, gemini_model, local_model,"
                " created, updated) VALUES ('New chat', ?, ?, ?, ?, ?, ?, ?)",
                (local_only, ",".join(seats), models["claude"], models["gemini"], models["local"], now(), now()),
            ).lastrowid

    def chats(self) -> list[dict]:
        with self._db() as db:
            return [with_seats(r) for r in db.execute("SELECT * FROM chats ORDER BY updated DESC, id DESC")]

    def chat(self, chat_id: int) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
            return with_seats(row) if row else None

    def update_chat(self, chat_id: int, **changes) -> None:
        if not changes.keys() <= CHAT_FIELDS:
            raise ValueError(f"Can't change {changes.keys() - CHAT_FIELDS}")
        if "seats" in changes:
            changes["seat"] = ",".join(changes.pop("seats"))
        if changes:
            columns = ", ".join(f"{name} = ?" for name in changes)
            with self._db() as db:
                db.execute(f"UPDATE chats SET {columns} WHERE id = ?", (*changes.values(), chat_id))

    def delete_chat(self, chat_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM chats WHERE id = ?", (chat_id,))

    def thread(self, chat_id: int) -> list[dict]:
        with self._db() as db:
            db.execute("BEGIN")
            questions = [
                dict(r) | {"answers": [], "notes": [], "verdict": None, "files": []}
                for r in db.execute("SELECT * FROM questions WHERE chat_id = ? ORDER BY id", (chat_id,))
            ]
            by_id = {q["id"]: q for q in questions}
            for row in db.execute(
                "SELECT a.* FROM answers a JOIN questions q ON q.id = a.question_id"
                " WHERE q.chat_id = ? ORDER BY a.id",
                (chat_id,),
            ):
                question, answer = by_id[row["question_id"]], readable(row)
                if answer["role"] == "verdict":
                    question["verdict"], question["notes"] = answer, []
                else:
                    question["notes" if answer["role"] == "note" else "answers"].append(answer)
            for row in db.execute(
                "SELECT f.id, f.question_id, f.name, f.kind, f.note FROM files f JOIN questions q"
                " ON q.id = f.question_id WHERE q.chat_id = ? ORDER BY f.id", (chat_id,),
            ):
                by_id[row["question_id"]]["files"].append(dict(row))
            for question in questions:
                question["carried"] = (carried(question) or {}).get("id")
            return questions

    def add_question(self, chat_id: int, text: str, side_by_side: bool = False, files: list[int] = ()) -> int:
        with self._db() as db:
            first = not db.execute("SELECT 1 FROM questions WHERE chat_id = ?", (chat_id,)).fetchone()
            question = db.execute(
                "INSERT INTO questions (chat_id, text, side_by_side, created) VALUES (?, ?, ?, ?)",
                (chat_id, text, side_by_side, now()),
            ).lastrowid
            if first:
                line = " ".join("".join(c if c.isprintable() or c in "\u200c\u200d" else " " for c in text).split())
                title = line if len(line) <= 60 else line[:57].rstrip() + "..."
                db.execute("UPDATE chats SET title = ? WHERE id = ? AND title = 'New chat'", (title or "New chat", chat_id))
            db.execute("UPDATE chats SET updated = ? WHERE id = ?", (now(), chat_id))
            for file_id in files:
                db.execute("UPDATE files SET question_id = ? WHERE id = ? AND question_id IS NULL", (question, file_id))
            return question

    def add_file(self, loaded) -> dict:
        with self._db() as db:
            file_id = db.execute(
                "INSERT INTO files (name, kind, text, note, created) VALUES (?, ?, ?, ?, ?)",
                (loaded.name, loaded.kind, loaded.text, loaded.note, now()),
            ).lastrowid
            db.executemany(
                "INSERT INTO pictures (file_id, name, mime, data) VALUES (?, ?, ?, ?)",
                [(file_id, p.name, p.mime, p.data) for p in loaded.pictures],
            )
            return {"id": file_id, "name": loaded.name, "kind": loaded.kind, "note": loaded.note}

    def waiting_files(self, file_ids: list[int]) -> bool:
        with self._db() as db:
            return all(
                db.execute("SELECT 1 FROM files WHERE id = ? AND question_id IS NULL", (i,)).fetchone() for i in file_ids
            )

    def drop_file(self, file_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM files WHERE id = ? AND question_id IS NULL", (file_id,))

    def drop_unsent_files(self) -> None:
        with self._db() as db:
            db.execute("DELETE FROM files WHERE question_id IS NULL")

    def picture_of(self, file_id: int) -> tuple[str, bytes] | None:
        with self._db() as db:
            row = db.execute("SELECT mime, data FROM pictures WHERE file_id = ? ORDER BY id LIMIT 1", (file_id,)).fetchone()
            return (row["mime"], row["data"]) if row else None

    def _asked(self, question: dict) -> Message:
        if not question["files"]:
            return Message("user", question["text"])
        with self._db() as db:
            ids = [f["id"] for f in question["files"]]
            texts = [db.execute("SELECT name, text FROM files WHERE id = ?", (i,)).fetchone() for i in ids]
            pictures = [
                Picture(r["name"], r["mime"], r["data"]) for i in ids
                for r in db.execute("SELECT name, mime, data FROM pictures WHERE file_id = ? ORDER BY id", (i,))
            ]
        return Message("user", question["text"], tuple(pictures), tuple((t["name"], t["text"]) for t in texts if t["text"]))

    def question_chat(self, question_id: int) -> int | None:
        with self._db() as db:
            row = db.execute("SELECT chat_id FROM questions WHERE id = ?", (question_id,)).fetchone()
            return row[0] if row else None

    def messages_up_to(self, question_id: int) -> list[Message]:
        chat_id = self.question_chat(question_id)
        messages: list[Message] = []
        for question in self.thread(chat_id):
            if question["id"] == question_id:
                messages.append(self._asked(question))
                break
            if answer := carried(question):
                messages += [self._asked(question), Message("assistant", answer["text"])]
        return messages

    def choose(self, question_id: int, answer_id: int) -> bool:
        with self._db() as db:
            return db.execute(
                "UPDATE questions SET chosen = ? WHERE id = ? AND EXISTS (SELECT 1 FROM answers"
                " WHERE id = ? AND question_id = ? AND status = 'done' AND role != 'note')",
                (answer_id, question_id, answer_id, question_id),
            ).rowcount == 1

    def add_answer(self, question_id: int, seat: str, model: str, role: str = "answer", letters: str = "") -> int:
        with self._db() as db:
            return db.execute(
                "INSERT INTO answers (question_id, seat, model, status, created, role, letters)"
                " VALUES (?, ?, ?, 'running', ?, ?, ?)",
                (question_id, seat, model, now(), role, letters),
            ).lastrowid

    def answer(self, answer_id: int) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM answers WHERE id = ?", (answer_id,)).fetchone()
            return readable(row) if row else None

    def finished_texts(self, answer_ids: list[int]) -> dict[str, str]:
        with self._db() as db:
            rows = [db.execute("SELECT seat, text FROM answers WHERE id = ? AND status = 'done'", (i,)).fetchone()
                    for i in answer_ids]
            return {row["seat"]: row["text"] for row in rows if row and row["text"].strip()}

    def last_decider(self) -> str | None:
        with self._db() as db:
            row = db.execute(
                "SELECT seat FROM answers WHERE role = 'verdict' AND status = 'done' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return row[0] if row else None

    def running_in(self, chat_id: int) -> list[int]:
        with self._db() as db:
            return [r[0] for r in db.execute(
                "SELECT a.id FROM answers a JOIN questions q ON q.id = a.question_id"
                " WHERE q.chat_id = ? AND a.status = 'running'", (chat_id,))]

    def save_text(self, answer_id: int, text: str) -> None:
        with self._db() as db:
            db.execute("UPDATE answers SET text = ? WHERE id = ?", (clean(text), answer_id))

    def set_left_out(self, answer_id: int, count: int) -> None:
        with self._db() as db:
            db.execute("UPDATE answers SET left_out = ? WHERE id = ?", (count, answer_id))

    def finish(self, answer_id: int, reply: Reply) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE answers SET status = 'done', text = ?, model = ?, warning = ?, input_tokens = ?,"
                " output_tokens = ?, seconds = ? WHERE id = ?",
                (clean(reply.text), reply.model, reply.warning, reply.input_tokens, reply.output_tokens,
                 reply.seconds, answer_id),
            )
            db.execute(
                "UPDATE questions SET chosen = ?1 WHERE id = (SELECT question_id FROM answers WHERE id = ?1 AND role = 'verdict')",
                (answer_id,),
            )

    def end(self, answer_id: int, status: str, text: str, error: str | None = None, kind: str | None = None) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE answers SET status = ?, text = ?, error = ?, error_kind = ? WHERE id = ?",
                (status, clean(text), clean(error) if error else error, kind, answer_id),
            )
