import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chat_ollama import capture_chat_usage, send_chat, use_local_adapter
from qlora_runtime import AdapterConfig, MODEL


class AdapterRoutingTests(unittest.TestCase):
    def test_vision_configuration_is_optional_for_the_text_model(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for name in ("python.exe", "config.json", "tokenizer.json", "adapter_config.json", "adapter_model.safetensors"):
                (base / name).touch()
            file = base / "qlora-runtime.json"
            file.write_text(json.dumps({
                "python": str(base / "python.exe"), "base": str(base), "tokenizer": str(base),
                "adapter": str(base), "adapter_sha256": "f" * 64, "vision_base": str(base),
            }), encoding="utf-8")
            config = AdapterConfig.load(base)
            self.assertIsNotNone(config)
            self.assertIsNone(config.vision_base)
            for name in ("preprocessor_config.json", "video_preprocessor_config.json", "model.safetensors.index.json",
                         "model.safetensors-00001-of-00002.safetensors", "model.safetensors-00002-of-00002.safetensors"):
                (base / name).touch()
            self.assertEqual(AdapterConfig.load(base).vision_base, base)

    def test_only_the_optimized_model_uses_the_adapter(self):
        messages = [{"role": "user", "content": "Hello"}]
        reply = {"message": {"role": "assistant", "content": "Hello"}, "prompt_eval_count": 8, "eval_count": 2}
        with patch("chat_ollama.request_ollama", return_value=reply) as ollama:
            with patch("qlora_runtime.AdapterSession.chat", return_value=reply) as adapter:
                with use_local_adapter(object()), capture_chat_usage() as usage:
                    self.assertEqual(send_chat(messages, model=MODEL), reply["message"])
                    ollama.assert_not_called()
                    self.assertEqual(send_chat(messages, model="qwen3.5:4b"), reply["message"])
                    self.assertEqual(usage.tokens, 20)
                self.assertEqual(adapter.call_count, 1)
                self.assertEqual(ollama.call_args.args[1]["model"], "qwen3.5:4b")
                self.assertEqual(ollama.call_args.args[1]["keep_alive"], 0)
                send_chat(messages, model="qwen3.5:4b")
                self.assertNotIn("keep_alive", ollama.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
