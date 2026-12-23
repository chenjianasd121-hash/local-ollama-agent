"""Registry for bundled skills. Skill text cannot alter permissions."""

import sqlite3
from pathlib import Path

from rag_api import identifier, read_json
from rag_store import RagError, missing


SKILLS = {
    "report-review": {"title": "引用报告复核", "applies_to": "knowledge_report", "guide": "report-review/guide.md"},
}
ROOT = Path(__file__).with_name("skills")
PATH = "/api/skills"


class SkillStore:
    def __init__(self, personal):
        self.personal = personal
        with self.personal.write() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS app_skill_settings (
                profile TEXT NOT NULL, id TEXT NOT NULL, enabled INTEGER NOT NULL, PRIMARY KEY(profile,id)
            )""")

    def list(self, profile):
        with self.personal.connect() as db:
            enabled = dict(db.execute("SELECT id,enabled FROM app_skill_settings WHERE profile=?", (profile,)))
        return [{"id": ident, "title": skill["title"], "applies_to": skill["applies_to"],
                 "enabled": bool(enabled.get(ident))} for ident, skill in SKILLS.items()]

    def configure(self, profile, ident, enabled):
        if ident not in SKILLS:
            raise missing()
        with self.personal.write() as db:
            db.execute("""INSERT INTO app_skill_settings VALUES (?,?,?)
                          ON CONFLICT(profile,id) DO UPDATE SET enabled=excluded.enabled""", (profile, ident, enabled))

    def load(self, profile, ident):
        if ident not in SKILLS:
            raise missing()
        if not any(item["id"] == ident and item["enabled"] for item in self.list(profile)):
            raise RagError("skill_disabled", "该 Skill 尚未在当前工作区启用。", 403)
        path = (ROOT / SKILLS[ident]["guide"]).resolve()
        if not path.is_relative_to(ROOT.resolve()):
            raise RagError("skill_guide", "Skill 手册必须位于本机允许的目录内。", 503)
        with path.open(encoding="utf-8") as file:
            guide = file.read(4097)
        if not guide or len(guide) > 4096:
            raise RagError("skill_guide", "本机 Skill 手册不可用。", 503)
        return guide


def serve_skills(handler, method):
    if handler.path != PATH and not handler.path.startswith(PATH + "/"):
        return False
    try:
        store = handler.server.skills
        if store is None:
            raise RagError("skills_unavailable", "本机 Skills 服务暂不可用。", 503)
        profile = identifier(handler.headers.get("X-Local-Profile"))
        if handler.path == PATH and method == "GET":
            handler.send_json(200, {"skills": store.list(profile)})
            return True
        ident = handler.path.removeprefix(PATH + "/")
        if method == "PATCH":
            enabled = read_json(handler, {"enabled"}, {"enabled"})["enabled"]
            if type(enabled) is not bool:
                raise RagError("skill_setting", "启用开关必须为布尔值。")
            store.configure(profile, ident, enabled)
            handler.send_json(200, {"skills": store.list(profile)})
        elif method == "GET":
            handler.send_json(200, {"guide": store.load(profile, ident)})
        else:
            raise missing()
    except RagError as error:
        handler.send_json(error.status, {"code": error.code, "error": str(error)})
    except (sqlite3.Error, OSError):
        handler.send_json(503, {"error": "本机 Skills 暂不可访问。"})
    return True
