import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import local_agent


class GroundingTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        (root / "极光任务看板.md").write_text("最近浏览任务保存在 IndexedDB。", encoding="utf-8")
        (root / "星桥接口服务.md").write_text("使用 PostgreSQL。", encoding="utf-8")
        knowledge = patch.object(local_agent, "KNOWLEDGE_DIR", root)
        knowledge.start()
        self.addCleanup(knowledge.stop)

    def test_unresolved_reference_asks_before_model_call(self):
        history = []
        with patch.object(local_agent, "send_chat") as model:
            answer = local_agent.run_agent("帮我查本地资料，这个项目的最近浏览记录存在哪里？", history=history)
        self.assertIn("哪个项目", answer)
        self.assertEqual([item["role"] for item in history], ["user", "assistant"])
        model.assert_not_called()

    def test_multiple_projects_ask_for_clarification(self):
        history = [{"role": "user", "content": "介绍极光任务看板和星桥接口服务"}]
        self.assertIn("哪个项目", local_agent.clarify_local_reference("这个项目用了什么？", history))

    def test_context_resolves_reference(self):
        history = [{"role": "user", "content": "极光任务看板用了哪种框架？"},
                   {"role": "assistant", "content": "极光任务看板使用 Vue 3。"}]
        self.assertIsNone(local_agent.clarify_local_reference("这个项目保存在哪里？", history))

    def test_search_sources_are_included_and_saved(self):
        responses = [
            {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "search_notes", "arguments": {"query": "极光"}}}]},
            {"role": "assistant", "content": "保存在 IndexedDB。"},
        ]
        result = {"results": [{"source": "极光任务看板.md", "excerpt": "IndexedDB"},
                              {"source": "极光任务看板.md", "excerpt": "其他片段"}]}
        history = []
        with patch.object(local_agent, "send_chat", side_effect=responses), \
             patch.object(local_agent, "execute_tool", return_value=result):
            answer = local_agent.run_agent("查询极光任务看板", history=history)
        self.assertEqual(answer.count("极光任务看板.md"), 1)
        self.assertEqual(history[-1]["content"], answer)

    def test_existing_source_is_not_duplicated(self):
        responses = [
            {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "search_notes", "arguments": {"query": "极光"}}}]},
            {"role": "assistant", "content": "见极光任务看板.md。"},
        ]
        with patch.object(local_agent, "send_chat", side_effect=responses), \
             patch.object(local_agent, "execute_tool", return_value={"results": [{"source": "极光任务看板.md"}]}):
            answer = local_agent.run_agent("查极光任务看板")
        self.assertEqual(answer, "见极光任务看板.md。")

    def test_no_results_do_not_create_sources(self):
        responses = [
            {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "search_notes", "arguments": {"query": "不存在"}}}]},
            {"role": "assistant", "content": "本地资料没有相关信息。"},
        ]
        with patch.object(local_agent, "send_chat", side_effect=responses), \
             patch.object(local_agent, "execute_tool", return_value={"results": []}):
            answer = local_agent.run_agent("查本地资料")
        self.assertEqual(answer, "本地资料没有相关信息。")

    def test_plain_chat_remains_available(self):
        with patch.object(local_agent, "send_chat", return_value={"role": "assistant", "content": "你好"}):
            self.assertEqual(local_agent.run_agent("这个项目是什么？", tools_enabled=False), "你好")


if __name__ == "__main__":
    unittest.main()
