import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier, Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from ollama_models import LocalModel
from web_chat import ChatServer


MODEL = "test:latest"
TOOLS = "/api/tools"
APPROVALS = f"{TOOLS}/approvals"
TASKS = "/api/v1/personal/tasks"
DAY = "2026-12-22"
QUESTION = f"查询上海 {DAY} 天气，用计算器计算温差，然后创建任务。"
TASK = {
    "title": "准备温差提醒",
    "description": "上海当天最高 18.5°C，最低 10°C，温差 8.5°C。",
    "priority": "normal",
    "due": f"{DAY}T20:00",
    "steps": ["核对上海温差", "准备分层穿衣"],
}
FORECAST = {
    "city": "上海", "date": DAY, "timezone": "Asia/Shanghai", "temperature_min_c": 10,
    "temperature_max_c": 18.5, "precipitation_probability_max_percent": 30, "weather_code": 3,
    "source": "Open-Meteo", "source_url": "https://open-meteo.com/", "retrieved_at_utc": f"{DAY}T02:00:00+00:00",
}


def tool_call(name, **arguments):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": name, "arguments": arguments}},
    ]}


class ToolsTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.profile = str(uuid4())
        self.other = str(uuid4())
        self.session = str(uuid4())
        catalog = patch("web_chat.ModelCatalog.installed", return_value={MODEL: LocalModel(MODEL, True)})
        catalog.start()
        self.addCleanup(catalog.stop)

    @contextmanager
    def server(self):
        with ChatServer(0, MODEL, self.directory) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            self.address = f"http://127.0.0.1:{server.server_port}"
            try:
                yield server
            finally:
                server.shutdown()
                thread.join()

    def request(self, path, method="GET", payload=None, *, profile=None, origin=None):
        headers = {"X-Local-Profile": profile or self.profile}
        if origin:
            headers["Origin"] = origin
        if payload is not None:
            headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        try:
            response = urlopen(Request(self.address + path, data=data, headers=headers, method=method), timeout=8)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def chat(self, question, *, revision=0, session=None):
        return self.request("/api/chat", "POST", {"session": session or self.session, "model": MODEL,
                            "message": question, "revision": revision, "think": False})

    def tools(self, **kwargs):
        status, payload = self.request(TOOLS, **kwargs)
        self.assertEqual(status, 200, payload)
        return {item["name"]: item for item in payload["tools"]}

    def approvals(self, **kwargs):
        status, payload = self.request(APPROVALS, **kwargs)
        self.assertEqual(status, 200, payload)
        return {item["id"]: item for item in payload["approvals"]}

    def task_list(self):
        status, payload = self.request(TASKS)
        self.assertEqual(status, 200, payload)
        return payload["tasks"]

    def decide(self, ident, decision, *, fields=None, **kwargs):
        return self.request(f"{APPROVALS}/{ident}/decision", "POST", {"decision": decision, **(fields or {})}, **kwargs)

    def enable_weather(self):
        weather = self.tools()["weather"]
        status, payload = self.request(f"{TOOLS}/weather/configure", "POST",
                                       {"confirmed": True, "revision": weather["revision"]})
        self.assertEqual(status, 200, payload)
        configured = payload["tool"]
        self.assertTrue(configured["configured"])
        self.assertFalse(configured["enabled"])
        status, payload = self.request(f"{TOOLS}/weather", "PATCH",
                                       {"enabled": True, "revision": configured["revision"]})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["tool"]["enabled"])

    def propose_task(self, *, session=None):
        with patch("local_agent.send_chat", return_value=tool_call("create_task", **TASK)) as model:
            status, reply = self.chat("请创建一个任务，名为准备温差提醒。", session=session)
        self.assertEqual(status, 200, reply)
        self.assertEqual(model.call_count, 1)
        ident = reply["approval_id"]
        self.assertEqual(self.approvals()[ident]["status"], "pending")
        return ident

    def test_task_validation_can_be_retried_and_unsubmitted_tasks_are_reported(self):
        missing = tool_call("create_task", title=TASK["title"])
        with self.server():
            with patch("local_agent.send_chat", side_effect=[missing, tool_call("create_task", **TASK)]):
                status, result = self.chat("请创建一个任务，名为准备温差提醒。")
            self.assertEqual(status, 200, result)
            self.assertEqual(self.approvals()[result["approval_id"]]["status"], "pending")
            self.assertEqual(self.task_list(), [])

            falsely_claimed = {"role": "assistant", "content": "任务已创建。"}
            with patch("local_agent.send_chat", side_effect=[missing, falsely_claimed]):
                status, result = self.chat("请创建一个新任务。", session=str(uuid4()))
            self.assertEqual(status, 200, result)
            self.assertIn("任务未提交审批", result["answer"])
            self.assertNotIn("任务已创建", result["answer"])
            self.assertNotIn("approval_id", result)
            self.assertEqual(self.task_list(), [])

    def test_multi_tool_chain_persists_and_approval_creates_one_exact_task(self):
        prior_task = {**TASK, "title": "原有任务"}
        calls = []

        def model(messages, *, tools, **kwargs):
            enabled = {item["function"]["name"] for item in tools}
            self.assertTrue({"weather", "calculate", "create_task"} <= enabled)
            round_number = len(calls)
            calls.append(round_number)
            if round_number == 0:
                return tool_call("weather", city="上海", date=DAY)
            if round_number == 1:
                self.assertEqual(messages[-1]["tool_name"], "weather")
                self.assertEqual(json.loads(messages[-1]["content"])["temperature_min_c"], 10)
                return tool_call("calculate", expression="18.5 - 10")
            self.assertEqual(round_number, 2)
            self.assertEqual(messages[-1]["tool_name"], "calculate")
            self.assertEqual(json.loads(messages[-1]["content"])["result"], 8.5)
            return tool_call("create_task", **TASK)

        with self.server():
            status, payload = self.request(TASKS, "POST", prior_task)
            self.assertEqual(status, 201, payload)
            prior_id = payload["task"]["id"]
            self.enable_weather()
            with (patch("agent_tools.query_weather", return_value=FORECAST) as weather,
                  patch("local_agent.send_chat", side_effect=model)):
                status, reply = self.chat(QUESTION)
                self.assertEqual(status, 200, reply)
                self.assertEqual(self.chat(QUESTION), (status, reply))
            weather.assert_called_once()
            self.assertEqual(calls, [0, 1, 2])
            ident = reply["approval_id"]
            self.assertEqual([row["name"] for row in reply["tool_trace"]], ["weather", "calculate", "create_task"])
            self.assertEqual([row["status"] for row in reply["tool_trace"]], ["returned", "returned", "pending"])
            pending = self.approvals()[ident]
            self.assertEqual(pending["parameters"], TASK)
            self.assertEqual(pending["session"], self.session)
            self.assertEqual(pending["question"], QUESTION)
            self.assertEqual([task["id"] for task in self.task_list()], [prior_id])

        with self.server() as restarted:
            self.assertTrue(self.tools()["weather"]["enabled"])
            self.assertEqual(self.approvals()[ident]["status"], "pending")
            status, history = self.request(f"/api/conversations/{self.session}")
            self.assertEqual(status, 200, history)
            self.assertEqual(history["entries"][-1]["approval_id"], ident)
            self.assertEqual(history["entries"][-1]["tool_trace"], reply["tool_trace"])
            self.assertEqual([task["id"] for task in self.task_list()], [prior_id])

            barrier = Barrier(2, timeout=4)

            def concurrent_approval():
                barrier.wait()
                return self.decide(ident, "approve")

            with ThreadPoolExecutor(max_workers=2) as pool:
                requests = [pool.submit(concurrent_approval) for _ in range(2)]
                receipts = [reply.result(timeout=10) for reply in requests]

            for status, result in receipts:
                self.assertEqual(status, 200, result)
                self.assertEqual(result["approval"]["status"], "approved")
            task_id = receipts[0][1]["approval"]["task_id"]
            self.assertTrue(task_id)
            self.assertEqual(receipts[1][1]["approval"]["task_id"], task_id)
            self.assertEqual(self.decide(ident, "approve"), receipts[0])
            self.assertEqual(self.decide(ident, "reject")[0], 409)
            tasks = {task["id"]: task for task in self.task_list()}
            self.assertEqual(set(tasks), {prior_id, task_id})
            task = tasks[task_id]
            self.assertEqual({key: task[key] for key in ("title", "description", "priority", "due")},
                             {key: TASK[key] for key in ("title", "description", "priority", "due")})
            self.assertEqual([step["title"] for step in task["steps"]], TASK["steps"])
            with restarted.personal.connect() as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_approval_cannot_be_edited_decided_across_profiles_or_reused_after_rejection(self):
        with self.server():
            ident = self.propose_task()
            self.assertEqual(self.approvals(profile=self.other), {})
            self.assertEqual(self.decide(ident, "approve", profile=self.other)[0], 404)
            self.assertEqual(self.decide(ident, "approve", origin="https://example.invalid")[0], 403)
            self.assertEqual(self.decide(ident, "approve", fields={"parameters": {"title": "覆盖参数"}})[0], 400)
            self.assertEqual(self.approvals()[ident]["parameters"], TASK)
            status, rejected = self.decide(ident, "reject")
            self.assertEqual(status, 200, rejected)
            self.assertEqual(rejected["approval"]["status"], "rejected")
            self.assertEqual(self.decide(ident, "reject"), (status, rejected))
            self.assertEqual(self.decide(ident, "approve")[0], 409)
            self.assertEqual(self.task_list(), [])

    def test_expiry_prevents_task_creation(self):
        with self.server() as server:
            ident = self.propose_task()
            with server.personal.write() as db:
                db.execute("UPDATE tool_approvals SET expires=? WHERE id=?", (1, ident))
            self.assertEqual(self.approvals()[ident]["status"], "expired")
            self.assertIn(self.decide(ident, "approve")[0], (409, 410))
            self.assertEqual(self.task_list(), [])

    def test_deleting_original_conversation_prevents_task_creation(self):
        with self.server():
            ident = self.propose_task()
            conversation = f"/api/conversations/{self.session}"
            self.assertEqual(self.request(conversation, "DELETE")[0], 200)
            self.assertEqual(self.request(conversation)[0], 404)
            self.assertIn(self.decide(ident, "approve")[0], (404, 409, 410))
            self.assertEqual(self.task_list(), [])

    def test_disabling_task_creation_blocks_pending_request_and_future_calls(self):
        with self.server():
            ident = self.propose_task()
            settings = self.tools()["create_task"]
            status, disabled = self.request(f"{TOOLS}/create_task", "PATCH",
                                            {"enabled": False, "revision": settings["revision"]})
            self.assertEqual(status, 200, disabled)
            self.assertFalse(disabled["tool"]["enabled"])
            self.assertTrue(self.tools(profile=self.other)["create_task"]["enabled"])
            self.assertIn(self.decide(ident, "approve")[0], (403, 409, 410))

            def model(messages, *, tools, **kwargs):
                self.assertNotIn("create_task", {item["function"]["name"] for item in tools})
                if messages[-1]["role"] != "tool":
                    return tool_call("create_task", **TASK)
                self.assertIn("error", json.loads(messages[-1]["content"]))
                return {"role": "assistant", "content": "工具停用。"}

            with patch("local_agent.send_chat", side_effect=model):
                status, reply = self.chat("请创建一个任务。", session=str(uuid4()))
            self.assertEqual(status, 200, reply)
            self.assertFalse(reply.get("approval_id"))
            self.assertEqual(set(self.approvals()), {ident})
            self.assertEqual(self.task_list(), [])

    def test_weather_requires_configuration_and_rejects_stale_toggle(self):
        with self.server():
            original = self.tools()["weather"]
            self.assertFalse(original["enabled"])
            self.assertFalse(original["configured"])
            before = self.request(f"{TOOLS}/weather", "PATCH", {"enabled": True, "revision": original["revision"]})
            self.assertIn(before[0], (400, 409, 422), before)
            self.enable_weather()
            stale = self.request(f"{TOOLS}/weather", "PATCH", {"enabled": False, "revision": original["revision"]})
            self.assertEqual(stale[0], 409, stale)
            self.assertTrue(self.tools()["weather"]["enabled"])
            self.assertFalse(self.tools(profile=self.other)["weather"]["enabled"])

    def test_calculator_is_available_without_enabling_weather(self):
        def model(messages, *, tools, **kwargs):
            enabled = {item["function"]["name"] for item in tools}
            self.assertIn("calculate", enabled)
            self.assertNotIn("weather", enabled)
            if messages[-1]["role"] != "tool":
                return tool_call("calculate", expression="22.5 - 10")
            self.assertEqual(json.loads(messages[-1]["content"])["result"], 12.5)
            return {"role": "assistant", "content": "计算结果是 12.5。"}

        with self.server(), patch("local_agent.send_chat", side_effect=model):
            status, reply = self.chat("请用计算器计算 22.5 减 10。")
            self.assertEqual(status, 200, reply)
            self.assertEqual(reply["answer"], "计算结果是 12.5。")
            self.assertEqual([(step["name"], step["status"]) for step in reply["tool_trace"]],
                             [("calculate", "returned")])
            self.assertEqual(self.approvals(), {})

    def test_weather_rejects_city_not_supplied_in_current_question(self):
        def model(messages, **kwargs):
            if messages[-1]["role"] != "tool":
                return tool_call("weather", city="北京", date=DAY)
            self.assertIn("error", json.loads(messages[-1]["content"]))
            return {"role": "assistant", "content": "请告诉我要查询的城市。"}

        with self.server():
            self.enable_weather()
            with (patch("agent_tools.query_weather") as weather,
                  patch("local_agent.send_chat", side_effect=model)):
                status, reply = self.chat(f"帮我查询 {DAY} 的天气。")
            self.assertEqual(status, 200, reply)
            weather.assert_not_called()
            self.assertEqual(reply["tool_trace"][0]["status"], "failed")
