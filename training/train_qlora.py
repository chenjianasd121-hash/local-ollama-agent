"""Single-step QLoRA gate followed by SFT and paired held-out evaluation."""

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median
from time import perf_counter
from contextlib import nullcontext

import bitsandbytes as bnb
import peft
import torch
import transformers
from transformers import AutoTokenizer, BitsAndBytesConfig, GenerationConfig, Qwen3_5ForCausalLM

from corpus import SYSTEM, TEST, VALIDATION, save_corpus


ROOT = Path.cwd()
SEED = 573


def records(path, values):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(values, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temp.replace(path)


def append(path, value):
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def peak():
    torch.cuda.synchronize()
    free, total = torch.cuda.mem_get_info()
    return {
        "peak_allocated_mib": round(torch.cuda.max_memory_allocated() / 2**20, 2),
        "peak_reserved_mib": round(torch.cuda.max_memory_reserved() / 2**20, 2),
        "device_free_mib": round(free / 2**20, 2),
        "device_total_mib": round(total / 2**20, 2),
    }


def prompt_ids(tokenizer, prompt):
    rendered = tokenizer.apply_chat_template(
        [{"role":"system","content":SYSTEM},{"role":"user","content":prompt}],
        tokenize=False, add_generation_prompt=True, enable_thinking=False,
    )
    return tokenizer(rendered, add_special_tokens=False)["input_ids"]


def make_example(tokenizer, case, length):
    prefix = prompt_ids(tokenizer, case["prompt"])
    answer = tokenizer(case["response"], add_special_tokens=False)["input_ids"] + [tokenizer.eos_token_id]
    tokens = prefix + answer
    if len(tokens) > length:
        raise ValueError(f"{case['id']} has {len(tokens)} tokens, exceeds {length}")
    return {"input_ids": torch.tensor([tokens], device="cuda"),
            "labels": torch.tensor([[-100] * len(prefix) + answer], device="cuda"),
            "use_cache":False}


def qlora_model(output, adapter_path=None, *, base_path=None):
    dtype = torch.bfloat16
    cfg = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                             bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=dtype)
    base, loading = Qwen3_5ForCausalLM.from_pretrained(
        base_path or ROOT / "text-model", quantization_config=cfg, device_map={"":0}, dtype=dtype,
        local_files_only=True, attn_implementation="sdpa", output_loading_info=True,
    )
    checked = {name:sorted(values) for name,values in loading.items() if values and name.endswith("_keys")}
    if output is not None:
        records(output/("reload-check.json" if adapter_path else "load-check.json"),checked)
    if checked:
        raise RuntimeError(f"Checkpoint key check failed: {checked}")
    quantized = sum(isinstance(module, bnb.nn.Linear4bit) for module in base.modules())
    if not quantized or not getattr(base,"is_loaded_in_4bit",False):
        raise RuntimeError("Expected the official language model to load in 4-bit")
    base.config.use_cache = False
    base = peft.prepare_model_for_kbit_training(base, use_gradient_checkpointing=True,
                                               gradient_checkpointing_kwargs={"use_reentrant":False})
    # This table is tied, frozen, and large. Preserve the source BF16 representation
    # instead of PEFT's general-purpose FP32 cast, keeping both tied uses on GPU.
    embedding = base.get_input_embeddings().weight
    assert embedding is base.get_output_embeddings().weight and not embedding.requires_grad
    embedding.data = embedding.data.to(dtype)
    if adapter_path is not None:
        return peft.PeftModel.from_pretrained(base, adapter_path, is_trainable=False), quantized
    adapter = peft.get_peft_model(
        base, peft.LoraConfig(r=8, lora_alpha=16, lora_dropout=0.0, bias="none",
                             target_modules=["q_proj","v_proj"], task_type="CAUSAL_LM"),
    )
    adapter.print_trainable_parameters()
    return adapter, quantized


