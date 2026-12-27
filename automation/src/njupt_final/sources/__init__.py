from collections.abc import Iterator
from pathlib import Path
from typing import Protocol


class SourceAdapter(Protocol):
    def files(self) -> Iterator[Path]:
        """Yield regular, read-only inputs under an authorized local root."""
        ...


class LocalInboxAdapter:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise ValueError("收件目录不存在")

    def checked(self, relative: str) -> Path:
        path = self.root
        if Path(relative).is_absolute():
            raise ValueError("禁止绝对路径")
        for part in Path(relative).parts:
            path /= part
            if part.startswith(".") or path.is_symlink():
                raise ValueError("不安全的收件路径")
        if not path.resolve().is_relative_to(self.root) or not path.is_file():
            raise ValueError("原文件已移走或路径不安全")
        return path

    def files(self):
        def visit(folder):
            for path in sorted(folder.iterdir()):
                if path.name.startswith(".") or path.is_symlink():
                    continue
                if path.is_dir():
                    yield from visit(path)
                elif path.is_file():
                    yield self.checked(str(path.relative_to(self.root)))

        yield from visit(self.root)


class QQGroupFileAdapter:
    """Reserved for authorized manual exports. No SDK, credentials or network access."""

    def files(self) -> Iterator[Path]:
        raise PermissionError("QQ 群文件适配器未授权且已禁用，请手动导出至 inbox")
