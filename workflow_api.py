"""Loopback API for user-requested local workflows and their downloadable reports."""

import re
import sqlite3

from chat_documents import MIME
from ollama_models import model_tag
from rag_api import identifier, read_json, scope_from, text
from rag_store import RagError, missing


PATH = "/api/workflows"
FIELDS = {"request_id", "title", "question", "scope", "expression", "format", "model", "skill", "mode", "start_paused"}
EXPRESSION = re.compile(r"[0-9.eE+\-*/÷×−^()%\s]+")


def served(handler, method):
    if handler.path != PATH and not handler.path.startswith(PATH + "/"):
        return False
    try:
        service = handler.server.workflow
        if service is None:
            raise RagError("workflow_unavailable", "本机工作流服务暂不可用。", 503)
        profile = identifier(handler.headers.get("X-Local-Profile"))
        parts = handler.path.removeprefix(PATH).split("/")[1:]
        if len(parts) == 3 and parts[1] == "artifacts" and method == "GET":
            file = service.store.download(profile, identifier(parts[0]), identifier(parts[2]))
            handler.send_body(200, file.content, MIME[file.format], filename=file.filename)
            return True
        status, response = dispatch(handler, service, profile, parts, method)
    except RagError as error:
        status, response = error.status, {"code": error.code, "error": str(error)}
    except sqlite3.Error:
        status, response = 503, {"code": "workflow_storage", "error": "本机工作流数据暂不可访问。"}
    handler.send_json(status, response)
    return True


def dispatch(handler, service, profile, parts, method):
    if not parts and method == "GET":
        return 200, {"workflows": service.store.list(profile)}
    if not parts and method == "POST":
        body = read_json(handler, FIELDS, FIELDS - {"model", "skill", "mode", "start_paused"})
        scope = scope_from(body["scope"])
        if service.rag is None:
            raise RagError("rag_unavailable", "知识库暂不可用。", 503)
        with service.rag.store.connect() as db:
            service.rag.store.library(db, profile, scope["library_id"], active=True)
            if scope["document_id"]:
                row = service.rag.store.document(db, profile, scope["document_id"], active=True)
                if row["library_id"] != scope["library_id"]:
                    raise missing()
        expression = text(body["expression"], 130, required=True)
        if expression.count("$value") != 1 or not EXPRESSION.fullmatch(expression.replace("$value", "1")):
            raise RagError("workflow_expression", "算式须包含一个 $value，用来引用知识库中的数值。")
        output_format = text(body["format"], 5, required=True)
        if output_format not in {"pdf", "docx", "both"}:
            raise RagError("workflow_format", "报告格式应为 PDF、Word 或两种格式。")
        spec = {"title": text(body["title"], 80, required=True), "question": text(body["question"], 1000, required=True),
                "scope": scope, "expression": expression, "format": output_format}
        start_paused = body.get("start_paused", False)
        if type(start_paused) is not bool:
            raise RagError("workflow_start", "初始暂停设置必须为布尔值。")
        if start_paused:
            spec["start_paused"] = True
        if "mode" in body:
            mode = text(body["mode"], 8, required=True)
            if mode not in {"fixed", "adaptive"}:
                raise RagError("workflow_mode", "请选择固定工作流或自适应复核。")
            spec["mode"] = mode
        if "model" in body:
            spec["model"] = model_tag(text(body["model"], 128, required=True))
        if "skill" in body:
            spec["skill"] = text(body["skill"], 40, required=True)
            service.load_skill(profile, spec)
        result, created = service.store.submit(profile, identifier(body["request_id"]), spec)
        service.changed.set()
        return (202 if created else 200), {"workflow": result}
    if len(parts) == 1 and method == "GET":
        ident = identifier(parts[0])
        session = service.store.pending_chat_session(profile, ident)
        if session:
            conversation = handler.server.store.load(profile, session)
            if conversation is None or not any(item.get("workflow_id") == ident for item in conversation.entries):
                raise missing()
            service.store.activate_chat(profile, ident)
            service.changed.set()
        return 200, {"workflow": service.store.get(profile, ident)}
    if len(parts) == 2 and parts[1] == "evidence" and method == "POST":
        choice = identifier(read_json(handler, {"choice_id"}, {"choice_id"})["choice_id"])
        result = service.store.choose_evidence(profile, identifier(parts[0]), choice)
        service.changed.set()
        return 200, {"workflow": result}
    if len(parts) == 2 and parts[1] == "actions" and method == "POST":
        value = read_json(handler, {"action"}, {"action"})["action"]
        if not isinstance(value, str) or value not in {"pause", "cancel", "resume"}:
            raise RagError("workflow_action", "请选择暂停、取消或恢复。")
        result = service.store.action(profile, identifier(parts[0]), value)
        service.changed.set()
        return 200, {"workflow": result}
    raise missing()
