"""Process lifecycle and configuration for the optional local QLoRA model."""

import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from threading import Thread


MODEL = "qwen3.5-4b-optimized:local"
LABEL = "Qwen3.5-4B · 优化版"
WORKER = Path(__file__).resolve().parent / "training" / "serve_adapter.py"


@dataclass(frozen=True)
class AdapterConfig:
    python: Path
    base: Path
    tokenizer: Path
    adapter: Path
    sha256: str
    vision_base: Path | None = None

    @classmethod
    def load(cls, directory):
        path = directory / "qlora-runtime.json"
        try:
            with path.open(encoding="utf-8-sig") as source:
                content = source.read(8193)
            if len(content) > 8192:
                raise ValueError("Invalid configuration size")
            values = json.loads(content)
            names = ("python", "base", "tokenizer", "adapter")
            paths = {name: Path(values[name]) for name in names}
            digest = values["adapter_sha256"]
            if not all(value.is_absolute() for value in paths.values()) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("Invalid adapter paths or digest")
            files = (paths["python"], paths["base"] / "config.json", paths["tokenizer"] / "tokenizer.json",
                     paths["adapter"] / "adapter_config.json", paths["adapter"] / "adapter_model.safetensors")
            if not all(file.is_file() for file in files):
                raise ValueError("Adapter environment or model files are missing")
            vision = cls.visual_checkpoint(values.get("vision_base"))
            return cls(**paths, sha256=digest, vision_base=vision)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError):
            logging.warning("本机 QLoRA 模型配置不可用。请检查 %s。", path.name)
            return None

    @staticmethod
    def visual_checkpoint(value):
        if value is None:
            return None
        if isinstance(value, str):
            folder = Path(value)
            required = ("config.json", "preprocessor_config.json", "video_preprocessor_config.json",
                        "tokenizer.json", "model.safetensors.index.json",
                        "model.safetensors-00001-of-00002.safetensors", "model.safetensors-00002-of-00002.safetensors")
            if folder.is_absolute() and all((folder / name).is_file() for name in required):
                return folder
        logging.warning("本机 QLoRA 视觉权重不完整，优化版仍可进行文本对话。")
        return None

    def start(self):
        environment = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
        command = [str(self.python), "-B", "-X", "utf8", "-u", str(WORKER),
                   str(self.base), str(self.tokenizer), str(self.adapter), self.sha256]
        if self.vision_base is not None:
            command.extend(("--vision-base", str(self.vision_base)))
        return subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="strict", bufsize=1, env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


class AdapterSession:
    """Keep the GPU model available for the calls in a single Agent turn."""

    def __init__(self, configuration):
        self.configuration = configuration
        self.process = None
        self.responses = Queue()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.process is None:
            return
        with self.process:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None

    def collect_responses(self, stream):
        try:
            for line in stream:
                self.responses.put(line)
        except (OSError, UnicodeError, ValueError):
            pass
        finally:
            self.responses.put(None)

    def chat(self, payload, timeout):
        try:
            if self.process is None:
                self.process = self.configuration.start()
                reader = Thread(target=self.collect_responses, args=(self.process.stdout,), daemon=True)
                reader.start()
            self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
            reply = self.responses.get(timeout=timeout)
        except Empty as error:
            raise ValueError("优化版模型本轮等待超时。请尝试缩短消息或稍后重试。") from error
        except OSError as error:
            raise ValueError("无法启动优化版模型。请检查本机训练环境和模型文件。") from error
        if reply is None:
            raise ValueError("优化版模型进程提前退出。请检查本机显存和模型环境。")
        response = json.loads(reply)
        if response.get("error"):
            raise ValueError(response["error"])
        if not isinstance(response.get("message"), dict):
            raise ValueError("优化版模型未返回有效消息。")
        return response
