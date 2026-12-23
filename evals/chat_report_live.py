"""Run typed chat workflows and opt-in public search in a temporary workbench."""

import argparse
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.request import Request, urlopen
from uuid import uuid4

from docx import Document
from pypdf import PdfReader

from agentic_rag_live import Client, running


def wait_for(client, ident, state):
    deadline = monotonic() + 100
    while monotonic() < deadline:
        record = client.request(f"/api/workflows/{ident}")[0]["workflow"]
        if record["state"] == state:
            return record
        if record["state"] == "failed" or record["state"] == "waiting_input":
            raise AssertionError(record)
        sleep(0.24)
    raise AssertionError(record)


def test_report(client, folder, ident):
    run = wait_for(client, ident, "succeeded")
    assert run["output"]["calculate"]["display"] == "19 件/小时 × 4 小时 = 76 件", run
    assert run["output"]["retrieve"]["quantity"]["unit"] == "件"
    results = []
    for file in run["artifacts"]:
        url = f"{client.base}/api/workflows/{ident}/artifacts/{file['id']}"
        request = Request(url, headers={"X-Local-Profile": client.profile})
        with urlopen(request, timeout=10) as response:
            data = response.read()
        if file["format"] == "pdf":
            content = "\n".join(page.extract_text() for page in PdfReader(BytesIO(data)).pages)
        else:
            content = "\n".join(p.text for p in Document(BytesIO(data)).paragraphs)
        assert "76 件" in content and "19 件" in content and "版本 1" in content and "白塔" in content, content
        name = f"{ident}.{file['format']}"
        (folder / name).write_bytes(data)
        results.append(name)
    assert {item["format"] for item in run["artifacts"]} == {"pdf", "docx"}, run
    return {"run": run, "files": results}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--network", action="store_true")
    args = parser.parse_args()
    folder = args.output.parent
    folder.mkdir(parents=True, exist_ok=True)
    report = {}
    try:
        with TemporaryDirectory(prefix="agent-typed-report-") as scratch, running(Path(scratch), "qwen3.5:4b") as port:
            profile = str(uuid4())
            client = Client(port, profile, "qwen3.5:4b")
            other = str(uuid4())
            client.library("产量模拟库", {"模拟-巡检.md": "模拟数据。2026 年白塔工位每小时产量为 19 件。"})
            session = str(uuid4())
            message = "请查产量模拟库里白塔工位的每小时产量，算出 4 小时的总产量，再生成 PDF 和 Word 报告。"
            reply, _ = client.chat(message, session=session)
            ident = reply["workflow_id"]
            assert client.chat(message, session=session)[0]["workflow_id"] == ident
            result = test_report(client, folder, ident)
            shadow = client.request(f"/api/conversations/{session}")[0]
            assert shadow["entries"][-1]["workflow_id"] == ident and len(shadow["entries"]) == 2
            print("PASS chat started one workflow: 19 件/小时 × 4 小时 = 76 件, verified real PDF and Word", flush=True)
            report["normal"] = result
            client.library("冲突模拟库", {
                "模拟-班组一.md": "模拟数据。白塔工位每小时产量为 19 件，记录来自班组一。",
                "模拟-班组二.md": "模拟数据。白塔工位每小时产量为 21 件，记录来自班组二。",
            })
            conflict = client.chat(message.replace("产量模拟库", "冲突模拟库"))[0]["workflow_id"]
            waiting = wait_for(client, conflict, "waiting_input")
            assert not waiting["artifacts"] and waiting["cursor"] == 0
            choices = waiting["output"]["conflict"]["choices"]
            assert {choice["value"] for choice in choices} == {"19", "21"}, waiting
            selected = next(choice for choice in choices if choice["value"] == "19")
            endpoint = f"/api/workflows/{conflict}/evidence"
            client.request(endpoint, {"choice_id": selected["choice_id"]}, profile=other, expected=404)
            client.request(endpoint, {"choice_id": selected["choice_id"]})
            report["conflict"] = {"waiting": waiting, "selected": test_report(client, folder, conflict)}
            print("PASS contradictory sources waited for a choice with no artifacts, rejected cross-workspace selection", flush=True)
            clock, trace_id = client.chat("现在几点了？")
            assert clock["tools"] == ["local_time"] and "本机时钟" in clock["answer"], clock
            report["clock"] = {"reply": clock, "trace": client.trace(trace_id)}
            search, _ = client.chat("联网搜索：Python language")
            assert "启用维基百科" in search["answer"] and not search.get("web_sources"), search
            print("PASS local time and web search disabled by default", flush=True)
            if args.network:
                client.request("/api/tools/web_search/configure", {"confirmed": True, "revision": 0})
                client.request("/api/tools/web_search", {"enabled": True, "revision": 1}, method="PATCH")
                lookup, trace_id = client.chat("联网搜索：Python language")
                trace = client.trace(trace_id)
                assert "Python language" not in json.dumps(trace, ensure_ascii=False), trace
                report["web"] = {"reply": lookup, "trace": trace}
                sources = lookup.get("web_sources", [])
                assert sources and all(source["url"].startswith("https://en.wikipedia.org/") for source in sources), lookup
                print("PASS actual Wikipedia search", flush=True)
    finally:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
