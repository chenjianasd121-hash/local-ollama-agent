"""Render editable Word and searchable PDF reports from local chat text."""

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from uuid import uuid4
from xml.sax.saxutils import escape


MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
MAX_BODY = 12_000
HEADING = re.compile(r"^(#{1,3})\s+(.+)$")
LIST_ITEM = re.compile(r"^(?:[-*+]\s+|(\d+[.)])\s+)(.+)$")
PDF_LOCK = Lock()


@dataclass(frozen=True)
class DocumentFile:
    id: str
    filename: str
    format: str
    content: bytes

    def describe(self):
        return {"id": self.id, "filename": self.filename, "format": self.format, "bytes": len(self.content)}


def document_name(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .")
    name = re.sub(r"\.(?:pdf|docx)$", "", name, flags=re.I).strip(" .")
    if re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", name, re.I):
        name = "文档-" + name
    return name[:80] or "生成文档"


def paragraphs(title, body):
    result = []
    for line in body.splitlines():
        line = "".join(char for char in line if char.isprintable() or char == "\t").strip()
        if not line or line.startswith("```"):
            continue
        line = re.sub(r"\*\*([^*]+)\*\*|`([^`]+)`", lambda match: match[1] or match[2], line)
        heading = HEADING.fullmatch(line)
        bullet = LIST_ITEM.fullmatch(line)
        if heading:
            if result or heading[2] != title:
                result.append((f"heading{len(heading[1])}", heading[2]))
        elif bullet:
            result.append(("numbered", f"{bullet[1]} {bullet[2]}") if bullet[1] else ("bullet", bullet[2]))
        else:
            result.append(("text", line))
    return result


def render_word(title, content):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    doc = Document()
    doc.core_properties.title = title
    doc.core_properties.author = ""
    page = doc.sections[0]
    for edge in ("top", "bottom", "left", "right"):
        setattr(page, edge + "_margin", Inches(1))
    page.page_width, page.page_height = Inches(8.5), Inches(11)
    for name, size in (("Normal", 12), ("Title", 19), ("Heading 1", 15),
                       ("Heading 2", 13), ("Heading 3", 12), ("List Bullet", 12)):
        style = doc.styles[name]
        style.font.name = "Times New Roman"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(25, 27, 31)
        font = style.element.get_or_add_rPr().rFonts
        for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            font.attrib.pop(qn(f"w:{attribute}"), None)
        font.set(qn("w:eastAsia"), "SimSun")
        style.paragraph_format.space_after = Pt(6)
        style.paragraph_format.line_spacing = 1.1
        style.paragraph_format.space_before = Pt(9 if name.startswith("Heading") else 0)
        if name.startswith("Heading") or name == "Title":
            style.font.bold = True
            style.paragraph_format.keep_with_next = True
    for border in doc.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    doc.add_paragraph(title, "Title")
    for role, text in content:
        if role.startswith("heading"):
            doc.add_heading(text, level=int(role[-1]))
        else:
            paragraph = doc.add_paragraph(text, "List Bullet" if role == "bullet" else "Normal")
            if role == "numbered":
                paragraph.paragraph_format.left_indent = Inches(0.18)
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


@lru_cache(maxsize=1)
def chinese_pdf_font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont, TTFError

    override = os.environ.get("LOCAL_AGENT_PDF_FONT")
    windows_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    choices = [
        windows_fonts / "simsun.ttc",
        windows_fonts / "Noto Sans SC (TrueType).otf",
        windows_fonts / "msyh.ttc",
        Path("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf"),
    ]
    for path in ([Path(override)] if override else choices):
        if path.is_file():
            try:
                pdfmetrics.registerFont(TTFont("AgentDocumentCJK", str(path)))
                return "AgentDocumentCJK"
            except (OSError, TTFError):
                continue
    raise ValueError("生成中文 PDF 需要可嵌入的中文 TrueType 字体。可将 LOCAL_AGENT_PDF_FONT 指向系统中的 .ttf 或 .ttc 文件。")


def render_pdf(title, content):
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    buffer = BytesIO()
    with PDF_LOCK:
        font = "Helvetica" if title.isascii() and all(text.isascii() for _, text in content) else chinese_pdf_font()
        regular = ParagraphStyle("ReportText", fontName=font, fontSize=12, leading=16, wordWrap="CJK",
                                 textColor=HexColor("#191b1f"), spaceAfter=6)
        styles = {
            "title": ParagraphStyle("ReportTitle", parent=regular, fontSize=19, leading=24, spaceAfter=14, keepWithNext=True),
            "heading1": ParagraphStyle("ReportH1", parent=regular, fontSize=15, leading=20, spaceBefore=9, keepWithNext=True),
            "heading2": ParagraphStyle("ReportH2", parent=regular, fontSize=13, leading=17, spaceBefore=8, keepWithNext=True),
            "heading3": ParagraphStyle("ReportH3", parent=regular, spaceBefore=5, keepWithNext=True),
            "bullet": ParagraphStyle("ReportBullet", parent=regular, leftIndent=15, bulletIndent=3,
                                     bulletFontName=font, bulletFontSize=10),
            "numbered": ParagraphStyle("ReportNumbered", parent=regular, leftIndent=15),
            "text": regular,
        }
        layout = SimpleDocTemplate(buffer, pagesize=LETTER, title=title, author="", leftMargin=72,
                                   rightMargin=72, topMargin=72, bottomMargin=72)
        parts = [Paragraph(escape(title), styles["title"])]
        for role, text in content:
            parts.append(Paragraph(escape(text), styles[role], bulletText="•" if role == "bullet" else None))

        def page_number(canvas, document):
            canvas.setFont("Helvetica", 9)
            canvas.setFillColor(HexColor("#555b66"))
            canvas.drawCentredString(LETTER[0] / 2, 36, str(document.page))

        layout.build(parts, onFirstPage=page_number, onLaterPages=page_number)
    return buffer.getvalue()


def generate_document(title, body, output_format):
    title = "".join(char for char in title if char.isprintable()).strip()
    if not title or not 0 < len(body) <= MAX_BODY:
        raise ValueError("请提供文档标题和 1 至 12000 字的正文。")
    content = paragraphs(title, body)
    if not content:
        raise ValueError("文档正文为空。")
    formats = ("pdf", "docx") if output_format == "both" else (output_format,)
    handlers = {"pdf": render_pdf, "docx": render_word}
    if any(item not in handlers for item in formats):
        raise ValueError("文档格式可选 PDF、Word 或两种同时生成。")
    stem = document_name(title)
    try:
        return [DocumentFile(str(uuid4()), f"{stem}.{item}", item, handlers[item](title, content)) for item in formats]
    except ImportError as error:
        raise ValueError("当前网页环境缺少文档生成依赖。请先运行 start-agent.cmd -Prepare。") from error
