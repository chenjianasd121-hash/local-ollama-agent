"""Validate a local image attachment and retain a stable identity for retries."""

import base64
import binascii
import hashlib
from dataclasses import dataclass
from pathlib import PureWindowsPath


MAX_IMAGE_BYTES = 3 * 1024 * 1024
MAX_IMAGE_ENCODED = ((MAX_IMAGE_BYTES + 2) // 3) * 4


@dataclass(frozen=True)
class ChatImage:
    name: str
    data: str
    sha256: str


def chat_image(value):
    if not isinstance(value, dict) or not isinstance(value.get("data"), str):
        raise ValueError("请上传 PNG、JPEG 或 WebP 图片。")
    data = value["data"]
    if not 0 < len(data) <= MAX_IMAGE_ENCODED:
        raise ValueError("图片大小不能超过 3 MB。")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("图片数据格式无效，请重新选择。") from error
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("图片大小不能超过 3 MB。")
    png = raw.startswith(b"\x89PNG\r\n\x1a\n") and raw[12:16] == b"IHDR"
    jpeg = raw.startswith(b"\xff\xd8\xff")
    webp = raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"
    if not (png or jpeg or webp):
        raise ValueError("请上传 PNG、JPEG 或 WebP 图片。")
    name = value.get("name")
    name = PureWindowsPath(name).name if isinstance(name, str) else ""
    name = "".join(char for char in name if char.isprintable()).strip()[:120] or "图片"
    return ChatImage(name, data, hashlib.sha256(raw).hexdigest())
