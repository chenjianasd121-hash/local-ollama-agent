"""Resume each large official shard directly from its last confirmed byte."""

import concurrent.futures
import http.client
import json
import re
import shutil
from pathlib import Path
from urllib.request import Request, urlopen

from prepare_model import BASE, FILES, HOST, REVISION, ROOT, retrieve


OUT = ROOT / "official-model"
BLOCK = 512 * 1024 * 1024
STREAMS = ROOT / "weight-streams"


def stream(job):
    name, left, stop, total = job
    partial = STREAMS / f"{name}.{left}-{stop - 1}"
    stalled = 0
    while stalled < 8:
        current = partial.stat().st_size if partial.is_file() else 0
        if current == stop - left:
            print(f"Complete {name[18:31]} {left:,}-{stop-1:,}",flush=True)
            return partial
        if current > stop-left:
            raise RuntimeError("A shard portion is invalid")
        request = Request(f"{HOST}/{BASE}/resolve/{REVISION}/{name}?download=true",
                          headers={"Range":f"bytes={left+current}-{stop-1}","Accept-Encoding":"identity",
                                   "User-Agent":"local-agent-checkpoint"})
        try:
            with urlopen(request,timeout=24) as response:
                expected = f"bytes {left+current}-{stop-1}/{total}"
                if response.status != 206 or response.headers.get("Content-Range") != expected:
                    raise OSError("Unexpected range response")
                with partial.open("ab") as writer:
                    announced = current
                    while block := response.read(1024 * 1024):
                        if writer.tell() + len(block) > stop-left:
                            raise RuntimeError("Server returned more data than requested")
                        writer.write(block)
                        if writer.tell() - announced >= 128*1024*1024:
                            announced = writer.tell()
                            print(f"Progress {name[18:31]} {left:,}: {announced:,}/{stop-left:,}",flush=True)
        except (OSError,http.client.HTTPException) as error:
            new = partial.stat().st_size if partial.is_file() else 0
            stalled = 0 if new > current else stalled+1
            print(f"Resume {name[18:31]} at {left+new:,} ({type(error).__name__}, stalls {stalled})",flush=True)
            continue
        if partial.stat().st_size < stop-left:
            stalled = 0 if partial.stat().st_size > current else stalled+1
    raise RuntimeError(f"Unable to complete {name} at {left:,}")


def existing_parts(name):
    prefix = OUT / (name + ".partial")
    sources = [(0,prefix.stat().st_size,prefix)] if prefix.is_file() else []
    for path in (ROOT/"weight-ranges").glob(f"{name}.*"):
        match = re.fullmatch(r"(\d+)-(\d+)",path.name.removeprefix(name+"."))
        if match:
            left, right = map(int,match.groups())
            if path.stat().st_size == right-left+1:
                sources.append((left,right+1,path))
    return sorted(sources)


def gaps(sources,total):
    cursor = 0
    for left,stop,_ in sources + [(total,total,None)]:
        if left < cursor or stop > total:
            raise ValueError("Invalid overlap in local recovered ranges")
        while cursor < left:
            end = min(left,cursor+BLOCK)
            yield cursor,end
            cursor = end
        cursor = stop


def main():
    with urlopen(f"{HOST}/api/models/{BASE}/revision/{REVISION}?blobs=true",timeout=30) as response:
        info = json.load(response)
    assert info["sha"] == REVISION
    metadata = {row["rfilename"]:row for row in info["siblings"]}
    STREAMS.mkdir(exist_ok=True)
    donors = {}
    ranges = []
    for name in [name for name in FILES if name.endswith(".safetensors") and not (OUT/name).is_file()]:
        donors[name] = existing_parts(name)
        total = metadata[name]["size"]
        ranges.extend((name,left,stop,total) for left,stop in gaps(donors[name],total))
    ranges.sort(key=lambda job: job[1]/job[3])
    print(f"{len(ranges)} resumable streams. Reusing {sum(stop-left for group in donors.values() for left,stop,_ in group):,} local bytes.",flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for job,path in zip(ranges,pool.map(stream,ranges)):
            donors[job[0]].append((job[1],job[2],path))
    for name, sources in donors.items():
        merged = OUT / (name + ".assembled")
        cursor = 0
        with merged.open("wb") as destination:
            for left,stop,path in sorted(sources):
                if cursor != left or path.stat().st_size != stop-left:
                    raise RuntimeError(f"Wrong coverage for {name}")
                with path.open("rb") as part:
                    shutil.copyfileobj(part,destination,8*1024*1024)
                cursor = stop
        assert cursor == metadata[name]["size"]
        merged.replace(OUT/name)
    verified = [retrieve(name,metadata[name],OUT) for name in FILES if name in metadata]
    proof = {"model":BASE,"revision":REVISION,"license":info.get("cardData",{}).get("license"),
             "files":verified,"total_bytes":sum(item["bytes"] for item in verified)}
    (ROOT/"official-checkpoint.json").write_text(json.dumps(proof,indent=2),encoding="utf-8")
    print(f"Verified all official bytes: {proof['total_bytes']:,}",flush=True)


if __name__ == "__main__":
    main()
