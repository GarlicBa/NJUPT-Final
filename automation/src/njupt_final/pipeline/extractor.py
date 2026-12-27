"""Untrusted inputs supply keyword evidence only. Never extract archives to disk."""

import re
from dataclasses import dataclass
from itertools import islice
from pathlib import Path, PureWindowsPath
from typing import Protocol
from xml.etree.ElementTree import XMLParser
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from pypdf import PdfReader

LIMIT = 64 * 1024
OFFICE_XML_LIMIT = 8 * 1024 * 1024
INJECTION = re.compile(
    r"ignore.{0,60}(instructions?|previous|above|prompt)|system\s*(prompt|message|:)|"
    r"forget.{0,40}instructions?|<\|?(?:system|assistant)|"
    r"(?:忽略|无视|忘记|覆盖).{0,60}(指令|提示|规则|要求|之前|前面)|系统提示词|绕过审批",
    re.IGNORECASE,
)
DANGEROUS = {
    ".js",
    ".exe",
    ".cmd",
    ".com",
    ".bat",
    ".sh",
    ".vbs",
    ".ps1",
    ".py",
    ".app",
    ".dll",
    ".jar",
    ".msi",
    ".docm",
    ".xlsm",
    ".pptm",
    ".html",
    ".svg",
    ".scr",
    ".lnk",
}
OFFICE_XML = {
    "docx": re.compile(r"word/document\.xml"),
    "pptx": re.compile(r"ppt/slides/slide[0-9]+\.xml"),
}
# Opaque formats are never unpacked or launched. These signatures identify the
# container only, so the existing approval gate still applies to the original.
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
SIGNATURES = {
    "doc": OLE,
    "ppt": OLE,
    "xls": OLE,
    "png": b"\x89PNG\r\n\x1a\n",
    "jpg": b"\xff\xd8\xff",
    "jpeg": b"\xff\xd8\xff",
    "rar": (b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00"),
    "7z": b"7z\xbc\xaf\x27\x1c",
    "mp3": (b"ID3", b"\xff\xfb", b"\xff\xfa", b"\xff\xf3", b"\xff\xf2", b"\xff\xe3", b"\xff\xe2"),
}
ARCHIVES = {"zip", "xlsx", *OFFICE_XML}
SUPPORTED = {"txt", "md", "pdf", "webp", *ARCHIVES, *SIGNATURES}


class OCRProvider(Protocol):
    def read(self, path: Path) -> str: ...


class NoopOCRProvider:
    def read(self, path: Path) -> str:
        return ""


@dataclass(frozen=True)
class Evidence:
    text: str = ""
    warning: str = ""
    blocked: bool = False


class OfficeText:
    """Stream text runs without building a tree or accepting entity declarations."""

    def __init__(self):
        self.parts = []
        self.in_text = False

    def doctype(self, *args):
        raise ValueError("Office XML 禁止 DTD")

    def start(self, tag, attrs):
        local = tag.rsplit("}", 1)[-1]
        if local == "t":
            self.in_text = True
        elif local in {"p", "br", "tab"}:
            self.parts.append("\n")

    def end(self, tag):
        if tag.rsplit("}", 1)[-1] == "t":
            self.in_text = False

    def data(self, text):
        if self.in_text:
            self.parts.append(text)

    def close(self):
        return "".join(self.parts).strip()


def office_text(archive, fmt):
    parts = [i for i in archive.infolist() if OFFICE_XML[fmt].fullmatch(i.filename)]
    if not parts or len({i.filename for i in parts}) != len(parts):
        return Evidence("", "Office 正文缺失或重复", True)
    if fmt == "pptx":
        parts.sort(key=lambda i: (len(i.filename), i.filename))
    remaining = OFFICE_XML_LIMIT
    texts = []
    for info in parts:
        if info.file_size > remaining or info.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
            return Evidence("", "Office 正文过大或压缩方式受限", True)
        with archive.open(info) as stream:
            data = stream.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0 or len(data) != info.file_size:
            return Evidence("", "Office 正文大小异常", True)
        parser = XMLParser(target=OfficeText())
        parser.feed(data)
        texts.append(parser.close())
    return Evidence("\n".join(texts))


def inspect_archive(path, fmt):
    names = []
    with ZipFile(path) as archive:
        if len(archive.infolist()) > 5000:
            return Evidence("", "压缩包条目过多", True)
        for info in archive.infolist():
            name = info.filename
            member = PureWindowsPath(name)
            if (
                member.anchor
                or ".." in member.parts
                or ":" in name
                or info.flag_bits & 1
                or (info.external_attr >> 16) & 0o170000 == 0o120000
                or member.suffix.lower() in DANGEROUS
                or name.lower().endswith("vbaproject.bin")
            ):
                return Evidence("", "压缩包含危险路径、加密文件或程序", True)
            names.append(name)
        if fmt in OFFICE_XML:
            return office_text(archive, fmt)
        if fmt == "xlsx":
            if not any(name.startswith("xl/") for name in names):
                return Evidence("", "Office 格式不符", True)
            return Evidence("", "Office 文档须人工确认")
    return Evidence("\n".join(names)[:LIMIT])


def extract(path: Path, fmt: str, ocr: OCRProvider | None = None) -> Evidence:
    try:
        with path.open("rb") as stream:
            header = stream.read(LIMIT)
        if not header or header.startswith((b"MZ", b"\x7fELF", b"#!")):
            return Evidence("", "空文件或可执行内容", True)
        if fmt in {"txt", "md"}:
            if b"\0" in header:
                return Evidence("", "二进制内容", True)
            text = header.decode("utf-8-sig", errors="replace")
        elif fmt == "pdf" and header.startswith(b"%PDF-"):
            with path.open("rb") as stream:
                reader = PdfReader(stream)
                text = "\n".join(
                    (page.extract_text() or "")[:LIMIT] for page in islice(reader.pages, 5)
                )
            if not text.strip():
                text = (ocr or NoopOCRProvider()).read(path)
        elif fmt in ARCHIVES and header.startswith(b"PK"):
            archive = inspect_archive(path, fmt)
            if archive.warning:
                return archive
            text = archive.text
        elif (
            fmt in SIGNATURES
            and header.startswith(SIGNATURES[fmt])
            or fmt == "webp"
            and header.startswith(b"RIFF")
            and header[8:12] == b"WEBP"
        ):
            return Evidence()
        else:
            return Evidence("", "格式受限或文件头不符", True)
        if INJECTION.search(text):
            return Evidence("", "疑似 Prompt Injection，已隔离文本")
        return Evidence(text[:LIMIT])
    except Exception:  # noqa: BLE001
        # Untrusted parsers can raise a wide range of errors. Never expose parser text.
        return Evidence("", "解析失败，请人工检查", True)
