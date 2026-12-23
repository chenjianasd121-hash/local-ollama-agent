"""Attach the trained language adapters to Qwen3.5's original vision model."""

import base64
import re
from io import BytesIO

import bitsandbytes as bnb
import peft
import torch
from PIL import Image, ImageOps
from safetensors.torch import load_file
from transformers import AutoProcessor, BitsAndBytesConfig, Qwen3_5ForConditionalGeneration


LANGUAGE_MAPPING = {r"^model\.layers\.": "model.language_model.layers."}
MAX_IMAGE_EDGE = 1024
MAX_DECODE_PIXELS = 16_000_000


def load_visual_adapter(base, adapter):
    quantization = BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16, llm_int8_skip_modules=["model.visual", "lm_head"],
    )
    processor = AutoProcessor.from_pretrained(base, local_files_only=True)
    model, loading = Qwen3_5ForConditionalGeneration.from_pretrained(
        base, quantization_config=quantization, device_map={"": 0}, dtype=torch.bfloat16,
        local_files_only=True, attn_implementation="sdpa", output_loading_info=True,
    )
    unexpected = {name: sorted(keys) for name, keys in loading.items() if keys and name.endswith("_keys")}
    if unexpected or not getattr(model, "is_loaded_in_4bit", False):
        raise RuntimeError(f"Visual checkpoint does not match Qwen3.5-4B: {unexpected}")
    if any(isinstance(module, bnb.nn.Linear4bit) for module in model.model.visual.modules()):
        raise RuntimeError("Expected the original vision encoder to remain in BF16")

    model = peft.PeftModel.from_pretrained(
        model, adapter, is_trainable=False, key_mapping=LANGUAGE_MAPPING, strict_adapter_check="error",
    )
    # Verify that PEFT applied every tensor from the same adapter as the text-only path.
    original = load_file(adapter / "adapter_model.safetensors", device="cpu")
    expected = {}
    for name, tensor in original.items():
        mapped, count = re.subn(r"^base_model\.model\.model\.layers\.", "base_model.model.model.language_model.layers.", name)
        if count != 1:
            raise RuntimeError("Adapter contains an unexpected tensor outside the language model")
        expected[mapped] = tensor
    actual = peft.get_peft_model_state_dict(model)
    if not expected or expected.keys() != actual.keys() or any(
        not torch.equal(tensor, actual[name].detach().cpu()) for name, tensor in expected.items()
    ):
        raise RuntimeError("Loaded visual adapter tensors differ from the evaluated language adapter")
    return model, processor


def load_image(data):
    try:
        with Image.open(BytesIO(base64.b64decode(data, validate=True))) as original:
            if original.width * original.height > MAX_DECODE_PIXELS:
                raise ValueError("这张图片的分辨率过大，请裁小后再发。")
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
            return image
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("本机视觉模型无法读取这张图片，请换一张 PNG、JPEG 或 WebP 图片。") from error


def visual_messages(messages):
    prepared = []
    for item in messages:
        message = {key: value for key, value in item.items() if key != "images"}
        if item.get("images"):
            images = [{"type": "image", "image": load_image(data)} for data in item["images"]]
            message["content"] = [*images, {"type": "text", "text": item["content"]}]
        prepared.append(message)
    return prepared
