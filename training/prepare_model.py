"""Fetch and verify only the public files for the fixed official checkpoint."""

import concurrent.futures
import hashlib
import json
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen


ROOT = Path.cwd()
BASE = "Qwen/Qwen3.5-4B"
REVISION = "851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a"
HOST = "https://huggingface.co"
FILES = (
    "config.json", "generation_config.json", "tokenizer_config.json", "tokenizer.json", "chat_template.jinja",
    "preprocessor_config.json", "video_preprocessor_config.json",
    "model.safetensors.index.json", "model.safetensors-00001-of-00002.safetensors",
    "model.safetensors-00002-of-00002.safetensors", "LICENSE",
)


def retrieve(name, metadata, target):
    final = target / name
    size = metadata.get("size")
    if size is None:
        raise RuntimeError(f"Missing official size for {name}")
    partial = final.with_suffix(final.suffix + ".partial")
    if not (final.is_file() and final.stat().st_size == size):
        print(f"Downloading {name}: {size:,} bytes", flush=True)
        if not (partial.is_file() and partial.stat().st_size == size):
            command = [
                "curl.exe", "-q", "--location", "--fail", "--retry", "3", "--retry-delay", "3", "--connect-timeout", "20",
                "--max-time", "2400", "--silent", "--show-error", "--continue-at", "-", "--output", str(partial),
                f"{HOST}/{BASE}/resolve/{REVISION}/{name}",
            ]
            subprocess.run(command, check=True)
        if partial.stat().st_size != size:
            raise RuntimeError(f"Downloaded byte count for {name} is incorrect")
        partial.replace(final)
    expected_hash = (metadata.get("lfs") or {}).get("sha256")
    if expected_hash:
        digest = hashlib.sha256()
        with final.open("rb") as handle:
            for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != expected_hash:
            raise RuntimeError(f"Official checksum mismatch: {name}")
    print(f"Verified {name}", flush=True)
    return {"name": name, "bytes": size, "official_sha256": expected_hash}


def main():
    endpoint = f"{HOST}/api/models/{BASE}/revision/{REVISION}?blobs=true"
    with urlopen(Request(endpoint, headers={"User-Agent": "local-agent-phase-5"}), timeout=30) as source:
        info = json.load(source)
    if info["sha"] != REVISION:
        raise RuntimeError("The public registry returned a different revision")
    members = {item["rfilename"]: item for item in info["siblings"]}
    target = ROOT / "official-model"
    target.mkdir(exist_ok=True)
    selected = [name for name in FILES if name in members]
    required = {"config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors.index.json",
                "model.safetensors-00001-of-00002.safetensors", "model.safetensors-00002-of-00002.safetensors",
                "preprocessor_config.json", "video_preprocessor_config.json"}
    if not required.issubset(selected):
        raise RuntimeError("The official snapshot is missing required files")
    print(f"Model: {BASE}@{REVISION}", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        verified = list(pool.map(lambda name: retrieve(name, members[name], target), selected))
    output = {"model":BASE, "revision":REVISION, "license":info.get("cardData",{}).get("license"),
              "files":verified, "total_bytes":sum(item["bytes"] for item in verified)}
    (ROOT/"official-checkpoint.json").write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"All files verified: {output['total_bytes']:,} bytes", flush=True)


if __name__ == "__main__":
    main()
