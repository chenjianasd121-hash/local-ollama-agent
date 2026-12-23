import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from ollama_models import LocalModel
from web_chat import ChatServer


MODEL = "test:latest"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMBAAZ/lR0AAAAASUVORK5CYII="


def fake_agent(question, *, history, **settings):
    answer = f"{history[-2]['content']} → {question}" if history else f"已收到 {question}"
    history.extend((
        {"role": "user", "content": question, **({"images": [settings["image"]]} if settings.get("image") else {})},
        {"role": "assistant", "content": answer, "thinking": "内部推理测试值"},
    ))
    return answer


class ChatHistoryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.data_dir = Path(scratch.name)
        self.profile = str(uuid4())
        self.session = str(uuid4())
        catalog = patch("web_chat.ModelCatalog.installed", return_value={MODEL: LocalModel(MODEL, False)})
        agent = patch("web_chat.run_agent", side_effect=fake_agent)
        self.catalog = catalog.start()
        self.agent = agent.start()
        self.addCleanup(catalog.stop)
        self.addCleanup(agent.stop)

    @contextmanager
    def server(self):
        with ChatServer(0, MODEL, self.data_dir) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            self.address = f"http://127.0.0.1:{server.server_port}"
            try:
                yield server
            finally:
                server.shutdown()
                thread.join()

    def request(self, path, *, payload=None, method=None, profile=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(
            self.address + path, data=data, method=method,
            headers={"Content-Type": "application/json", "X-Local-Profile": profile or self.profile},
        )
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def send(self, message, revision=0, **extras):
        return self.request("/api/chat", payload={
            "session": self.session, "message": message, "revision": revision, "think": False, "model": MODEL,
            **extras,
        })

    @property
    def thread_path(self):
        return f"/api/conversations/{self.session}"

    def test_restart_restores_transcript_and_context(self):
        with self.server() as first:
            self.assertEqual(self.send("代号青竹")[0], 200)
            saved = first.store.load(self.profile, self.session)
            self.assertNotIn("thinking", saved.history[-1])

        with self.server():
            status, history = self.request("/api/conversations")
            self.assertEqual(status, 200)
            self.assertEqual(history["conversations"], [{"id": self.session, "title": "代号青竹", "revision": 1}])
            status, thread = self.request(self.thread_path)
            self.assertEqual(status, 200)
            self.assertEqual([entry["content"] for entry in thread["entries"]], ["代号青竹", "已收到 代号青竹"])
            status, reply = self.send("再说一次", revision=1)
            self.assertEqual(status, 200)
            self.assertEqual(reply["answer"], "代号青竹 → 再说一次")

    def test_retry_and_conflict_leave_a_single_turn(self):
        with self.server():
            original = self.send("你好")
            self.assertEqual(original[0], 200)
            self.assertEqual(self.send("你好"), original)
            self.assertEqual(self.send("另一条消息")[0], 409)
            self.assertEqual(self.agent.call_count, 1)
            self.assertEqual(len(self.request(self.thread_path)[1]["entries"]), 2)

    def test_profiles_are_isolated_and_deleted_turn_cannot_continue(self):
        other = str(uuid4())
        with self.server():
            self.assertEqual(self.send("我的对话")[0], 200)
            self.assertEqual(self.request(self.thread_path, profile=other)[0], 404)
            self.assertEqual(self.request("/api/conversations", profile=other)[1]["conversations"], [])
            self.request(self.thread_path, method="DELETE", profile=other)
            self.assertEqual(self.request(self.thread_path)[0], 200)
            self.assertEqual(self.request(self.thread_path, method="DELETE")[0], 200)
            self.assertEqual(self.request(self.thread_path)[0], 404)
            self.assertEqual(self.send("旧的追问", revision=1)[0], 409)

    def test_model_failure_does_not_commit_an_incomplete_turn(self):
        with self.server():
            self.agent.side_effect = URLError("offline")
            self.assertEqual(self.send("请回复")[0], 502)
            self.assertEqual(self.request(self.thread_path)[0], 404)
            self.agent.side_effect = fake_agent
            self.assertEqual(self.send("请回复")[0], 200)

    def test_latest_visual_attachment_is_durable_without_exporting_image_bytes(self):
        self.catalog.return_value = {MODEL: LocalModel(MODEL, False, vision=True)}
        attachment = {"name": "first.png", "data": PNG}
        with self.server() as first:
            reply = self.send("读取第一张图", image=attachment)
            self.assertEqual(reply[0], 200)
            self.assertEqual(self.send("读取第一张图", image=attachment), reply)
            self.assertEqual(self.agent.call_count, 1)
            self.assertEqual(first.store.load(self.profile, self.session).history[0]["images"], [PNG])
            transcript = self.request(self.thread_path)[1]
            self.assertEqual(transcript["entries"][0]["image_name"], "first.png")
            self.assertNotIn(PNG, json.dumps(transcript))

        with self.server() as second:
            self.assertEqual(self.send("读取第二张图", revision=1, image={"name": "second.png", "data": PNG})[0], 200)
            saved = second.store.load(self.profile, self.session)
            self.assertEqual([index for index, item in enumerate(saved.history) if item.get("images")], [2])
            self.assertEqual([item["image_name"] for item in saved.entries if "image_name" in item], ["first.png", "second.png"])

    def test_invalid_or_unsupported_image_never_reaches_the_model(self):
        with self.server():
            status, reply = self.send("读图片", image={"name": "invalid.png", "data": "dGV4dA=="})
            self.assertEqual((status, reply["code"]), (400, "invalid_image"))
            status, reply = self.send("读图片", image={"name": "sample.png", "data": PNG})
            self.assertEqual((status, reply["code"]), (400, "vision_required"))
            self.agent.assert_not_called()


if __name__ == "__main__":
    unittest.main()
