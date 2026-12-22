"""Run the local Agent against the synthetic regression cases with Ollama."""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from local_agent import run_agent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--output", type=Path, help="Optional local JSON results path")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    cases = json.loads((Path(__file__).parent / "cases.json").read_text(encoding="utf-8"))
    records = []
    for case in cases:
        for repeat in range(1, args.repeat + 1):
            history = [{"role": role, "content": text} for role, text in case["history"]]
            start = len(history)
            try:
                answer = run_agent(case["prompt"], model=args.model, history=history)
                tools = [call["function"]["name"] for message in history[start:]
                         for call in message.get("tool_calls", [])]
                checks = [any(term.casefold() in answer.casefold() for term in group)
                          for group in case["groups"]]
                banned = bool(case["banned"] and re.search(case["banned"], answer, re.I))
                passed = all(checks) and not banned and set(tools) == set(case["tools"])
                record = {"id": case["id"], "repeat": repeat, "passed": passed,
                          "answer": answer, "tools": tools, "checks": checks, "banned": banned}
            except Exception as error:
                record = {"id": case["id"], "repeat": repeat, "passed": False, "error": str(error)}
            records.append(record)
            print(case["id"], repeat, "PASS" if record["passed"] else "FAIL", flush=True)
    passed = sum(record["passed"] for record in records)
    print(f"Passed {passed}/{len(records)}")
    if args.output:
        args.output.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if passed == len(records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
