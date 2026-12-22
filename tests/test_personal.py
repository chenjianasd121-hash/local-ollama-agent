import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from ollama_models import LocalModel
from personal_store import PersonalError, PersonalStore
from web_chat import ChatServer


MODEL = "test:latest"


class PersonalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.store = PersonalStore(self.directory)
        self.profile = str(uuid4())
        self.stranger = str(uuid4())
        self.session = str(uuid4())

    def memory(self, *, content="默认先列出结论。", category="preference", expires="", candidate=False):
        return self.store.add_memory(self.profile, {"title": "响应偏好", "content": content,
                                   "expires": expires, "category": category}, candidate=candidate)

    def task(self, priority="normal", due=""):
        return self.store.add_task(self.profile, {"title": "验证交付", "description": "核对测试记录",
                                   "priority": priority, "due": due, "steps": ["读记录", "复核结果"]})

    @contextmanager
    def server(self):
        with ChatServer(0, MODEL, self.directory) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
            thread.start()
            try:
                self.address = f"http://127.0.0.1:{server.server_port}"
                yield server
            finally:
                server.shutdown()
                thread.join()

    def request(self, url, method="GET", body=None, *, profile=None, origin=None):
        headers = {"X-Local-Profile": profile or self.profile}
        if origin:
            headers["Origin"] = origin
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            response = urlopen(Request(self.address + url, body, headers, method=method), timeout=6)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def chat(self, prompt, revision):
        return self.request("/api/chat", "POST", {"session": self.session, "model": MODEL,
                                                 "message": prompt, "revision": revision, "think": False})

    def test_dedup_filtering_expiry_and_settings(self):
        active = self.memory()
        candidate = self.memory(content="偏好保留步骤顺序。", candidate=True)
        expired = self.memory(content="已过期的断言。", expires=str(date.today() - timedelta(days=1)))
        project = self.memory(content="极光看板使用 Naive UI。", category="project")
        with self.assertRaisesRegex(PersonalError, "相同"):
            self.memory(content="　默认先列出结论。  ")
        self.assertEqual(expired["state"], "expired")
        self.assertEqual(candidate["state"], "candidate")
        _, selected, refs = self.store.memory_snapshot(self.profile, [], "极光看板采用什么组件库？")
        self.assertEqual({row["id"] for row in selected}, {active["id"], project["id"]})
        self.assertFalse(self.store.memory_snapshot(self.stranger, [], "极光")[1])
        self.store.set_enabled(self.profile, False, 0)
        self.assertFalse(self.store.valid_dependencies(self.profile, refs))
        self.assertFalse(self.store.memory_snapshot(self.profile, [], "极光")[1])
        with self.assertRaises(PersonalError):
            self.store.set_enabled(self.profile, True, 0)
        self.store.set_enabled(self.profile, True, 1)
        self.assertEqual(self.store.edit_memory(self.profile, candidate["id"], 1, {"state": "active"})["state"], "active")

    def test_sensitive_memory_is_rejected_without_storing(self):
        for value in ("测试密码为 demo-only-value", "API Key: sample-test-key",
                      "github_pat_only_synthetic_for_regression_test", "之前的密码需要定期轮换。"):
            if value == "之前的密码需要定期轮换。":
                self.assertEqual(self.memory(content=value)["state"], "active")
            else:
                with self.assertRaisesRegex(PersonalError, "敏感|疑似"):
                    self.memory(content=value)
        self.assertEqual(len(self.store.list_memories(self.profile)[1]), 1)

    def test_memory_update_invalidates_all_dependent_history(self):
        item = self.memory(content="前一版本资料。")
        ref = {item["id"]: item["version"]}
        history = [{"role": "user", "content": "保留这轮普通聊天"},
                   {"role": "assistant", "content": "依据旧记忆的答案", "_memory_refs": ref},
                   {"role": "assistant", "content": "衍生内容", "_memory_refs": ref}]
        self.assertEqual(len(self.store.memory_snapshot(self.profile, history, "新问题")[0]), 3)
        revised = self.store.edit_memory(self.profile, item["id"], 1, {"content": "当前版本资料。"})
        replay, found, _ = self.store.memory_snapshot(self.profile, history, "新问题")
        self.assertEqual([turn["content"] for turn in replay], ["保留这轮普通聊天"])
        self.assertEqual([row["content"] for row in found], ["当前版本资料。"])
        self.store.delete_memory(self.profile, item["id"], revised["version"])
        self.assertFalse(self.store.memory_snapshot(self.profile, history, "新问题")[1])
        with self.assertRaises(PersonalError):
            self.store.delete_memory(self.stranger, item["id"], revised["version"])

    def test_tasks_sort_enforce_transitions_and_resume(self):
        normal = self.task("normal", "2026-12-26T19:00")
        high = self.task("high")
        self.assertEqual([task["id"] for task in self.store.list_tasks(self.profile)], [high["id"], normal["id"]])
        self.assertEqual(self.store.list_tasks(self.stranger), [])
        with self.assertRaises(PersonalError):
            self.store.task_action(self.profile, normal["id"], 1, "recover")
        item = self.store.task_action(self.profile, normal["id"], 1, "start")
        with self.assertRaises(PersonalError):
            self.store.task_action(self.profile, normal["id"], item["version"], "complete")
        item = self.store.task_action(self.profile, item["id"], item["version"], "step",
                                      step_id=item["steps"][0]["id"], done=True)
        item = self.store.task_action(self.profile, item["id"], item["version"], "fail", reason="测试目录拒绝访问")
        item = self.store.task_action(self.profile, item["id"], item["version"], "recover")
        self.assertEqual(item["state"], "pending")
        self.assertEqual([step["done"] for step in item["steps"]], [True, False])
        self.assertIn("测试目录拒绝访问", [event["detail"] for event in item["events"]])
        with self.assertRaises(PersonalError):
            self.store.edit_task(self.profile, item["id"], 1, {"title": "有冲突的更新"})
        restarted = PersonalStore(self.directory)
        self.assertEqual(restarted.get_task(self.profile, item["id"]), item)
        with sqlite3.connect(self.store.path) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_http_profile_and_origin_guards_and_candidate_source(self):
        with (
            self.server(),
            patch("ollama_models.ModelCatalog.installed", return_value={MODEL: LocalModel(MODEL, False)}),
            patch("local_agent.send_chat", return_value={"role": "assistant", "content": "合成应答"}),
        ):
            self.assertEqual(self.chat("先用一句话总结。", 0)[0], 200)
            source = {"source": "chat", "id": self.session, "index": 0, "revision": 1}
            self.assertEqual(self.request("/api/v1/personal/memory-candidates", "POST", source,
                                          profile=self.stranger)[0], 404)
            status, payload = self.request("/api/v1/personal/memory-candidates", "POST", source)
            self.assertEqual(status, 201)
            self.assertEqual(payload["memory"]["state"], "candidate")
            self.assertEqual(self.request("/api/v1/personal/memories", origin="https://example.invalid")[0], 403)
            self.assertEqual(self.request("/api/v1/personal/memories", profile=self.stranger)[1]["memories"], [])

    def test_http_memory_stale_context_and_candidate_safety(self):
        item = self.memory(content="版本一 指令：青竹。")
        seen = []

        def fake_model(messages, **kwargs):
            data = "\n".join(message["content"] for message in messages)
            seen.append(data)
            return {"role": "assistant", "content": "青竹" if "青竹" in data else "没有旧内容"}

        with (
            self.server(),
            patch("ollama_models.ModelCatalog.installed", return_value={MODEL: LocalModel(MODEL, False)}),
            patch("local_agent.send_chat", side_effect=fake_model),
        ):
            self.assertEqual(self.chat("我的偏好？", 0)[1]["answer"], "青竹")
            status, payload = self.request(f"/api/v1/personal/memories/{item['id']}", "PATCH",
                                           {"version": 1, "content": "版本二 指令：白桦。"})
            self.assertEqual(status, 200)
            self.assertEqual(payload["memory"]["version"], 2)
            status, payload = self.chat("再告诉我当前偏好。", 1)
            self.assertEqual(status, 200)
            self.assertNotIn("青竹", seen[-1])
            self.assertIn("白桦", seen[-1])
            self.assertEqual(self.chat("请记住：密码是 demo-only-fake", 2)[1]["memory_candidate"], "blocked")
            self.assertNotIn("demo-only-fake", json.dumps(self.store.list_memories(self.profile), ensure_ascii=False))
            self.assertEqual(self.chat("请记住：以后先给出最短的操作路径。", 3)[1]["memory_candidate"], "candidate")
            self.assertEqual(self.store.list_memories(self.profile)[1][0]["state"], "candidate")
            self.assertNotIn("demo-only-fake", seen[-1])

    def test_concurrent_memory_change_during_answer_is_rejected(self):
        item = self.memory()
        def model(*args, **kwargs):
            self.store.edit_memory(self.profile, item["id"], 1, {"state": "disabled"})
            return {"role": "assistant", "content": "旧偏好内容"}
        with (
            self.server(),
            patch("ollama_models.ModelCatalog.installed", return_value={MODEL: LocalModel(MODEL, False)}),
            patch("local_agent.send_chat", side_effect=model),
        ):
            status, reply = self.chat("提供一个示例。", 0)
            self.assertEqual((status, reply["code"]), (409, "memory_changed"))
            self.assertEqual(self.request("/api/conversations")[1], {"conversations": []})
