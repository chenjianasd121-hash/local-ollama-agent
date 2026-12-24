import json
import sqlite3
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from uuid import uuid4

from conversation_store import Conversation
from local_auth import LocalAuth, REMEMBER_SECONDS, SESSION_SECONDS, SlideGate
from web_chat import ChatServer


PASSWORD = "演示用长密码-Local-2026"
NEW_PASSWORD = "更换后的演示密码-Local-2026"


class LocalAuthTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.port = None

    def start(self):
        server = ChatServer(0, "fixture:latest", self.directory, require_login=True)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            thread.join()
            server.server_close()

        self.addCleanup(stop)
        self.port = server.server_port
        return server

    def request(self, path, body=None, *, headers=None, method=None):
        headers = dict(headers or {})
        if body is not None:
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=10)) as client:
            client.request(method or ("GET" if body is None else "POST"), path, body, headers)
            response = client.getresponse()
            payload = response.read()
            if response.getheader("Content-Type") == "application/json":
                payload = json.loads(payload)
            return response.status, payload, response.headers

    def slide(self):
        status, info, headers = self.request("/api/auth/slide", {})
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";")[0]
        status, verified, _ = self.request("/api/auth/slide/verify",
                                           {"challenge": info["challenge"], "points": [0, 18, 51, 71, 100]},
                                           headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        return cookie, verified["ticket"]

    def login(self, profile=None, *, password=PASSWORD, setup=True, remember=False):
        cookie, ticket = self.slide()
        response = self.request("/api/auth/login", {"username": "测试用户", "password": password, "setup": setup,
            "remember": remember, "profile_hint": profile, "ticket": ticket}, headers={"Cookie": cookie})
        return response

    def test_workspace_needs_session_and_keeps_the_existing_browser_profile(self):
        server = self.start()
        own, other, own_thread, other_thread = (str(uuid4()) for _ in range(4))
        self.assertTrue(server.store.save(own, own_thread, 0, Conversation(revision=1, title="原会话")))
        self.assertTrue(server.store.save(other, other_thread, 0, Conversation(revision=1, title="另一工作区")))
        self.assertEqual(self.request("/")[2]["Location"], "/login")
        for path in ("/api/conversations", "/api/v1/libraries", "/api/tools", "/api/workflows"):
            self.assertEqual(self.request(path, headers={"X-Local-Profile": own})[0], 401)
        self.assertEqual(self.request("/api/chat", {})[0], 401)
        self.assertEqual(self.request("/api/v1/libraries", {}, method="PATCH")[0], 401)
        status, account, headers = self.login(own, remember=True)
        self.assertEqual((status, account["profile"]), (200, own))
        set_cookie = headers.get_all("Set-Cookie")[0]
        self.assertIn("HttpOnly; SameSite=Strict", set_cookie)
        self.assertIn(f"Max-Age={REMEMBER_SECONDS}", set_cookie)
        cookie = set_cookie.split(";")[0]
        session = {"Cookie": cookie, "X-Local-Profile": other}
        self.assertEqual(self.request("/", headers=session)[0], 200)
        self.assertEqual(self.request("/api/conversations", headers=session)[1]["conversations"][0]["id"], own_thread)
        self.assertEqual(self.request(f"/api/conversations/{other_thread}", headers=session)[0], 404)
        self.assertEqual(self.request("/api/auth/logout", {}, headers=session)[0], 200)
        self.assertEqual(self.request("/api/conversations", headers=session)[0], 401)
        self.assertEqual(self.login(other, setup=True)[0], 409)
        result = self.login(other, setup=False)
        self.assertEqual(result[1]["profile"], own)
        self.assertNotIn("Max-Age=", result[2].get_all("Set-Cookie")[0])

    def test_slider_requires_progress_and_the_same_browser_and_is_single_use(self):
        self.start()
        headers = self.request("/api/auth/slide", {})[2]
        cookie = headers["Set-Cookie"].split(";")[0]
        challenge = self.request("/api/auth/slide", {}, headers={"Cookie": cookie})[1]["challenge"]
        self.assertEqual(self.request("/api/auth/slide/verify", {"challenge": challenge, "points": [0, 100]},
                                      headers={"Cookie": cookie})[0], 400)
        self.assertEqual(self.request("/api/auth/login", {"username": "测试用户", "password": PASSWORD,
                                      "remember": False, "setup": True, "ticket": "invalid"})[0], 400)
        self.assertEqual(self.request("/api/auth/slide", {}, headers={"Origin": "http://localhost:1"})[0], 403)
        cookie, ticket = self.slide()
        body = {"username": "测试用户", "password": PASSWORD, "remember": False, "setup": True, "ticket": ticket}
        self.assertEqual(self.request("/api/auth/login", body)[0], 400)
        self.assertEqual(self.request("/api/auth/login", body, headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self.request("/api/auth/login", body, headers={"Cookie": cookie})[0], 400)
        self.assertEqual(self.login(password=NEW_PASSWORD, setup=False)[0], 401)

    def test_expiry_and_password_reset(self):
        elapsed = [0]
        clock = lambda: elapsed[0]
        gate = SlideGate(clock)
        challenge = gate.issue("fixture")
        elapsed[0] = 91
        with self.assertRaisesRegex(ValueError, "失效"):
            gate.verify(challenge, "fixture", [0, 20, 60, 100])
        auth = LocalAuth(self.directory, clock=clock)
        values = {"username": "测试用户", "password": PASSWORD, "setup": True, "remember": False, "profile_hint": None}
        profile, token, _ = auth.sign_in(**values)
        self.assertEqual(LocalAuth(self.directory, clock=clock).profile(token), profile)
        with sqlite3.connect(auth.path) as db:
            salt, digest = db.execute("SELECT salt, password_hash FROM local_account").fetchone()
            self.assertEqual((len(salt), len(digest)), (16, 32))
            self.assertNotEqual(digest, PASSWORD.encode())
        elapsed[0] += SESSION_SECONDS
        self.assertIsNone(auth.profile(token))
        _, active, _ = auth.sign_in(**{**values, "setup": False, "remember": True})
        auth.reset_password(NEW_PASSWORD)
        self.assertIsNone(auth.profile(active))
        self.assertEqual(auth.sign_in(**{**values, "setup": False, "password": NEW_PASSWORD})[0], profile)
