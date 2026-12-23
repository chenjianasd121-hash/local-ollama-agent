"""Local workflow checkpoints and artifacts, scoped to a browser workspace."""

import json
import sqlite3
from contextlib import closing, contextmanager
from time import time
from uuid import uuid4

from chat_documents import DocumentFile
from knowledge_report import evidence_from
from rag_store import RagError, missing


STEPS = ("retrieve", "calculate", "report")
LEASE_SECONDS = 260
MAX_OPEN = 12


def workflow_steps(spec):
    return ("retrieve", "calculate", "review", "report") if spec.get("mode") == "adaptive" else STEPS


class WorkflowStore:
    def __init__(self, directory, *, clock=time):
        self.path = directory / "workflows.sqlite3"
        self.clock = clock
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY, profile TEXT NOT NULL, request_id TEXT NOT NULL, spec TEXT NOT NULL,
                    state TEXT NOT NULL, cursor INTEGER NOT NULL DEFAULT 0, output TEXT NOT NULL DEFAULT '{}',
                    command TEXT, lease_until REAL, token TEXT, error TEXT, created REAL NOT NULL, updated REAL NOT NULL,
                    UNIQUE(profile, request_id)
                );
                CREATE INDEX IF NOT EXISTS workflow_queue ON workflows(state, created);
                CREATE TABLE IF NOT EXISTS workflow_artifacts (
                    run_id TEXT NOT NULL REFERENCES workflows(id), id TEXT NOT NULL, filename TEXT NOT NULL,
                    format TEXT NOT NULL, content BLOB NOT NULL, PRIMARY KEY(run_id, id)
                );
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    @contextmanager
    def write(self):
        with self.connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def owned(db, profile, ident):
        row = db.execute("SELECT * FROM workflows WHERE profile=? AND id=?", (profile, ident)).fetchone()
        if row is None:
            raise missing()
        return row

    @staticmethod
    def describe(db, row, *, detail=True):
        result = {key: row[key] for key in ("id", "state", "cursor", "command", "error", "created", "updated")}
        spec = json.loads(row["spec"])
        result["title"] = spec["title"]
        if detail:
            result["steps"] = [{"kind": kind, "complete": ix < row["cursor"]}
                               for ix, kind in enumerate(workflow_steps(spec))]
            result["output"] = json.loads(row["output"])
            result["artifacts"] = [dict(item) for item in db.execute(
                "SELECT id,filename,format,length(content) AS bytes FROM workflow_artifacts WHERE run_id=? ORDER BY format",
                (row["id"],))]
        return result

    def submit(self, profile, request_id, spec, *, chat_session=None):
        if chat_session is not None:
            spec = {**spec, "chat_session": chat_session}
        with self.write() as db:
            prior = db.execute("SELECT * FROM workflows WHERE profile=? AND request_id=?", (profile, request_id)).fetchone()
            if prior is not None:
                if json.loads(prior["spec"]) != spec:
                    raise RagError("workflow_request_conflict", "这个请求标识已用于不同的工作流。", 409)
                return self.describe(db, prior), False
            opened, = db.execute(
                "SELECT count(*) FROM workflows WHERE profile=? AND state IN ('queued','running','paused','waiting_input','held')",
                (profile,)).fetchone()
            if opened >= MAX_OPEN:
                raise RagError("workflow_limit", "待处理工作流过多，请先完成或取消部分工作流。", 429)
            ident, now = str(uuid4()), self.clock()
            initial = "held" if chat_session is not None else "paused" if spec.get("start_paused") else "queued"
            db.execute("INSERT INTO workflows (id,profile,request_id,spec,state,created,updated) VALUES (?,?,?,?,?,?,?)",
                       (ident, profile, request_id, json.dumps(spec, ensure_ascii=False), initial, now, now))
            return self.describe(db, self.owned(db, profile, ident)), True

    def get(self, profile, ident):
        with self.connect() as db:
            return self.describe(db, self.owned(db, profile, ident))

    def list(self, profile):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM workflows WHERE profile=? AND state!='held' ORDER BY created DESC LIMIT 100", (profile,))
            return [self.describe(db, row, detail=False) for row in rows]

    def pending_chat_session(self, profile, ident):
        with self.connect() as db:
            row = self.owned(db, profile, ident)
            return json.loads(row["spec"]).get("chat_session") if row["state"] == "held" else None

    def activate_chat(self, profile, ident):
        with self.write() as db:
            db.execute("UPDATE workflows SET state='queued',updated=? WHERE profile=? AND id=? AND state='held'",
                       (self.clock(), profile, ident))

    def choose_evidence(self, profile, ident, choice_id):
        with self.write() as db:
            row = self.owned(db, profile, ident)
            output = json.loads(row["output"])
            if output.get("retrieve", {}).get("selected_choice") == choice_id:
                return self.describe(db, row)
            if row["state"] != "waiting_input":
                raise RagError("workflow_state", "当前工作流没有待确认的引用。", 409)
            conflict = output.get("conflict", {})
            choice = next((item for item in conflict.get("choices", []) if item["choice_id"] == choice_id), None)
            if choice is None:
                raise missing()
            output.pop("conflict", None)
            output["retrieve"] = evidence_from(choice)
            if conflict.get("trace_id"):
                output["retrieve"]["trace_id"] = conflict["trace_id"]
            db.execute("UPDATE workflows SET state='queued',cursor=1,output=?,updated=? WHERE id=?",
                       (json.dumps(output, ensure_ascii=False), self.clock(), ident))
            return self.describe(db, self.owned(db, profile, ident))

    def claim(self):
        with self.write() as db:
            now = self.clock()
            db.execute("""UPDATE workflows SET
                state=CASE command WHEN 'cancel' THEN 'cancelled' WHEN 'pause' THEN 'paused' ELSE 'queued' END,
                command=NULL,token=NULL,lease_until=NULL,updated=?
                WHERE state='running' AND lease_until<=?""", (now, now))
            if db.execute("SELECT 1 FROM workflows WHERE state='running' LIMIT 1").fetchone():
                return None
            row = db.execute("SELECT * FROM workflows WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if row is None:
                return None
            token = str(uuid4())
            db.execute("UPDATE workflows SET state='running',token=?,lease_until=?,updated=? WHERE id=?",
                       (token, now + LEASE_SECONDS, now, row["id"]))
            return {**dict(row), "token": token}

    def action(self, profile, ident, action):
        with self.write() as db:
            row = self.owned(db, profile, ident)
            state, command, cursor, output = (row[key] for key in ("state", "command", "cursor", "output"))
            if action == "resume" and state in {"paused", "failed"}:
                state = "queued"
                if row["error"] == "workflow_sources_changed":
                    cursor, output = 0, "{}"
            elif action in {"pause", "cancel"} and state == "running":
                if command == "cancel" and action == "pause":
                    raise RagError("workflow_state", "任务正在取消。", 409)
                command = action
            elif action == "cancel" and state == "waiting_input":
                state = "cancelled"
            elif action in {"pause", "cancel"} and state in {"queued", "paused"}:
                state = "paused" if action == "pause" else "cancelled"
            else:
                raise RagError("workflow_state", "当前状态不允许此操作。", 409)
            db.execute("UPDATE workflows SET state=?,command=?,cursor=?,output=?,error=NULL,updated=? WHERE id=?",
                       (state, command, cursor, output, self.clock(), ident))
            return self.describe(db, self.owned(db, profile, ident))

    def checkpoint(self, run, *, result=None, files=(), error=None, trace_id=None):
        with self.write() as db:
            now = self.clock()
            current = db.execute("SELECT * FROM workflows WHERE id=? AND token=? AND lease_until>?",
                                 (run["id"], run["token"], now)).fetchone()
            if current is None:
                return
            cursor, output = current["cursor"], json.loads(current["output"])
            command = current["command"]
            if command:
                state, error = ("paused" if command == "pause" else "cancelled"), None
            elif error:
                state = "failed"
                output["last_failure"] = {"code": error, "trace_id": trace_id}
            else:
                output.pop("last_failure", None)
                steps = workflow_steps(json.loads(current["spec"]))
                kind = steps[cursor]
                if kind == "retrieve" and result.get("choices"):
                    output["conflict"] = result
                    state = "waiting_input"
                elif kind == "review" and result.get("decision") == "recheck":
                    output = {"adaptation": result}
                    cursor, state = 0, "queued"
                else:
                    output[kind] = result
                    cursor += 1
                    state = "succeeded" if cursor == len(steps) else "queued"
                db.executemany("INSERT INTO workflow_artifacts VALUES (?,?,?,?,?)",
                               ((run["id"], file.id, file.filename, file.format, file.content) for file in files))
            db.execute("""UPDATE workflows SET state=?,cursor=?,output=?,error=?,updated=?,
                          command=NULL,token=NULL,lease_until=NULL WHERE id=?""",
                       (state, cursor, json.dumps(output, ensure_ascii=False), error, now, run["id"]))

    def download(self, profile, run_id, file_id):
        with self.connect() as db:
            self.owned(db, profile, run_id)
            row = db.execute("SELECT id,filename,format,content FROM workflow_artifacts WHERE run_id=? AND id=?",
                             (run_id, file_id)).fetchone()
            if row is None:
                raise missing()
            return DocumentFile(**dict(row))
