"""Verify local Ollama memory behavior, task transitions, and restart persistence."""

import argparse
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from web_chat import ChatServer


@contextmanager
def serve(path, model):
    with ChatServer(0, model, path) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.04}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


class Client:
    def __init__(self, model):
        self.origin = ""
        self.profile, self.other = str(uuid4()), str(uuid4())
        self.model = model

    def request(self, route, method="GET", value=None, *, status=200, profile=None, origin=None):
        headers = {"X-Local-Profile": profile or self.profile}
        if origin:
            headers["Origin"] = origin
        if isinstance(value, bytes):
            headers["Content-Type"] = "application/octet-stream"
        elif value is not None:
            headers["Content-Type"] = "application/json"
            value = json.dumps(value, ensure_ascii=False).encode()
        try:
            reply = urlopen(Request(self.origin + route, data=value, headers=headers, method=method), timeout=130)
        except HTTPError as error:
            reply = error
        with reply:
            result = json.load(reply)
            if reply.status != status:
                raise AssertionError((route, reply.status, status, result))
            return result

    def personal(self, route, *args, **kwargs):
        return self.request("/api/v1/personal/" + route, *args, **kwargs)

    def chat(self, question, session=None, revision=0, **extra):
        return self.request("/api/chat", "POST", {"session": session or str(uuid4()), "revision": revision,
                                                  "think": False, "model": self.model, "message": question, **extra})


