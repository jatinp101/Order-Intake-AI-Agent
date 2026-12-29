"""Remember every document, where it got to, and who decided what (SQLite).

    ready     cleared, but not in the ERP yet (sent on the next run if the ERP was down)
    sent      in the ERP
    review    waiting for a person
    rejected  a person decided not to enter it
"""
import sqlite3
from dataclasses import dataclass

from .models import IntakeResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY, sha256 TEXT UNIQUE, file TEXT, status TEXT, result TEXT, erp_id INTEGER);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, document_id INTEGER REFERENCES documents (id),
    at TEXT DEFAULT CURRENT_TIMESTAMP, actor TEXT, event TEXT);
"""


@dataclass
class Document:
    id: int
    file: str
    status: str
    result: IntakeResult
    erp_id: int | None


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def _load(self, where: str, value) -> list[Document]:
        rows = self.db.execute(
            f"SELECT id, file, status, result, erp_id FROM documents WHERE {where} = ? ORDER BY id", (value,))
        return [Document(i, f, s, IntakeResult.model_validate_json(r), e) for i, f, s, r, e in rows]

    def get(self, doc_id: int) -> Document | None:
        return next(iter(self._load("id", doc_id)), None)

    def by_hash(self, sha256: str) -> Document | None:
        return next(iter(self._load("sha256", sha256)), None)

    def with_status(self, status: str) -> list[Document]:
        return self._load("status", status)

    def add(self, sha256: str, file: str, result: IntakeResult) -> Document:
        """Store a processed document. A document seen before (a retry) is replaced."""
        status = "ready" if result.status == "auto" else "review"
        with self.db:
            self.db.execute(
                """INSERT INTO documents (sha256, file, status, result) VALUES (?, ?, ?, ?)
                   ON CONFLICT (sha256) DO UPDATE SET status = excluded.status, result = excluded.result""",
                (sha256, file, status, result.model_dump_json()))
            doc = self.by_hash(sha256)
            self._log(doc.id, "system", "; ".join([f"processed: {status}", *result.reasons]))
        return doc

    def save(self, doc: Document, actor: str, event: str) -> None:
        with self.db:
            self.db.execute("UPDATE documents SET status = ?, result = ?, erp_id = ? WHERE id = ?",
                            (doc.status, doc.result.model_dump_json(), doc.erp_id, doc.id))
            self._log(doc.id, actor, event)

    def _log(self, doc_id: int, actor: str, event: str) -> None:
        self.db.execute("INSERT INTO events (document_id, actor, event) VALUES (?, ?, ?)", (doc_id, actor, event))

    def history(self, doc_id: int) -> list[tuple[str, str, str]]:
        return self.db.execute(
            "SELECT at, actor, event FROM events WHERE document_id = ? ORDER BY id", (doc_id,)).fetchall()
