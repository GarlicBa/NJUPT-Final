"""File operations shared by the private library and public export."""

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]


def now():
    return datetime.now(ZoneInfo("Asia/Shanghai"))


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def disjoint(*paths: Path):
    resolved = [p.resolve() for p in paths]
    for i, p in enumerate(resolved):
        for q in resolved[:i]:
            if p.is_relative_to(q) or q.is_relative_to(p):
                raise ValueError(f"路径不可重叠：{p} 与 {q}")


@contextmanager
def temporary_file(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        try:
            yield stream
        finally:
            Path(stream.name).unlink(missing_ok=True)


def atomic_write(path: Path, data: bytes):
    with temporary_file(path) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        os.replace(stream.name, path)


def encode(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def read_json(path: Path):
    return json.loads(path.read_bytes())


@contextmanager
def locked(state: Path):
    """Serialize local commands without creating a lockfile during dry runs."""
    import fcntl

    fd = os.open(state, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)
