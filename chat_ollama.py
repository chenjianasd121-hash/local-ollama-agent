import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from qlora_runtime import AdapterSession, MODEL as ADAPTER_MODEL
from request_trace import trace_step


DEFAULT_MODEL = "qwen3.5:4b"
OLLAMA_URL = "http://127.0.0.1:11434"
ACTIVE_USAGE = ContextVar("active_chat_usage", default=None)
ACTIVE_ADAPTER = ContextVar("active_chat_adapter", default=None)
ACTIVE_DELTA = ContextVar("active_chat_delta", default=None)


@dataclass
class ChatUsage:
    calls: int = 0
    measured: int = 0
    total: int = 0

    @property
    def tokens(self):
        return self.total if self.calls and self.calls == self.measured else None


@contextmanager
def capture_chat_usage():
    usage = ChatUsage()
    scope = ACTIVE_USAGE.set(usage)
    try:
        yield usage
    finally:
        ACTIVE_USAGE.reset(scope)


@contextmanager
def use_local_adapter(configuration):
    if configuration is None:
        yield
        return
    with AdapterSession(configuration) as worker:
        scope = ACTIVE_ADAPTER.set(worker)
        try:
            yield
        finally:
            ACTIVE_ADAPTER.reset(scope)


@contextmanager
def stream_chat_to(callback):
    scope = ACTIVE_DELTA.set(callback)
    try:
        yield
    finally:
        ACTIVE_DELTA.reset(scope)


def open_ollama(path: str, payload: dict | None, timeout: float):
    if path == "/api/embed" and payload is not None and ACTIVE_ADAPTER.get() is not None:
        payload = {**payload, "keep_alive": 0}
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(f"{OLLAMA_URL}{path}", data=data, headers={"Content-Type": "application/json"})
    return urlopen(request, timeout=timeout)


def request_ollama(path: str, payload: dict | None = None, *, timeout: float = 120) -> dict:
    with open_ollama(path, payload, timeout) as response:
        return json.load(response)


def streamed_ollama_chat(payload, timeout, on_delta):
    options = {**payload.get("options", {}), "num_predict": 1024}
    with open_ollama("/api/chat", {**payload, "stream": True, "options": options}, timeout) as response:
        parts = []
        for line in response:
            chunk = json.loads(line)
            if chunk.get("error"):
                raise ValueError("本机 Ollama 提前结束生成。")
            delta = chunk.get("message", {}).get("content")
            if isinstance(delta, str) and delta:
                on_delta(delta)
                parts.append(delta)
            if chunk.get("done"):
                return {**chunk, "message": {"role": "assistant", "content": "".join(parts)}}
    raise ValueError("本机 Ollama 未返回完整生成结果。")


def send_chat(
    messages: list[dict],
    *,
    model: str = DEFAULT_MODEL,
    output_schema: dict | None = None,
    temperature: float | None = None,
    tools: list[dict] | None = None,
    think: bool | str | None = False,
    timeout: float = 120,
) -> dict:
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
    }
    if think is not None:
        payload["think"] = think
    if output_schema is not None:
        payload["format"] = output_schema
    if temperature is not None:
        payload["options"] = {"temperature": temperature}
    if tools is not None:
        payload["tools"] = tools

    usage = ACTIVE_USAGE.get()
    if usage is not None:
        usage.calls += 1
    worker = ACTIVE_ADAPTER.get()
    adapted = worker is not None and model == ADAPTER_MODEL
    with trace_step("model", model=model, operation="chat", backend="adapter" if adapted else "ollama",
                    input_tokens=None, output_tokens=None) as step:
        if adapted:
            response = worker.chat(payload, timeout)
        else:
            if worker is not None:
                payload["keep_alive"] = 0
            on_delta = ACTIVE_DELTA.get()
            if on_delta is not None and not output_schema and not tools:
                response = streamed_ollama_chat(payload, timeout, on_delta)
            else:
                response = request_ollama("/api/chat", payload, timeout=timeout)
        counts = [response.get(field) for field in ("prompt_eval_count", "eval_count")]
        for field, count in zip(("input_tokens", "output_tokens"), counts):
            if type(count) is int and count >= 0:
                step[field] = count
        if usage is not None and all(type(count) is int and count >= 0 for count in counts):
            usage.total += sum(counts)
            usage.measured += 1
        return response["message"]


def ask_ollama(
    prompt: str, *, model: str = DEFAULT_MODEL, output_schema: dict | None = None,
    temperature: float | None = None, think: bool | str | None = False,
) -> str:
    message = send_chat(
        [{"role": "user", "content": prompt}],
        model=model,
        output_schema=output_schema,
        temperature=temperature,
        think=think,
    )
    return message["content"]


if __name__ == "__main__":
    question = input("输入问题（直接回车使用上次的测试问题）：").strip()
    question = question or "用一句话解释什么是 AI Agent。"
    try:
        print(ask_ollama(question))
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise SystemExit(f"Ollama 返回 HTTP {error.code}：{detail}") from None
    except (URLError, TimeoutError) as error:
        raise SystemExit(f"连接 Ollama 失败。请确认 Ollama 已打开。详情：{error}") from None
