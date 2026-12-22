"""Same-origin HTTP interface for the local knowledge workspace."""

import json
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

from rag_documents import DocumentError, MAX_UPLOAD, file_kind
from rag_service import MODES
from rag_store import RagError, missing


PREFIX = "/api/v1/"
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def identifier(value):
    if not isinstance(value, str) or not UUID.fullmatch(value):
        raise RagError("invalid_id", "项目标识无效。")
    return value


def text(value, limit, *, required=False):
    if not isinstance(value, str):
        raise RagError("invalid_text", "字段需为文本。")
    cleaned = value.strip()
    if len(cleaned) > limit or (required and not cleaned) or any(ord(c) < 32 for c in cleaned):
        raise RagError("invalid_text", f"请输入有效文字，最多 {limit} 个字符。")
    return cleaned


def tags(values):
    if not isinstance(values, list) or len(values) > 12:
        raise RagError("invalid_tags", "标签必须为列表，最多 12 个。")
    return list(dict.fromkeys(text(value, 32, required=True) for value in values))


def scope_from(value):
    if not isinstance(value, dict) or set(value).difference({"library_id", "document_id", "tag", "mode", "rerank"}):
        raise RagError("invalid_scope", "知识库筛选条件无效。")
    mode = value.get("mode", "hybrid")
    rerank = value.get("rerank", False)
    if not isinstance(mode, str) or mode not in MODES or type(rerank) is not bool:
        raise RagError("invalid_scope", "检索方式或重排参数无效。")
    document_id = value.get("document_id") or ""
    return {"library_id": identifier(value.get("library_id")),
            "document_id": identifier(document_id) if document_id else "",
            "tag": text(value.get("tag", ""), 32), "mode": mode, "rerank": rerank}


def read_body(handler, limit, mime):
    if handler.headers.get_content_type() != mime:
        raise RagError("content_type", f"请使用 {mime} 请求。", 415)
    try:
        length = int(handler.headers.get("Content-Length", "0"))
    except ValueError as error:
        raise RagError("length", "请求大小无效。") from error
    if not 0 < length <= limit:
        raise RagError("length", f"请求为空或超过 {limit // 1024} KiB。", 413)
    handler.connection.settimeout(20)
    try:
        result = handler.rfile.read(length)
    except (TimeoutError, OSError) as error:
        raise RagError("read_timeout", "读取请求超时，请重试。", 408) from error
    if len(result) != length:
        raise RagError("incomplete_upload", "请求未完整接收，请重试。")
    return result


def read_json(handler, allowed, required=()):
    try:
        value = json.loads(read_body(handler, 16_384, "application/json"))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise RagError("invalid_json", "请求需要有效的 JSON。") from error
    if not isinstance(value, dict) or set(value).difference(allowed) or set(required).difference(value):
        raise RagError("invalid_fields", "请求字段不完整，或包含未知字段。")
    return value


def version(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"[1-9][0-9]{0,8}", raw):
        raise RagError("version_required", "需要当前文档版本。")
    return int(raw)


def option(query, name, default=""):
    values = query.get(name, [default])
    if len(values) != 1:
        raise RagError("invalid_query", "查询字段不能重复。")
    return values[0]


def served(handler, method):
    if not handler.path.startswith(PREFIX):
        return False
    try:
        service = handler.server.rag
        if not service:
            raise RagError("rag_unavailable", "本机知识库暂不可用，请检查数据库。", 503)
        profile = identifier(handler.headers.get("X-Local-Profile"))
        path = urlsplit(handler.path)
        pieces = path.path.removeprefix(PREFIX).split("/")
        try:
            query = parse_qs(path.query, keep_blank_values=True, max_num_fields=20)
        except ValueError as error:
            raise RagError("invalid_query", "请求查询参数过多。") from error
        status, result = dispatch(handler, service, profile, method, pieces, query)
    except RagError as error:
        status, result = error.status, {"code": error.code, "error": str(error)}
    except DocumentError as error:
        status, result = 400, {"code": "invalid_document", "error": str(error)}
    except sqlite3.Error:
        status, result = 503, {"code": "storage", "error": "知识库存储暂时不可用，请稍后重试。"}
    handler.send_json(status, result)
    return True


def dispatch(handler, service, profile, method, pieces, query):
    store = service.store
    if pieces == ["libraries"]:
        if method == "GET":
            return 200, {"libraries": store.list_libraries(profile), "embedding_model": service.embeddings.model}
        if method == "POST":
            body = read_json(handler, {"name", "description"}, {"name"})
            library = store.create_library(profile, text(body["name"], 60, required=True),
                                           text(body.get("description", ""), 240))
            return 201, {"library": library}
    if pieces[0] == "libraries" and len(pieces) in (2, 3):
        library_id = identifier(pieces[1])
        if len(pieces) == 2 and method == "PATCH":
            body = read_json(handler, {"name", "description", "archived"})
            if "name" in body:
                body["name"] = text(body["name"], 60, required=True)
            if "description" in body:
                body["description"] = text(body["description"], 240)
            if "archived" in body and type(body["archived"]) is not bool:
                raise RagError("invalid_archive", "归档状态必须为布尔值。")
            library = store.update_library(profile, library_id, body)
            service.wake.set()
            return 200, {"library": library}
        if len(pieces) == 3 and pieces[2] == "documents":
            if method == "GET":
                return 200, {"documents": store.list_documents(profile, library_id)}
            if method == "POST":
                return upload(handler, service, profile, library_id, query)
    if pieces[0] == "documents" and len(pieces) in (2, 3):
        ident = identifier(pieces[1])
        if len(pieces) == 2 and method == "PATCH":
            body = read_json(handler, {"tags"}, {"tags"})
            return 200, {"document": store.update_tags(profile, ident, tags(body["tags"]))}
        if len(pieces) == 2 and method == "DELETE":
            store.delete_document(profile, ident, version(option(query, "version")))
            return 200, {"deleted": True}
        if len(pieces) == 3 and pieces[2] == "retry" and method == "POST":
            document = store.retry(profile, ident)
            service.wake.set()
            return 202, {"document": document}
        if len(pieces) == 3 and pieces[2] == "content" and method == "PUT":
            return upload(handler, service, profile, "", query, ident=ident)
    if len(pieces) == 2 and pieces[0] == "chunks" and method == "GET":
        return 200, {"chunk": store.chunk(profile, identifier(pieces[1]))}
    if pieces == ["search"] and method == "POST":
        body = read_json(handler, {"question", "scope"}, {"question", "scope"})
        return 200, {"results": service.retrieve(profile, text(body["question"], 2500, required=True),
                                                  scope_from(body["scope"]))}
    raise missing()


def upload(handler, service, profile, library_id, query, *, ident=None):
    if set(query).difference({"name", "tag", "version"}):
        raise RagError("invalid_query", "上传参数无效。")
    name = option(query, "name")
    kind = file_kind(name)
    labels = tags(query.get("tag", []))
    data = read_body(handler, MAX_UPLOAD, "application/octet-stream")
    existing_version = version(option(query, "version")) if ident else None
    if kind == "pdf" and not data.startswith(b"%PDF-") or kind == "docx" and not data.startswith(b"PK\x03\x04"):
        raise DocumentError("文件内容与扩展名不符。")
    item, duplicate = service.store.save_upload(profile, library_id, name, kind, labels, data,
                                               ident=ident, expected=existing_version)
    if not duplicate:
        service.wake.set()
    return (200 if duplicate else 202), {"document": item, "duplicate": duplicate}
