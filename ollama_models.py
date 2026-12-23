from dataclasses import dataclass
from threading import Lock
from urllib.error import HTTPError

from chat_ollama import request_ollama


def model_tag(name: str) -> str:
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


@dataclass(frozen=True)
class LocalModel:
    name: str
    tools: bool
    think_on: bool | str | None = None
    think_off: bool | str | None = None
    label: str | None = None
    vision: bool = False

    def describe(self) -> dict:
        description = {"name": self.name, "tools": self.tools, "thinking": self.think_on is not None}
        if self.label:
            description["label"] = self.label
        if self.vision:
            description["vision"] = True
        return description


def describe_model(name: str, info: dict) -> LocalModel | None:
    capabilities = info.get("capabilities", [])
    if info.get("remote_host") or info.get("remote_model") or "completion" not in capabilities:
        return None

    if "thinking" not in capabilities:
        return LocalModel(name, "tools" in capabilities, vision="vision" in capabilities)

    values = (info.get("thinking") or {}).get("values", [False, True])
    levels = [value for value in values if isinstance(value, str)]
    off = False if False in values else None
    on = True if True in values else None
    if levels:
        off = "low" if "low" in levels else levels[0]
        on = "high" if "high" in levels else levels[-1]
    return LocalModel(name, "tools" in capabilities, on, off, vision="vision" in capabilities)


class ModelCatalog:
    def __init__(self) -> None:
        self._lock = Lock()
        self._cache: dict[str, tuple[str, LocalModel | None]] = {}

    def installed(self) -> dict[str, LocalModel]:
        with self._lock:
            entries = request_ollama("/api/tags", timeout=3)["models"]
            cache = {}
            models = {}
            for entry in sorted(entries, key=lambda item: item["name"].casefold()):
                name = entry["name"]
                if entry.get("remote_host") or entry.get("remote_model") or name.casefold().endswith((":cloud", "-cloud")):
                    continue
                digest = entry.get("digest", "")
                cached = self._cache.get(name)
                if cached is not None and digest and cached[0] == digest:
                    model = cached[1]
                else:
                    try:
                        info = request_ollama("/api/show", {"model": name}, timeout=3)
                    except HTTPError as error:
                        if error.code == 404:
                            continue
                        raise
                    model = describe_model(name, info)
                cache[name] = (digest, model)
                if model is not None:
                    models[name] = model
            self._cache = cache
            return models
