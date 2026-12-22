"""Create a language-only view of the verified official Safetensors weights."""

import json
import struct
from pathlib import Path


ROOT = Path.cwd()
PREFIX = "model.language_model."


def convert_shard(source, destination, keys):
    with source.open("rb") as reader:
        (length,) = struct.unpack("<Q", reader.read(8))
        if not 0 < length < 8 * 1024 * 1024:
            raise ValueError("Unexpected Safetensors header size")
        header = json.loads(reader.read(length))
        data_start = 8 + length
        selected = sorted(keys, key=lambda name: header[name]["data_offsets"][0])
        target_header = {"__metadata__":{"format":"pt"}}
        end = 0
        for old_name in selected:
            item = header[old_name]
            start, stop = item["data_offsets"]
            if start < 0 or start > stop or stop + data_start > source.stat().st_size:
                raise ValueError(f"Invalid source tensor offsets: {old_name}")
            target_header["model." + old_name.removeprefix(PREFIX)] = {
                "shape": item["shape"], "dtype": item["dtype"], "data_offsets":[end, end + stop - start],
            }
            end += stop - start
        encoded = json.dumps(target_header, separators=(",", ":")).encode("utf-8")
        encoded += b" " * (-len(encoded) % 8)
        temporary = destination.with_suffix(".partial")
        with temporary.open("wb") as writer:
            writer.write(struct.pack("<Q",len(encoded)))
            writer.write(encoded)
            for name in selected:
                start, stop = header[name]["data_offsets"]
                reader.seek(data_start + start)
                remaining = stop - start
                while remaining:
                    block = reader.read(min(remaining, 8 * 1024 * 1024))
                    if not block:
                        raise IOError(f"Incomplete tensor: {name}")
                    writer.write(block)
                    remaining -= len(block)
        temporary.replace(destination)
    return end


def main():
    origin = ROOT / "official-model"
    target = ROOT / "text-model"
    provenance = json.loads((ROOT / "official-checkpoint.json").read_text(encoding="utf-8"))
    index = json.loads((origin / "model.safetensors.index.json").read_text(encoding="utf-8"))["weight_map"]
    text_mapping = {key: shard for key,shard in index.items() if key.startswith(PREFIX)}
    if provenance["model"] != "Qwen/Qwen3.5-4B" or len(text_mapping) != 426:
        raise ValueError("Unexpected official language-weight manifest")
    target.mkdir(exist_ok=True)
    official_config = json.loads((origin / "config.json").read_text(encoding="utf-8"))
    config = dict(official_config["text_config"], architectures=["Qwen3_5ForCausalLM"],
                  tie_word_embeddings=official_config["tie_word_embeddings"])
    total = 0
    for shard in sorted(set(text_mapping.values())):
        keys = [name for name,mapped_shard in text_mapping.items() if mapped_shard == shard]
        total += convert_shard(origin/shard,target/shard,keys)
        print(f"Copied {len(keys)} unchanged language tensors: {shard}",flush=True)
    expected = {"metadata":{"total_size":total},
                "weight_map":{"model." + key.removeprefix(PREFIX):shard for key,shard in text_mapping.items()}}
    (target / "config.json").write_text(json.dumps(config,indent=2),encoding="utf-8")
    (target / "model.safetensors.index.json").write_text(json.dumps(expected,indent=2),encoding="utf-8")
    (target / "source.json").write_text(json.dumps({"model":provenance["model"],"revision":provenance["revision"],
        "language_tensors":len(text_mapping),"excluded":len(index)-len(text_mapping),"language_bytes":total},indent=2),encoding="utf-8")


if __name__ == "__main__":
    main()
