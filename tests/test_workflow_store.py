import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from chat_documents import DocumentFile
from rag_store import RagError
from workflow_store import LEASE_SECONDS, WorkflowStore


class WorkflowStoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = 1000
        self.store = WorkflowStore(self.root, clock=lambda: self.now)
        self.profile = str(uuid4())
        self.request = str(uuid4())
        self.spec = {"title": "模拟检查"}
        self.run = self.store.submit(self.profile, self.request, self.spec)[0]["id"]

    def test_recovery_reuses_checkpoint_and_ignores_expired_publisher(self):
        retrieval = self.store.claim()
        self.store.checkpoint(retrieval, result={"operand": "7"})
        interrupted = self.store.claim()
        self.now += LEASE_SECONDS + 1
        reopened = WorkflowStore(self.root, clock=lambda: self.now)
        retry = reopened.claim()
        self.assertEqual(retry["cursor"], 1)
        self.assertNotEqual(interrupted["token"], retry["token"])
        reopened.checkpoint(interrupted, result={"result_text": "invalid"})
        reopened.checkpoint(retry, result={"result_text": "21"})
        report = reopened.claim()
        artifact = DocumentFile(str(uuid4()), "report.pdf", "pdf", b"fixture")
        reopened.checkpoint(report, result={"count": 1}, files=(artifact,))
        reopened.checkpoint(report, result={"count": 1}, files=(artifact,))
        result = reopened.get(self.profile, self.run)
        self.assertEqual((result["state"], result["cursor"]), ("succeeded", 3))
        self.assertEqual(result["output"]["calculate"]["result_text"], "21")
        self.assertEqual(len(result["artifacts"]), 1)
        with self.assertRaises(RagError):
            reopened.download(str(uuid4()), self.run, artifact.id)

    def test_pause_cancel_and_submit_idempotence(self):
        self.assertFalse(self.store.submit(self.profile, self.request, self.spec)[1])
        with self.assertRaises(RagError):
            self.store.submit(self.profile, self.request, {"title": "不同参数"})
        claimed = self.store.claim()
        self.store.action(self.profile, self.run, "pause")
        self.store.checkpoint(claimed, result={"operand": "7"})
        result = self.store.get(self.profile, self.run)
        self.assertEqual((result["state"], result["cursor"]), ("paused", 0))
        self.assertIsNone(self.store.claim())
        self.store.action(self.profile, self.run, "resume")
        claimed = self.store.claim()
        self.store.action(self.profile, self.run, "cancel")
        self.store.checkpoint(claimed, result={"operand": "7"})
        self.assertEqual(self.store.get(self.profile, self.run)["state"], "cancelled")

    def test_adaptive_review_persists_one_recheck_and_restarts_step_order(self):
        self.store.action(self.profile, self.run, "cancel")
        ident = self.store.submit(self.profile, str(uuid4()), {**self.spec, "mode": "adaptive"})[0]["id"]
        self.store.checkpoint(self.store.claim(), result={"operand": "7"})
        self.store.checkpoint(self.store.claim(), result={"result_text": "21"})
        self.store.checkpoint(self.store.claim(), result={"decision": "recheck", "query": "授权资料 7"})
        persisted = WorkflowStore(self.root, clock=lambda: self.now).get(self.profile, ident)
        self.assertEqual((persisted["state"], persisted["cursor"]), ("queued", 0))
        self.assertEqual(persisted["output"], {"adaptation": {"decision": "recheck", "query": "授权资料 7"}})

    def test_create_paused_is_idempotent_and_requires_resume(self):
        self.store.action(self.profile, self.run, "cancel")
        request = str(uuid4())
        spec = {**self.spec, "start_paused": True}
        created, new = self.store.submit(self.profile, request, spec)
        self.assertTrue(new)
        self.assertEqual(created["state"], "paused")
        self.assertIsNone(self.store.claim())
        self.assertFalse(self.store.submit(self.profile, request, spec)[1])
        self.store.action(self.profile, created["id"], "resume")
        self.assertEqual(self.store.claim()["id"], created["id"])
