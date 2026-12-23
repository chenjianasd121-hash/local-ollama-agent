"""Run the fixed local workflow with real Ollama, temporary data and real report files."""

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


def verify(directory, model, adaptive=False):
    profile, stranger = str(uuid4()), str(uuid4())
    with running(directory, model) as port:
        client = Client(port, profile, model)
        library = client.library("合成产量库", {
            "模拟-产量.txt": "演示数据。青石工位的每日产量是 37 件。",
        })
        payload = {"request_id": str(uuid4()), "scope": {"library_id": library},
                   "question": "青石工位的每日产量是多少件？", "expression": "$value * 5",
                   "title": "模拟青石工位产量报告", "format": "both"}
        if adaptive:
            payload.update(mode="adaptive", skill="report-review")
            client.request("/api/workflows", payload, expected=403)
            client.request("/api/skills/report-review", {"enabled": True}, method="PATCH")
            guides = client.request("/api/skills/report-review")[0]
            assert "复核" in guides["guide"]
        request = client.request("/api/workflows", payload, expected=202)[0]["workflow"]
        path = f"/api/workflows/{request['id']}"
        replay = client.request("/api/workflows", payload)[0]["workflow"]
        assert request["id"] == replay["id"]
        client.request("/api/workflows", {**payload, "title": "不同请求"}, expected=409)
        client.request(path, expected=404, profile=stranger)
        end = monotonic() + 145
        while monotonic() < end:
            finished = client.request(path)[0]["workflow"]
            if finished["state"] in ("succeeded", "failed"):
                break
            sleep(0.25)
        assert finished["state"] == "succeeded", finished
        assert finished["output"]["retrieve"]["operand"] == "37", finished
        assert finished["output"]["calculate"]["result_text"] == "185", finished
        if adaptive:
            assert finished["output"]["review"]["decision"] == "report", finished
        assert {file["format"] for file in finished["artifacts"]} == {"pdf", "docx"}
        traces = {kind: client.trace(step["trace_id"]) for kind, step in finished["output"].items()}
        for file in finished["artifacts"]:
            download = path + "/artifacts/" + file["id"]
            client.request(download, expected=404, profile=stranger)
            with urlopen(Request(client.base + download, headers={"X-Local-Profile": profile}), timeout=10) as response:
                content = response.read()
            if file["format"] == "pdf":
                body = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(content)).pages)
            else:
                body = "\n".join(part.text for part in Document(BytesIO(content)).paragraphs)
            assert "185" in body and "青石" in body and "模拟-产量.txt" in body, body
            if adaptive:
                assert "复核" in body, body
    with running(directory, model) as port:
        reopened = Client(port, profile, model).request(path)[0]["workflow"]
        assert reopened == finished, reopened
    return {"succeeded": True, "isolated": True, "restart_verified": True, "idempotent": True,
            "workflow": finished, "traces": traces}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model", default="qwen3.5:4b")
    cli.add_argument("--output", required=True, type=Path)
    cli.add_argument("--adaptive", action="store_true")
    args = cli.parse_args()
    with TemporaryDirectory(prefix="agent-workflow-live-") as scratch:
        result = verify(Path(scratch), args.model, args.adaptive)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS local RAG retrieved 37, calculator returned 185, verified PDF and Word, checkpoint persisted after restart")


if __name__ == "__main__":
    main()
