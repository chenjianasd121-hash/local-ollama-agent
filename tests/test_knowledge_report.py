import unittest

from agent_tool_handlers import calculate
from knowledge_report import evidence_from, facts_for, format_calculation, report_spec, select_fact
from rag_store import RagError
from reference_tools import TIME_REQUEST, local_time, search_query


class KnowledgeReportTests(unittest.TestCase):
    def setUp(self):
        self.spec = report_spec("请查白塔工位每小时产量，算出 4 小时的总产量，再生成 PDF 和 Word 报告。",
                                {"library_id": "demo"}, "fixture")

    def evidence(self, ident, quote):
        return {"id": ident, "document_id": f"doc-{ident}", "name": f"{ident}.txt",
                "location": "第 1 行", "version": 2, "text": quote}

    def test_dates_and_grouped_digits_are_not_extra_operands(self):
        quote = "2026 年白塔工位每小时产量为 1,200 件。"
        candidates = facts_for(self.spec["question"], [self.evidence("one", quote)])
        chosen = select_fact(candidates, {"one": [quote]})
        result = format_calculation(calculate("1200 * 4"), chosen["quantity"], self.spec["quantity"])
        self.assertEqual(chosen["quantity"]["period"], "2026")
        self.assertEqual(chosen["quantity"]["quote"], quote)
        self.assertEqual(result["display"], "1200 件/小时 × 4 小时 = 4800 件")

    def test_two_numeric_sources_require_user_choice_even_if_model_picked_one(self):
        facts = facts_for(self.spec["question"], [self.evidence("a", "白塔工位每小时产量为 19 件。"),
                                                    self.evidence("b", "白塔工位每小时产量为 21 件。")])
        result = select_fact(facts, {"a": [facts[0]["quote"]]})
        self.assertEqual({item["value"] for item in result["choices"]}, {"19", "21"})
        self.assertEqual(evidence_from(result["choices"][0])["sources"][0]["version"], 2)

    def test_negated_publication_cannot_enqueue_workflow(self):
        self.assertIsNone(report_spec("查白塔工位，然后乘以 4，不要生成 PDF 和 Word。", {"library_id": "demo"}, "fixture"))

    def test_explicit_duration_after_multiplication_is_used(self):
        spec = report_spec("查白塔工位每小时产量，然后乘以 4 小时，再生成 PDF 和 Word。", {}, "fixture")
        self.assertEqual(spec["quantity"], {"factor": "4", "duration": "小时"})

    def test_chained_multiplication_requires_one_multiplier(self):
        with self.assertRaises(RagError):
            report_spec("查白塔工位每小时产量，然后乘以 4 再乘以 3，再生成 PDF。", {}, "fixture")


class ReferenceToolTests(unittest.TestCase):
    def test_only_current_explicit_prefix_selects_web_search(self):
        self.assertIsNone(search_query("请在本地资料中搜索，历史里有人提到联网搜索。"))
        self.assertEqual(search_query("请联网搜索资料：Python language，顺便总结"), "Python language")
        self.assertEqual(search_query("联网搜索：Python language\n这里是别的资料"), "Python language")

    def test_time_is_local_and_has_an_offset(self):
        self.assertTrue(TIME_REQUEST.fullmatch("现在几点了？"))
        answer = local_time("UTC")
        self.assertTrue(answer["time"].endswith("+00:00"))
