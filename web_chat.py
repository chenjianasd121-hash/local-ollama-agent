import argparse
import json
import logging
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import quote

from agent_tools import ToolRun, ToolStore
from app_skills import SkillStore, serve_skills
from auth_api import read_cookie, same_workbench, serve_auth
from automation import AutomationService
from automation_api import served as serve_automation
from chat_context import prepare_context
from chat_documents import MIME as DOCUMENT_MIME
from chat_images import MAX_IMAGE_ENCODED, chat_image
from chat_ollama import capture_chat_usage, stream_chat_to, use_local_adapter
from chat_stream import StreamCancelled, StreamTurn
from conversation_store import Conversation, ConversationStore, default_data_dir
from local_agent import execute_tool, run_agent
from local_auth import LocalAuth
from model_lab import served as serve_models
from ollama_models import LocalModel, ModelCatalog, model_tag
from personal_api import asks_to_remember, maybe_propose, served as serve_personal
from personal_store import PersonalError, PersonalStore
from qlora_runtime import AdapterConfig, LABEL as ADAPTER_LABEL, MODEL as ADAPTER_MODEL
from rag_api import identifier, read_json, scope_from, served as serve_rag
from rag_service import DEFAULT_EMBED_MODEL, RagService
from rag_store import RagError
from request_router import MIXED_NOTICE, MODES as ROUTE_MODES, plan_route
from request_trace import ACTIVE_TRACE, Trace, TraceStore, capture_trace, trace_step
from reference_tools import SEARCH_REQUEST, TIME_REQUEST
from tool_api import served as serve_tools
from knowledge_report import report_spec
from uuid import NAMESPACE_URL, uuid5
from workflow import WorkflowService
from workflow_api import served as serve_workflow


ASSETS = Path(__file__).resolve().parent / "web"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/login": ("login.html", "text/html; charset=utf-8"),
    "/login.css": ("login.css", "text/css; charset=utf-8"),
    "/login.js": ("login.js", "text/javascript; charset=utf-8"),
    "/account.js": ("account.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
    "/rag.js": ("rag.js", "text/javascript; charset=utf-8"),
    "/rag.css": ("rag.css", "text/css; charset=utf-8"),
    "/personal.js": ("personal.js", "text/javascript; charset=utf-8"),
    "/personal.css": ("personal.css", "text/css; charset=utf-8"),
    "/tools.js": ("tools.js", "text/javascript; charset=utf-8"),
    "/tools.css": ("tools.css", "text/css; charset=utf-8"),
    "/automation.js": ("automation.js", "text/javascript; charset=utf-8"),
    "/automation.css": ("automation.css", "text/css; charset=utf-8"),
    "/model-lab.js": ("model-lab.js", "text/javascript; charset=utf-8"),
    "/model-lab.css": ("model-lab.css", "text/css; charset=utf-8"),
    "/workflow.js": ("workflow.js", "text/javascript; charset=utf-8"),
    "/skills.js": ("skills.js", "text/javascript; charset=utf-8"),
}
IDENTIFIER = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
CONVERSATIONS_PATH = "/api/conversations"
STREAM_PATH = "/api/chat/stream"
STREAM_CANCEL_PATH = STREAM_PATH + "/cancel"
TRACE_PATH = re.compile(rf"/api/traces/({IDENTIFIER.pattern})")
APPROVAL_PATH = re.compile(rf"/api/tools/approvals/{IDENTIFIER.pattern}/decision")
DOCUMENT_PATH = re.compile(rf"{CONVERSATIONS_PATH}/({IDENTIFIER.pattern})/documents/({IDENTIFIER.pattern})")
CONFLICT = {"error": "对话已更新，请加载最新记录后重试。"}
STORAGE_ERROR = {"error": "目前无法访问本机聊天记录，请稍后重试。"}
MAX_TEXT_REQUEST = 80_000


