"""Local, profile-scoped persistence for memory and manual tasks."""

import json
import re
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from datetime import date, datetime
from time import time
from uuid import uuid4


MAX_MEMORIES = 400
MAX_TASKS = 300
MAX_STEPS = 20
CATEGORIES = {"preference", "project", "task"}
PRIORITIES = {"high", "normal", "low"}
SECRET = re.compile(
    r"(?ix)(?:\b(?:password|passwd|api[ _-]*key|access[ _-]*token|secret[ _-]*key)\s*(?:[:：=]|\bis\b)\s*\S"
    r"|(?:口令|密码|密钥|令牌|验证码)\s*(?:[:：=]|是|为)\s*\S"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:sk-(?:proj-)?[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{16,}|github_pat_[a-z0-9_]{16,}|"
    r"AKIA[A-Z0-9]{16}|AIza[a-z0-9_-]{20,}|xox[baprs]-[a-z0-9-]{12,})"
    r"|\bBearer\s+[a-z0-9._~+/=-]{12,}|\beyJ[a-z0-9_-]{8,}\.[a-z0-9_-]{8,}\.[a-z0-9_-]{8,})"
)
WORDS = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")
NOISE = {"什么", "哪些", "哪个", "请问", "怎么", "如何", "帮我", "的", "the", "what", "please"}

SCHEMA = """
CREATE TABLE memory_settings (
    profile TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    revision INTEGER NOT NULL
);
CREATE TABLE memories (
    id TEXT PRIMARY KEY, profile TEXT NOT NULL, title TEXT NOT NULL,
    content TEXT NOT NULL, normalized TEXT NOT NULL, category TEXT NOT NULL,
    state TEXT NOT NULL, expires TEXT NOT NULL, source_kind TEXT NOT NULL,
    source_id TEXT NOT NULL, source_label TEXT NOT NULL, version INTEGER NOT NULL,
    created REAL NOT NULL, updated REAL NOT NULL, UNIQUE(profile, normalized)
);
CREATE INDEX memory_scope ON memories(profile, state, updated);
CREATE TABLE tasks (
    id TEXT PRIMARY KEY, profile TEXT NOT NULL, title TEXT NOT NULL,
    description TEXT NOT NULL, priority TEXT NOT NULL, due TEXT NOT NULL,
    state TEXT NOT NULL, failure TEXT NOT NULL, version INTEGER NOT NULL,
    steps TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL
);
CREATE INDEX tasks_scope ON tasks(profile, state, updated);
CREATE TABLE task_events (
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
    kind TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL
);
CREATE INDEX task_events_scope ON task_events(task_id, id);
"""


class PersonalError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def not_found():
    return PersonalError("not_found", "没有找到此记录，或当前浏览器无权访问。", 404)


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def guard_memory(*values):
    if any(SECRET.search(normalized(value)) for value in values):
        raise PersonalError("sensitive_memory", "检测到疑似密码、密钥或令牌，该内容未保存。", 422)


def terms(text):
    result = set()
    for word in WORDS.findall(normalized(text)):
        if word.isascii() or len(word) < 2:
            result.add(word)
        else:
            result.update(word[i:i+2] for i in range(len(word)-1))
    return result - NOISE


def effective_state(row, today):
    return "expired" if row["state"] != "candidate" and row["expires"] and row["expires"] < today else row["state"]


def due_value(value):
    if not value:
        return ""
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except ValueError as error:
        raise PersonalError("invalid_due", "截止时间须使用有效的本机日期和时间。") from error
    if parsed.isoformat(timespec="minutes") != value:
        raise PersonalError("invalid_due", "截止时间须使用有效的本机日期和时间。")
    return value


class PersonalStore:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "assistant_state.sqlite3"
        with self.write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise PersonalError("schema", "当前版本无法读取记忆和任务数据库。", 503)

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

    @staticmethod
    def setting(db, profile):
        row = db.execute("SELECT enabled,revision FROM memory_settings WHERE profile=?", (profile,)).fetchone()
        return {"enabled": bool(row["enabled"]), "revision": row["revision"]} if row else {"enabled": True, "revision": 0}

    def set_enabled(self, profile, enabled, expected):
        with self.write() as db:
            existing = self.setting(db, profile)
            if existing["revision"] != expected:
                raise PersonalError("conflict", "记忆设置已变化，请刷新后重试。", 409)
            db.execute("INSERT INTO memory_settings VALUES (?,?,?) ON CONFLICT(profile) DO UPDATE "
                       "SET enabled=excluded.enabled,revision=excluded.revision", (profile, int(enabled), expected + 1))
            return {"enabled": enabled, "revision": expected + 1}

    @staticmethod
    def owned(db, table, profile, ident):
        row = db.execute(f"SELECT * FROM {table} WHERE id=? AND profile=?", (ident, profile)).fetchone()
        if row is None:
            raise not_found()
        return row

    @staticmethod
    def memory_info(row, enabled=True, today=None):
        value = {key: row[key] for key in ("id", "title", "content", "category", "expires", "source_kind", "source_id",
                                           "source_label", "version", "created", "updated")}
        value["state"] = effective_state(row, today or date.today().isoformat())
        value["usable"] = enabled and value["state"] == "active"
        return value

    def list_memories(self, profile):
        with self.connect() as db:
            db.execute("BEGIN")
            settings = self.setting(db, profile)
            rows = db.execute("SELECT * FROM memories WHERE profile=? ORDER BY updated DESC,id", (profile,))
            return settings, [self.memory_info(row, settings["enabled"]) for row in rows]

    def add_memory(self, profile, values, *, source=("manual", "", "手动添加"), candidate=False):
        title, content = values["title"], values["content"]
        guard_memory(title, content, source[2])
        with self.write() as db:
            dupe = db.execute("SELECT id FROM memories WHERE profile=? AND normalized=?",
                              (profile, normalized(content))).fetchone()
            if dupe:
                raise PersonalError("memory_duplicate", "已有相同内容的记忆，请查看或更新现有条目。", 409)
            if db.execute("SELECT count(*) FROM memories WHERE profile=?", (profile,)).fetchone()[0] >= MAX_MEMORIES:
                raise PersonalError("memory_limit", "当前记忆数量已达上限。", 409)
            ident = str(uuid4())
            now = time()
            db.execute("INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (ident, profile, title, content, normalized(content), values["category"],
                        "candidate" if candidate else "active", values.get("expires", ""), *source, 1, now, now))
            return self.memory_info(self.owned(db, "memories", profile, ident), self.setting(db, profile)["enabled"])

    def edit_memory(self, profile, ident, version, changes):
        with self.write() as db:
            current = self.owned(db, "memories", profile, ident)
            self.check_version(current, version)
            updated = dict(current)
            updated.update(changes)
            guard_memory(updated["title"], updated["content"])
            expires = updated["expires"]
            today = date.today().isoformat()
            if changes.get("state") == "active" and expires and expires < today:
                raise PersonalError("memory_expired", "请更新有效期，再启用这条记忆。", 409)
            if effective_state(current, today) == "expired" and updated["state"] == "active" and "state" not in changes:
                updated["state"] = "disabled"
            content = normalized(updated["content"])
            if db.execute("SELECT 1 FROM memories WHERE profile=? AND normalized=? AND id<>?",
                          (profile, content, ident)).fetchone():
                raise PersonalError("memory_duplicate", "已有相同内容的记忆，请查看或更新现有条目。", 409)
            db.execute("UPDATE memories SET title=?,content=?,normalized=?,category=?,expires=?,state=?,"
                       "version=version+1,updated=? WHERE id=?",
                       (updated["title"], updated["content"], content, updated["category"], expires,
                        updated["state"], time(), ident))
            return self.memory_info(self.owned(db, "memories", profile, ident), self.setting(db, profile)["enabled"])

    def delete_memory(self, profile, ident, version):
        with self.write() as db:
            row = self.owned(db, "memories", profile, ident)
            self.check_version(row, version)
            db.execute("DELETE FROM memories WHERE id=?", (ident,))

    @staticmethod
    def check_version(row, version):
        if row["version"] != version:
            raise PersonalError("conflict", "记录已变化，请刷新后重试。", 409)

    def memory_snapshot(self, profile, history, question):
        with self.connect() as db:
            db.execute("BEGIN")
            enabled = self.setting(db, profile)["enabled"]
            current = dict(db.execute(
                "SELECT id,version FROM memories WHERE profile=? AND state='active' AND (expires='' OR expires>=?)",
                (profile, date.today().isoformat()),
            ).fetchall()) if enabled else {}
            qualified = []
            for item in db.execute(
                "SELECT id,title,category,content,version FROM memories WHERE profile=? AND state='active' "
                "AND (expires='' OR expires>=?) ORDER BY updated DESC", (profile, date.today().isoformat()),
            ) if enabled else []:
                qualified.append(dict(item))
        dependencies = {}
        filtered = []
        for message in history:
            if message.get("_memory_capture"):
                continue
            refs = message.get("_memory_refs") or {}
            if all(current.get(ident) == version for ident, version in refs.items()):
                filtered.append({key: value for key, value in message.items() if key != "_memory_refs"})
                dependencies.update(refs)
        query = terms(question)
        ranked = []
        for item in qualified:
            overlap = len(query & terms(item["title"] + " " + item["content"]))
            if item["category"] == "preference" or overlap:
                ranked.append((1 + overlap if item["category"] == "preference" else overlap * 2, item))
        ranked.sort(key=lambda entry: -entry[0])
        selected = []
        budget = 1450
        for _, item in ranked:
            if len(selected) >= 4:
                break
            size = len(item["content"]) + len(item["title"])
            if size <= budget:
                selected.append(item)
                budget -= size
                dependencies[item["id"]] = item["version"]
        return filtered, selected, dependencies

    def valid_dependencies(self, profile, versions):
        if not versions:
            return True
        with self.connect() as db:
            db.execute("BEGIN")
            if not self.setting(db, profile)["enabled"]:
                return False
            active = dict(db.execute("SELECT id,version FROM memories WHERE profile=? AND state='active' "
                                     "AND (expires='' OR expires>=?)", (profile, date.today().isoformat())).fetchall())
            return all(active.get(ident) == version for ident, version in versions.items())

    @staticmethod
    def task_info(db, row, *, full=False):
        task = {key: row[key] for key in ("id", "title", "description", "priority", "due", "state", "failure",
                                          "version", "created", "updated")}
        task["steps"] = json.loads(row["steps"])
        if full:
            task["events"] = [dict(item) for item in db.execute(
                "SELECT id,kind,detail,created FROM task_events WHERE task_id=? ORDER BY id DESC", (row["id"],)
            )]
        return task

    def list_tasks(self, profile):
        with self.connect() as db:
            return [self.task_info(db, row) for row in db.execute(
                "SELECT * FROM tasks WHERE profile=? ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,"
                "due='',due,updated DESC,id", (profile,)
            )]

    def get_task(self, profile, ident):
        with self.connect() as db:
            db.execute("BEGIN")
            return self.task_info(db, self.owned(db, "tasks", profile, ident), full=True)

    @staticmethod
    def log_event(db, ident, kind, detail):
        db.execute("INSERT INTO task_events(task_id,kind,detail,created) VALUES (?,?,?,?)", (ident, kind, detail, time()))

    def add_task(self, profile, values):
        with self.write() as db:
            return self.add_task_in_transaction(db, profile, values)

    def add_task_in_transaction(self, db, profile, values, *, event_detail="创建任务。"):
        if db.execute("SELECT count(*) FROM tasks WHERE profile=?", (profile,)).fetchone()[0] >= MAX_TASKS:
            raise PersonalError("task_limit", "当前任务数量已达上限。", 409)
        steps = [{"id": str(uuid4()), "title": title, "done": False} for title in values["steps"]]
        ident = str(uuid4())
        now = time()
        db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,'',?,?,?,?)",
                   (ident, profile, values["title"], values["description"], values["priority"], values["due"],
                    "pending", 1, json.dumps(steps, ensure_ascii=False), now, now))
        self.log_event(db, ident, "created", event_detail)
        return self.task_info(db, self.owned(db, "tasks", profile, ident), full=True)

    def edit_task(self, profile, ident, version, values):
        with self.write() as db:
            record = self.owned(db, "tasks", profile, ident)
            self.check_version(record, version)
            updated = self.task_info(db, record)
            steps = {step["title"]: step for step in updated["steps"]}
            updated.update(values)
            if "steps" in values:
                updated["steps"] = [steps[title] if title in steps else {"id": str(uuid4()), "title": title, "done": False}
                                    for title in values["steps"]]
            if updated["state"] == "done" and not all(step["done"] for step in updated["steps"]):
                updated["state"] = "pending"
            self.write_task(db, ident, updated)
            self.log_event(db, ident, "edited", "更新任务信息。")
            return self.task_info(db, self.owned(db, "tasks", profile, ident), full=True)

    @staticmethod
    def write_task(db, ident, updated):
        db.execute("UPDATE tasks SET title=?,description=?,priority=?,due=?,state=?,failure=?,steps=?,"
                   "version=version+1,updated=? WHERE id=?",
                   (updated["title"], updated["description"], updated["priority"], updated["due"], updated["state"],
                    updated["failure"], json.dumps(updated["steps"], ensure_ascii=False), time(), ident))

    def task_action(self, profile, ident, version, action, *, step_id=None, done=None, reason=""):
        with self.write() as db:
            record = self.owned(db, "tasks", profile, ident)
            self.check_version(record, version)
            item = self.task_info(db, record)
            expected = {"start": "pending", "step": "running", "complete": "running", "fail": "running", "recover": "failed"}
            if expected.get(action) != item["state"]:
                raise PersonalError("invalid_transition", "当前任务状态不允许此操作。", 409)
            if action == "step":
                step = next((entry for entry in item["steps"] if entry["id"] == step_id), None)
                if step is None:
                    raise not_found()
                if step["done"] == done:
                    return self.task_info(db, record, full=True)
                step["done"] = done
                detail = ("完成子任务" if done else "撤销完成") + " · " + step["title"]
            elif action == "start":
                item["state"] = "running"
                detail = "开始手动处理。"
            elif action == "complete":
                if not all(step["done"] for step in item["steps"]):
                    raise PersonalError("steps_incomplete", "请完成全部子任务后再结束任务。", 409)
                item["state"] = "done"
                detail = "全部子任务已完成。"
            elif action == "fail":
                item["state"], item["failure"] = "failed", reason
                detail = reason
            else:
                item["state"], item["failure"] = "pending", ""
                detail = "恢复为待处理，保留已完成子任务及历史失败记录。"
            self.write_task(db, ident, item)
            self.log_event(db, ident, action, detail)
            return self.task_info(db, self.owned(db, "tasks", profile, ident), full=True)