def train(model, tokenizer, rows, args, output):
    log = output / "training.jsonl"
    parameters = [param for param in model.parameters() if param.requires_grad]
    assert parameters and len(parameters) < 100
    optimizer = torch.optim.AdamW(parameters, lr=1e-4, foreach=False)
    order = list(rows)
    random.Random(SEED).shuffle(order)
    model.train()
    logs = []
    for step in range(1,args.more_steps+2):
        case = order[(step-1) % len(order)]
        optimizer.zero_grad(set_to_none=True)
        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()
        start = perf_counter()
        batch = make_example(tokenizer,case,args.max_length)
        with torch.autocast("cuda", dtype=torch.bfloat16):
            loss = model(**batch).loss
        value = float(loss.detach())
        if not math.isfinite(value):
            raise RuntimeError(f"Non-finite loss at step {step}")
        loss.backward()
        norm = float(torch.nn.utils.clip_grad_norm_(parameters,1.0))
        if not 0 < norm < math.inf:
            raise RuntimeError(f"Invalid or zero adapter gradient at step {step}: {norm}")
        tested = next(param for param in parameters if param.grad is not None and torch.count_nonzero(param.grad))
        before = tested.detach().clone()
        optimizer.step()
        delta = float((tested.detach()-before).abs().max())
        if not delta > 0:
            raise RuntimeError(f"The optimizer did not change an adapter parameter at step {step}")
        event = {"step":step,"phase":"gate" if step==1 else "sft","sample":case["id"],
                 "input_tokens":batch["input_ids"].shape[1],"supervised_tokens":int((batch["labels"]!=-100).sum()),
                 "loss":value,"grad_norm":norm,"parameter_delta":delta,**peak(),"seconds":round(perf_counter()-start,3)}
        append(log,event)
        print(json.dumps(event,ensure_ascii=False),flush=True)
        logs.append(event)
        if step == 1:
            records(output/"first-step.json",event)
            print("Gate passed: optimizer updated the adapter. Starting the requested small SFT run.",flush=True)
        del loss, batch, before
    optimizer.zero_grad(set_to_none=True)
    model.save_pretrained(output/"adapter",safe_serialization=True)
    return logs


def judge(case, answer):
    if case["kind"] == "exact":
        return answer.strip() == case["expected"], None
    if case["kind"] == "contains":
        term = case["expected"]
        if term.isdecimal():
            return bool(re.search(r"(?<![\d.])" + re.escape(term) + r"(?![\d.])",answer)), None
        return term in answer, None
    try:
        data = json.loads(answer)
        if case["kind"] == "json":
            return data == case["expected"], None
        if set(data) != {"tool","arguments"} or data["tool"] != "calculate" or set(data["arguments"]) != {"expression"}:
            return False, None
        from agent_tool_handlers import calculate
        result = calculate(data["arguments"]["expression"])
        return result["result_text"] == case["expected"], result
    except (TypeError, KeyError, ValueError, AttributeError):
        return False, None


def generate(model, tokenizer, prompt, *, adapted, maximum):
    token_ids = torch.tensor([prompt_ids(tokenizer,prompt)], device="cuda")
    end = tokenizer.eos_token_id
    model_ends = model.config.eos_token_id
    if not isinstance(model_ends, (list, tuple)):
        model_ends = [model_ends]
    stop_ids = sorted({value for value in [end,*model_ends] if isinstance(value,int)})
    settings = GenerationConfig(
        max_new_tokens=maximum, do_sample=False, eos_token_id=stop_ids,
        pad_token_id=tokenizer.pad_token_id if tokenizer.pad_token_id is not None else end, use_cache=True,
    )
    scope = nullcontext() if adapted else model.disable_adapter()
    torch.cuda.synchronize()
    start = perf_counter()
    with scope, torch.inference_mode(), torch.autocast("cuda", dtype=torch.bfloat16):
        out = model.generate(input_ids=token_ids,attention_mask=torch.ones_like(token_ids),generation_config=settings)
    torch.cuda.synchronize()
    elapsed = round((perf_counter()-start)*1000,2)
    tokens = out[0,token_ids.shape[1]:]
    return tokenizer.decode(tokens,skip_special_tokens=True).strip(), elapsed, tokens.numel()


def evaluate(model,tokenizer,output):
    model.eval()
    model.gradient_checkpointing_disable()
    model.config.use_cache = True
    for mode in (False,True):
        generate(model,tokenizer,"只输出整数 1。",adapted=mode,maximum=8)
    all_rows = []
    for index,case in enumerate(TEST):
        row = dict(case)
        for adapted in ((False,True) if index%2 == 0 else (True,False)):
            answer,elapsed,generated = generate(model,tokenizer,case["prompt"],adapted=adapted,maximum=64)
            passed,tool_result = judge(case,answer)
            row["adapted" if adapted else "baseline"] = {
                "output":answer,"passed":passed,"elapsed_ms":elapsed,"new_tokens":generated,"tool_result":tool_result,
            }
        append(output/"evaluation-cases.jsonl",row)
        all_rows.append(row)
        print(f"{case['id']}: {row['baseline']['passed']} -> {row['adapted']['passed']}",flush=True)
    groups = defaultdict(list)
    for row in all_rows:
        groups[row["group"]].append(row)
    scores = {}
    for key,rows in list(groups.items())+[("全部",all_rows)]:
        scores[key] = {"cases":len(rows),"baseline":sum(row["baseline"]["passed"] for row in rows),
                       "adapted":sum(row["adapted"]["passed"] for row in rows)}
    return {"scores":scores,"baseline_median_ms":median(row["baseline"]["elapsed_ms"] for row in all_rows),
            "adapted_median_ms":median(row["adapted"]["elapsed_ms"] for row in all_rows),
            "improved":[row["id"] for row in all_rows if not row["baseline"]["passed"] and row["adapted"]["passed"]],
            "regressed":[row["id"] for row in all_rows if row["baseline"]["passed"] and not row["adapted"]["passed"]],
            "generation":{"greedy":True,"max_new_tokens":64,"enable_thinking":False,"warmups_per_mode":1,
                          "autocast":"BF16"},
            "comparison":"Same NF4 checkpoint with only the trained adapter switched off/on"}


