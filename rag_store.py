"""SQLite persistence for versioned local libraries and their search index."""

import sqlite3
from contextlib import closing, contextmanager
from hashlib import sha256
from time import time
from uuid import uuid4


LEASE_SECONDS = 100
MAX_LIBRARY_DOCUMENTS = 200
MAX_PROFILE_BYTES = 256 * 1024 * 1024
MAX_SEARCH_CHUNKS = 6000
ACTIVE = "l.profile=? AND l.archived=0 AND d.state='ready' AND c.version=d.version"
JOIN = "JOIN documents d ON d.id=c.document_id JOIN libraries l ON l.id=d.library_id"

SCHEMA = """
CREATE TABLE libraries (
    id TEXT PRIMARY KEY, profile TEXT NOT NULL, name TEXT NOT NULL COLLATE NOCASE,
    description TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
    updated REAL NOT NULL, UNIQUE(profile, name)
);
CREATE TABLE documents (
    id TEXT PRIMARY KEY, library_id TEXT NOT NULL REFERENCES libraries(id),
    name TEXT NOT NULL, kind TEXT NOT NULL, version INTEGER NOT NULL,
    digest TEXT NOT NULL, size INTEGER NOT NULL, state TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '', done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0, reused INTEGER NOT NULL DEFAULT 0,
    token TEXT, lease REAL NOT NULL DEFAULT 0, updated REAL NOT NULL,
    UNIQUE(library_id, digest)
);
CREATE TABLE document_versions (
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version INTEGER NOT NULL, data BLOB NOT NULL,
    PRIMARY KEY (document_id, version)
);
CREATE TABLE document_tags (
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    name TEXT NOT NULL, PRIMARY KEY(document_id, name)
);
CREATE TABLE chunks (
    id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version INTEGER NOT NULL, location TEXT NOT NULL, text TEXT NOT NULL,
    embedding BLOB NOT NULL, model_key TEXT NOT NULL
);
CREATE INDEX chunks_by_document ON chunks(document_id, version);
CREATE VIRTUAL TABLE chunk_fts USING fts5(chunk_id UNINDEXED, terms);
"""


class RagError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def missing():
    return RagError("not_found", "没有找到该项目，或当前浏览器无权访问。", 404)


