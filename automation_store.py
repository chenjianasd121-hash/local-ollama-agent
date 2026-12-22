"""SQLite scheduling, leases, and execution receipts for the local workspace."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, time as wall_time, timedelta, timezone
from time import time
from uuid import uuid4

from personal_api import choice, field
from personal_store import PersonalError, guard_memory, not_found


ZONES = {"Asia/Shanghai": timezone(timedelta(hours=8)), "UTC": timezone.utc}
ACTIONS = {"calculate": "计算器", "search_notes": "查询项目资料", "weather": "天气查询"}
PLAN_FIELDS = {"name", "tool", "content", "frequency", "date", "time", "weekday", "zone", "missed", "retries"}
TERMINAL = ("done", "failed", "cancelled", "skipped")
SCHEMA = """
CREATE TABLE automation_jobs (
 id TEXT PRIMARY KEY, profile TEXT NOT NULL, name TEXT NOT NULL, spec TEXT NOT NULL,
 status TEXT NOT NULL, next_at REAL, revision INTEGER NOT NULL, created REAL NOT NULL
);
CREATE INDEX automation_jobs_due ON automation_jobs(status,next_at);
CREATE INDEX automation_jobs_scope ON automation_jobs(profile,created);
CREATE TABLE automation_runs (
 id TEXT PRIMARY KEY, profile TEXT NOT NULL, job_id TEXT REFERENCES automation_jobs(id),
 name TEXT NOT NULL, spec TEXT NOT NULL, trigger TEXT NOT NULL, status TEXT NOT NULL,
 queued_at REAL NOT NULL, scheduled_at REAL, started_at REAL, finished_at REAL,
 lease_until REAL, owner TEXT, stop_requested INTEGER NOT NULL DEFAULT 0,
 parent_id TEXT REFERENCES automation_runs(id), request_id TEXT,
 attempt INTEGER NOT NULL, reason TEXT NOT NULL DEFAULT '', result TEXT,
 model_calls INTEGER NOT NULL DEFAULT 0, tokens INTEGER, approval_id TEXT
);
CREATE UNIQUE INDEX automation_slots ON automation_runs(job_id,scheduled_at)
 WHERE trigger IN ('schedule','recovery');
