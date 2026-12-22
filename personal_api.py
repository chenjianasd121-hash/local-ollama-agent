"""Versioned local endpoints for memory and manual tasks."""

import re
import sqlite3
from datetime import date
from urllib.parse import parse_qs, urlsplit

from personal_store import CATEGORIES, MAX_STEPS, PRIORITIES, PersonalError, due_value, not_found
from rag_api import identifier, option, read_json, version
from rag_store import RagError


PREFIX = "/api/v1/personal/"
REMEMBER = re.compile(r"^(?:请记住|帮我记住|记住这条)[：:]\s*(.+)$", re.S)


def asks_to_remember(question):
    return REMEMBER.fullmatch(question) is not None


def field(value, limit, *, required=False, multiline=False):
    if not isinstance(value, str):
        raise PersonalError("invalid_field", "请使用文本字段。")
    value = value.strip()
    unsafe = any(ord(char) < 32 and (not multiline or char not in "\r\n\t") or ord(char) == 127 for char in value)
    if unsafe or len(value) > limit or (required and not value):
        raise PersonalError("invalid_field", f"请填写有效内容，最多 {limit} 个字符。")
    return value.replace("\r\n", "\n").replace("\r", "\n")


def integer(value, *, minimum=1):
    if type(value) is not int or not minimum <= value <= 999_999_999:
        raise PersonalError("invalid_number", "版本或位置标识无效。")
    return value


def choice(value, allowed, label):
    value = field(value, 30, required=True)
    if value not in allowed:
        raise PersonalError("invalid_choice", f"{label}不受支持。")
    return value


def expiry(value):
    value = field(value, 10)
    if value:
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError as error:
            raise PersonalError("invalid_expiry", "请输入有效的到期日（YYYY-MM-DD）。") from error
    return value


def memory_fields(fields, *, create=False):
    result = {}
    if "title" in fields:
        result["title"] = field(fields["title"], 70, required=True)
    if "content" in fields:
        result["content"] = field(fields["content"], 650, required=True, multiline=True)
    if "category" in fields or create:
        result["category"] = choice(fields.get("category", "preference"), CATEGORIES, "记忆类型")
    if "expires" in fields or create:
        result["expires"] = expiry(fields.get("expires", ""))
    if "state" in fields:
        result["state"] = choice(fields["state"], {"active", "disabled"}, "记忆状态")
    return result


def task_fields(fields, *, create=False):
    result = {}
    if "title" in fields:
        result["title"] = field(fields["title"], 85, required=True)
    if "description" in fields or create:
        result["description"] = field(fields.get("description", ""), 600, multiline=True)
    if "priority" in fields or create:
        result["priority"] = choice(fields.get("priority", "normal"), PRIORITIES, "优先级")
    if "due" in fields or create:
        result["due"] = due_value(field(fields.get("due", ""), 16))
    if "steps" in fields:
        raw = fields["steps"]
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS:
            raise PersonalError("invalid_steps", f"请提供 1 至 {MAX_STEPS} 个子任务。")
        result["steps"] = [field(step, 150, required=True) for step in raw]
        if len(set(result["steps"])) != len(result["steps"]):
            raise PersonalError("duplicate_step", "子任务名称不能重复。")
    return result


def add_from_chat(handler, store, profile, request):
    session = identifier(request.get("id"))
    revision = integer(request.get("revision"))
    index = integer(request.get("index"), minimum=0)
    conversation = handler.server.store.load(profile, session)
    if not conversation or index >= len(conversation.entries) or conversation.entries[index]["role"] != "user":
        raise not_found()
    if conversation.revision != revision:
        raise PersonalError("conflict", "会话已更新，请刷新后再选择来源。", 409)
    content = field(conversation.entries[index]["content"], 650, required=True, multiline=True)
    return store.add_memory(profile, {"title": "来自对话的候选", "content": content,
                                      "category": choice(request.get("category", "preference"), CATEGORIES, "记忆类型")},
                            source=("chat", session, "手动选取的对话内容"), candidate=True)


def add_from_task(store, profile, request):
    ident = identifier(request.get("id"))
    task = store.get_task(profile, ident)
    if task["state"] != "done":
        raise PersonalError("task_incomplete", "请在任务完成后保存任务记忆。", 409)
    if task["version"] != integer(request.get("version")):
        raise PersonalError("conflict", "任务已更新，请刷新后重试。", 409)
    content = field(task["description"] or task["title"], 650, required=True, multiline=True)
    return store.add_memory(profile, {"title": task["title"][:70], "content": content, "category": "task"},
                            source=("task", ident, "已完成任务"), candidate=True)


