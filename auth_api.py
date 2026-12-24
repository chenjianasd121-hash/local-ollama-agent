"""HTTP boundary for the local account and slider verification."""

import logging
import secrets
import sqlite3
from http.cookies import CookieError, SimpleCookie

from local_auth import AuthError, TOKEN
from rag_api import read_json
from rag_store import RagError


def cookie_name(handler, kind):
    return f"local_assistant_{kind}_{handler.server.server_port}"


def read_cookie(handler, kind):
    raw = handler.headers.get("Cookie", "")
    if len(raw) > 8192:
        return None
    try:
        value = SimpleCookie(raw).get(cookie_name(handler, kind))
    except CookieError:
        return None
    return value.value if value and TOKEN.fullmatch(value.value) else None


def cookie(handler, kind, token, lifetime=None):
    parts = [f"{cookie_name(handler, kind)}={token}", "Path=/", "HttpOnly", "SameSite=Strict"]
    if lifetime is not None:
        parts.append(f"Max-Age={lifetime}")
    return "Set-Cookie", "; ".join(parts)


def same_workbench(handler):
    site = handler.headers.get("Sec-Fetch-Site")
    origin = handler.headers.get("Origin")
    return site not in {"cross-site", "same-site"} and (
        origin is None or origin == "http://" + handler.headers.get("Host", ""))


def serve_auth(handler, method):
    auth = handler.server.auth
    if handler.path == "/api/auth/status" and method == "GET":
        if auth is None:
            handler.send_json(200, {"enabled": False})
            return True
        try:
            profile = auth.profile(read_cookie(handler, "session"))
            handler.send_json(200, {"enabled": True, "authenticated": profile is not None,
                                    "setup_required": auth.needs_setup()})
        except sqlite3.Error:
            handler.send_json(503, {"error": "本机登录存储暂不可用。"})
        return True
    if auth is None or method != "POST" or not handler.path.startswith("/api/auth/"):
        return False
    try:
        if not same_workbench(handler):
            raise AuthError("请从当前工作台提交。", 403)
        if handler.path == "/api/auth/slide":
            read_json(handler, {})
            binding = read_cookie(handler, "slide") or secrets.token_urlsafe(32)
            challenge = auth.slide.issue(binding)
            handler.send_json(200, {"challenge": challenge}, headers=(cookie(handler, "slide", binding, 600),))
        elif handler.path == "/api/auth/slide/verify":
            body = read_json(handler, {"challenge", "points"}, {"challenge", "points"})
            ticket = auth.slide.verify(body["challenge"], read_cookie(handler, "slide"), body["points"])
            handler.send_json(200, {"ticket": ticket})
        elif handler.path == "/api/auth/login":
            fields = {"username", "password", "remember", "setup", "profile_hint", "ticket"}
            body = read_json(handler, fields, fields - {"profile_hint"})
            auth.slide.consume(body.pop("ticket"), read_cookie(handler, "slide"))
            body.setdefault("profile_hint", None)
            profile, token, age = auth.sign_in(**body)
            auth.sign_out(read_cookie(handler, "session"))
            handler.send_json(200, {"authenticated": True, "profile": profile},
                              headers=(cookie(handler, "session", token, age), cookie(handler, "slide", "", 0)))
        elif handler.path == "/api/auth/logout":
            read_json(handler, {})
            auth.sign_out(read_cookie(handler, "session"))
            handler.send_json(200, {"authenticated": False}, headers=(cookie(handler, "session", "", 0),))
        else:
            raise AuthError("登录接口不存在。", 404)
    except (AuthError, RagError) as error:
        handler.send_json(error.status, {"error": str(error)})
    except sqlite3.Error:
        logging.warning("本机登录存储暂不可用。", exc_info=True)
        handler.send_json(503, {"error": "本机登录存储暂不可用。"})
    return True
