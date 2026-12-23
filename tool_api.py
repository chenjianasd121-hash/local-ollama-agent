"""Same-origin tool configuration and approval endpoints."""

import sqlite3

from personal_api import integer
from personal_store import PersonalError, not_found
from rag_api import identifier, read_json
from rag_store import RagError
from agent_tools import TOOLS
from agent_tool_handlers import ToolExecutionError, ToolInputError
from mcp_local import TOOL_ID as MCP_TOOL_ID, discover, text_length
from personal_store import guard_memory
from request_trace import trace_step
from reference_tools import SEARCH_NAME


PATH = "/api/tools"


def served(handler, method):
    path = handler.path
    if path != PATH and not path.startswith(f"{PATH}/"):
        return False
    try:
        store = handler.server.tools
        if not store:
            raise PersonalError("tools_unavailable", "本机工具设置和审批暂不可用。", 503)
        profile = identifier(handler.headers.get("X-Local-Profile"))
        segments = path[len(PATH):].split("/")[1:]
        status, payload = dispatch(handler, store, profile, method, segments)
    except (PersonalError, RagError) as error:
        status, payload = error.status, {"code": error.code, "error": str(error)}
    except ToolInputError as error:
        status, payload = 400, {"code": "invalid_tool_input", "error": str(error)}
    except ToolExecutionError as error:
        status, payload = 502, {"code": "mcp_unavailable", "error": str(error)}
    except sqlite3.Error:
        status, payload = 503, {"code": "storage", "error": "本机审批数据库暂不可用。"}
    handler.send_json(status, payload)
    return True


def dispatch(handler, store, profile, method, segments):
    if not segments and method == "GET":
        return 200, {"tools": store.list_tools(profile)}
    if segments == ["approvals"] and method == "GET":
        return 200, {"approvals": store.list_approvals(profile)}
    if segments == ["mcp", "tools"] and method == "GET":
        require_mcp(store, profile)
        return 200, {"tools": discover()}
    if segments == ["mcp", "call"] and method == "POST":
        require_mcp(store, profile)
        body = read_json(handler, {"tool", "text"}, {"tool", "text"})
        if body["tool"] != MCP_TOOL_ID or not isinstance(body["text"], str):
            raise ToolInputError("仅可调用已登记的本机字符统计工具。")
        guard_memory(body["text"])
        return 200, {"result": text_length(body["text"])}
    if len(segments) == 1 and segments[0] in TOOLS and method == "PATCH":
        values = read_json(handler, {"enabled", "revision"}, {"enabled", "revision"})
        if type(values["enabled"]) is not bool:
            raise PersonalError("invalid_setting", "工具开关必须为布尔值。")
        tool = store.configure(profile, segments[0], integer(values["revision"], minimum=0), enabled=values["enabled"])
        return 200, {"tool": tool}
    if len(segments) == 2 and segments[0] in {"weather", SEARCH_NAME} and segments[1] == "configure" and method == "POST":
        values = read_json(handler, {"confirmed", "revision"}, {"confirmed", "revision"})
        if values["confirmed"] is not True:
            raise PersonalError("confirmation_required", "请确认外部服务的联网范围。")
        return 200, {"tool": store.configure(profile, segments[0], integer(values["revision"], minimum=0))}
    if len(segments) == 3 and segments[0] == "approvals" and segments[2] == "decision" and method == "POST":
        ident = identifier(segments[1])
        decision = read_json(handler, {"decision"}, {"decision"})["decision"]
        if decision not in ("approve", "reject"):
            raise PersonalError("invalid_decision", "请选择批准或拒绝。")

        def linked(session, approval_id):
            conversation = handler.server.store.load(profile, session)
            return conversation is not None and any(entry.get("approval_id") == approval_id
                                                    for entry in conversation.entries)

        with trace_step("approval", decision=decision) as step:
            approval = store.decide(profile, ident, decision, linked)
            step["status"] = approval["status"]
        return 200, {"approval": approval}
    raise not_found()


def require_mcp(store, profile):
    if not store.get_settings(profile, MCP_TOOL_ID)["enabled"]:
        raise PersonalError("tool_disabled", "请先在工具中心启用本机 MCP 示例。", 403)
