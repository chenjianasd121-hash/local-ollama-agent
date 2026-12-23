"""Limited MCP client for the bundled, explicitly enabled stdio sample."""

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Thread
from time import monotonic

from agent_tool_handlers import ToolExecutionError, ToolInputError
from mcp_sample_server import TOOL_NAME, TOOL_SCHEMA, VERSION
from request_trace import trace_step


SERVER_SCRIPT = Path(__file__).with_name("mcp_sample_server.py")
TOOL_ID = "mcp_text_length"
TIMEOUT = 5
FRAME_BYTES = 12_288


def read_stdout(pipe, responses):
    try:
        while line := pipe.readline(FRAME_BYTES + 1):
            if len(line) > FRAME_BYTES:
                break
            responses.put_nowait(line)
    except (OSError, Full):
        pass
    finally:
        try:
            responses.put_nowait(None)
        except Full:
            pass


@contextmanager
def session():
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ}
    try:
        with subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-u", str(SERVER_SCRIPT)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            responses = Queue(maxsize=8)
            reader = Thread(target=read_stdout, args=(process.stdout, responses), daemon=True)
            reader.start()
            deadline, serial = monotonic() + TIMEOUT, 0

            def send(method, params=None, *, notify=False):
                nonlocal serial
                serial += 1
                body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
                if not notify:
                    body["id"] = serial
                process.stdin.write(json.dumps(body, ensure_ascii=False).encode("utf-8") + b"\n")
                process.stdin.flush()
                if notify:
                    return None
                line = responses.get(timeout=max(0.01, deadline - monotonic()))
                reply = json.loads(line) if line is not None else {}
                if (reply.get("jsonrpc") != "2.0" or reply.get("id") != serial
                        or not isinstance(reply.get("result"), dict)):
                    raise ToolExecutionError("本机 MCP 返回了无效结果。")
                return reply["result"]

            try:
                initialized = send("initialize", {"protocolVersion": VERSION, "capabilities": {},
                                                  "clientInfo": {"name": "local-ollama-agent", "version": "1.0"}})
                if initialized.get("protocolVersion") != VERSION or "tools" not in initialized.get("capabilities", {}):
                    raise ToolExecutionError("本机 MCP 协议或能力不匹配。")
                send("notifications/initialized", notify=True)
                yield send
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=0.4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                reader.join(timeout=0.4)
    except (Empty, subprocess.SubprocessError, OSError, ValueError, UnicodeError, AttributeError) as error:
        raise ToolExecutionError("本机 MCP 启动失败、响应无效或超过时限。") from error


def discovered(send):
    tools = send("tools/list").get("tools")
    if not isinstance(tools, list) or len(tools) != 1 or not isinstance(tools[0], dict):
        raise ToolExecutionError("本机 MCP 工具清单无效。")
    tool = tools[0]
    if tool.get("name") != TOOL_NAME or tool.get("inputSchema") != TOOL_SCHEMA:
        raise ToolExecutionError("本机 MCP 工具名称或结构未获授权。")
    return {"name": TOOL_ID, "source": "内置 MCP 示例", "permission": "read", "inputSchema": TOOL_SCHEMA}


def discover():
    with trace_step("mcp", operation="discover"), session() as send:
        return [discovered(send)]


def text_length(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 256 or not text.strip():
        raise ToolInputError("请输入 1 至 256 个字符。")
    with trace_step("mcp", operation="call", tool=TOOL_ID), session() as send:
        discovered(send)
        result = send("tools/call", {"name": TOOL_NAME, "arguments": {"text": text}})
        content = result.get("content")
        if (result.get("isError") or not isinstance(content, list) or len(content) != 1
                or not isinstance(content[0], dict) or content[0].get("type") != "text"):
            raise ToolExecutionError("本机 MCP 返回的字符数不可用。")
        count = int(content[0]["text"])
        if count != len(text):
            raise ToolExecutionError("本机 MCP 返回的字符数与输入不一致。")
        return {"characters": count}
