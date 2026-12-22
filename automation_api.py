"""Same-origin routes for schedule and execution-log management."""

import sqlite3
from urllib.parse import parse_qs, urlsplit

from automation_store import ACTIONS, PLAN_FIELDS, plan_fields
from personal_api import choice, integer
from personal_store import PersonalError, not_found
from rag_api import identifier, option, read_json
from rag_store import RagError


ROOT = "/api/automation"
REQUIRED_PLAN = PLAN_FIELDS - {"date", "weekday"}


def served(handler, method):
    if not handler.path.startswith(ROOT + "/"):
        return False
    try:
        url = urlsplit(handler.path)
        service = handler.server.automation
        if not service:
            raise PersonalError("automation_unavailable", "本机自动化服务暂不可用。", 503)
        profile = identifier(handler.headers.get("X-Local-Profile"))
        try:
            query = parse_qs(url.query, keep_blank_values=True, max_num_fields=4)
        except ValueError as error:
            raise PersonalError("invalid_query", "查询条件无效。") from error
        status, payload = dispatch(handler, service, profile, method, url.path.removeprefix(ROOT + "/").split("/"), query)
        if method != "GET":
            service.wake()
    except (PersonalError, RagError) as error:
        status, payload = error.status, {"code": error.code, "error": str(error)}
    except sqlite3.Error:
        status, payload = 503, {"code": "automation_storage", "error": "自动化数据库暂时不可用。"}
    handler.send_json(status, payload)
    return True


def with_tools(service, profile):
    tools = service.tools
    settings = {item["name"]: item for item in tools.list_tools(profile)} if tools else {}
    return [{"name": key, "label": label, "enabled": bool(settings.get(key, {}).get("enabled")),
             "configured": bool(settings.get(key, {}).get("configured"))} for key, label in ACTIONS.items()]


def dispatch(handler, service, profile, method, path, query):
    store = service.store
    if path == ["plans"]:
        if method == "GET":
            return 200, {"plans": store.jobs(profile), "tools": with_tools(service, profile),
                         "worker_ready": service.worker.is_alive(), "server_time": store.clock()}
        if method == "POST":
            values = read_json(handler, PLAN_FIELDS, REQUIRED_PLAN)
            return 201, {"plan": store.save_job(profile, plan_fields(values))}

    if path[0] == "plans" and len(path) in (2, 3):
        ident = identifier(path[1])
        if len(path) == 2 and method == "PATCH":
            values = read_json(handler, PLAN_FIELDS | {"revision"}, REQUIRED_PLAN | {"revision"})
            revision = integer(values.pop("revision"))
            return 200, {"plan": store.save_job(profile, plan_fields(values), ident=ident, revision=revision)}
        if len(path) == 3 and method == "POST":
            if path[2] == "state":
                values = read_json(handler, {"action", "revision"}, {"action", "revision"})
                action = choice(values["action"], {"pause", "resume", "cancel"}, "计划状态操作")
                return 200, {"plan": store.set_job_state(profile, ident, action, integer(values["revision"]))}
            if path[2] == "run":
                request_id = identifier(read_json(handler, {"request_id"}, {"request_id"})["request_id"])
                return 202, {"run": store.manual(profile, ident, request_id)}

    if path[0] == "runs":
        if method == "GET" and len(path) in (1, 2):
            if service.tools:
                approvals = {item["id"]: item for item in service.tools.list_approvals(profile)}
                store.reconcile_approvals(profile, approvals)
            if len(path) == 2:
                return 200, {"run": store.run(profile, identifier(path[1]))}
            interval = choice(option(query, "range", "7"), {"all", "today", "7"}, "时间范围")
            job = option(query, "plan")
            return 200, store.runs(profile, interval, identifier(job) if job else None)
        if method == "POST" and len(path) == 3:
            ident = identifier(path[1])
            if path[2] == "retry":
                request_id = identifier(read_json(handler, {"request_id"}, {"request_id"})["request_id"])
                return 202, {"run": store.retry_run(profile, ident, request_id)}
            if path[2] == "cancel":
                read_json(handler, set())
                return 200, {"run": store.cancel_run(profile, ident)}
    raise not_found()
