import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from model_lab import inventory, read_report


class ModelLabTests(unittest.TestCase):
    def test_only_local_models_are_present_without_paths(self):
        tags = {"models":[
            {"name":"qwen3.5:4b","size":123,"details":{"format":"gguf","quantization_level":"Q4_K_M",
                                                       "parent_model":"D:\\private\\model.gguf"}},
            {"name":"qwen3-embedding:0.6b","details":{}},
            {"name":"temporary:cloud","details":{}},
        ]}
        with patch("model_lab.request_ollama",side_effect=[tags,{"version":"test"}]), patch("model_lab.hardware",return_value=None):
            found = inventory("qwen3.5:4b")
        self.assertEqual([item["name"] for item in found["models"]],["qwen3.5:4b","qwen3-embedding:0.6b"])
        self.assertEqual(found["models"][0]["parent"],"")
        self.assertEqual(found["models"][1]["kind"],"embedding")

    def test_report_never_advertises_missing_training_or_eval(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "report.json"
            self.assertEqual(read_report(file),{"status":"pending"})
            payload = {"schema":1,"status":"first_step_verified","first_step":{"step":1,"loss":0.5}}
            file.write_text(json.dumps(payload),encoding="utf-8")
            self.assertEqual(read_report(file),payload)
            file.write_text(json.dumps(dict(payload,status="verified")),encoding="utf-8")
            self.assertEqual(read_report(file),{"status":"unavailable"})
