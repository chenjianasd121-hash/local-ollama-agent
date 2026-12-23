"""Bundled MCP stdio example. Text length is its only operation."""

import json
import sys


VERSION = "2025-06-18"
TOOL_NAME = "text_length"
TOOL_SCHEMA = {"type": "object", "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 256}},
               "required": ["text"], "additionalProperties": False}
TOOL = {"name": TOOL_NAME, "description": "Count Unicode code points.", "inputSchema": TOOL_SCHEMA,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}


def handle(method, params):
    if method == "initialize":
        return {"protocolVersion": VERSION, "capabilities": {"tools": {}},
                "serverInfo": {"name": "local-text-sample", "version": "1.0.0"}}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        args = params.get("arguments")
        if params.get("name") != TOOL_NAME or not isinstance(args, dict) or set(args) != {"text"} or not (
                isinstance(args["text"], str) and 1 <= len(args["text"]) <= 256):
            raise ValueError
        count = len(args["text"])
        return {"content": [{"type": "text", "text": str(count)}], "isError": False}
    raise LookupError


def main():
    initialized = False
    while line := sys.stdin.buffer.readline(8193):
        if len(line) > 8192:
            return
        try:
            request = json.loads(line)
            if request.get("jsonrpc") != "2.0":
                continue
        except (ValueError, AttributeError):
            continue
        method, ident = request.get("method"), request.get("id")
        if ident is None:
            if method == "notifications/initialized":
                initialized = True
            continue
        reply = {"jsonrpc": "2.0", "id": ident}
        try:
            if method != "initialize" and not initialized:
                raise LookupError
            reply["result"] = handle(method, request.get("params") or {})
        except LookupError:
            reply["error"] = {"code": -32601, "message": "Method not available"}
        except (ValueError, AttributeError, TypeError):
            reply["error"] = {"code": -32602, "message": "Invalid arguments"}
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