CREATE UNIQUE INDEX automation_requests ON automation_runs(profile,request_id) WHERE request_id IS NOT NULL;
CREATE UNIQUE INDEX automation_approval ON automation_runs(profile,approval_id) WHERE approval_id IS NOT NULL;
CREATE INDEX automation_runs_scope ON automation_runs(profile,queued_at DESC);
CREATE INDEX automation_runs_queue ON automation_runs(status,queued_at);
CREATE TABLE automation_events (
 id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES automation_runs(id), at REAL NOT NULL,
 name TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL, duration_ms INTEGER, data TEXT
);
CREATE INDEX automation_events_order ON automation_events(run_id,id);
"""


def json_text(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def plan_fields(data):
    name = field(data.get("name"), 60, required=True)
    tool = choice(data.get("tool"), ACTIONS, "执行工具")
    content = field(data.get("content"), 60 if tool == "weather" else 160, required=True)
    guard_memory(name, content)
    frequency = choice(data.get("frequency"), {"once", "daily", "weekly"}, "重复方式")
    zone = choice(data.get("zone"), ZONES, "时区")
    missed = choice(data.get("missed"), {"skip", "once"}, "漏跑策略")
    clock = field(data.get("time"), 5, required=True)
    day = field(data.get("date", ""), 10, required=frequency == "once")
    weekday = data.get("weekday", 0)
    retries = data.get("retries")
    try:
        if wall_time.fromisoformat(clock).isoformat(timespec="minutes") != clock:
            raise ValueError
        if day and date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except ValueError as error:
        raise PersonalError("invalid_schedule", "请填写有效日期和时间。") from error
    if type(weekday) is not int or not 0 <= weekday <= 6 or type(retries) is not int or retries not in (0, 1):
        raise PersonalError("invalid_schedule", "星期或重试次数无效。")
    return dict(name=name, tool=tool, content=content, frequency=frequency, date=day, time=clock,
                weekday=weekday, zone=zone, missed=missed, retries=retries)


def next_slot(spec, after):
    zone = ZONES[spec["zone"]]
    local_now = datetime.fromtimestamp(after, zone)
    clock = wall_time.fromisoformat(spec["time"])
    if spec["frequency"] == "once":
        at = datetime.combine(date.fromisoformat(spec["date"]), clock, zone).timestamp()
        return at if at > after else None
    at = datetime.combine(local_now.date(), clock, zone)
    weekly = spec["frequency"] == "weekly"
    if weekly:
        at += timedelta(days=(spec["weekday"] - at.isoweekday()) % 7)
    if at.timestamp() <= after:
        at += timedelta(days=7 if weekly else 1)
    return at.timestamp()


def most_recent_slot(spec, first, now):
    if spec["frequency"] == "once":
        return first
    interval = (7 if spec["frequency"] == "weekly" else 1) * 86400
    return first + ((now - first) // interval) * interval


class AutomationStore:
    def __init__(self, directory, *, clock=time):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "automation.sqlite3"
        self.clock = clock
        with self.write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise PersonalError("schema", "当前版本无法读取自动化数据库。", 503)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=4)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    @contextmanager
    def write(self):
        with self.connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def owned(db, table, profile, ident):
        row = db.execute(f"SELECT * FROM {table} WHERE profile=? AND id=?", (profile, ident)).fetchone()
        if row is None:
            raise not_found()
        return row

    @staticmethod
    def job_info(row):
        return dict(json.loads(row["spec"]), **{key: row[key] for key in ("id", "status", "next_at", "revision", "created")})

    @staticmethod
    def run_info(db, row, *, detail=False):
        info = {key: row[key] for key in ("id", "job_id", "name", "trigger", "status", "queued_at", "scheduled_at",
                "started_at", "finished_at", "parent_id", "attempt", "reason", "model_calls", "tokens", "approval_id")}
        info["stop_requested"] = bool(row["stop_requested"])
        start, end = row["started_at"], row["finished_at"]
        info["duration_ms"] = None if start is None or end is None else max(0, round((end - start) * 1000))
        if detail:
            info["result"] = json.loads(row["result"]) if row["result"] else None
            info["events"] = [
                {**dict(item), "data": json.loads(item["data"]) if item["data"] else None}
                for item in db.execute("SELECT at,name,status,detail,duration_ms,data FROM automation_events "
                                       "WHERE run_id=? ORDER BY id", (row["id"],))
            ]
        return info

    def jobs(self, profile):
        with self.connect() as db:
            db.execute("BEGIN")
            result = []
            for row in db.execute("SELECT * FROM automation_jobs WHERE profile=? ORDER BY created DESC,id", (profile,)):
                job = self.job_info(row)
                recent = db.execute("SELECT * FROM automation_runs WHERE job_id=? ORDER BY queued_at DESC,id LIMIT 1",
                                    (row["id"],)).fetchone()
                job["latest"] = self.run_info(db, recent) if recent else None
                result.append(job)
            return result

    def save_job(self, profile, spec, *, ident=None, revision=None):
        with self.write() as db:
            now = self.clock()
            due = next_slot(spec, now)
            if due is None:
                raise PersonalError("past_schedule", "单次触发时间必须晚于现在。")
            if ident is None:
                if db.execute("SELECT count(*) FROM automation_jobs WHERE profile=? AND status IN ('active','paused')",
                              (profile,)).fetchone()[0] >= 100:
                    raise PersonalError("job_limit", "启用或暂停的计划已达 100 条。", 409)
                ident = str(uuid4())
                db.execute("INSERT INTO automation_jobs VALUES (?,?,?,?,'active',?,1,?)",
                           (ident, profile, spec["name"], json_text(spec), due, now))
            else:
                row = self.owned(db, "automation_jobs", profile, ident)
                self.check_revision(row, revision)
                if row["status"] not in ("active", "paused"):
                    raise PersonalError("job_closed", "已完成或取消的计划不能编辑。", 409)
                if db.execute("SELECT 1 FROM automation_runs WHERE job_id=? AND scheduled_at=? "
                              "AND trigger IN ('schedule','recovery')", (ident, due)).fetchone():
                    raise PersonalError("slot_used", "此计划时段已经触发，请选择其他时间。", 409)
                db.execute("UPDATE automation_jobs SET name=?,spec=?,next_at=?,revision=revision+1 WHERE id=?",
                           (spec["name"], json_text(spec), due if row["status"] == "active" else None, ident))
            return self.job_info(self.owned(db, "automation_jobs", profile, ident))

    @staticmethod
    def check_revision(row, revision):
        if row["revision"] != revision:
            raise PersonalError("conflict", "计划已变化，请刷新后重试。", 409)

    def set_job_state(self, profile, ident, action, revision):
        with self.write() as db:
            row = self.owned(db, "automation_jobs", profile, ident)
            self.check_revision(row, revision)
            state = row["status"]
            if action == "pause" and state == "active":
                status, due = "paused", None
            elif action == "resume" and state == "paused":
                due = next_slot(json.loads(row["spec"]), self.clock())
                if due is None:
                    raise PersonalError("past_schedule", "计划时间已过，请编辑时间后恢复。", 409)
                status = "active"
            elif action == "cancel" and state in ("active", "paused"):
                status, due = "cancelled", None
            else:
                raise PersonalError("invalid_state", "计划已变更，无法执行此操作。", 409)
            db.execute("UPDATE automation_jobs SET status=?,next_at=?,revision=revision+1 WHERE id=?", (status, due, ident))
            return self.job_info(self.owned(db, "automation_jobs", profile, ident))

    @staticmethod
    def event(db, run_id, at, name, status, detail, *, duration_ms=None, data=None):
        db.execute("INSERT INTO automation_events(run_id,at,name,status,detail,duration_ms,data) VALUES (?,?,?,?,?,?,?)",
                   (run_id, at, name, status, detail, duration_ms, json_text(data) if data is not None else None))

    def enqueue(self, db, profile, job_id, name, spec, trigger, now, *, slot=None, parent=None, request_id=None,
                attempt=1, skipped=False):
        ident = str(uuid4())
        values = (ident, profile, job_id, name, spec, trigger, "skipped" if skipped else "queued", now, slot,
                  now if skipped else None, parent, request_id, attempt)
        db.execute("""INSERT INTO automation_runs
            (id,profile,job_id,name,spec,trigger,status,queued_at,scheduled_at,finished_at,parent_id,request_id,attempt)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", values)
        if skipped:
            reason = "错过计划时间，按配置跳过。"
            db.execute("UPDATE automation_runs SET reason=? WHERE id=?", (reason, ident))
            self.event(db, ident, now, "应用漏跑策略", "skipped", reason)
        else:
            labels = {"schedule": "到达计划时间，进入队列。", "manual": "收到手动触发，进入队列。",
                      "retry": "收到重试请求，保留原运行。", "recovery": "恢复后补跑最近一次错过的计划。"}
            self.event(db, ident, now, "调度已触发", "done", labels[trigger])
        return self.owned(db, "automation_runs", profile, ident)

    def manual(self, profile, job_id, request_id):
        with self.write() as db:
            prior = self.prior_request(db, profile, request_id, "manual", job_id)
            if prior:
                return self.run_info(db, prior)
            job = self.owned(db, "automation_jobs", profile, job_id)
            if job["status"] == "cancelled":
                raise PersonalError("job_closed", "该计划已取消。", 409)
            self.check_queue(db, profile, job_id)
            row = self.enqueue(db, profile, job_id, job["name"], job["spec"], "manual", self.clock(),
                               request_id=request_id)
            return self.run_info(db, row)

    @staticmethod
    def prior_request(db, profile, request_id, trigger, subject):
        row = db.execute("SELECT * FROM automation_runs WHERE profile=? AND request_id=?", (profile, request_id)).fetchone()
        if row and (row["trigger"] != trigger or row["job_id" if trigger == "manual" else "parent_id"] != subject):
            raise PersonalError("request_used", "请求标识已用于其他操作。", 409)
        return row

    @staticmethod
    def check_queue(db, profile, job_id):
        waiting = db.execute("SELECT job_id FROM automation_runs WHERE profile=? AND status IN ('queued','running')",
                             (profile,)).fetchall()
        if any(item["job_id"] == job_id for item in waiting):
            raise PersonalError("job_busy", "该计划已有运行排队或正在执行。", 409)
        if len(waiting) >= 20:
            raise PersonalError("queue_full", "自动化队列繁忙，请稍后重试。", 409)

    def retry_run(self, profile, ident, request_id):
        with self.write() as db:
            prior = self.prior_request(db, profile, request_id, "retry", ident)
            if prior:
                return self.run_info(db, prior)
            row = self.owned(db, "automation_runs", profile, ident)
            if row["status"] != "failed" or not row["job_id"]:
                raise PersonalError("not_retryable", "只有失败的定时计划运行可以从此处重试。", 409)
            job = self.owned(db, "automation_jobs", profile, row["job_id"])
            if job["status"] == "cancelled":
                raise PersonalError("job_closed", "该计划已取消。", 409)
            self.check_queue(db, profile, job["id"])
            return self.run_info(db, self.queue_retry(db, row, self.clock(), request_id=request_id))

    def queue_retry(self, db, row, now, request_id=None):
        return self.enqueue(db, row["profile"], row["job_id"], row["name"], row["spec"], "retry", now,
                            slot=row["scheduled_at"], parent=row["id"], request_id=request_id,
                            attempt=row["attempt"] + 1)

    def cancel_run(self, profile, ident):
        with self.write() as db:
            row = self.owned(db, "automation_runs", profile, ident)
            now = self.clock()
            if row["status"] == "queued":
                db.execute("UPDATE automation_runs SET status='cancelled',finished_at=?,reason=? WHERE id=?",
                           (now, "运行在开始前取消。", ident))
                self.event(db, ident, now, "取消运行", "cancelled", "运行在开始前取消。")
            elif row["status"] == "running" and not row["stop_requested"]:
                db.execute("UPDATE automation_runs SET stop_requested=1 WHERE id=?", (ident,))
                self.event(db, ident, now, "收到取消请求", "running", "当前步骤结束后停止。")
            elif row["status"] not in ("running", "cancelled"):
                raise PersonalError("run_closed", "此运行已结束或正在等待权限审批。", 409)
            return self.run_info(db, self.owned(db, "automation_runs", profile, ident), detail=True)

    def queue_due(self, db, now):
        for job in db.execute("SELECT * FROM automation_jobs WHERE status='active' AND next_at<=? "
                              "ORDER BY next_at LIMIT 100", (now,)).fetchall():
            spec = json.loads(job["spec"])
            slot = most_recent_slot(spec, job["next_at"], now)
            missed = now - slot > 8
            skipped = missed and spec["missed"] == "skip"
            trigger = "recovery" if missed and not skipped else "schedule"
            existing = db.execute("SELECT 1 FROM automation_runs WHERE job_id=? AND scheduled_at=? "
                                  "AND trigger IN ('schedule','recovery')", (job["id"], slot)).fetchone()
            if not existing:
                self.enqueue(db, job["profile"], job["id"], job["name"], job["spec"], trigger, now,
                             slot=slot, skipped=skipped)
            due = next_slot(spec, now)
            db.execute("UPDATE automation_jobs SET next_at=?,status=?,revision=revision+1 WHERE id=?",
                       (due, "active" if due is not None else "done", job["id"]))

    def claim(self, owner):
        with self.write() as db:
            now = self.clock()
            stale = db.execute("SELECT * FROM automation_runs WHERE status='running' AND lease_until<=?", (now,)).fetchall()
            for row in stale:
                status = "cancelled" if row["stop_requested"] else "failed"
                reason = "服务中断，运行租约已过期。"
                self.end(db, row, now, status, reason)
            self.queue_due(db, now)
            if db.execute("SELECT 1 FROM automation_runs WHERE status='running' LIMIT 1").fetchone():
                return None
            row = db.execute("SELECT * FROM automation_runs WHERE status='queued' ORDER BY queued_at,id LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE automation_runs SET status='running',started_at=?,lease_until=?,owner=? WHERE id=?",
                       (now, now + 90, owner, row["id"]))
            self.event(db, row["id"], now, "开始执行", "running", "执行器已领取本次运行。")
            return dict(row, started_at=now)

    def begin_tool(self, run_id, owner, name):
        with self.write() as db:
            row = db.execute("SELECT * FROM automation_runs WHERE id=? AND owner=? AND status='running'",
                             (run_id, owner)).fetchone()
            if row is None or row["stop_requested"] or row["lease_until"] <= self.clock():
                return False
            self.event(db, run_id, self.clock(), "权限校验", "done", "已核对当前工具配置与只读执行范围。")
            self.event(db, run_id, self.clock(), name, "running", "开始调用工具。")
            return True

    def end(self, db, row, now, status, reason, result=None):
        db.execute("UPDATE automation_runs SET status=?,finished_at=?,lease_until=NULL,owner=NULL,reason=?,result=? "
                   "WHERE id=?", (status, now, reason, json_text(result) if result is not None else None, row["id"]))
        labels = {"done": "运行完成", "failed": "运行失败", "cancelled": "取消运行"}
        self.event(db, row["id"], now, labels[status], status, reason or "结果已保存在本次运行中。")
        if status == "failed" and row["attempt"] == 1 and json.loads(row["spec"])["retries"] == 1:
            job = db.execute("SELECT status FROM automation_jobs WHERE id=?", (row["job_id"],)).fetchone()
            if job and job["status"] not in ("cancelled", "paused"):
                retry = self.queue_retry(db, row, now)
                self.event(db, row["id"], now, "安排重试", "done", "已生成一次新的运行记录。",
                           data={"下一次运行": retry["id"]})

    def finish(self, run_id, owner, status, *, reason="", result=None, tool_event=None):
        with self.write() as db:
            now = self.clock()
            row = db.execute("SELECT * FROM automation_runs WHERE id=? AND owner=? AND status='running' AND lease_until>?",
                             (run_id, owner, now)).fetchone()
            if row is None:
                return
            if tool_event:
                self.event(db, run_id, now, **tool_event)
            if row["stop_requested"]:
                status, reason = "cancelled", "本次运行已取消，保留已完成步骤。"
            self.end(db, row, now, status, reason, result)

    def run(self, profile, ident):
        with self.connect() as db:
            db.execute("BEGIN")
            return self.run_info(db, self.owned(db, "automation_runs", profile, ident), detail=True)

    def runs(self, profile, range_key, job_id=None):
        conditions, params = ["profile=?"], [profile]
        if range_key != "all":
            today = datetime.fromtimestamp(self.clock(), ZONES["Asia/Shanghai"]).date()
            day = today - timedelta(days=6 if range_key == "7" else 0)
            conditions.append("queued_at>=?")
            params.append(datetime.combine(day, wall_time.min, ZONES["Asia/Shanghai"]).timestamp())
        if job_id:
            conditions.append("job_id=?")
            params.append(job_id)
        scope = " WHERE " + " AND ".join(conditions)
        with self.connect() as db:
            db.execute("BEGIN")
            if job_id:
                self.owned(db, "automation_jobs", profile, job_id)
            summary = db.execute("""SELECT count(*) total,
                count(CASE WHEN status='done' THEN 1 END) succeeded,
                count(CASE WHEN status='failed' THEN 1 END) failed,
                count(CASE WHEN status IN ('queued','running','waiting') THEN 1 END) active,
                avg(CASE WHEN status IN ('done','failed') THEN max(0,finished_at-started_at)*1000 END) mean_ms
                FROM automation_runs""" + scope, params).fetchone()
            records = [self.run_info(db, row) for row in db.execute(
                "SELECT * FROM automation_runs" + scope + " ORDER BY queued_at DESC,id LIMIT 200", params)]
            return {"summary": dict(summary), "runs": records}

    def agent_log(self, profile, *, started, steps, calls, tokens, approval_id=None, failed=False):
        with self.write() as db:
            now = self.clock()
            ident = str(uuid4())
            status = "waiting" if approval_id else "failed" if failed or any(step["status"] == "failed" for step in steps) else "done"
            db.execute("""INSERT INTO automation_runs
                (id,profile,name,spec,trigger,status,queued_at,started_at,finished_at,attempt,model_calls,tokens,approval_id)
                VALUES (?,?,'对话工具运行','{}','chat',?,?,?,?,1,?,?,?)""",
                       (ident, profile, status, started, started, now, calls, tokens, approval_id))
            for step in steps:
                self.event(db, ident, step["at"], step["name"], step["status"], step["detail"],
                           duration_ms=step["duration_ms"])

    def reconcile_approvals(self, profile, approvals):
        with self.write() as db:
            waiting = db.execute("SELECT id,approval_id FROM automation_runs WHERE profile=? AND status='waiting'",
                                 (profile,)).fetchall()
            for row in waiting:
                approval = approvals.get(row["approval_id"])
                if not approval or approval["status"] == "pending":
                    continue
                status = "done" if approval["status"] == "approved" and approval["task_id"] else "cancelled"
                detail = {"approved": "审批通过并取得创建任务回执。",
                          "rejected": "用户拒绝本次任务写入。", "expired": "任务写入审批已过期。"}[approval["status"]]
                at = approval["decided"] or approval["expires"]
                db.execute("UPDATE automation_runs SET status=?,reason=? WHERE id=?", (status, detail, row["id"]))
                self.event(db, row["id"], at, "权限审批结果", status, detail)