class RagStore:
    def __init__(self, directory):
        self.path = directory / "platform.sqlite3"
        with self.write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.strip().split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise RagError("schema", "当前应用无法读取该知识库数据库版本。", 503)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    @contextmanager
    def write(self):
        with self.connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def list_libraries(self, profile):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT l.id,l.name,l.description,l.archived,l.updated,count(d.id) AS document_count "
                "FROM libraries l LEFT JOIN documents d ON d.library_id=l.id WHERE l.profile=? "
                "GROUP BY l.id ORDER BY l.updated DESC", (profile,)
            )]

    def library(self, db, profile, library_id, *, active=False):
        row = db.execute("SELECT * FROM libraries WHERE profile=? AND id=?", (profile, library_id)).fetchone()
        if row is None:
            raise missing()
        if active and row["archived"]:
            raise RagError("archived", "请先恢复已归档的知识库。", 409)
        return row

    def create_library(self, profile, name, description):
        try:
            with self.write() as db:
                if db.execute("SELECT count(*) FROM libraries WHERE profile=?", (profile,)).fetchone()[0] >= 50:
                    raise RagError("limit", "知识库数量已达上限。", 409)
                ident = str(uuid4())
                db.execute("INSERT INTO libraries(id,profile,name,description,updated) VALUES (?,?,?,?,?)",
                           (ident, profile, name, description, time()))
                return dict(self.library(db, profile, ident))
        except sqlite3.IntegrityError as error:
            raise RagError("library_exists", "已有同名知识库。", 409) from error

    def update_library(self, profile, ident, changes):
        try:
            with self.write() as db:
                old = dict(self.library(db, profile, ident))
                old.update(changes)
                db.execute("UPDATE libraries SET name=?,description=?,archived=?,updated=? WHERE id=?",
                           (old["name"], old["description"], old["archived"], time(), ident))
                return dict(self.library(db, profile, ident))
        except sqlite3.IntegrityError as error:
            raise RagError("library_exists", "已有同名知识库。", 409) from error

    def document(self, db, profile, ident, *, active=False):
        row = db.execute(
            "SELECT d.*, l.archived FROM documents d JOIN libraries l ON l.id=d.library_id "
            "WHERE l.profile=? AND d.id=?", (profile, ident)
        ).fetchone()
        if row is None:
            raise missing()
        if active and row["archived"]:
            raise RagError("archived", "请先恢复已归档的知识库。", 409)
        return row

    @staticmethod
    def document_info(db, row):
        fields = ("id", "library_id", "name", "kind", "version", "size", "state", "error", "done",
                  "total", "reused", "updated")
        tags = [item[0] for item in db.execute(
            "SELECT name FROM document_tags WHERE document_id=? ORDER BY name", (row["id"],)
        )]
        return {**{field: row[field] for field in fields}, "tags": tags}

    def list_documents(self, profile, library_id):
        with self.connect() as db:
            self.library(db, profile, library_id)
            return [self.document_info(db, row) for row in db.execute(
                "SELECT * FROM documents WHERE library_id=? ORDER BY updated DESC", (library_id,)
            )]

    def set_tags(self, db, ident, tags):
        db.execute("DELETE FROM document_tags WHERE document_id=?", (ident,))
        db.executemany("INSERT INTO document_tags VALUES (?,?)", ((ident, tag) for tag in tags))

    def update_tags(self, profile, ident, tags):
        with self.write() as db:
            row = self.document(db, profile, ident, active=True)
            self.set_tags(db, ident, tags)
            return self.document_info(db, row)

    def save_upload(self, profile, library_id, name, kind, tags, data, *, ident=None, expected=None):
        digest = sha256(data).hexdigest()
        with self.write() as db:
            if ident:
                current = self.document(db, profile, ident, active=True)
                library_id = current["library_id"]
                if expected != current["version"]:
                    raise RagError("conflict", "文档版本已变化，请刷新后再更新。", 409)
            self.library(db, profile, library_id, active=True)
            match = db.execute("SELECT * FROM documents WHERE library_id=? AND digest=?",
                               (library_id, digest)).fetchone()
            if match:
                if ident and match["id"] != ident:
                    raise RagError("duplicate_document", "替换内容与同库另一份文档相同。", 409)
                return self.document_info(db, match), True
            used = db.execute(
                "SELECT coalesce(sum(length(v.data)),0) FROM document_versions v "
                "JOIN documents d ON d.id=v.document_id JOIN libraries l ON l.id=d.library_id WHERE l.profile=?",
                (profile,)
            ).fetchone()[0]
            if used + len(data) > MAX_PROFILE_BYTES:
                raise RagError("quota", "本机知识库原始文件存储已达上限。", 409)
            if ident:
                version = current["version"] + 1
                db.execute("UPDATE documents SET name=?,kind=?,version=?,digest=?,size=?,state='queued',"
                           "error='',done=0,total=0,reused=0,token=NULL,lease=0,updated=? WHERE id=?",
                           (name, kind, version, digest, len(data), time(), ident))
            else:
                if db.execute("SELECT count(*) FROM documents WHERE library_id=?",
                              (library_id,)).fetchone()[0] >= MAX_LIBRARY_DOCUMENTS:
                    raise RagError("limit", "此知识库的文档数量已达上限。", 409)
                ident, version = str(uuid4()), 1
                db.execute("INSERT INTO documents(id,library_id,name,kind,version,digest,size,state,updated)"
                           " VALUES (?,?,?,?,?,?,?,'queued',?)",
                           (ident, library_id, name, kind, version, digest, len(data), time()))
            db.execute("INSERT INTO document_versions VALUES (?,?,?)", (ident, version, data))
            self.set_tags(db, ident, tags)
            db.execute("UPDATE libraries SET updated=? WHERE id=?", (time(), library_id))
            return self.document_info(db, self.document(db, profile, ident)), False

    @staticmethod
    def clear_chunks(db, ident):
        db.execute("DELETE FROM chunk_fts WHERE chunk_id IN (SELECT id FROM chunks WHERE document_id=?)", (ident,))
        db.execute("DELETE FROM chunks WHERE document_id=?", (ident,))

    def delete_document(self, profile, ident, expected):
        with self.write() as db:
            current = self.document(db, profile, ident, active=True)
            if expected != current["version"]:
                raise RagError("conflict", "文档版本已变化，请刷新后再移除。", 409)
            self.clear_chunks(db, ident)
            db.execute("DELETE FROM documents WHERE id=?", (ident,))

    def retry(self, profile, ident):
        with self.write() as db:
            row = self.document(db, profile, ident, active=True)
            if row["state"] not in ("failed", "ready"):
                raise RagError("index_running", "此文档已在队列中，请等待处理。", 409)
            db.execute("UPDATE documents SET state='queued',error='',done=0,total=0,reused=0,"
                       "token=NULL,lease=0,updated=? WHERE id=?", (time(), ident))
            return self.document_info(db, self.document(db, profile, ident))

    def claim(self):
        with self.write() as db:
            row = db.execute(
                "SELECT d.id,d.version,d.kind,d.name,v.data FROM documents d JOIN libraries l ON l.id=d.library_id "
                "JOIN document_versions v ON v.document_id=d.id AND v.version=d.version "
                "WHERE l.archived=0 AND (d.state='queued' OR (d.state IN ('parsing','embedding') AND d.lease<?)) "
                "ORDER BY d.updated LIMIT 1", (time(),)
            ).fetchone()
            if row is None:
                return None
            token = str(uuid4())
            db.execute("UPDATE documents SET token=?,lease=?,state='parsing',done=0,total=0,reused=0 WHERE id=?",
                       (token, time() + LEASE_SECONDS, row["id"]))
            return {**dict(row), "token": token}

    @staticmethod
    def job_key(job):
        return job["id"], job["version"], job["token"]

    def progress(self, job, state, done, total, reused):
        with self.write() as db:
            return db.execute(
                "UPDATE documents SET state=?,done=?,total=?,reused=?,lease=? WHERE id=? AND version=? AND token=?",
                (state, done, total, reused, time() + LEASE_SECONDS, *self.job_key(job))
            ).rowcount == 1

    def cached_vectors(self, ident, model_key):
        with self.connect() as db:
            return dict(db.execute("SELECT text,embedding FROM chunks WHERE document_id=? AND model_key=?",
                                   (ident, model_key)).fetchall())

    def finish(self, job, chunks, model_key, reused):
        with self.write() as db:
            updated = db.execute(
                "UPDATE documents SET state='ready',error='',done=?,total=?,reused=?,token=NULL,lease=0,updated=? "
                "WHERE id=? AND version=? AND token=?",
                (len(chunks), len(chunks), reused, time(), *self.job_key(job))
            )
            if updated.rowcount != 1:
                return
            self.clear_chunks(db, job["id"])
            for chunk, vector, terms in chunks:
                ident = str(uuid4())
                db.execute("INSERT INTO chunks VALUES (?,?,?,?,?,?,?)",
                           (ident, job["id"], job["version"], chunk["location"], chunk["text"], vector, model_key))
                db.execute("INSERT INTO chunk_fts VALUES (?,?)", (ident, terms))

    def fail(self, job, message):
        with self.write() as db:
            db.execute("UPDATE documents SET state='failed',error=?,token=NULL,lease=0 WHERE id=? AND version=? AND token=?",
                       (message, *self.job_key(job)))

    def search_rows(self, profile, library_id, document_id, tag, fts, *, vectors):
        with self.connect() as db:
            db.execute("BEGIN")
            self.library(db, profile, library_id, active=True)
            filter_sql = ACTIVE + " AND l.id=?"
            args = [profile, library_id]
            if document_id:
                row = self.document(db, profile, document_id)
                if row["library_id"] != library_id:
                    raise missing()
                filter_sql += " AND d.id=?"
                args.append(document_id)
            if tag:
                filter_sql += " AND EXISTS (SELECT 1 FROM document_tags t WHERE t.document_id=d.id AND t.name=?)"
                args.append(tag)
            columns = "c.id,c.location,c.text,c.version,c.document_id,d.name"
            lexical = []
            if fts:
                lexical = db.execute(
                    f"SELECT {columns}, bm25(chunk_fts) AS keyword_score FROM chunk_fts "
                    f"JOIN chunks c ON c.id=chunk_fts.chunk_id {JOIN} "
                    f"WHERE {filter_sql} AND chunk_fts MATCH ? ORDER BY keyword_score,c.id LIMIT 30", (*args, fts)
                ).fetchall()
            dense = db.execute(
                f"SELECT {columns},c.embedding,c.model_key FROM chunks c {JOIN} WHERE {filter_sql} "
                f"LIMIT {MAX_SEARCH_CHUNKS + 1}", args
            ).fetchall() if vectors else []
            if len(dense) > MAX_SEARCH_CHUNKS:
                raise RagError("scope_too_wide", "当前范围片段较多。请选择文档或标签缩小范围，或使用关键词检索。", 409)
            return lexical, dense

    def chunk(self, profile, ident):
        with self.connect() as db:
            row = db.execute(f"SELECT c.id,c.location,c.text,c.version,c.document_id,d.name FROM chunks c "
                             f"{JOIN} WHERE {ACTIVE} AND c.id=?", (profile, ident)).fetchone()
            if row is None:
                raise missing()
            return dict(row)

    def active_chunks(self, profile, ids, *, library_id, tag=""):
        if not ids:
            return set()
        marks = ",".join("?" for _ in ids)
        tag_filter = " AND EXISTS (SELECT 1 FROM document_tags t WHERE t.document_id=d.id AND t.name=?)" if tag else ""
        args = [profile, library_id, *ids] + ([tag] if tag else [])
        with self.connect() as db:
            return {row[0] for row in db.execute(
                f"SELECT c.id FROM chunks c {JOIN} WHERE {ACTIVE} AND l.id=? AND c.id IN ({marks}){tag_filter}", args
            )}
