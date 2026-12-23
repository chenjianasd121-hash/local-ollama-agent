import json
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from time import time_ns

from chat_documents import DocumentFile


def default_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "LocalOllamaAssistant"


@dataclass
class Conversation:
    title: str = ""
    history: list[dict] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)
    revision: int = 0
    model: str = ""
    last_input: list | None = None
    last_reply: dict = field(default_factory=dict)

    def transcript(self) -> dict:
        return {"title": self.title, "entries": self.entries, "revision": self.revision}


class ConversationStore:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "conversations.sqlite3"
        with closing(self.connect()) as db, db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    profile TEXT NOT NULL,
                    session TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    PRIMARY KEY (profile, session)
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS conversation_documents (
                    profile TEXT NOT NULL, session TEXT NOT NULL, id TEXT NOT NULL,
                    filename TEXT NOT NULL, format TEXT NOT NULL, content BLOB NOT NULL,
                    PRIMARY KEY (profile, session, id),
                    FOREIGN KEY (profile, session) REFERENCES conversations(profile, session) ON DELETE CASCADE
                )
                """
            )

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def list_for(self, profile: str) -> list[dict]:
        with closing(self.connect()) as db:
            records = db.execute(
                "SELECT session, title, revision FROM conversations WHERE profile = ? ORDER BY updated_at DESC",
                (profile,),
            ).fetchall()
        return [{"id": session, "title": title, "revision": revision} for session, title, revision in records]

    def load(self, profile: str, session: str) -> Conversation | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT content FROM conversations WHERE profile = ? AND session = ?", (profile, session)
            ).fetchone()
        return Conversation(**json.loads(row[0])) if row is not None else None

    def save(self, profile: str, session: str, expected: int, conversation: Conversation, *, documents=()) -> bool:
        values = (
            conversation.revision,
            conversation.title,
            time_ns(),
            json.dumps(asdict(conversation), ensure_ascii=False),
            profile,
            session,
        )
        with closing(self.connect()) as db, db:
            if expected == 0:
                result = db.execute(
                    """INSERT OR IGNORE INTO conversations
                    (revision, title, updated_at, content, profile, session) VALUES (?, ?, ?, ?, ?, ?)""",
                    values,
                )
            else:
                result = db.execute(
                    """UPDATE conversations SET revision = ?, title = ?, updated_at = ?, content = ?
                    WHERE profile = ? AND session = ? AND revision = ?""",
                    (*values, expected),
                )
            if result.rowcount != 1:
                return False
            if documents:
                db.executemany(
                    "INSERT INTO conversation_documents (profile, session, id, filename, format, content) VALUES (?, ?, ?, ?, ?, ?)",
                    [(profile, session, item.id, item.filename, item.format, item.content) for item in documents],
                )
            return True

    def get_document(self, profile: str, session: str, ident: str) -> DocumentFile | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT id, filename, format, content FROM conversation_documents WHERE profile = ? AND session = ? AND id = ?",
                (profile, session, ident),
            ).fetchone()
        return DocumentFile(*row) if row is not None else None

    def delete(self, profile: str, session: str) -> None:
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM conversations WHERE profile = ? AND session = ?", (profile, session))
