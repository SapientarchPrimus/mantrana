import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from council.types import Reply

log = logging.getLogger("council")


class Ledger:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        try:
            self._create()
        except sqlite3.OperationalError as exc:
            log.warning("Usage can't be recorded: %s", exc)
        except sqlite3.DatabaseError:
            log.warning("%s was damaged, so it was set aside and usage starts again", path)
            os.replace(path, path.with_name(f"{path.name}.damaged"))
            self._create()

    def _create(self) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls ("
                "id INTEGER PRIMARY KEY, at TEXT NOT NULL, provider TEXT NOT NULL,"
                "model TEXT NOT NULL, ok INTEGER NOT NULL, input_tokens INTEGER NOT NULL,"
                "output_tokens INTEGER NOT NULL, seconds REAL NOT NULL, error TEXT)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def _add(self, *call) -> None:
        try:
            self._insert(*call)
        except sqlite3.Error as exc:
            log.warning("Usage wasn't recorded: %s", exc)

    def _insert(self, provider, model, ok, tokens_in, tokens_out, seconds, error) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO calls (at, provider, model, ok, input_tokens, output_tokens,"
                " seconds, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    datetime.now(timezone.utc).isoformat(),
                    provider, model, ok, tokens_in, tokens_out, seconds, error,
                ),
            )

    def record(self, reply: Reply) -> None:
        self._add(reply.provider, reply.model, 1, reply.input_tokens,
                  reply.output_tokens, reply.seconds, None)

    def record_failure(self, provider: str, model: str, kind: str) -> None:
        self._add(provider, model, 0, 0, 0, 0.0, kind)

    def totals(self) -> list[tuple[str, str, int, int, int, int]]:
        with closing(self._connect()) as db:
            return db.execute(
                "SELECT provider, model, SUM(ok), SUM(1 - ok), SUM(input_tokens),"
                " SUM(output_tokens) FROM calls GROUP BY provider, model"
                " ORDER BY provider, model"
            ).fetchall()

    def gemini_calls_today(self) -> dict[str, int]:
        midnight = datetime.now(ZoneInfo("America/Los_Angeles")).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        try:
            with closing(self._connect()) as db:
                return dict(db.execute(
                    "SELECT model, COUNT(*) FROM calls WHERE provider = 'gemini' AND ok = 1 AND at >= ?"
                    " GROUP BY model",
                    (midnight.astimezone(timezone.utc).isoformat(),),
                ).fetchall())
        except sqlite3.Error as exc:
            log.warning("Usage couldn't be read: %s", exc)
            return {}
