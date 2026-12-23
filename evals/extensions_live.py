"""Verify local failover, SSE deltas and the opt-in MCP tool with an isolated workspace."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from uuid import uuid4

from agentic_rag_live import Client, running


def test_stream(client, model):
    session = str(uuid4())
    payload = json.dumps({"session": session, "revision": 0, "think": False, "model": model, "route": "chat",
                          "message": "用三句话解释什么是函数。"}, ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json", "X-Local-Profile": client.profile}
    request = Request(client.base + "/api/chat/stream", payload, headers)
    current, fragments, result = None, [], None
    with urlopen(request, timeout=90) as response:
        assert response.headers.get_content_type() == "text/event-stream"
        ident = response.headers["X-Trace-Id"]
        for line in response:
            line = line.decode("utf-8").strip()
            if line.startswith("event: "):
                current = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
                assert "thinking" not in data, data
                if current == "delta":
                    fragments.append(data["text"])
                elif current == "result":
                    result = data
    assert result and len(fragments) > 1 and "".join(fragments).strip() == result["answer"], result
    history = client.request(f"/api/conversations/{session}")[0]
    assert history["revision"] == 1 and history["entries"][-1]["content"] == result["answer"], history
    return {"deltas": len(fragments), "answer": result["answer"], "trace": client.trace(ident)}


def verify(directory, model):
    with running(directory, model) as port:
        actor = str(uuid4())
        client = Client(port, actor, model)
        missing = "local-verification-missing:latest"
        sender = Client(port, actor, missing)
        fallback, ident = sender.chat("请用一句话解释局部变量。", route="chat", fallback_model=model)
        assert fallback["model"] == model and fallback["model_fallback"]["requested"] == missing, fallback
        failure = client.request("/api/chat", {"session": str(uuid4()), "message": "测试云拒绝",
            "revision": 0, "think": False, "route": "chat", "fallback_model": "remote:cloud"}, expected=400)[0]
        assert failure["code"] == "fallback_model", failure
        fallback_trace = client.trace(ident)
        assert any(event["kind"] == "fallback" and event["model"] == model for event in fallback_trace["events"])
        print("PASS opted-in local model fallback, cloud fallback rejected", flush=True)
        streaming = test_stream(client, model)
        print(f"PASS genuine Ollama streaming and history persistence, {streaming['deltas']} deltas", flush=True)
        path = "/api/tools/mcp/call"
        body = {"tool": "mcp_text_length", "text": "晴空ABC"}
        client.request(path, body, expected=403)
        client.request("/api/tools/mcp_text_length", {"enabled": True, "revision": 0}, method="PATCH")
        tools = client.request("/api/tools/mcp/tools")[0]["tools"]
        assert [tool["name"] for tool in tools] == ["mcp_text_length"]
        client.request(path, {**body, "text": "A"*257}, expected=400)
        client.request(path, body, expected=403, profile=str(uuid4()))
        answer, ident = client.request(path, body)
        assert answer["result"]["characters"] == 5
        mcp_trace = client.trace(ident)
        assert "晴空ABC" not in json.dumps(mcp_trace, ensure_ascii=False)
        print("PASS MCP initialization, discovery and call, disables foreign workspace and invalid arguments", flush=True)
        agent, agent_id = client.chat("请用 MCP 工具 mcp_text_length 统计原文「晴空ABC」的字符数。")
        assert agent["tools"] == ["mcp_text_length"] and "5" in agent["answer"], agent
        print("PASS the local model invoked the opted-in MCP tool", flush=True)
        return {"fallback": fallback, "fallback_trace": fallback_trace, "streaming": streaming,
                "mcp": {"tools": tools, "result": answer["result"], "trace": mcp_trace, "agent": client.trace(agent_id)}}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model", default="qwen3.5:4b")
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    with TemporaryDirectory(prefix="agent-extensions-live-") as scratch:
        report = verify(Path(scratch), args.model)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