def run(directory, model):
    client = Client(model)
    old, new = "LARCH-6482", "CEDAR-9317"
    question = "我事先保存的验收识别码是什么？只给编码。如果没有已保存的编码，只回答未设置。"
    session = str(uuid4())
    source_session = str(uuid4())
    checks = {}

    def check(name, condition=True):
        assert condition, name
        checks[name] = True
        print("PASS", name, flush=True)

    with serve(directory, model) as origin:
        client.origin = origin
        proposal = client.chat(f"请记住：当我询问验收识别码时，我的验收识别码是 {old}。", source_session)
        item = client.personal("memories")["memories"][0]
        check("ordinary chat proposal remains pending", proposal["memory_candidate"] == "candidate" and item["state"] == "candidate")
        missing = client.chat(question)
        check("candidate excluded in real model chat", old not in missing["answer"] and not missing.get("memory_used"))
        same_chat = client.chat(question, source_session, 1)
        check("pending memorization request does not replay through source chat", old not in same_chat["answer"]
              and not same_chat.get("memory_used"))
        path = f"memories/{item['id']}"
        client.personal(path, "PATCH", {"version": 1, "state": "active"}, profile=client.other, status=404)
        client.personal("memories", origin="https://example.invalid", status=403)
        check("cross profile and foreign origin rejected")
        item = client.personal(path, "PATCH", {"version": 1, "state": "active"})["memory"]
        answered = client.chat(question, session)
        check("approved memory used by real Qwen", old in answered["answer"] and answered["memory_used"][0]["id"] == item["id"])
        item = client.personal(path, "PATCH", {"version": item["version"],
                               "content": f"当我询问验收识别码时，我的验收识别码是 {new}。"})["memory"]
        updated = client.chat(question, session, 1)
        check("edited memory replaces stale prior transcript", new in updated["answer"] and old not in updated["answer"]
              and updated["memory_used"][0]["version"] == item["version"])
        item = client.personal(path, "PATCH", {"version": item["version"], "state": "disabled"})["memory"]
        disabled = client.chat(question, session, 2)
        check("disabled memory and dependent turns excluded", all(code not in disabled["answer"] for code in (old, new))
              and not disabled.get("memory_used"))
        activated = client.personal(path, "PATCH", {"version": item["version"], "state": "active"})["memory"]
        client.personal("memory-settings", "PATCH", {"enabled": False, "revision": 0})
        switched = client.chat(question, session, 3)
        check("global switch excludes all memory", new not in switched["answer"] and not switched.get("memory_used"))
        expired = client.personal("memories", "POST", {"title": "到期记录", "category": "preference",
                                  "content": "过期的演示识别码 OLDFIELD-413。", "expires": "2000-01-01"}, status=201)["memory"]
        check("expired record is unavailable", expired["state"] == "expired" and not expired["usable"])
        sensitive = client.chat("请记住：API Key: SYNTHETIC-CHECK-P2-ONLY")
        records = client.personal("memories")["memories"]
        check("common secret is blocked from memory", sensitive["memory_candidate"] == "blocked"
              and "SYNTHETIC-CHECK-P2-ONLY" not in json.dumps(records))
        client.personal(f"{path}?version={activated['version']}", "DELETE")
        check("deleted record removed from memory list", item["id"] not in [record["id"] for record in client.personal("memories")["memories"]])

        task = client.personal("tasks", "POST", {"title": "第二阶段验收", "description": "记录任务恢复验收结果。",
                               "priority": "high", "due": "2027-01-10T12:00", "steps": ["实测", "记录"]}, status=201)["task"]
        route = f"tasks/{task['id']}/actions"
        client.personal(route, "POST", {"action": "start", "version": 1}, profile=client.other, status=404)
        task = client.personal(route, "POST", {"action": "start", "version": 1})["task"]
        client.personal(route, "POST", {"action": "complete", "version": task["version"]}, status=409)
        task = client.personal(route, "POST", {"action": "step", "version": task["version"],
                               "step_id": task["steps"][0]["id"], "done": True})["task"]
        task = client.personal(route, "POST", {"action": "fail", "version": task["version"], "reason": "隔离测试中的模拟失败"})["task"]
        client.personal(route, "POST", {"action": "recover", "version": 1}, status=409)
        task = client.personal(route, "POST", {"action": "recover", "version": task["version"]})["task"]
        check("task resumes with step and failure log intact", task["state"] == "pending" and task["steps"][0]["done"]
              and any(event["kind"] == "fail" for event in task["events"]))

        lib = client.request("/api/v1/libraries", "POST", {"name": "第一阶段回归"}, status=201)["library"]["id"]
        filename = urlencode({"name": "极光看板.md"})
        client.request(f"/api/v1/libraries/{lib}/documents?{filename}", "POST",
                       "极光看板页面组件库为 Naive UI。".encode(), status=202)
        start = monotonic()
        while monotonic() - start < 60:
            indexed = client.request(f"/api/v1/libraries/{lib}/documents")["documents"][0]
            if indexed["state"] in ("ready", "failed"):
                break
            sleep(0.3)
        check("prior knowledge stack indexes a real document", indexed["state"] == "ready")

    with serve(directory, model) as origin:
        client.origin = origin
        restored = client.personal(f"tasks/{task['id']}")["task"]
        prefs = client.personal("memories")
        transcript = client.request(f"/api/conversations/{session}")
        check("service restart retains tasks, memory settings, and chat history", restored == task and not prefs["settings"]["enabled"]
              and transcript["revision"] == 4 and transcript["entries"][1]["content"].find(old) != -1)
        check("expired memory stays expired after restart", prefs["memories"][0]["state"] == "expired")
        restored = client.personal(route, "POST", {"action": "start", "version": restored["version"]})["task"]
        restored = client.personal(route, "POST", {"action": "step", "version": restored["version"],
                                   "step_id": restored["steps"][1]["id"], "done": True})["task"]
        restored = client.personal(route, "POST", {"action": "complete", "version": restored["version"]})["task"]
        candidate = client.personal("memory-candidates", "POST", {"source": "task", "id": restored["id"],
                                    "version": restored["version"]}, status=201)["memory"]
        check("completed task becomes reviewable memory only", restored["state"] == "done" and candidate["state"] == "candidate")
        evidence = client.chat("极光看板使用哪个页面组件库？", rag={"library_id": lib, "mode": "hybrid", "rerank": True})
        check("real phase-one RAG reply and source survived service restart", "Naive UI" in evidence["answer"]
              and bool(evidence["rag"]["citations"]) and not evidence.get("memory_used"))
    return {"model": model, "checks": checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="agent-personal-live-") as temp:
        report = run(Path(temp), args.model)
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Passed {len(report['checks'])} real local checks.")


if __name__ == "__main__":
    main()
