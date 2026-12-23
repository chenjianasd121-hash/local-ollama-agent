"""Run the verified adapter behind the Agent using a local pipe."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import torch
from transformers import AutoTokenizer, GenerationConfig

from train_qlora import qlora_model


MAX_CONTEXT = 4096
MAX_NEW_TOKENS = 384
DOCUMENT_NEW_TOKENS = 1152
CALL = re.compile(r"<tool_call>\s*<function=([A-Za-z_][A-Za-z_0-9]*)>(.*?)</function>\s*</tool_call>", re.S)
PARAMETER = re.compile(r"<parameter=([A-Za-z_][A-Za-z_0-9]*)>\s*(.*?)\s*</parameter>", re.S)


def parse_output(output, definitions):
    content = output.strip()
    reply = {"role": "assistant", "content": content}
    if not definitions or "<tool_call>" not in content:
        return reply
    tools = {item["function"]["name"]: item["function"]["parameters"] for item in definitions}
    calls = list(CALL.finditer(content))
    if not calls or CALL.sub("", content[calls[0].start():]).strip():
        return reply
    parsed = []
    for call in calls:
        name, source = call.groups()
        schema = tools.get(name)
        if schema is None or PARAMETER.sub("", source).strip():
            return reply
        properties = schema.get("properties", {})
        arguments = {}
        for parameter in PARAMETER.finditer(source):
            field, raw = parameter.groups()
            if field in arguments or field not in properties:
                return reply
            if properties[field].get("type") == "string":
                arguments[field] = raw
            else:
                try:
                    arguments[field] = json.loads(raw)
                except ValueError:
                    return reply
        parsed.append({"function": {"name": name, "arguments": arguments}})
    return {"role": "assistant", "content": content[:calls[0].start()].strip(), "tool_calls": parsed}


def messages_for(payload):
    messages = [
        {key: value for key, value in message.items() if key in {"role", "content", "tool_calls", "images"}}
        for message in payload["messages"]
    ]
    if payload.get("format"):
        schema = json.dumps(payload["format"], ensure_ascii=False, separators=(",", ":"))
        instruction = "\n严格按以下 JSON Schema 输出一个 JSON 对象，省略 Markdown 围栏和说明文字。\n" + schema
        if messages[0]["role"] != "system":
            messages.insert(0, {"role": "system", "content": instruction})
        else:
            messages[0]["content"] += instruction
    return messages


def fit_context(messages, encode, token_count, output_budget):
    end_of_system = int(messages[0]["role"] == "system")
    while True:
        inputs = encode(messages)
        if token_count(inputs) + output_budget <= MAX_CONTEXT:
            return inputs
        # Discard complete earlier exchanges and preserve the current user query.
        next_user = next((i for i in range(end_of_system + 1, len(messages)) if messages[i]["role"] == "user"), None)
        if next_user is None:
            raise ValueError("当前消息和资料超出优化版的上下文额度，请缩短后重试。")
        del messages[end_of_system:next_user]


def prompt_ids(tokenizer, messages, tools, output_budget):
    def encode(group):
        rendered = tokenizer.apply_chat_template(
            group, tools=tools, enable_thinking=False, tokenize=False, add_generation_prompt=True,
        )
        return tokenizer(rendered, add_special_tokens=False)["input_ids"]

    return fit_context(messages, encode, len, output_budget)


class Runner:
    def __init__(self, args):
        self.args = args
        self.model = None
        self.processor = None

    def load(self, *, vision):
        adapter_file = self.args.adapter / "adapter_model.safetensors"
        if hashlib.sha256(adapter_file.read_bytes()).hexdigest() != self.args.sha256:
            raise ValueError("优化版适配器校验失败，请检查本机模型配置。")
        if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
            raise ValueError("当前 Python 环境没有检测到支持 BF16 的 CUDA 显卡。")
        if vision:
            if self.args.vision_base is None:
                raise ValueError("当前优化版缺少本机视觉权重。")
            from adapter_vision import load_visual_adapter
            model, self.processor = load_visual_adapter(self.args.vision_base, self.args.adapter)
            tokenizer = self.processor.tokenizer
        else:
            tokenizer = AutoTokenizer.from_pretrained(self.args.tokenizer, local_files_only=True)
            model, _ = qlora_model(None, self.args.adapter, base_path=self.args.base)
        model.eval()
        model.gradient_checkpointing_disable()
        model.config.use_cache = True
        ends = model.config.get_text_config().eos_token_id
        if not isinstance(ends, (list, tuple)):
            ends = [ends]
        end = tokenizer.eos_token_id
        self.settings = GenerationConfig(
            max_new_tokens=MAX_NEW_TOKENS, do_sample=False, eos_token_id=sorted({value for value in [end, *ends] if isinstance(value, int)}),
            pad_token_id=tokenizer.pad_token_id if tokenizer.pad_token_id is not None else end, use_cache=True,
        )
        self.tokenizer = tokenizer
        self.model = model

    def chat(self, payload):
        messages = messages_for(payload)
        tools = payload.get("tools") or ()
        can_generate = any(item["function"]["name"] == "generate_document" for item in tools)
        output_budget = DOCUMENT_NEW_TOKENS if can_generate else MAX_NEW_TOKENS
        if self.model is None:
            self.load(vision=any(item.get("images") for item in messages))
        if self.processor is not None:
            from adapter_vision import visual_messages

            def encode(group):
                return self.processor.apply_chat_template(
                    group, tools=payload.get("tools"), add_generation_prompt=True, enable_thinking=False,
                    tokenize=True, return_dict=True, return_tensors="pt",
                )

            inputs = fit_context(
                visual_messages(messages), encode, lambda group: group["input_ids"].shape[-1], output_budget,
            ).to("cuda")
        else:
            ids = torch.tensor([prompt_ids(self.tokenizer, messages, payload.get("tools"), output_budget)], device="cuda")
            inputs = {"input_ids": ids, "attention_mask": torch.ones_like(ids)}
        length = inputs["input_ids"].shape[-1]
        with torch.inference_mode(), torch.autocast("cuda", dtype=torch.bfloat16):
            result = self.model.generate(**inputs, generation_config=self.settings, max_new_tokens=output_budget)
        completion = result[0, length:]
        content = self.tokenizer.decode(completion, skip_special_tokens=True)
        return {
            "message": parse_output(content, payload.get("tools")),
            "prompt_eval_count": length,
            "eval_count": completion.numel(),
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("tokenizer", type=Path)
    parser.add_argument("adapter", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("--vision-base", type=Path)
    runner = Runner(parser.parse_args())
    for line in sys.stdin:
        try:
            reply = runner.chat(json.loads(line))
        except torch.OutOfMemoryError:
            reply = {"error": "当前可用显存不足。请关闭其他正在使用显卡的模型后重试。"}
        except ValueError as error:
            reply = {"error": str(error)}
        except (OSError, RuntimeError, TypeError, KeyError):
            reply = {"error": "优化版模型无法完成本轮推理。请检查模型文件、显存和本机运行环境。"}
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
