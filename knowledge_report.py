"""Interpret bounded report requests and bind calculator operands to source text."""

import re
from decimal import Decimal
from uuid import uuid4

from rag_service import query_terms
from rag_store import RagError


DURATION = r"分钟|小时|天|周|月|年"
FACTOR = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
MULTIPLY = re.compile(rf"(?:乘以|乘上|乘|[×*])\s*(?P<factor>{FACTOR})(?![\d,.])(?:\s*(?P<duration>{DURATION}))?")
TOTAL = re.compile(rf"(?:计算|算出|求|估算)\s*(?P<factor>{FACTOR})\s*(?P<duration>{DURATION})\s*(?:内|的)?\s*(?:总|累计)")
OPERATION = re.compile(r"(?:再|然后|接着)\s*(?=计算|算出|求|乘|估算|生成|制作|导出|输出)|"
                       r"\s*(?=计算\s*\d|算出\s*\d|乘以\s*\d)")
PUBLICATION = re.compile(r"(?:生成|制作|导出|输出|提供).{0,30}(?:pdf|word|docx)", re.I)
DECLINED = re.compile(r"(?:别|不要|无需|不用|禁止|怎么|如何|怎样).{0,12}(?:生成|制作|导出|输出|提供)", re.I)
NUMERIC = r"[+-]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?"
UNIT = r"千克|公斤|克|吨|毫升|升|千米|公里|厘米|毫米|米|元|件|台|份|笔|个|册|箱|瓶|人|次|%|％|kg|km|ml|L"
MEASURE = re.compile(rf"(?<![a-zA-Z0-9.,])(?P<value>{NUMERIC})\s*(?P<unit>{UNIT})(?![a-zA-Z0-9])"
                     rf"(?:\s*[/／]\s*(?P<rate>{DURATION}))?")
RATE = re.compile(rf"每\s*(?:1\s*)?(?P<duration>{DURATION})")
PERIOD = re.compile(r"(?<!\d)(20\d{2})\s*年(?:\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*日)?)?")
GENERIC = set(query_terms("请帮我查询知识库资料中的数值单位每分钟小时每天每周每日每月每年"
                          "多少什么总量合计计算结果中的报告数据的文档"))
SOURCE_FIELDS = ("id", "document_id", "name", "location", "version")
UNIT_ALIASES = {"公斤": "千克", "kg": "千克", "km": "千米", "公里": "千米", "ml": "毫升", "L": "升", "％": "%"}


def normalize_number(text):
    return format(Decimal(text.replace(",", "").replace("，", "").replace("．", ".")).normalize(), "f")


def report_spec(message, scope, model):
    """Recognize explicit local document generation with a bounded multiplication."""
    if not PUBLICATION.search(message) or DECLINED.search(message):
        return None
    operation = TOTAL.search(message) or MULTIPLY.search(message)
    if operation is None:
        if re.search(r"(?:再|然后|接着)\s*(?:计算|算出|求|乘)", message):
            raise RagError("report_factor_required", "请补充计算方式，例如「算出 4 小时的总产量」或「把查到的数值乘以 4」。")
        return None
    if MULTIPLY.search(message, operation.end()) or TOTAL.search(message, operation.end()):
        raise RagError("report_multiple_operations", "这类报告每次支持一次乘法，请指定本次使用的乘数。")
    factor = normalize_number(operation["factor"])
    if not Decimal("0") < Decimal(factor) <= Decimal("1000000000"):
        raise RagError("report_factor_invalid", "请指定 0 到 10 亿之间的正乘数。")
    question = OPERATION.split(message[:operation.end()], maxsplit=1)[0].rstrip(" ，,。；;")
    if len(question) > 1000 or not question:
        raise RagError("report_question_invalid", "请把查证问题限制在 1,000 字以内。")
    formats = [extension for token, extension in ((r"pdf", "pdf"), (r"word|docx", "docx"))
               if re.search(token, message[operation.end():], re.I)]
    if not formats:
        return None
    return {"title": (question + "报告")[:75], "question": question, "scope": scope, "model": model,
            "format": "both" if len(formats) == 2 else formats[0],
            "expression": f"$value * {factor}", "quantity": {"factor": factor, "duration": operation.groupdict().get("duration")}}


def period_of(text):
    match = PERIOD.search(text)
    return "/".join(value for value in match.groups() if value) if match else ""


def facts_for(question, candidates):
    """Collect all matching quantities before the model can prefer a source."""
    terms = set(query_terms(question)) - GENERIC
    expected_period = period_of(question)
    expected_rate = RATE.search(question)
    supported = []
    for item in candidates:
        for sentence in re.split(r"(?<=[。！？!?；])\s*|\n+", item["text"]):
            quote = sentence.strip()
            if not 0 < len(quote) <= 450 or (terms and not terms.intersection(query_terms(quote))):
                continue
            period = period_of(quote)
            if expected_period:
                requested_period = expected_period.split("/")
                if period.split("/")[:len(requested_period)] != requested_period:
                    continue
            rate = RATE.search(quote)
            for match in MEASURE.finditer(quote):
                basis = match["rate"] or (rate["duration"] if rate else "")
                if expected_rate and basis != expected_rate["duration"]:
                    continue
                unit = UNIT_ALIASES.get(match["unit"], match["unit"])
                supported.append({
                    "choice_id": str(uuid4()), "value": normalize_number(match["value"]), "unit": unit,
                    "basis": basis, "period": period, "quote": quote,
                    "source": {key: item[key] for key in SOURCE_FIELDS},
                })
    return supported


def select_fact(facts, verified_quotes):
    if not facts:
        raise RagError("workflow_quantity_missing", "找不到带单位并能核对原文的数值。", 422)
    groups = {}
    for fact in facts:
        key = tuple(fact[field] for field in ("value", "unit", "basis", "period"))
        if key not in groups or is_verified(fact, verified_quotes):
            groups[key] = fact
    if len(groups) > 1:
        if len(groups) > 12:
            raise RagError("workflow_scope_too_broad", "同一检索范围内存在过多可能的数值，请缩小范围。", 422)
        return {"choices": list(groups.values())}
    fact, = groups.values()
    if not is_verified(fact, verified_quotes):
        raise RagError("workflow_insufficient_evidence", "找不到能直接回答本轮问题的数值证据。", 422)
    return evidence_from(fact)

def is_verified(fact, quotes):
    for quote in quotes.get(fact["source"]["id"], []):
        if quote not in fact["quote"] and fact["quote"] not in quote:
            continue
        for match in MEASURE.finditer(quote):
            if (normalize_number(match["value"]) == fact["value"] and
                    UNIT_ALIASES.get(match["unit"], match["unit"]) == fact["unit"]):
                return True
    return False


def evidence_from(fact):
    return {"operand": fact["value"], "answer": f"“{fact['quote']}” [1]", "sources": [fact["source"]],
            "quantity": fact, "selected_choice": fact["choice_id"]}


def format_calculation(result, fact, plan):
    duration = plan.get("duration")
    if duration and duration != fact["basis"]:
        raise RagError("workflow_unit_mismatch", "原文的计量周期与请求不匹配，请核对单位后重新发起。", 422)
    operand_unit = fact["unit"] + (f"/{fact['basis']}" if fact["basis"] else "")
    result_unit = fact["unit"] if duration else operand_unit
    multiplier = plan["factor"] + (f" {duration}" if duration else "")
    display = f"{fact['value']} {operand_unit} × {multiplier} = {result['result_text']} {result_unit}"
    return {**result, "unit": result_unit, "display": display}
