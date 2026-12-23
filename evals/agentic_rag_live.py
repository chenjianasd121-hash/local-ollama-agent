"""Verify automatic routing and redacted traces against local Ollama and mock business documents."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from web_chat import ChatServer


class Client:
    def __init__(self, port, profile, model):
        self.base = f"http://127.0.0.1:{port}"
        self.profile = profile
        self.model = model

    def request(self, path, body=None, *, method=None, expected=200, profile=None, foreign=False):
        headers = {"X-Local-Profile": profile or self.profile}
        if foreign:
            headers["Origin"] = "https://example.invalid"
        if isinstance(body, bytes):
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body, ensure_ascii=False).encode()
        request = Request(self.base + path, body, headers, method=method)
        try:
            response = urlopen(request, timeout=240)
        except HTTPError as error:
            response = error
        with response:
            result = json.load(response)
            assert response.status == expected, (path, response.status, result)
            return result, response.headers.get("X-Trace-Id")

    def chat(self, question, session=None, revision=0, **options):
        body = {"route": "auto", "message": question, "session": session or str(uuid4()),
                "revision": revision, "think": False, "model": self.model, **options}
        return self.request("/api/chat", body)

    def trace(self, ident):
        return self.request(f"/api/traces/{ident}")[0]["trace"]

    def library(self, name, docs, *, profile=None):
        library = self.request("/api/v1/libraries", {"name": name}, expected=201, profile=profile)[0]["library"]
        root = f"/api/v1/libraries/{library['id']}/documents"
        for filename, text in docs.items():
            self.request(root + "?" + urlencode({"name": filename}), text.encode(), expected=202, profile=profile)
        end = monotonic() + 90
        while monotonic() < end:
            rows = self.request(root, profile=profile)[0]["documents"]
            assert all(item["state"] != "failed" for item in rows), rows
            if len(rows) == len(docs) and all(item["state"] == "ready" for item in rows):
                return library["id"]
            sleep(0.25)
        raise AssertionError("Synthetic documents did not reach ready")


@contextmanager
def running(directory, model):
    with ChatServer(0, model, directory) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def assert_cited(client, reply, expected_text, filename):
    assert expected_text in reply["answer"], reply
    sources = {item["id"]: item for item in reply["rag"]["candidates"]}
    cited = [sources[citation["id"]] for citation in reply["rag"]["citations"]]
    matching = [source for source in cited if source["name"] == filename]
    assert matching, cited
    for source in matching:
        original = client.request(f"/api/v1/chunks/{source['id']}")[0]["chunk"]
        assert original["version"] == source["version"] and original["location"] == source["location"]
        assert expected_text in original["text"], original


def benchmark(client, library):
    cases = [
        ("岚桥网关的监听端口是什么？", "模拟-岚桥部署.md"),
        ("岚桥网关的交接负责人是谁？", "模拟-岚桥交接.txt"),
        ("LAB-ORBIT-14 是哪个服务的部署代号？", "模拟-岚桥部署.md"),
        ("岚桥数据归档的周期是什么？", "模拟-岚桥归档.txt"),
    ]
    result = {}
    for mode in ("keyword", "vector", "hybrid"):
        reciprocal_ranks, timings = [], []
        for question, filename in cases:
            search, trace_id = client.request("/api/v1/search", {
                "question": question, "scope": {"library_id": library, "mode": mode},
            })
            rank = next((i for i, row in enumerate(search["results"], 1) if row["name"] == filename), None)
            reciprocal_ranks.append(1/rank if rank else 0)
            timings.append(client.trace(trace_id)["elapsed_ms"])
        result[mode] = {"cases": len(cases), "recall_at_6": sum(rank > 0 for rank in reciprocal_ranks)/len(cases),
                        "mrr_at_6": sum(reciprocal_ranks)/len(cases), "latency_ms": timings}
    return result


def run(client, report):
    other = str(uuid4())
    target = client.library("岚桥示例库", {
        "模拟-岚桥部署.md": "# 模拟验收数据\n\n岚桥网关的部署代号是 LAB-ORBIT-14。监听端口是 8427。",
        "模拟-岚桥交接.txt": "模拟验收数据\n\n岚桥网关的交接负责人是林青。",
        "模拟-岚桥归档.txt": "模拟验收数据\n\n岚桥数据归档每 18 天进行一次。",
    })
    client.library("栖湾示例库", {"模拟-栖湾网关.txt": "模拟验收数据。栖湾网关的监听端口是 9911。"})
    forbidden = client.library("独立工作区示例库", {
        "模拟-独立资料.txt": "模拟验收数据。独立工作区的验收代号是 PRIVATE-ISOLATION-88。",
    }, profile=other)
    report["retrieval_benchmark"] = benchmark(client, target)

    def record(label, reply, ident):
        trace = client.trace(ident)
        assert trace["id"] == ident and trace["route"] == reply["route"]["kind"], (reply, trace)
        assert len([step for step in trace["events"] if step["kind"] == "retrieval"]) <= 2, trace
        report["cases"][label] = {"reply": reply, "trace": trace}
        print(f"PASS {label}: {reply['route']['kind']} - {trace['elapsed_ms']} ms", flush=True)
        return trace["events"]

    marker = "TRACE-REDACTION-742"
    ordinary, ident = client.chat(f"用一句话解释计算机中的递归。内部测试标记 {marker}。")
    assert ordinary["route"]["kind"] == "chat" and ordinary["answer"]
    events = record("direct", ordinary, ident)
    assert [step["kind"] for step in events] == ["routing", "context", "model"], events
    assert marker not in json.dumps(events, ensure_ascii=False)
    client.request(f"/api/traces/{ident}", profile=other, expected=404)
    client.request(f"/api/traces/{ident}", foreign=True, expected=403)
    report["direct_trace_id"] = ident

    reply, ident = client.chat("请查一下知识库，告诉我监听端口。")
    assert reply["route"]["kind"] == "clarify" and "哪个知识库" in reply["answer"], reply
    assert [step["kind"] for step in record("ambiguous", reply, ident)] == ["routing"]

    session = str(uuid4())
    reply, ident = client.chat("岚桥示例库中的岚桥网关部署代号是什么？", session)
    assert reply["route"]["scope"]["library_id"] == target
    assert_cited(client, reply, "LAB-ORBIT-14", "模拟-岚桥部署.md")
    record("named_library", reply, ident)

    reply, ident = client.chat("那监听端口是多少？", session, 1)
    assert_cited(client, reply, "8427", "模拟-岚桥部署.md")
    assert "9911" not in reply["answer"]
    events = record("follow_up", reply, ident)
    assert reply["route"]["reason"] == "previous_library"
    assert any(step["kind"] == "rewrite" and step["status"] == "completed" for step in events)
    replay, trace_id = client.chat("那监听端口是多少？", session, 1)
    assert replay == reply and trace_id != ident
    replay_trace = client.trace(trace_id)
    assert replay_trace["replay"] and not replay_trace["events"], replay_trace
    report["cases"]["replay"] = replay_trace

    reply, ident = client.chat("那交接负责人呢？", session, 2)
    assert_cited(client, reply, "林青", "模拟-岚桥交接.txt")
    record("follow_up_again", reply, ident)

    reply, ident = client.chat("岚桥示例库里的岚桥网关监听端口是多少？交接负责人是谁？")
    assert_cited(client, reply, "8427", "模拟-岚桥部署.md")
    assert_cited(client, reply, "林青", "模拟-岚桥交接.txt")
    assert sum(event["kind"] == "retrieval" for event in record("decomposition", reply, ident)) == 2

    reply, ident = client.chat("岚桥示例库里的岚桥网关研发预算是多少？")
    assert reply["rag"]["state"] == "insufficient" and not reply["rag"]["citations"], reply
    events = record("refusal", reply, ident)
    assert [event["mode"] for event in events if event["kind"] == "retrieval"] == ["hybrid", "keyword"]

    reply, ident = client.chat("先查岚桥示例库的岚桥网关监听端口，再生成 Word 报告。")
    assert reply["route"]["kind"] == "mixed" and not reply.get("documents"), reply
    assert_cited(client, reply, "8427", "模拟-岚桥部署.md")
    assert not any(event["kind"] == "tool" for event in record("mixed_retrieval_only", reply, ident))

    reply, ident = client.chat("请调用计算器计算 17 * 13。")
    events = record("calculator", reply, ident)
    assert "221" in reply["answer"] and reply["tools"] == ["calculate"], reply
    assert any(step.get("tool") == "calculate" and step["status"] == "completed" for step in events)

    invalid, trace_id = client.request("/api/chat", {"session": str(uuid4()), "message": "查独立库",
        "revision": 0, "think": False, "route": "auto", "rag": {"library_id": forbidden}}, expected=404)
    assert "PRIVATE-ISOLATION-88" not in json.dumps(invalid)
    assert any(event["kind"] == "retrieval" and event["status"] == "failed"
               for event in client.trace(trace_id)["events"])
    client.request(f"/api/v1/libraries/{target}", {"archived": True}, method="PATCH")
    reply, ident = client.chat("那归档周期呢？", session, 3)
    assert reply["route"]["reason"] == "unavailable_previous_library" and "rag" not in reply
    record("archived_scope", reply, ident)
    report["isolation"] = {"foreign_trace_404": True, "foreign_origin_403": True,
                           "foreign_library_404": True, "archived_scope_not_reused": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    profile = str(uuid4())
    report = {"model": args.model, "corpus": "synthetic", "cases": {}}
    try:
        with TemporaryDirectory(prefix="agentic-rag-live-") as scratch:
            directory = Path(scratch)
            with running(directory, args.model) as port:
                run(Client(port, profile, args.model), report)
            with running(directory, args.model) as port:
                trace = Client(port, profile, args.model).trace(report["direct_trace_id"])
                assert trace == report["cases"]["direct"]["trace"], trace
                report["restart_preserved_trace"] = True
            report["sqlite"] = {}
            for path in sorted(directory.glob("*.sqlite3")):
                with closing(sqlite3.connect(path)) as db:
                    report["sqlite"][path.name] = db.execute("PRAGMA quick_check").fetchone()[0]
            expected = {"conversations.sqlite3", "platform.sqlite3", "assistant_state.sqlite3",
                        "automation.sqlite3", "request_traces.sqlite3"}
            assert expected <= report["sqlite"].keys() and set(report["sqlite"].values()) == {"ok"}, report["sqlite"]
    except Exception as error:
        report["failure"] = repr(error)
        raise
    finally:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"PASS {len(report['cases'])} cases, profile isolation, restart and SQLite checks", flush=True)


if __name__ == "__main__":
    main()
