"""Render the recorded optimizer losses and CUDA peaks."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run",type=Path)
    run = parser.parse_args().run
    points = [json.loads(line) for line in (run/"training.jsonl").read_text(encoding="utf-8").splitlines()]
    steps = [point["step"] for point in points]
    assert steps == list(range(1,len(points)+1))
    fig, (loss, memory) = plt.subplots(2,1,figsize=(9.3,6.6),sharex=True,layout="constrained")
    fig.suptitle("Qwen3.5-4B · Local QLoRA Measurements",fontsize=15,weight="bold")
    loss.plot(steps,[p["loss"] for p in points],marker="o",color="#5145ca",linewidth=1.4,markersize=4)
    loss.set_ylabel("Training loss")
    loss.set_title("Each optimizer step uses one sample",loc="left",fontsize=10)
    memory.plot(steps,[p["peak_reserved_mib"] for p in points],label="CUDA reserved",color="#5145ca")
    memory.plot(steps,[p["peak_allocated_mib"] for p in points],label="CUDA allocated",color="#187456")
    memory.set_xlabel("Optimizer step")
    memory.set_ylabel("Per-step peak (MiB)")
    memory.legend(loc="best",frameon=False)
    for axis in (loss,memory):
        axis.axvline(1,color="#805519",alpha=0.45,linewidth=1,linestyle="--")
        axis.spines[["top","right"]].set_visible(False)
        axis.grid(axis="y",color="#e5e3ee",alpha=0.85)
        axis.set_axisbelow(True)
    fig.savefig(run/"training-curves.png",dpi=165)


if __name__ == "__main__":
    main()
