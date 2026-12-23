"""Read-only local inventory and verified training receipts for the model workspace."""

import json
import subprocess
from urllib.error import URLError

from chat_ollama import request_ollama
from qlora_runtime import LABEL as ADAPTER_LABEL, MODEL as ADAPTER_MODEL


PATH = "/api/model-lab"
REPORT_LIMIT = 512_000


def hardware():
    query = ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"]
    try:
        result = subprocess.run(query, capture_output=True, text=True, encoding="utf-8", timeout=3, check=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = result.stdout.strip().splitlines()[0]
        label, total, free = (part.strip() for part in line.rsplit(",", 2))
        return {"name": label, "total_mib": int(total), "free_mib": int(free)}
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def inventory(default, adapter=None):
    try:
        installed = request_ollama("/api/tags", timeout=3)["models"]
        version = request_ollama("/api/version", timeout=3)["version"]
    except (URLError, TimeoutError, OSError, ValueError, KeyError):
        installed, version = [], None
    models = []
    for item in installed:
        details = item.get("details") or {}
        name = item["name"]
        if name.casefold().endswith((":cloud", "-cloud")):
            continue
        kind = "embedding" if details.get("embedding_only") or "embed" in name.casefold() else "local"
        parent = details.get("parent_model") or ""
        if "/" in parent or "\\" in parent or parent.endswith(".gguf"):
            parent = ""
        models.append({"name": name, "kind": kind, "format": details.get("format"),
                       "quantization": details.get("quantization_level"), "bytes": item.get("size"),
                       "parent": parent, "family": details.get("family")})
    if adapter:
        models.append({"name": ADAPTER_MODEL, "label": ADAPTER_LABEL, "kind": "local",
                       "format": "PEFT / Safetensors", "quantization": "NF4",
                       "parent": "Qwen/Qwen3.5-4B", "engine": "Transformers",
                       "bytes": None, "vision": adapter.vision_base is not None})
    return {"models": models, "ollama": version, "status": "ready" if version or models else "offline",
            "gpu": hardware(), "default": default}


def read_report(path):
    try:
        with path.open("rb") as source:
            content = source.read(REPORT_LIMIT + 1)
        if len(content) > REPORT_LIMIT:
            raise ValueError("report exceeds limit")
        data = json.loads(content)
        if not isinstance(data, dict) or data.get("schema") != 1 or data.get("status") not in (
                "verified", "first_step_verified", "blocked"):
            raise ValueError("unknown report schema")
        if data["status"] in ("verified", "first_step_verified"):
            step = data.get("first_step")
            if not isinstance(step, dict) or step.get("step") != 1 or not isinstance(step.get("loss"), (int, float)):
                raise ValueError("missing real first-step metrics")
        if data["status"] == "verified":
            evaluation, cases = data.get("evaluation"), data.get("cases")
            if not isinstance(evaluation, dict) or not isinstance(evaluation.get("scores"), dict) or (
                    not isinstance(cases, list) or not cases):
                raise ValueError("missing paired evaluation")
        return data
    except FileNotFoundError:
        return {"status": "pending"}
    except (OSError, ValueError):
        return {"status": "unavailable"}


def served(handler, method):
    if handler.path not in {PATH, PATH + "/report"}:
        return False
    if method != "GET":
        handler.send_json(405, {"error": "模型工作区为只读。"})
    elif handler.path.endswith("/report"):
        handler.send_json(200, {"report": read_report(handler.server.model_report)})
    else:
        handler.send_json(200, inventory(handler.server.model, handler.server.adapter))
    return True
