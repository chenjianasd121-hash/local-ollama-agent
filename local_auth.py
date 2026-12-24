"""Account, gesture verification, and sessions for the loopback workbench."""

import argparse
import getpass
import hashlib
import hmac
import re
import secrets
import sqlite3
from collections import deque
from contextlib import closing
from threading import Lock
from time import monotonic, time
from uuid import uuid4

from conversation_store import default_data_dir


PASSWORD_ROUNDS = 600_000
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
PROFILE = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
SLIDE_SECONDS = 90
TICKET_SECONDS = 120
SESSION_SECONDS = 12 * 60 * 60
REMEMBER_SECONDS = 30 * 24 * 60 * 60


class AuthError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class SlideGate:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.lock = Lock()
        self.entries = {}

    def _discard_expired(self, now):
        for token in [key for key, (_, _, expires) in self.entries.items() if expires <= now]:
            del self.entries[token]

    def issue(self, binding):
        with self.lock:
            now = self.clock()
            self._discard_expired(now)
            if len(self.entries) >= 160:
                raise AuthError("验证请求过多，请稍后重试。", 429)
            token = secrets.token_urlsafe(32)
            self.entries[token] = (binding, False, now + SLIDE_SECONDS)
            return token

    def _take(self, token, binding, verified):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise AuthError("请先完成滑动验证。")
        entry = self.entries.get(token)
        if not entry or entry[:2] != (binding, verified) or entry[2] <= self.clock():
            raise AuthError("验证已失效，请重新滑动。")
        del self.entries[token]

    def verify(self, token, binding, points):
        with self.lock:
            self._take(token, binding, False)
            valid = (isinstance(points, list) and 4 <= len(points) <= 128
                     and all(type(point) is int and 0 <= point <= 100 for point in points)
                     and points[0] <= 5 and points[-1] >= 98
                     and any(10 <= point <= 40 for point in points)
                     and any(55 <= point <= 90 for point in points))
            if not valid:
                raise AuthError("请从左侧滑块开始，完整滑动至右端。")
            ticket = secrets.token_urlsafe(32)
            self.entries[ticket] = (binding, True, self.clock() + TICKET_SECONDS)
            return ticket

    def consume(self, ticket, binding):
        with self.lock:
            self._take(ticket, binding, True)


def validate_password(password):
    if not isinstance(password, str) or not 15 <= len(password) <= 128:
        raise AuthError("密码须为 15 至 128 个字符。")
    try:
        return password.encode("utf-8")
    except UnicodeEncodeError as error:
        raise AuthError("密码包含无效字符。") from error


def password_digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password, salt, PASSWORD_ROUNDS)


def token_digest(token):
    return hashlib.sha256(token.encode("ascii")).digest()


class LocalAuth:
    def __init__(self, directory, *, clock=time):
        self.path = directory / "auth.sqlite3"
        directory.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.slide = SlideGate()
        self.attempt_lock = Lock()
        self.attempts = deque()
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS local_account (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    username TEXT NOT NULL, salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL, profile TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash BLOB PRIMARY KEY, expires REAL NOT NULL
                );
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def needs_setup(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM local_account").fetchone() is None

    def _admit_attempt(self):
        now = self.clock()
        with self.attempt_lock:
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 8:
                raise AuthError("尝试次数过多，请稍等一分钟。", 429)
            self.attempts.append(now)

    def sign_in(self, *, username, password, setup, remember, profile_hint):
        if type(setup) is not bool or type(remember) is not bool:
            raise AuthError("登录参数无效。")
        if not isinstance(username, str):
            raise AuthError("请输入有效账号。")
        username = username.strip()
        if not 2 <= len(username) <= 40 or any(not (c.isalnum() or c in "_.-") for c in username):
            raise AuthError("账号为 2 至 40 个字符，可用文字、数字、点、下划线和连字符。")
        secret = validate_password(password)
        self._admit_attempt()
        lifetime = REMEMBER_SECONDS if remember else SESSION_SECONDS
        token = secrets.token_urlsafe(32)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            account = db.execute("SELECT username, salt, password_hash, profile FROM local_account").fetchone()
            if setup != (account is None):
                raise AuthError("账号状态已变化，请刷新页面后重试。", 409)
            if account is None:
                profile = profile_hint if isinstance(profile_hint, str) and PROFILE.fullmatch(profile_hint) else str(uuid4())
                salt = secrets.token_bytes(16)
                db.execute("INSERT INTO local_account VALUES (1, ?, ?, ?, ?)",
                           (username, salt, password_digest(secret, salt), profile))
            else:
                saved_name, salt, stored_hash, profile = account
                valid_password = hmac.compare_digest(password_digest(secret, salt), stored_hash)
                if saved_name.casefold() != username.casefold() or not valid_password:
                    raise AuthError("账号或密码不正确。", 401)
            now = self.clock()
            db.execute("DELETE FROM auth_sessions WHERE expires <= ?", (now,))
            db.execute("INSERT INTO auth_sessions VALUES (?, ?)", (token_digest(token), now + lifetime))
        return profile, token, lifetime if remember else None

    def profile(self, token):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            return None
        with closing(self.connect()) as db:
            row = db.execute("""SELECT profile FROM local_account
                WHERE EXISTS (SELECT 1 FROM auth_sessions WHERE token_hash = ? AND expires > ?)""",
                             (token_digest(token), self.clock())).fetchone()
            return row[0] if row else None

    def sign_out(self, token):
        if isinstance(token, str) and TOKEN.fullmatch(token):
            with closing(self.connect()) as db, db:
                db.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_digest(token),))

    def reset_password(self, password):
        secret = validate_password(password)
        salt = secrets.token_bytes(16)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("UPDATE local_account SET salt = ?, password_hash = ?",
                                 (salt, password_digest(secret, salt))).rowcount
            if not changed:
                raise AuthError("尚未创建账号，请从登录页初始化。")
            db.execute("DELETE FROM auth_sessions")


if __name__ == "__main__":
    from pathlib import Path

    parser = argparse.ArgumentParser(description="重设本机工作台密码。")
    parser.add_argument("action", choices=["reset-password"])
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    args = parser.parse_args()
    if not (args.data_dir / "auth.sqlite3").is_file():
        parser.exit(1, "该目录尚未创建本机账号。\n")
    password = getpass.getpass("输入新密码（至少 15 字符）：")
    if password != getpass.getpass("再次输入新密码："):
        parser.exit(1, "两次密码不一致。\n")
    try:
        LocalAuth(args.data_dir).reset_password(password)
    except (AuthError, sqlite3.Error) as error:
        parser.exit(1, f"重设失败：{error}\n")
    print("密码已重设。请重新登录。")
