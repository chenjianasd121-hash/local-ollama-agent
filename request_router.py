"""Choose a local chat path from user text and server-authorized library metadata."""

import re
from dataclasses import dataclass
from reference_tools import SEARCH_REQUEST, TIME_REQUEST


MODES = {"auto", "chat", "agent", "rag"}
KNOWLEDGE = re.compile(r"知识库|(?:文档|资料|手册|档案)(?:里|中|上|说|写|记载|是否|的)|"
                       r"(?:查|根据|依据|参考|引用|检索|搜索).{0,12}(?:文档|资料|手册|档案)|"
                       r"knowledge base|according to (?:the |our )?(?:docs?|documents?|manual)", re.I)
ACTION = re.compile(r"天气|温差|(?:算一下|算出|计算(?!机|科学|复杂|方法|原理|资源|工具)|求值|换算)|"
                    r"\d\s*[+*/÷×]\s*\d|"
                    r"(?:创建|新建|添加|安排|设个|记个).{0,12}(?:待办|任务)|"
                    r"(?:生成|制作|导出|下载|写成).{0,18}(?:报告|文档|文件|pdf|word)|"
                    r"岗位匹配|匹配.{0,8}岗位|mcp|字符数|多少个字符|"
                    r"(?:weather|calculate|count characters|create a task|generate (?:a |the )?report)", re.I)
PLAN = re.compile(r"先.{1,100}(?:再|然后|接着)|(?:first.{1,100}(?:then|after))", re.I)
CONCEPT = re.compile(r"^(?:请)?(?:用.{1,12})?(?:解释|介绍|说明|什么是|如何理解|讲讲)|"
                     r"(?:的原理|的定义|是什么意思)[？?。]?$")
FOLLOW_UP = re.compile(r"^(?:请问[，,\s]*)?(?:那(?:么)?|还有|它|这个|该(?:项目|服务|系统|文档)|"
                       r"刚才|上面|\band\b|what about\b)|(?:吗|呢)[？?]?$", re.I)
NEW_TOPIC = re.compile(r"换个话题|接下来聊|另一个话题|new topic", re.I)
VAGUE = re.compile(r"^(?:请|能)?(?:帮我|处理|查一下|看看|弄一下|帮忙|做一下|继续)(?:帮我|处理|查一下|看看|弄一下|帮忙|做一下|这个|一下|吗)?[。？?！!\s]*$")

CHOOSE_LIBRARY = "你希望我查询哪个知识库？请告诉我库名，或在「知识问答」里手动选择。"
NEED_TASK = "你希望我做什么？可以直接提问、指定要查的知识库，或说明要完成的操作。"
MIXED_NOTICE = "这轮已完成资料检索。后续操作尚未执行，可以根据下方引文另发计算、创建任务或生成报告的请求。"


@dataclass
class Route:
    kind: str
    reason: str
    scope: dict | None = None
    anchor: str = ""
    reply: str = ""

    def describe(self):
        result = {"kind": self.kind, "reason": self.reason}
        if self.scope is not None:
            result["scope"] = self.scope
        return result


def plan_route(requested, question, libraries, *, scope=None, prior=None, image=False, memory_capture=False):
    if requested != "auto":
        if scope is not None:
            return Route("rag", "manual_scope", scope)
        return Route(requested or "agent", "manual" if requested else "legacy")
    if image or memory_capture:
        return Route("agent", "image" if image else "memory")
    if scope is None and (SEARCH_REQUEST.match(question) or TIME_REQUEST.fullmatch(question)):
        return Route("agent", "action")

    visible = {item["id"]: item for item in libraries if not item["archived"]}
    matching = [ident for ident, item in visible.items() if item["name"].casefold() in question.casefold()]
    # Prefer a complete name over a shorter library name contained in it.
    matching = [ident for ident in matching if not any(
        visible[ident]["name"].casefold() != visible[other]["name"].casefold()
        and visible[ident]["name"].casefold() in visible[other]["name"].casefold()
        for other in matching
    )]
    action = bool(ACTION.search(question))
    follow = bool(prior and len(question) <= 180 and FOLLOW_UP.search(question) and not NEW_TOPIC.search(question))
    if scope is not None or matching or KNOWLEDGE.search(question) or (follow and not action):
        if scope is not None:
            reason = "manual_scope"
        elif len(matching) > 1:
            return Route("clarify", "ambiguous_library", reply=CHOOSE_LIBRARY)
        elif matching:
            scope = library_scope(matching[0])
            reason = "named_library"
        elif follow:
            if prior[0]["library_id"] not in visible:
                return Route("clarify", "unavailable_previous_library", reply=CHOOSE_LIBRARY)
            scope = prior[0]
            reason = "previous_library"
        elif len(visible) == 1:
            scope = library_scope(next(iter(visible)))
            reason = "only_library"
        elif not visible:
            return Route("clarify", "no_library", reply="当前没有可用的知识库。添加模拟或自选资料后，就可以按来源查询。")
        else:
            return Route("clarify", "ambiguous_library", reply=CHOOSE_LIBRARY)
        anchor = prior[1] if follow and prior[0] == scope and not matching else ""
        return Route("mixed" if action else "rag", reason, scope, anchor)

    if PLAN.search(question) or (action and not CONCEPT.search(question)):
        return Route("agent", "action")
    if VAGUE.fullmatch(question):
        return Route("clarify", "unclear_request", reply=NEED_TASK)
    return Route("chat", "direct")


def library_scope(ident):
    return {"library_id": ident, "document_id": "", "tag": "", "mode": "hybrid", "rerank": False}
