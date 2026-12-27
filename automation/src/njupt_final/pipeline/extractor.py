"""Untrusted inputs supply keyword evidence only. Never extract archives to disk."""

import re
from dataclasses import dataclass
from itertools import islice
from pathlib import Path, PureWindowsPath
from typing import Protocol
from zipfile import ZipFile

from pypdf import PdfReader

LIMIT = 64 * 1024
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
OFFICE = {"docx": "word/", "xlsx": "xl/", "pptx": "ppt/"}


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
    if fmt in OFFICE:
        if not any(name.startswith(OFFICE[fmt]) for name in names):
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
        elif fmt in {"zip", *OFFICE} and header.startswith(b"PK"):
            archive = inspect_archive(path, fmt)
            if archive.warning:
                return archive
            text = archive.text
        elif (
            fmt == "png"
            and header.startswith(b"\x89PNG\r\n\x1a\n")
            or fmt == "jpg"
            and header.startswith(b"\xff\xd8\xff")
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
