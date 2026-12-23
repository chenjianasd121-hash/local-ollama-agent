"""Read-only public reference lookup and local time."""

import html
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from agent_tool_handlers import ToolExecutionError, ToolInputError


SEARCH_NAME = "web_search"
TIME_NAME = "local_time"
SEARCH_REQUEST = re.compile(r"^\s*(?:请帮我|请你|帮我|请)?\s*(?:(?:上网|联网|在网上)\s*(?:搜索|查找|查询|搜一下)|"
                            r"(?:在|用)?维基百科\s*(?:搜索|查询))\s*(?:(?:资料|关键词)\s*[:：]|[:：])?\s*", re.I)
TIME_REQUEST = re.compile(r"^\s*(?:请问|请告诉我|请查询|查一下)?\s*(?:(?:现在|当前|今天)(?:的)?"
                          r"(?:北京时间|本机时间|本地时间|时间|日期|几点(?:了)?|日期和时间)|"
                          r"(?:北京(?:现在)?几点(?:了)?|UTC\s*时间|本地日期和时间|本机日期和时间))\s*[？?。！!]*$", re.I)
USER_AGENT = "LocalOllamaAgent/1.0 (https://github.com/chenjianasd121-hash/local-ollama-agent)"
MAX_BODY = 128 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def search_query(message):
    match = SEARCH_REQUEST.match(message)
    if not match:
        return None
    return re.split(r"\r?\n|[，,；;]\s*(?:再|并|然后|顺便)", message[match.end():], maxsplit=1)[0].strip(" \t“”\"‘’。")


def time_zone(message):
    if "UTC" in message.upper():
        return "UTC"
    if "北京" in message:
        return "Asia/Shanghai"
    return "local"


def local_time(zone):
    if zone not in {"local", "UTC", "Asia/Shanghai"}:
        raise ToolInputError("时区支持本机时间、UTC 或北京时间。")
    targets = {"local": None, "UTC": timezone.utc, "Asia/Shanghai": timezone(timedelta(hours=8))}
    current = datetime.now(timezone.utc).astimezone(targets[zone])
    return {"time": current.isoformat(timespec="seconds"), "zone": zone}


def public_search(query):
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 160 or any(ord(c) < 32 for c in query):
        raise ToolInputError("请提供 1 至 160 个字符的公开检索关键词。")
    lang = "zh" if re.search(r"[\u3400-\u9fff]", query) else "en"
    base = f"https://{lang}.wikipedia.org"
    params = {"action": "query", "list": "search", "srsearch": query, "srlimit": 5,
              "srnamespace": 0, "srprop": "snippet", "format": "json", "formatversion": 2}
    request = Request(f"{base}/w/api.php?{urlencode(params)}",
                      headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=8) as response:
            data = response.read(MAX_BODY + 1)
        if len(data) > MAX_BODY:
            raise ValueError
        hits = json.loads(data)["query"]["search"]
        if not isinstance(hits, list):
            raise ValueError
        results = []
        for hit in hits[:5]:
            if not isinstance(hit, dict) or type(hit.get("pageid")) is not int or hit["pageid"] <= 0:
                continue
            title = str(hit.get("title", "")).strip()[:160]
            snippet = html.unescape(re.sub(r"<[^>]+>", "", str(hit.get("snippet", ""))))
            if title:
                results.append({"title": title, "snippet": " ".join(snippet.split())[:300],
                                "url": f"{base}/?curid={hit['pageid']}"})
        return {"source": "Wikipedia", "results": results}
    except (URLError, TimeoutError, OSError, KeyError, TypeError, ValueError) as error:
        raise ToolExecutionError("本次无法读取维基百科搜索结果，请稍后重试。") from error