def validate(model, tokenizer, length):
    model.eval()
    model.gradient_checkpointing_disable()
    result = {}
    for adapted in (False,True):
        values = []
        scope = nullcontext() if adapted else model.disable_adapter()
        with scope, torch.inference_mode(), torch.autocast("cuda", dtype=torch.bfloat16):
            for case in VALIDATION:
                values.append(float(model(**make_example(tokenizer,case,length)).loss))
        result["adapted" if adapted else "baseline"] = {"mean_loss":sum(values)/len(values),"cases":len(values)}
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--repo",type=Path,required=True)
    parser.add_argument("--max-length",type=int,default=256)
    parser.add_argument("--more-steps",type=int,default=16)
    parser.add_argument("--evaluate-only",action="store_true")
    args = parser.parse_args()
    assert args.more_steps >= 1
    output = args.output.resolve()
    sys.path.insert(0,str(args.repo.resolve()))
    torch.manual_seed(SEED)
    assert torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    version = json.loads((ROOT/"text-model/source.json").read_text(encoding="utf-8"))
    if args.evaluate_only:
        check_saved_run(output,version)
        tokenizer = AutoTokenizer.from_pretrained(ROOT/"official-model",local_files_only=True)
        model,_ = qlora_model(output,output/"adapter")
        records(output/"evaluation-summary.json",evaluate(model,tokenizer,output))
        return
    output.mkdir(parents=True,exist_ok=False)
    rows = save_corpus(output)
    provenance = dict(version, train_samples=len(rows), validation_samples=len(VALIDATION), test_samples=len(TEST), seed=SEED,
                      gpu=torch.cuda.get_device_name(0), python=sys.version.split()[0],
                      torch=torch.__version__, cuda=torch.version.cuda,
                      transformers=transformers.__version__, peft=peft.__version__, bitsandbytes=bnb.__version__,
                      base_precision="NF4 double quantization", compute_precision="BF16", lora_rank=8, lora_alpha=16,
                      max_length=args.max_length, learning_rate=1e-4, micro_batch=1, additional_steps=args.more_steps,
                      context_checkpointing=True, start_memory=peak(),
                      dataset_sha256={name:hashlib.sha256((output/name).read_bytes()).hexdigest()
                                      for name in ("train.jsonl","validation.jsonl","test.jsonl")})
    records(output/"configuration.json",provenance)
    print(json.dumps(provenance,ensure_ascii=False),flush=True)
    tokenizer = AutoTokenizer.from_pretrained(ROOT/"official-model",local_files_only=True)
    torch.cuda.reset_peak_memory_stats()
    model,quantized = qlora_model(output)
    provenance.update(model_load_peak=peak(), quantized_linear_count=quantized, adapter_targets=["q_proj","v_proj"])
    records(output/"configuration.json",provenance)
    print("Model loaded and matched: " + json.dumps(provenance["model_load_peak"]),flush=True)
    logs = train(model,tokenizer,rows,args,output)
    training = {"steps":len(logs),"further_sft_steps":len(logs)-1,"first_step":logs[0],
                "max_reserved_mib":max(row["peak_reserved_mib"] for row in logs),
                "max_allocated_mib":max(row["peak_allocated_mib"] for row in logs),
                "elapsed_steps_s":round(sum(row["seconds"] for row in logs),2)}
    records(output/"training-summary.json",training)
    print("Training complete. Starting paired evaluation.",flush=True)
    records(output/"validation-loss.json",validate(model,tokenizer,args.max_length))
    comparison = evaluate(model,tokenizer,output)
    records(output/"evaluation-summary.json",comparison)
    print(json.dumps(comparison,ensure_ascii=False,indent=2),flush=True)


def check_saved_run(output, version):
    config = json.loads((output/"configuration.json").read_text(encoding="utf-8"))
    if any(config.get(key) != value for key,value in version.items()):
        raise ValueError("Saved adapter does not reference the current official checkpoint")
    if not (output/"training-summary.json").is_file():
        raise ValueError("Training is incomplete")
    test_path = output/"test.jsonl"
    if hashlib.sha256(test_path.read_bytes()).hexdigest() != config["dataset_sha256"]["test.jsonl"]:
        raise ValueError("The saved test set has changed")
    locked = [json.loads(line) for line in test_path.read_text(encoding="utf-8").splitlines()]
    if list(TEST) != locked:
        raise ValueError("The evaluator's test set differs from the saved experiment")
    if (output/"evaluation-cases.jsonl").exists():
        raise FileExistsError("Archive the previous evaluation before rerunning")


if __name__ == "__main__":
    main()