class ChatServer(ThreadingHTTPServer):
    def __init__(self, port: int, model: str, data_dir: Path | None = None, *,
                 embedding_model=DEFAULT_EMBED_MODEL, require_login=False):
        self.model = model
        self.catalog = ModelCatalog()
        directory = data_dir if data_dir is not None else default_data_dir()
        self.auth = LocalAuth(directory) if require_login else None
        self.adapter = AdapterConfig.load(directory)
        self.adapter_model = (
            LocalModel(ADAPTER_MODEL, tools=True, think_off=False, label=ADAPTER_LABEL,
                       vision=self.adapter.vision_base is not None)
            if self.adapter else None
        )
        self.store = ConversationStore(directory)
        self.traces = None
        try:
            self.traces = TraceStore(directory)
        except sqlite3.Error:
            logging.warning("请求追踪数据库暂不可用。", exc_info=True)
        self.model_report = directory / "model-lab-report.json"
        self.generation = Lock()
        self.streams = {}
        self.streams_lock = Lock()
        self.rag = None
        self.personal = None
        self.tools = None
        self.automation = None
        self.workflow = None
        self.skills = None
        super().__init__(("127.0.0.1", port), ChatHandler)
        try:
            self.rag = RagService(directory, embedding_model, model_lock=self.generation)
        except (OSError, sqlite3.Error, ValueError):
            logging.warning("本机知识库初始化失败，原有聊天服务仍可使用。", exc_info=True)
        try:
            self.personal = PersonalStore(directory)
        except (OSError, sqlite3.Error, ValueError):
            logging.warning("本机记忆和任务初始化失败，原有功能仍可使用。", exc_info=True)
        if self.personal:
            try:
                self.tools = ToolStore(self.personal)
            except (OSError, sqlite3.Error, ValueError):
                logging.warning("本机工具设置和审批初始化失败。", exc_info=True)
            try:
                self.skills = SkillStore(self.personal)
            except (OSError, sqlite3.Error):
                logging.warning("本机 Skills 初始化失败。", exc_info=True)
        try:
            self.automation = AutomationService(directory, self.tools)
        except (OSError, sqlite3.Error, ValueError):
            logging.warning("本机自动化初始化失败，原有工作区仍可使用。", exc_info=True)
        try:
            self.workflow = WorkflowService(directory, self.rag, self.tools, self.traces,
                                            self.catalog, self.adapter, model_tag(model), self.skills)
        except (OSError, sqlite3.Error, ValueError):
            logging.warning("本机工作流初始化失败。", exc_info=True)

    def server_close(self):
        if self.workflow:
            self.workflow.close()
        if self.automation:
            self.automation.close()
        if self.rag:
            self.rag.close()
        super().server_close()


class ChatHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        pass

    def send_body(self, status: int, payload: bytes, content_type: str, *, filename=None, headers=()) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in headers:
            self.send_header(key, value)
        if filename:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename, safe='')}")
        trace = ACTIVE_TRACE.get()
        if trace is not None:
            self.send_header("X-Trace-Id", trace.id)
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, status: int, payload: dict, *, headers=()) -> None:
        trace = ACTIVE_TRACE.get()
        if trace is not None and trace.profile and self.server.traces is not None:
            approval_id = payload.get("approval_id") or (payload.get("approval") or {}).get("id")
            try:
                self.server.traces.save(trace, trace.finish(status, approval_id))
            except sqlite3.Error:
                logging.warning("请求追踪暂不可写。", exc_info=True)
        if self.path == STREAM_PATH and (status == 200 or getattr(self, "stream_started", False)):
            try:
                self.send_event("result" if status == 200 else "error", {"status": status, **payload})
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        self.send_body(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json", headers=headers)

    def send_event(self, event, data):
        if not getattr(self, "stream_started", False):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            trace = ACTIVE_TRACE.get()
            if trace is not None:
                self.send_header("X-Trace-Id", trace.id)
            self.end_headers()
            self.stream_started = True
        encoded = json.dumps(data, ensure_ascii=False)
        self.wfile.write(f"event: {event}\ndata: {encoded}\n\n".encode("utf-8"))
        self.wfile.flush()

    def local_request(self) -> bool:
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (origin is None or origin in {f"http://{host}" for host in hosts})

    def authorize_workspace(self) -> bool:
        if self.server.auth is None:
            return True
        if self.command != "GET" and not same_workbench(self):
            self.send_json(403, {"error": "请从当前工作台提交。"})
            return False
        try:
            profile = self.server.auth.profile(read_cookie(self, "session"))
        except sqlite3.Error:
            self.send_json(503, {"error": "本机登录存储暂不可用。"})
            return False
        if profile is None:
            if self.path == "/":
                self.send_body(303, b"", "text/plain", headers=(("Location", "/login"),))
            else:
                self.send_json(401, {"error": "请登录本地助手。"})
            return False
        del self.headers["X-Local-Profile"]
        self.headers["X-Local-Profile"] = profile
        return True

    def conversation_key(self) -> tuple[str, str | None] | None:
        profile = self.headers.get("X-Local-Profile", "")
        session = None if self.path == CONVERSATIONS_PATH else self.path.removeprefix(f"{CONVERSATIONS_PATH}/")
        if not IDENTIFIER.fullmatch(profile) or (session is not None and not IDENTIFIER.fullmatch(session)):
            self.send_json(400, {"error": "对话标识无效。"})
            return None
        return profile, session

    def download_document(self, session, ident):
        profile = self.headers.get("X-Local-Profile", "")
        if not IDENTIFIER.fullmatch(profile):
            self.send_json(400, {"error": "对话标识无效。"})
            return
        try:
            file = self.server.store.get_document(profile, session, ident)
        except sqlite3.Error:
            self.send_json(503, STORAGE_ERROR)
            return
        if file is None:
            self.send_json(404, {"error": "这个对话中找不到该文件。"})
            return
        self.send_body(200, file.content, DOCUMENT_MIME[file.format], filename=file.filename)

    def do_GET(self) -> None:
        if not self.local_request():
            self.send_json(403, {"error": "请从本机浏览器打开聊天页。"})
            return
        if serve_auth(self, "GET"):
            return
        if self.path in FILES:
            if self.path == "/" and not self.authorize_workspace():
                return
            file, content_type = FILES[self.path]
            self.send_body(200, (ASSETS / file).read_bytes(), content_type)
            return
        if not self.authorize_workspace():
            return
        trace = TRACE_PATH.fullmatch(self.path)
        if trace:
            self.get_trace(trace[1])
            return
        if (serve_models(self, "GET") or serve_workflow(self, "GET") or serve_skills(self, "GET")
                or serve_automation(self, "GET") or serve_tools(self, "GET")
                or serve_personal(self, "GET") or serve_rag(self, "GET")):
            return
        document = DOCUMENT_PATH.fullmatch(self.path)
        if document:
            self.download_document(*document.groups())
            return
        if self.path == "/api/status":
            requested = model_tag(self.server.model)
            engine = {}
            try:
                installed = self.server.catalog.installed()
            except (URLError, TimeoutError, OSError, ValueError):
                if self.server.adapter_model is None:
                    self.send_json(200, {"model": requested, "models": [], "status": "offline", "history": True})
                    return
                installed = {}
                engine["ollama_online"] = False
            if self.server.adapter_model is not None:
                installed = {**installed, ADAPTER_MODEL: self.server.adapter_model}
            default = requested if requested in installed else next(iter(installed), requested)
            self.send_json(200, {
                "model": default,
                "models": [{**model.describe(), "streaming": model.name != ADAPTER_MODEL} for model in installed.values()],
                "status": "ready" if installed else "missing",
                "history": True,
                "routing": True,
                "workflows": self.server.workflow is not None,
                "chat_reports": self.server.workflow is not None,
                "skills": self.server.skills is not None,
                "stream_control": True,
                **engine,
            })
        elif self.path == CONVERSATIONS_PATH or self.path.startswith(f"{CONVERSATIONS_PATH}/"):
            key = self.conversation_key()
            if key is None:
                return
            profile, session = key
            try:
                if session is None:
                    self.send_json(200, {"conversations": self.server.store.list_for(profile)})
                else:
                    conversation = self.server.store.load(profile, session)
                    if conversation is None:
                        self.send_json(404, {"error": "找不到这条对话。"})
                    else:
                        self.send_json(200, conversation.transcript())
            except sqlite3.Error:
                self.send_json(503, STORAGE_ERROR)
        else:
            self.send_json(404, {"error": "页面不存在。"})

    def get_trace(self, ident):
        profile = self.headers.get("X-Local-Profile", "")
        if not IDENTIFIER.fullmatch(profile):
            self.send_json(400, {"error": "工作区标识无效。"})
            return
        try:
            if self.server.traces is None:
                self.send_json(503, {"error": "请求追踪暂不可用。"})
                return
            record = self.server.traces.get(profile, ident)
        except sqlite3.Error:
            self.send_json(503, {"error": "请求追踪暂不可用。"})
            return
        if record is None:
            self.send_json(404, {"error": "找不到该请求记录。"})
            return
        self.send_json(200, {"trace": record})

    def do_DELETE(self) -> None:
        if not self.local_request():
            self.send_json(403, {"error": "请从本机浏览器打开聊天页。"})
            return
        if not self.authorize_workspace():
            return
        if serve_personal(self, "DELETE") or serve_rag(self, "DELETE"):
            return
        if not self.path.startswith(f"{CONVERSATIONS_PATH}/"):
            self.send_json(404, {"error": "接口不存在。"})
            return
        key = self.conversation_key()
        if key is None:
            return
        if not self.server.generation.acquire(blocking=False):
            self.send_json(429, {"error": "模型正在回复，请等这轮结束后再删除。"})
            return
        try:
            self.server.store.delete(*key)
        except sqlite3.Error:
            self.send_json(503, STORAGE_ERROR)
        else:
            self.send_json(200, {"deleted": True})
        finally:
            self.server.generation.release()

    def workspace_write(self, method: str) -> None:
        if not self.local_request():
            self.send_json(403, {"error": "请从本机浏览器打开聊天页。"})
        elif not self.authorize_workspace():
            return
        elif not (serve_skills(self, method) or serve_automation(self, method) or serve_tools(self, method)
                  or serve_personal(self, method) or serve_rag(self, method)):
            self.send_json(404, {"error": "接口不存在。"})

    def do_PATCH(self) -> None:
        self.workspace_write("PATCH")

    def do_PUT(self) -> None:
        self.workspace_write("PUT")

    def do_POST(self) -> None:
        if not self.local_request():
            self.send_json(403, {"error": "请从本机浏览器打开聊天页。"})
            return
        if serve_auth(self, "POST") or not self.authorize_workspace():
            return
        endpoint = {"/api/chat": "chat", STREAM_PATH: "chat_stream", "/api/v1/search": "search",
                    "/api/tools/mcp/call": "mcp"}.get(self.path)
        if APPROVAL_PATH.fullmatch(self.path):
            endpoint = "approval"
        if endpoint is None:
            self.post_local()
            return
        profile = self.headers.get("X-Local-Profile", "")
        with capture_trace(Trace(endpoint, profile if IDENTIFIER.fullmatch(profile) else None)):
            self.post_local()

    def post_local(self) -> None:
        if self.path == STREAM_CANCEL_PATH:
            self.cancel_stream()
            return
        if (serve_workflow(self, "POST") or serve_automation(self, "POST") or serve_tools(self, "POST")
                or serve_personal(self, "POST") or serve_rag(self, "POST")):
            return
        if self.path not in {"/api/chat", STREAM_PATH}:
            self.send_json(404, {"error": "接口不存在。"})
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": "请求需要 JSON 格式。"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_TEXT_REQUEST + MAX_IMAGE_ENCODED:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if length > MAX_TEXT_REQUEST and "image" not in body:
                raise ValueError
            session = body["session"]
            question = body["message"].strip()
            revision = body["revision"]
            think = body["think"]
            name = model_tag(body.get("model", self.server.model))
            profile = self.headers.get("X-Local-Profile", session)
            if not IDENTIFIER.fullmatch(session) or not IDENTIFIER.fullmatch(profile):
                raise ValueError
            if not 0 < len(question) <= 12_000:
                raise ValueError
            if type(think) is not bool or type(revision) is not int or revision < 0:
                raise ValueError
            rag_scope = scope_from(body["rag"]) if "rag" in body else None
            requested_route = body.get("route")
            fallback = body.get("fallback_model")
            has_profile = bool(self.headers.get("X-Local-Profile"))
            if "route" in body and (not isinstance(requested_route, str) or requested_route not in ROUTE_MODES):
                raise RagError("invalid_route", "请求模式无效。")
            if (requested_route == "rag" and not rag_scope) or (rag_scope and requested_route in {"chat", "agent"}):
                raise RagError("invalid_route", "选择知识问答须提供检索范围，聊天或工具模式不接受知识库范围。")
            if (rag_scope or requested_route == "auto") and (len(question) > 2500 or not has_profile):
                raise RagError("invalid_question", "知识问答需要浏览器标识，问题最多 2500 个字符。")
            if "fallback_model" in body:
                if not isinstance(fallback, str) or not 0 < len(fallback) <= 128 or requested_route != "chat" or not has_profile:
                    raise RagError("fallback_scope", "备用模型仅用于带工作区标识的普通聊天。")
                fallback = model_tag(fallback)
                if fallback == name or fallback.casefold().endswith((":cloud", "-cloud")):
                    raise RagError("fallback_model", "请选择不同的本机备用模型。")
            if self.path == STREAM_PATH and (not has_profile or requested_route != "chat" or
                                             "image" in body or name == ADAPTER_MODEL):
                raise RagError("stream_scope", "流式接口目前只支持本机 Ollama 的纯文本普通聊天。")
            stream_id = identifier(body["stream_id"]) if self.path == STREAM_PATH and "stream_id" in body else None
        except RagError as error:
            self.send_json(error.status, {"code": error.code, "error": str(error)})
            return
        except (AttributeError, KeyError, TypeError, ValueError):
            self.send_json(400, {"error": "请输入 1 到 12000 字符的消息。"})
            return
        image = None
        if "image" in body:
            if rag_scope is not None:
                self.send_json(400, {"code": "image_in_rag", "error": "请切回普通对话后发送图片。"})
                return
            try:
                image = chat_image(body["image"])
            except ValueError as error:
                self.send_json(400, {"code": "invalid_image", "error": str(error)})
                return

        if not self.server.generation.acquire(blocking=False):
            self.send_json(429, {"error": "本地模型正在回答另一条消息，请稍后重试。"})
            return
        stream = StreamTurn() if self.path == STREAM_PATH else None
        if stream_id is not None:
            with self.server.streams_lock:
                self.server.streams[profile, stream_id] = stream
        try:
            def delta(value):
                stream.check()
                self.send_event("delta", {"text": value})

            with use_local_adapter(self.server.adapter), stream_chat_to(delta if stream else None):
                status, reply = self.answer(profile, session, question, revision, think, name, rag_scope=rag_scope,
                                            has_profile=has_profile, image=image, requested_route=requested_route,
                                            fallback=fallback, stream=stream)
                if fallback and not getattr(self, "stream_started", False) and reply.get("code") in {
                        "model_unavailable", "model_backend"}:
                    if stream:
                        stream.check()
                    with trace_step("fallback", requested_model=name, model=fallback, reason=reply["code"]):
                        status, reply = self.answer(profile, session, question, revision, think, fallback,
                                                    requested_route=requested_route, image=image, has_profile=has_profile,
                                                    fallback=fallback, requested_model=name, fallback_reason=reply["code"],
                                                    stream=stream)
        except StreamCancelled:
            status, reply = 409, {"code": "stream_cancelled", "error": "已停止生成，本轮未保存。"}
        except sqlite3.Error:
            status, reply = 503, STORAGE_ERROR
        finally:
            if stream_id is not None:
                with self.server.streams_lock:
                    self.server.streams.pop((profile, stream_id), None)
            self.server.generation.release()
        self.send_json(status, reply)

    def cancel_stream(self):
        try:
            profile = identifier(self.headers.get("X-Local-Profile"))
            ident = identifier(read_json(self, {"stream_id"}, {"stream_id"})["stream_id"])
        except RagError as error:
            self.send_json(error.status, {"code": error.code, "error": str(error)})
            return
        with self.server.streams_lock:
            stream = self.server.streams.get((profile, ident))
        if stream is None or not stream.cancel():
            self.send_json(409, {"code": "stream_inactive", "error": "这轮回复已结束或尚未开始。"})
            return
        self.send_json(200, {"cancelled": True})

    def log_tool_run(self, profile, run, usage, *, approval_id=None, failed=False):
        if not self.server.automation or run is None or not run.audit:
            return
        try:
            self.server.automation.store.agent_log(
                profile, started=run.started, steps=run.audit, calls=usage.calls, tokens=usage.tokens,
                approval_id=approval_id, failed=failed,
            )
        except sqlite3.Error:
            logging.warning("对话工具日志暂不可写。", exc_info=True)

    def answer(
        self, profile: str, session: str, question: str, revision: int, think: bool, name: str, *, rag_scope=None,
        has_profile=False, image=None, requested_route=None, fallback=None, requested_model=None, fallback_reason=None,
        stream=None,
    ) -> tuple[int, dict]:
        store = self.server.store
        conversation = store.load(profile, session) or Conversation()
        last_input = [question, think, requested_model or name]
        if rag_scope is not None:
            last_input.append(rag_scope)
        if image:
            last_input.append({"image": image.sha256, "name": image.name})
        if requested_route:
            last_input.append({"route": requested_route})
        if fallback:
            last_input.append({"fallback_model": fallback})
        trace = ACTIVE_TRACE.get()
        if conversation.revision != revision:
            if conversation.revision == revision + 1 and conversation.last_input == last_input:
                if trace is not None:
                    trace.replay = True
                    trace.route = conversation.last_reply.get("route", {}).get("kind")
                self.activate_chat_workflow(profile, conversation.last_reply.get("workflow_id"))
                return 200, conversation.last_reply
            return 409, CONFLICT

        try:
            model = self.server.adapter_model if name == ADAPTER_MODEL and self.server.adapter_model else self.server.catalog.installed().get(name)
            if model is None:
                return 400, {"code": "model_unavailable", "error": "所选模型不在本地聊天模型列表中，请重新选择。"}
            if image and not model.vision:
                return 400, {"code": "vision_required", "error": "请选择支持图片的模型，例如 qwen3.5:4b。"}
            saved_history = conversation.history
            if name != conversation.model:
                saved_history = [
                    {key: value for key, value in message.items() if key in {"role", "content", "images", "_memory_refs", "_memory_capture"}}
                    for message in saved_history
                    if message["role"] in {"user", "assistant"} and not message.get("tool_calls")
                ]
            thinking = model.think_on if think and model.think_on is not None else model.think_off
            rag_result = None
            workflow_id = None
            tool_run = None
            selected, dependencies = [], {}
            memory_capture = rag_scope is None and asks_to_remember(question)
            libraries = self.server.rag.store.list_libraries(profile) if requested_route == "auto" and self.server.rag else []
            prior, anchor_index = previous_knowledge_turn(conversation)
            with trace_step("routing") as step:
                route = plan_route(requested_route, question, libraries, scope=rag_scope, prior=prior,
                                   image=bool(image), memory_capture=memory_capture)
                step.update(route=route.kind, reason=route.reason)
            if trace is not None:
                trace.route = route.kind
            if route.kind == "clarify":
                answer = route.reply
                new_turn = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
            elif route.kind in {"rag", "mixed"}:
                if not self.server.rag:
                    raise RagError("rag_unavailable", "本机知识库暂不可用，请检查数据库。", 503)
                spec = report_spec(question, route.scope, name) if requested_route == "auto" and route.kind == "mixed" else None
                if spec is not None:
                    service = self.server.workflow
                    if service is None:
                        raise RagError("workflow_unavailable", "本机工作流服务暂不可用。", 503)
                    request_id = str(uuid5(NAMESPACE_URL, json.dumps([profile, session, revision, last_input], ensure_ascii=False)))
                    with trace_step("workflow_submit"):
                        service.authorize(profile, "calculate")
                        service.authorize(profile, "generate_document")
                        job, _ = service.store.submit(profile, request_id, spec, chat_session=session)
                        workflow_id = job["id"]
                    answer = "我已提交查证、计算和报告生成。进度、原文和下载入口会显示在这条对话里。"
                elif requested_route == "auto":
                    query = question
                    if route.kind == "mixed":
                        # Retrieve from the user's research clause. This tier does not execute follow-on actions.
                        query = re.split(r"[，,；;。]?\s*(?:然后|再(?:生成|计算|创建|导出|制作|下载)|接着)|\s+then\s+",
                                         question, maxsplit=1, flags=re.I)[0]
                    answer, rag_result = self.server.rag.answer_routed(
                        profile, query, route.scope, model=name, think=thinking, anchor=route.anchor)
                    if route.kind == "mixed":
                        answer += f"\n\n{MIXED_NOTICE}"
                else:
                    answer, rag_result = self.server.rag.answer(profile, question, route.scope, model=name, think=thinking)
                new_turn = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
            else:
                if self.server.personal:
                    history, selected, dependencies = self.server.personal.memory_snapshot(profile, saved_history, question)
                else:
                    history = [item for item in saved_history if not item.get("_memory_refs") and not item.get("_memory_capture")]
                if image or not model.vision:
                    history = [{key: value for key, value in item.items() if key != "images"} for item in history]
                with trace_step("context", history_messages=len(history)) as step:
                    history, recap = prepare_context(history, question)
                    step.update(sent_messages=len(history), recap_chars=len(recap))
                start = len(history)
                text_tool = image is None and (SEARCH_REQUEST.match(question) or TIME_REQUEST.fullmatch(question))
                tools_enabled = route.kind == "agent" and (model.tools or text_tool)
                options = {"model": name, "think": thinking, "history": history,
                           "tools_enabled": tools_enabled, "tool_think": model.think_off}
                if recap:
                    options["recap"] = recap
                if image:
                    options["image"] = image.data
                if self.server.tools and tools_enabled and has_profile:
                    tool_run = ToolRun(self.server.tools, profile, question, execute_tool)
                    options["tool_run"] = tool_run
                elif has_profile and self.server.tools is None:
                    options["tools_enabled"] = False
                if selected:
                    options["memory"] = [{key: item[key] for key in ("title", "category", "content")} for item in selected]
                if memory_capture:
                    options["memory_capture"] = True
                with capture_chat_usage() as usage:
                    try:
                        answer = run_agent(question, **options)
                    except (OSError, ValueError):
                        self.log_tool_run(profile, tool_run, usage, failed=True)
                        raise
                new_turn = history[start:]
                if dependencies and not self.server.personal.valid_dependencies(profile, dependencies):
                    return 409, {"code": "memory_changed", "error": "生成期间记忆已更新，请重新发送。"}
        except RagError as error:
            return error.status, {"code": error.code, "error": str(error)}
        except HTTPError as error:
            if error.code == 404:
                return 502, {"code": "model_unavailable", "error": f"Ollama 中找不到模型 {name}。"}
            return 502, {"code": "model_backend", "error": f"Ollama 返回 HTTP {error.code}，请重试。"}
        except (URLError, TimeoutError):
            return 502, {"code": "model_backend", "error": "连接 Ollama 失败或等待超时，请确认 Ollama 已打开后重试。"}
        except (OSError, ValueError) as error:
            return 502, {"code": "model_backend", "error": str(error)}

        tools = {
            message["tool_name"]: message["content"]
            for message in new_turn
            if message["role"] == "tool"
        }
        approval_id = None
        if tool_run and tool_run.task is not None:
            values, tool_revision = tool_run.task
            try:
                approval_id = self.server.tools.propose(profile, session, question, values, tool_run.trace, tool_revision)
            except PersonalError as error:
                return error.status, {"code": error.code, "error": str(error)}
            tools["create_task"] = ""
        if list(tools) == ["match_job"]:
            report = json.loads(tools["match_job"])
            if "matched" in report:
                matched = "、".join(report["matched"]) or "无"
                missing = "、".join(report["missing"]) or "无"
                answer = f"**已匹配的技能**\n{matched}\n\n**经历中尚未提供证据的技能**\n{missing}"
                new_turn[-1] = {"role": "assistant", "content": answer}
        if image:
            saved_history = [{key: value for key, value in item.items() if key != "images"} for item in saved_history]
        for message in new_turn:
            sanitized = {key: value for key, value in message.items() if key != "thinking"}
            if dependencies:
                sanitized["_memory_refs"] = dependencies
            if memory_capture:
                sanitized["_memory_capture"] = True
            saved_history.append(sanitized)
        conversation.history = saved_history
        conversation.model = name
        conversation.revision += 1
        conversation.last_input = last_input
        conversation.last_reply = {
            "answer": answer, "tools": list(tools), "revision": conversation.revision, "model": name,
        }
        extra = {"rag": rag_result} if rag_result is not None else {}
        extra["route"] = route.describe()
        if fallback_reason:
            extra["model_fallback"] = {"requested": requested_model, "used": name, "reason": fallback_reason}
        if rag_result is not None:
            extra["route"]["anchor_index"] = anchor_index if route.anchor else len(conversation.entries)
        if workflow_id:
            extra["workflow_id"] = workflow_id
        if trace is not None and trace.profile:
            extra["trace_id"] = trace.id
        if tool_run and tool_run.trace:
            extra["tool_trace"] = tool_run.trace
        if tool_run and tool_run.web_sources:
            extra["web_sources"] = tool_run.web_sources
        documents = tool_run.documents if tool_run else ()
        if documents:
            extra["documents"] = [document.describe() for document in documents]
        if approval_id:
            extra["approval_id"] = approval_id
        if selected:
            extra["memory_used"] = [{key: item[key] for key in ("id", "title", "version")} for item in selected]
        conversation.last_reply.update(extra)
        if revision == 0:
            conversation.title = " ".join(question.split())[:36]
        conversation.entries.extend((
            {"role": "user", "content": question, **({"image_name": image.name} if image else {})},
            {"role": "assistant", "content": answer, "tools": list(tools), "model": name, **extra},
        ))
        if stream is not None:
            stream.seal()
        if not store.save(profile, session, revision, conversation, documents=documents):
            return 409, CONFLICT
        self.activate_chat_workflow(profile, workflow_id)
        if tool_run is not None:
            self.log_tool_run(profile, tool_run, usage, approval_id=approval_id)
        proposal = maybe_propose(self.server.personal, profile, session, question) if route.kind == "agent" else None
        return 200, {**conversation.last_reply, "memory_candidate": proposal} if proposal else conversation.last_reply

    def activate_chat_workflow(self, profile, ident):
        if ident and self.server.workflow is not None:
            try:
                self.server.workflow.store.activate_chat(profile, ident)
                self.server.workflow.changed.set()
            except sqlite3.Error:
                logging.warning("对话工作流等待重新连接。", exc_info=True)


def previous_knowledge_turn(conversation):
    if len(conversation.entries) < 2 or not conversation.entries[-1].get("rag"):
        return None, 0
    latest = conversation.entries[-1].get("route", {})
    index = latest.get("anchor_index", len(conversation.entries) - 2)
    scope = latest.get("scope")
    if not scope and conversation.last_input and len(conversation.last_input) > 3:
        scope = conversation.last_input[3]
    if isinstance(scope, dict) and "library_id" in scope and 0 <= index < len(conversation.entries):
        return (scope, conversation.entries[index]["content"]), index
    return None, 0


def main() -> None:
    parser = argparse.ArgumentParser(description="启动本地助手的网页聊天界面。")
    parser.add_argument("--port", type=int, default=8765, help="本地网页端口。")
    parser.add_argument("--model", default="my-local-assistant", help="本机 Ollama 模型名称。")
    parser.add_argument("--data-dir", type=Path, help="保存本机聊天记录的目录。")
    parser.add_argument("--embedding-model", default=DEFAULT_EMBED_MODEL, help="知识库使用的本机 Ollama 嵌入模型。")
    args = parser.parse_args()
    with ChatServer(args.port, args.model, args.data_dir, embedding_model=args.embedding_model, require_login=True) as server:
        print(f"本地助手已启动 http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n已关闭网页服务。")


if __name__ == "__main__":
    main()
