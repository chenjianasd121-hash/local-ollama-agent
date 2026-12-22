"""Read supported document formats in a separate, time-limited process."""

import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path


MAX_UPLOAD = 16 * 1024 * 1024
MAX_CHUNKS = 400
MAX_PAGES = 250
MAX_TEXT = 200_000
CHUNK_SIZE = 650
OVERLAP = 70
FORMATS = {".pdf", ".docx", ".txt", ".md", ".markdown"}


class DocumentError(ValueError):
    pass


def file_kind(name: str) -> str:
    if not name or len(name) > 180 or re.search(r'[/\\\x00-\x1f\x7f]', name):
        raise DocumentError("文件名无效。")
    suffix = Path(name).suffix.lower()
    if suffix not in FORMATS:
        raise DocumentError("请上传 PDF、DOCX、TXT 或 Markdown。旧版 .doc 请先转换成 DOCX。")
    return suffix.removeprefix(".")


def read_pdf(payload):
    from pypdf import PdfReader

    if not payload.startswith(b"%PDF-"):
        raise DocumentError("内容与 PDF 格式不匹配。")
    reader = PdfReader(io.BytesIO(payload))
    if reader.is_encrypted:
        raise DocumentError("PDF 已加密。请提供已解锁的副本，或替换成其他格式。")
    if len(reader.pages) > MAX_PAGES:
        raise DocumentError(f"PDF 超过 {MAX_PAGES} 页，请拆分后添加。")
    for page, item in enumerate(reader.pages, 1):
        yield f"第 {page} 页", item.extract_text()


def read_word(payload):
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    with zipfile.ZipFile(io.BytesIO(payload)) as package:
        members = package.infolist()
        names = set(package.namelist())
        if "word/document.xml" not in names or any("vbaproject" in name.casefold() for name in names):
            raise DocumentError("内容与普通 DOCX 格式不匹配。")
        if len(members) > 2000 or sum(item.file_size for item in members) > 48 * 1024 * 1024:
            raise DocumentError("DOCX 展开后超出处理限制，请拆分或压缩图片。")
    document = Document(io.BytesIO(payload))
    paragraphs = tables = 0
    for item in document.iter_inner_content():
        if isinstance(item, Paragraph):
            paragraphs += 1
            yield f"第 {paragraphs} 段", item.text
        elif isinstance(item, Table):
            tables += 1
            for row, cells in enumerate(item.rows, 1):
                # Combine a row so that related labels and values travel together.
                yield f"表格 {tables} · 第 {row} 行", " ".join(cell.text for cell in cells.cells)


def read_text(payload):
    try:
        encoding = "utf-16" if payload.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = payload.decode(encoding)
    except UnicodeError as error:
        raise DocumentError("文本编码无法识别，请另存为 UTF-8。") from error
    if "\x00" in text:
        raise DocumentError("文件内容不是可读取的纯文本。")
    lines = []
    start = 1
    for number, line in enumerate([*text.splitlines(), ""], 1):
        if line.strip():
            if not lines:
                start = number
            lines.append(line)
        elif lines:
            location = f"第 {start} 行" if start == number - 1 else f"第 {start}–{number - 1} 行"
            yield location, "\n".join(lines)
            lines = []


def extract(kind: str, data: bytes) -> list[dict]:
    sections = {"pdf": read_pdf, "docx": read_word}.get(kind, read_text)(data)
    chunks = []
    length = 0
    for location, section in sections:
        section = " ".join(section.split())
        if not section:
            continue
        length += len(section)
        if length > MAX_TEXT:
            raise DocumentError("提取文本过长，请拆分文档。")
        start = 0
        while start < len(section):
            end = min(start + CHUNK_SIZE, len(section))
            piece = section[start:end].strip()
            chunks.append({"location": location, "text": piece})
            if len(chunks) > MAX_CHUNKS:
                raise DocumentError("分块数量过多，请拆分文档。")
            if end == len(section):
                break
            start = end - OVERLAP
    if not chunks:
        message = "没有可提取的文本。扫描 PDF 请先做 OCR，再上传包含文本层的版本。"
        raise DocumentError(message if kind == "pdf" else "文件中没有可检索的文字。")
    return chunks


def parse_document(kind: str, data: bytes) -> list[dict]:
    try:
        process = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), kind],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=35,
            check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        result = json.loads(process.stdout)
    except subprocess.TimeoutExpired as error:
        raise DocumentError("解析超时。请缩减文件或拆分后重试。") from error
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        raise DocumentError("解析进程无法读取该文档，请检查格式与文件完整性。") from error
    if "error" in result:
        raise DocumentError(result["error"])
    return result["chunks"]


if __name__ == "__main__":
    try:
        payload = sys.stdin.buffer.read(MAX_UPLOAD + 1)
        if not 0 < len(payload) <= MAX_UPLOAD:
            raise DocumentError("文件为空或超出大小限制。")
        result = {"chunks": extract(sys.argv[1], payload)}
    except DocumentError as failure:
        result = {"error": str(failure)}
    except ImportError:
        result = {"error": "缺少 PDF/Word 解析依赖。请安装 requirements.txt 后重试。"}
    except Exception:
        result = {"error": "文档无法解析。请核对实际格式或提供完整的副本。"}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
