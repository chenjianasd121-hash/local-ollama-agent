import json
import unittest
from unittest.mock import patch

from chat_context import prepare_context
from chat_ollama import streamed_ollama_chat
from chat_stream import StreamCancelled, StreamTurn


class ContextTests(unittest.TestCase):
    def test_cancellation_and_commit_point_are_mutually_exclusive(self):
        cancelled = StreamTurn()
        self.assertTrue(cancelled.cancel())
        with self.assertRaises(StreamCancelled):
            cancelled.seal()

        saved = StreamTurn()
        saved.seal()
        self.assertFalse(saved.cancel())
        saved.check()

    def test_recap_uses_relevant_old_user_content_and_skips_secrets(self):
        history = [
            {"role": "user", "content": "岚桥网关使用本地网络。"},
            {"role": "assistant", "content": "一段先前生成的内容"},
            {"role": "user", "content": "岚桥网关的 API Key: secret-do-not-copy"},
            {"role": "assistant", "content": "已收到"},
        ]
        for index in range(9):
            history.extend([{"role": "user", "content": f"第 {index} 个独立问题"},
                            {"role": "assistant", "content": "一段回复"}])
        recent, recap = prepare_context(history, "岚桥网关从哪里访问？")
        self.assertEqual(len(recent), 16)
        self.assertIn("本地网络", recap)
        self.assertNotIn("secret-do-not-copy", recap)
        self.assertNotIn("先前生成", recap)

    def test_closed_client_stops_stream_without_reading_the_remaining_model_reply(self):
        consumed = []

        class Provider:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                consumed.append("closed")

            def __iter__(self):
                for part in ("first", "second"):
                    consumed.append(part)
                    yield (json.dumps({"message": {"content": part}, "done": False}) + "\n").encode()

        def client_disconnect(delta):
            self.assertEqual(delta, "first")
            raise BrokenPipeError

        with patch("chat_ollama.open_ollama", return_value=Provider()):
            with self.assertRaises(BrokenPipeError):
                streamed_ollama_chat({"model": "local"}, 10, client_disconnect)
        self.assertEqual(consumed, ["first", "closed"])
