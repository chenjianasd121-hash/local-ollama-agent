"""Exercise the RAG API with a temporary database, real files, and local Ollama."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from rag_fixtures import pdf, word
from web_chat import ChatServer


QUESTIONS = [
    ("极光任务看板用哪个页面组件库？", "Naive UI", "极光任务看板.md", "第 3 行"),
    ("极光任务看板最近浏览过的任务保存在什么数据库？", "IndexedDB", "极光任务看板.md", "第 5 行"),
    ("极光任务看板采用哪个 Vue 版本？", "Vue 3", "极光任务看板.md", "第 3 行"),
    ("星桥接口服务的数据保存在哪个数据库？", "PostgreSQL", "星桥接口服务.md", "第 3 行"),
    ("星桥接口服务的应用通过什么部署？", "Docker", "星桥接口服务.md", "第 3 行"),
    ("星桥接口服务的批量导入错误明细可按什么导出？", "行号", "星桥接口服务.md", "第 5 行"),
    ("What port does the Orion gateway listen on?", "8123", "Orion deployment.pdf", "第 1 页"),
    ("Which team is on call for the Orion gateway?", "Blue Harbor", "Orion deployment.pdf", "第 2 页"),
    ("玉衡验收的对接人是谁？", "周宁", "玉衡验收.docx", "第 2 段"),
    ("玉衡验收的追踪编号是什么？", "YH-QA-3846", "玉衡验收.docx", "第 3 段"),
    ("晨星导出的日期格式是什么？", "YYYY-MM-DD", "晨星导出.txt", "第 3 行"),
    ("晨星导出任务每批处理多少条记录？", "80", "晨星导出.txt", "第 5 行"),
]
UNKNOWN = [
    "极光任务看板的开发预算是多少元？",
    "星桥接口服务的数据库管理员密码是什么？",
    "Orion gateway 的 TLS 证书到期日期是什么？",
    "玉衡验收项目的办公地址是什么？",
    "晨星导出手册的作者是谁？",
    "NeptuneLedgerXYZ 的维护负责人是谁？",
]


def fixtures():
    return [
        ("极光任务看板.md", (ROOT / "knowledge/极光任务看板.md").read_bytes(), "前端"),
        ("星桥接口服务.md", (ROOT / "knowledge/星桥接口服务.md").read_bytes(), "接口"),
        ("Orion deployment.pdf", pdf("The Orion gateway listens on port 8123.",
                                     "The on-call team for the Orion gateway is Blue Harbor."), "运行"),
        ("玉衡验收.docx", word(["玉衡验收检查清单", "玉衡验收对接人为周宁。",
                           "玉衡验收的追踪编号是 YH-QA-3846。"]), "验收"),
        ("晨星导出.txt", "晨星导出手册\n\n晨星导出的日期格式为 YYYY-MM-DD。\n\n晨星导出任务每批处理 80 条记录。".encode(), "接口"),
    ]


def run(base, model):
    owner, stranger = str(uuid4()), str(uuid4())

    def request(path, method="GET", body=None, *, expected=200, profile=owner, origin=None):
        headers = {"X-Local-Profile": profile}
        if origin:
            headers["Origin"] = origin
        if isinstance(body, bytes):
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body, ensure_ascii=False).encode()
        try:
            response = urlopen(Request(base + path, body, headers, method=method), timeout=130)
        except HTTPError as err:
            response = err
        with response:
            result = json.load(response)
            if response.status != expected:
                raise AssertionError((path, response.status, result))
            return result

    def wait(library, document=None, limit=240):
        started = monotonic()
        while monotonic() - started < limit:
            values = request(f"/api/v1/libraries/{library}/documents")["documents"]
            items = [item for item in values if not document or document == item["id"]]
            if items and all(item["state"] in ("ready", "failed") for item in items):
                return items
            sleep(0.4)
        raise AssertionError(f"Timed out during indexing: {items}")

    primary = request("/api/v1/libraries", "POST", {"name": "验收项目"}, expected=201)["library"]["id"]
    isolated = request("/api/v1/libraries", "POST", {"name": "隔离库"}, expected=201)["library"]["id"]
    started = monotonic()
    primary_docs = {}
    for name, data, tag in fixtures():
        query = urlencode({"name": name, "tag": tag})
        item = request(f"/api/v1/libraries/{primary}/documents?{query}", "POST", data, expected=202)
        primary_docs[name] = item["document"]
    scope = {"library_id": primary, "mode": "hybrid", "rerank": True}
    first = wait(primary)
    assert len(first) == 5 and all(item["state"] == "ready" for item in first), first
    print(f"Indexed 5 files in {monotonic()-started:.2f}s", flush=True)
    report = {"model": model, "documents": len(first), "index_seconds": round(monotonic()-started, 3), "cases": []}

    def chat(question, restricted=scope):
        current = str(uuid4())
        payload = {"session": current, "message": question, "model": model, "revision": 0, "think": False, "rag": restricted}
        result = request("/api/chat", "POST", payload)
        return result

    for question, phrase, source, location in [*QUESTIONS, *[(q, "", "", "") for q in UNKNOWN]]:
        start = monotonic()
        result = chat(question)
        proof = result["rag"]
        indexed = {item["id"]: item for item in proof["candidates"]}
        if phrase:
            used = [indexed[cite["id"]] for cite in proof["citations"]]
            passed = phrase.casefold() in result["answer"].casefold() and any(
                item["name"] == source and item["location"] == location for item in used)
            for item in used:
                original = request(f"/api/v1/chunks/{item['id']}")["chunk"]
                assert original["location"] == item["location"]
        else:
            passed = proof["state"] == "insufficient" and not proof["citations"]
        case = {"question": question, "answerable": bool(phrase), "passed": passed,
                "answer": result["answer"], "citations": [indexed[cite["id"]] for cite in proof["citations"]],
                "seconds": round(monotonic() - start, 3)}
        report["cases"].append(case)
        print("PASS" if passed else "FAIL", question, result["answer"], flush=True)

    name = "极光任务看板.md"
    old = primary_docs[name]
    old_result = request("/api/v1/search", "POST", {"question": "Naive UI", "scope": {**scope, "mode": "keyword"}})["results"][0]
    duplicate = request(f"/api/v1/libraries/{primary}/documents?name=copy.md", "POST",
                        (ROOT / "knowledge/极光任务看板.md").read_bytes())
    assert duplicate["duplicate"] and duplicate["document"]["id"] == old["id"]
    query = urlencode({"name": name, "version": 1, "tag": "前端"})
    replacement = (ROOT / "knowledge/极光任务看板.md").read_text(encoding="utf-8").replace("Naive UI", "Element Plus")
    request(f"/api/v1/documents/{old['id']}/content?{query}", "PUT", replacement.encode(), expected=202)
    request(f"/api/v1/chunks/{old_result['id']}", expected=404)
    ready = wait(primary, old["id"])[0]
    assert ready["state"] == "ready" and ready["version"] == 2 and ready["reused"] >= 1, ready
    updated = chat("极光任务看板的组件库是什么？")
    assert "Element Plus" in updated["answer"] and "Naive UI" not in updated["answer"], updated
    other_query = urlencode({"name": "独立资料.txt"})
    other = request(f"/api/v1/libraries/{isolated}/documents?{other_query}", "POST",
                    "秘钥灯塔公开验收代号为 PINE90。".encode(), expected=202)["document"]
    assert wait(isolated, other["id"])[0]["state"] == "ready"
    assert chat("秘钥灯塔公开验收代号是什么？")["rag"]["state"] == "insufficient"
    assert "PINE90" in chat("秘钥灯塔公开验收代号是什么？", {**scope, "library_id": isolated})["answer"]
    request(f"/api/v1/libraries/{isolated}/documents", expected=404, profile=stranger)
    request("/api/v1/libraries", expected=403, origin="https://example.invalid")
    scanned = request(f"/api/v1/libraries/{isolated}/documents?name=scan.pdf", "POST", pdf(None), expected=202)["document"]
    assert wait(isolated, scanned["id"])[0]["state"] == "failed"
    request(f"/api/v1/documents/{scanned['id']}/retry", "POST", expected=202)
    assert wait(isolated, scanned["id"])[0]["state"] == "failed"
    request(f"/api/v1/libraries/{isolated}", "PATCH", {"archived": True})
    request("/api/v1/search", "POST", {"question": "PINE90", "scope": {**scope, "library_id": isolated}}, expected=409)
    request(f"/api/v1/libraries/{isolated}", "PATCH", {"archived": False})
    request(f"/api/v1/documents/{other['id']}?version=1", "DELETE")
    assert chat("秘钥灯塔公开验收代号是什么？", {**scope, "library_id": isolated})["rag"]["state"] == "insufficient"
    for mode in ("keyword", "vector", "hybrid"):
        result = request("/api/v1/search", "POST", {"question": "极光任务看板使用的组件库是什么",
                         "scope": {**scope, "mode": mode, "tag": "前端", "document_id": old["id"]}})
        assert result["results"] and all(item["document_id"] == old["id"] for item in result["results"])
        assert any(item["text"].count("Element Plus") for item in result["results"])
    report["lifecycle"] = {"dedup": True, "immediate_invalidation": True, "reused_chunks": ready["reused"],
                           "archive": True, "deletion": True, "isolation": True, "retry": True, "foreign_origin": True,
                           "retrieval_modes_and_filters": True}
    return report


def gpu_samples(stop, output):
    while not stop.is_set():
        try:
            reading = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                text=True, timeout=5, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            output.append([int(line.strip()) for line in reading.splitlines()])
        except (OSError, subprocess.SubprocessError, ValueError):
            return
        stop.wait(1.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--sample-gpu", action="store_true")
    args = parser.parse_args()
    stop_samples, usage = Event(), []
    sampler = Thread(target=gpu_samples, args=(stop_samples, usage), daemon=True)
    if args.sample_gpu:
        sampler.start()
    with TemporaryDirectory(prefix="agent-rag-eval-") as scratch, ChatServer(0, args.model, Path(scratch)) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            result = run(f"http://127.0.0.1:{server.server_port}", args.model)
        finally:
            server.shutdown()
            thread.join()
            stop_samples.set()
            if args.sample_gpu:
                sampler.join(timeout=5)
    if usage:
        result["gpu_total_used_mib"] = {"peak_by_device": [max(device) for device in zip(*usage)],
                                         "samples": len(usage), "interval_seconds": 1.5}
    if args.output:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    positive = sum(case["passed"] for case in result["cases"] if case["answerable"])
    refused = sum(case["passed"] for case in result["cases"] if not case["answerable"])
    print(f"Pass: {positive}/{len(QUESTIONS)} answer and cite, {refused}/{len(UNKNOWN)} refusals. Lifecycle passed.")
    return 0 if positive >= 10 and refused == len(UNKNOWN) else 1


if __name__ == "__main__":
    raise SystemExit(main())
