import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from rag_api import scope_from
from rag_documents import DocumentError, file_kind, parse_document
from rag_service import RagService, encode_vector
from rag_store import RagError
from rag_fixtures import pdf, word


class TestVectors:
    model = "fixture"

    def identity(self):
        return "fixture@stable"

    def encode(self, inputs):
        return [encode_vector([1, 0] if "极光" in item else [0.8, 0.6]) for item in inputs]


class RagTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rag = RagService(self.root, worker=False, embeddings=TestVectors())
        self.addCleanup(self.rag.close)
        self.store = self.rag.store
        self.owner = str(uuid4())
        self.other = str(uuid4())
        self.library = self.store.create_library(self.owner, "项目", "")["id"]
        self.second = self.store.create_library(self.owner, "另一库", "")["id"]

    def upload(self, text, *, lib=None, name="看板说明.md", tags=None):
        return self.store.save_upload(self.owner, lib or self.library, name, file_kind(name), tags or [],
                                      text.encode("utf-8"))

    def scope(self, **override):
        return scope_from({"library_id": self.library, "mode": "keyword", **override})

    def test_all_formats_return_locatable_text(self):
        self.assertEqual(parse_document("pdf", pdf("first", "Orion uses port 8123."))[1]["location"], "第 2 页")
        self.assertEqual(parse_document("docx", word(["验收说明", "玉衡对接人是周宁。"]))[1]["location"], "第 2 段")
        self.assertIn("第 3 行", parse_document("txt", "甲\n\n乙".encode())[1]["location"])
        self.assertIn("Naive UI", parse_document("md", "# 极光\n\n采用 Naive UI。".encode())[1]["text"])
        with self.assertRaisesRegex(DocumentError, "OCR"):
            parse_document("pdf", pdf(None))
        with self.assertRaises(DocumentError):
            file_kind("../secret.md")

    def test_dedup_and_scope_isolation(self):
        project, duplicate = self.upload("极光任务看板使用 Naive UI。", tags=["前端"])
        self.assertFalse(duplicate)
        self.assertTrue(self.upload("极光任务看板使用 Naive UI。", name="副本.md")[1])
        self.upload("极光任务看板使用 Arco。", lib=self.second)
        self.assertTrue(self.rag.index_one())
        self.assertTrue(self.rag.index_one())
        hits = self.rag.retrieve(self.owner, "极光任务看板组件库", self.scope(tag="前端"))
        self.assertEqual([row["document_id"] for row in hits], [project["id"]])
        self.assertEqual(self.rag.retrieve(self.owner, "极光", self.scope(tag="内部")), [])
        with self.assertRaises(RagError):
            self.rag.retrieve(self.other, "极光", self.scope())
        with self.assertRaises(RagError):
            self.store.chunk(self.other, hits[0]["id"])

    def test_update_immediately_excludes_old_version_and_reuses_unchanged(self):
        baseline = "极光看板的框架是 Vue。\n\n极光看板的组件库是 Naive UI。"
        doc, _ = self.upload(baseline)
        self.rag.index_one()
        before = self.rag.retrieve(self.owner, "Naive UI", self.scope())[0]
        self.store.save_upload(self.owner, "", doc["name"], "md", [],
                               baseline.replace("Naive UI", "Element Plus").encode(), ident=doc["id"], expected=1)
        self.assertEqual(self.rag.retrieve(self.owner, "极光看板", self.scope()), [])
        with self.assertRaises(RagError):
            self.store.chunk(self.owner, before["id"])
        self.rag.index_one()
        current = self.store.list_documents(self.owner, self.library)[0]
        self.assertEqual((current["version"], current["reused"], current["total"]), (2, 1, 2))
        self.assertIn("Element Plus", self.rag.retrieve(self.owner, "Element Plus", self.scope())[0]["text"])
        self.assertEqual(self.rag.retrieve(self.owner, "Naive UI", self.scope()), [])
        self.store.delete_document(self.owner, doc["id"], 2)
        self.assertEqual(self.rag.retrieve(self.owner, "极光看板", self.scope()), [])

    def test_failure_retry_archive_restore_and_restart(self):
        failed, _ = self.store.save_upload(self.owner, self.library, "扫描.pdf", "pdf", [], pdf(None))
        self.rag.index_one()
        self.assertEqual(self.store.list_documents(self.owner, self.library)[0]["state"], "failed")
        self.assertEqual(self.store.retry(self.owner, failed["id"])["state"], "queued")
        doc, _ = self.upload("极光组件库 Naive UI。")
        self.rag.index_one()  # Process queued failed PDF again.
        self.rag.index_one()
        self.store.update_library(self.owner, self.library, {"archived": True})
        with self.assertRaises(RagError):
            self.rag.retrieve(self.owner, "极光", self.scope())
        self.store.update_library(self.owner, self.library, {"archived": False})
        reopened = RagService(self.root, worker=False, embeddings=TestVectors())
        self.assertEqual(reopened.retrieve(self.owner, "极光", self.scope())[0]["document_id"], doc["id"])
        with sqlite3.connect(self.store.path) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_rejects_invalid_model_evidence(self):
        self.upload("极光看板采用 Naive UI。")
        self.rag.index_one()
        fabricated = {"quotes": [{"id": 1, "quote": "极光采用 React。"}, {"id": 99, "quote": "Naive UI"}]}
        with patch("rag_service.send_chat", return_value={"content": json.dumps(fabricated)}):
            answer, proof = self.rag.answer(self.owner, "极光看板用了什么？", self.scope(), model="fixture")
        self.assertIn("资料不足", answer)
        self.assertEqual(proof["citations"], [])

    def test_rewrite_cannot_replace_the_current_evidence_question(self):
        past = "极光网关的部署代号是什么？"
        current = "那它的监听端口呢？"
        self.upload("极光网关部署代号是 A-014。极光网关的监听端口是 8247。")
        self.rag.index_one()

        def choose_evidence(messages, **options):
            request = json.loads(messages[-1]["content"])
            self.assertEqual(request["question"], current)
            self.assertEqual(request["previous_user_question"], past)
            return {"content": json.dumps({"quotes": [{"id": 1, "quote": "极光网关的监听端口是 8247。"}]})}

        with patch.object(self.rag, "rewrite", return_value=[past]), patch("rag_service.send_chat", choose_evidence):
            answer, proof = self.rag.answer_routed(self.owner, current, self.scope(), model="fixture", anchor=past)
        self.assertIn("8247", answer)
        self.assertNotIn("A-014", answer)
        self.assertEqual(proof["state"], "answered")

    def test_index_job_cannot_publish_superseded_version(self):
        doc, _ = self.upload("旧版极光组件库 Naive UI。")
        old = self.store.claim()
        self.store.save_upload(self.owner, "", doc["name"], "md", [], "新版极光组件库是 Element Plus。".encode(),
                               ident=doc["id"], expected=1)
        self.rag.build(old)
        self.assertEqual(self.store.list_documents(self.owner, self.library)[0]["state"], "queued")
        self.assertEqual(self.rag.retrieve(self.owner, "极光", self.scope()), [])
        self.rag.index_one()
        self.assertIn("Element Plus", self.rag.retrieve(self.owner, "极光", self.scope())[0]["text"])
