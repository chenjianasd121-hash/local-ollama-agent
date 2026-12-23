import json
import tempfile
import unittest
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4
from unittest.mock import patch

from docx import Document
from pypdf import PdfReader

from web_chat import ChatServer
from ollama_models import LocalModel


MODEL = "test:latest"
TITLE = "Inspection Notes"
BODY = "## Result\nMeter G-210 passed.\n\n## Follow-up\n- File the record"


class ChatDocumentsTests(unittest.TestCase):
    @contextmanager
    def server(self):
        with tempfile.TemporaryDirectory() as directory, ChatServer(0, MODEL, Path(directory)) as server:
            server.catalog.installed = lambda: {MODEL: LocalModel(MODEL, True)}
            worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            self.root = f"http://127.0.0.1:{server.server_port}"
            worker.start()
            try:
                yield server
            finally:
                server.shutdown()
                worker.join()

    def request(self, path, profile, payload=None, method=None):
        headers = {"X-Local-Profile": profile, "Content-Type": "application/json"}
        data = json.dumps(payload).encode() if payload is not None else None
        try:
            response = urlopen(Request(self.root + path, data, headers, method=method), timeout=15)
        except HTTPError as error:
            response = error
        with response:
            return response.status, response.headers, response.read()

    def test_chat_downloads_are_scoped_to_the_saved_conversation(self):
        profile, session = str(uuid4()), str(uuid4())
        message = {"session": session, "revision": 0, "think": False, "model": MODEL, "message": "生成 PDF 和 Word 巡检记录"}
        prompt = {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "generate_document", "arguments": {"title": TITLE, "body": BODY, "output_format": "both"}}},
        ]}
        done = {"role": "assistant", "content": "可以下载。"}
        with self.server(), patch("local_agent.send_chat", side_effect=[prompt, done]) as model:
            status, _, raw = self.request("/api/chat", profile, message)
            self.assertEqual(status, 200, raw)
            docs = json.loads(raw)["documents"]
            self.assertEqual([row["filename"] for row in docs], [f"{TITLE}.pdf", f"{TITLE}.docx"])
            replay_status, _, replay = self.request("/api/chat", profile, message)
            self.assertEqual((replay_status, json.loads(replay)["documents"]), (200, docs))
            self.assertEqual(model.call_count, 2)

            route = f"/api/conversations/{session}/documents/"
            pdf, word = [self.request(route + item["id"], profile) for item in docs]
            self.assertEqual(pdf[0], 200)
            self.assertIn("application/pdf", pdf[1]["Content-Type"])
            self.assertIn("attachment", pdf[1]["Content-Disposition"])
            self.assertIn(TITLE, PdfReader(BytesIO(pdf[2])).pages[0].extract_text())
            self.assertEqual(word[0], 200)
            self.assertIn("wordprocessingml", word[1]["Content-Type"])
            self.assertIn("Meter G-210 passed.", [row.text for row in Document(BytesIO(word[2])).paragraphs])
            self.assertEqual(self.request(route + docs[0]["id"], str(uuid4()))[0], 404)
            self.assertEqual(self.request(f"/api/conversations/{session}", profile, method="DELETE")[0], 200)
            self.assertEqual(self.request(route + docs[0]["id"], profile)[0], 404)


if __name__ == "__main__":
    unittest.main()
