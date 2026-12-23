"""Small local request journal. Persist execution metadata only."""

import json
import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar
from time import monotonic, time
from uuid import uuid4


ACTIVE_TRACE = ContextVar("active_request_trace", default=None)
RETENTION_SECONDS = 30 * 86400
MAX_TRACES = 1000


class Trace:
    def __init__(self, endpoint, profile):
        self.id = str(uuid4())
        self.endpoint = endpoint
        self.profile = profile
        self.started_at = int(time())
        self.started = monotonic()
        self.route = None
        self.replay = False
        self.events = []

    def finish(self, http_status, approval_id=None):
        return {
            "id": self.id, "endpoint": self.endpoint, "route": self.route, "replay": self.replay,
            "http_status": http_status, "started_at": self.started_at, "elapsed_ms": elapsed_ms(self.started),
            "approval_id": approval_id, "events": self.events,
        }


def elapsed_ms(start):
    return round((monotonic() - start) * 1000)


@contextmanager
def capture_trace(trace):
    current = ACTIVE_TRACE.set(trace)
    try:
        yield
    finally:
        ACTIVE_TRACE.reset(current)


@contextmanager
def trace_step(kind, **fields):
    trace = ACTIVE_TRACE.get()
    if trace is None:
        yield fields
        return
    event = {"kind": kind, "status": "completed", **fields}
    trace.events.append(event)
    started = monotonic()
    try:
        yield event
    except Exception:
        event["status"] = "failed"
        raise
    finally:
        event["elapsed_ms"] = elapsed_ms(started)


class TraceStore:
    def __init__(self, directory):
        self.path = directory / "request_traces.sqlite3"
        with closing(sqlite3.connect(self.path, timeout=1)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS request_traces (
                id TEXT PRIMARY KEY, profile TEXT NOT NULL, started_at INTEGER NOT NULL, metadata TEXT NOT NULL
            )""")

    def save(self, trace, record):
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.execute("INSERT INTO request_traces VALUES (?,?,?,?)",
                       (trace.id, trace.profile, trace.started_at, json.dumps(record, ensure_ascii=False)))
            db.execute("DELETE FROM request_traces WHERE started_at<?", (trace.started_at - RETENTION_SECONDS,))
            db.execute("DELETE FROM request_traces WHERE id IN (SELECT id FROM request_traces "
                       "ORDER BY started_at DESC,rowid DESC LIMIT -1 OFFSET ?)", (MAX_TRACES,))

    def get(self, profile, ident):
        with closing(sqlite3.connect(self.path, timeout=1)) as db:
            row = db.execute("SELECT metadata FROM request_traces WHERE profile=? AND id=? AND started_at>=?",
                             (profile, ident, int(time()) - RETENTION_SECONDS)).fetchone()
        return json.loads(row[0]) if row else None