def maybe_propose(store, profile, session, question):
    if not store:
        return None
    match = REMEMBER.fullmatch(question)
    if not match:
        return None
    try:
        content = field(match[1], 650, required=True, multiline=True)
        category = "preference" if content.startswith(("我", "以后", "回复")) else "project"
        store.add_memory(profile, {"title": "来自对话的候选", "content": content, "category": category},
                         source=("chat", session, "对话中的记住指令"), candidate=True)
        return "candidate"
    except PersonalError as error:
        return {"sensitive_memory": "blocked", "memory_duplicate": "duplicate"}.get(error.code, "unavailable")
    except sqlite3.Error:
        return "unavailable"


def served(handler, method):
    if not handler.path.startswith(PREFIX):
        return False
    try:
        store = handler.server.personal
        if not store:
            raise PersonalError("personal_unavailable", "本机记忆和任务暂不可用。", 503)
        profile = identifier(handler.headers.get("X-Local-Profile"))
        url = urlsplit(handler.path)
        segments = url.path.removeprefix(PREFIX).strip("/").split("/")
        try:
            query = parse_qs(url.query, keep_blank_values=True, max_num_fields=8)
        except ValueError as error:
            raise PersonalError("invalid_query", "查询条件无效。") from error
        status, payload = dispatch(handler, store, profile, method, segments, query)
    except (PersonalError, RagError) as error:
        status, payload = error.status, {"code": error.code, "error": str(error)}
    except sqlite3.Error:
        status, payload = 503, {"code": "storage", "error": "本机记忆或任务数据库暂时不可用。"}
    handler.send_json(status, payload)
    return True


def dispatch(handler, store, profile, method, segments, query):
    if segments == ["memories"]:
        if method == "GET":
            settings, memories = store.list_memories(profile)
            return 200, {"settings": settings, "memories": memories}
        if method == "POST":
            values = read_json(handler, {"title", "content", "category", "expires"}, {"title", "content"})
            return 201, {"memory": store.add_memory(profile, memory_fields(values, create=True))}
    if segments == ["memory-settings"] and method == "PATCH":
        values = read_json(handler, {"enabled", "revision"}, {"enabled", "revision"})
        if type(values["enabled"]) is not bool:
            raise PersonalError("invalid_setting", "记忆开关必须为布尔值。")
        return 200, {"settings": store.set_enabled(profile, values["enabled"], integer(values["revision"], minimum=0))}
    if segments == ["memory-candidates"] and method == "POST":
        values = read_json(handler, {"source", "id", "index", "revision", "category", "version"}, {"source", "id"})
        if values["source"] == "chat":
            return 201, {"memory": add_from_chat(handler, store, profile, values)}
        if values["source"] == "task":
            return 201, {"memory": add_from_task(store, profile, values)}
        raise PersonalError("invalid_source", "不支持此记忆来源。")
    if segments[0] == "memories" and len(segments) == 2:
        ident = identifier(segments[1])
        if method == "PATCH":
            values = read_json(handler, {"title", "content", "category", "expires", "state", "version"}, {"version"})
            return 200, {"memory": store.edit_memory(profile, ident, integer(values.pop("version")), memory_fields(values))}
        if method == "DELETE":
            store.delete_memory(profile, ident, version(option(query, "version")))
            return 200, {"deleted": True}
    if segments == ["tasks"]:
        if method == "GET":
            return 200, {"tasks": store.list_tasks(profile)}
        if method == "POST":
            values = read_json(handler, {"title", "description", "priority", "due", "steps"}, {"title", "steps"})
            return 201, {"task": store.add_task(profile, task_fields(values, create=True))}
    if segments[0] == "tasks" and len(segments) in (2, 3):
        ident = identifier(segments[1])
        if len(segments) == 2 and method == "GET":
            return 200, {"task": store.get_task(profile, ident)}
        if len(segments) == 2 and method == "PATCH":
            values = read_json(handler, {"title", "description", "priority", "due", "steps", "version"}, {"version"})
            return 200, {"task": store.edit_task(profile, ident, integer(values.pop("version")), task_fields(values))}
        if len(segments) == 3 and segments[2] == "actions" and method == "POST":
            values = read_json(handler, {"action", "version", "step_id", "done", "reason"}, {"action", "version"})
            action = choice(values["action"], {"start", "step", "complete", "fail", "recover"}, "任务动作")
            if action == "step" and type(values.get("done")) is not bool:
                raise PersonalError("invalid_step", "请提供子任务的完成状态。")
            task = store.task_action(profile, ident, integer(values["version"]), action,
                                     step_id=identifier(values.get("step_id")) if action == "step" else None,
                                     done=values.get("done"),
                                     reason=field(values.get("reason"), 350, required=True) if action == "fail" else "")
            return 200, {"task": task}
    raise not_found()
