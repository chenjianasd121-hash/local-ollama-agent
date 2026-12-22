"""Run scheduled read-only tools using the registered local tool boundaries."""

import json
import logging
import sqlite3
from datetime import datetime
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from agent_tool_handlers import ToolExecutionError, ToolInputError, calculate, query_weather
from agent_tools import validate
from automation_store import ACTIONS, ZONES, AutomationStore
from knowledge_search import search_notes
from personal_store import PersonalError


class AutomationService:
    def __init__(self, directory, tools):
        self.store = AutomationStore(directory)
        self.tools = tools
        self.owner = str(uuid4())
        self.stopping = Event()
        self.changed = Event()
        self.worker = Thread(target=self.loop, name="automation-worker", daemon=True)
        self.worker.start()

    def wake(self):
        self.changed.set()

    def close(self):
        self.stopping.set()
        self.wake()
        self.worker.join(timeout=2)

    def loop(self):
        while not self.stopping.is_set():
            try:
                run = self.store.claim(self.owner)
                if run:
                    self.execute(run)
                    continue
            except Exception:
                logging.exception("本机自动化执行器暂不可用。")
            self.changed.wait(0.75)
            self.changed.clear()

    def execute(self, run):
        spec = json.loads(run["spec"])
        tool = spec["tool"]
        name = ACTIONS[tool]
        started = monotonic()
        permitted = False
        outcome, reason, result = "done", "", None
        try:
            if self.tools is None:
                raise PersonalError("tools_unavailable", "当前工具配置不可用。")
            setting = self.tools.get_settings(run["profile"], tool)
            if not setting["enabled"] or not setting["configured"]:
                raise PersonalError("tool_disabled", "该工具已停用或尚未配置。")
            permitted = self.store.begin_tool(run["id"], self.owner, name)
            if not permitted:
                self.store.finish(run["id"], self.owner, "cancelled", reason="工具启动前已取消。")
                return
            result = self.invoke(tool, spec, run)
        except (ToolExecutionError, PersonalError, ToolInputError) as error:
            outcome, reason = "failed", str(error)
        except (OSError, sqlite3.Error, UnicodeError, ValueError):
            outcome, reason = "failed", "工具执行暂不可用，请检查配置后重试。"
        event = {
            "name": name if permitted else "权限校验",
            "status": outcome,
            "detail": reason or "工具结果已核对并保存。",
            "duration_ms": round((monotonic() - started) * 1000),
            "data": result,
        }
        self.store.finish(run["id"], self.owner, outcome, reason=reason, result=result, tool_event=event)

    @staticmethod
    def invoke(tool, spec, run):
        content = spec["content"]
        if tool == "calculate":
            validate(tool, {"expression": content})
            result = calculate(content)
            return {"算式": result["expression"], "结果": result["result_text"]}
        if tool == "search_notes":
            validate(tool, {"query": content})
            hits = search_notes(content, file_limit=32, byte_limit=128 * 1024)
            return {"关键词": "已隐藏", "匹配条数": len(hits["results"])}
        at = run["scheduled_at"] or run["queued_at"]
        day = datetime.fromtimestamp(at, ZONES[spec["zone"]]).date().isoformat()
        validate(tool, {"city": content, "date": day})
        weather = query_weather(content, day)
        return {"城市": weather["city"], "日期": weather["date"], "最低气温 °C": weather["temperature_min_c"],
                "最高气温 °C": weather["temperature_max_c"], "来源": weather["source"]}
