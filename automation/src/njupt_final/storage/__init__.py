"""Immutable content-addressed storage. No client is created on a dry run."""

import hashlib
import os
import re
import shutil
import time
from contextlib import closing
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from ..files import sha256, temporary_file


class StorageBackend(Protocol):
    def put_file(self, local_path: Path, key: str, expected_sha256: str) -> None: ...
    def exists(self, key: str) -> bool: ...
    def verify(self, key: str, expected_sha256: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def public_url(self, key: str) -> str: ...


class MirrorStorage(StorageBackend, Protocol):
    """A future mirror implements the same operations with its own base URL."""


def safe_key(key: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*(?:/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)*", key):
        raise ValueError("非法存储对象路径")
    return key


def base_url(value: str) -> str:
    url = urlsplit(value)
    if not (
        value.startswith("/")
        and not value.startswith("//")
        or url.scheme == "https"
        and url.hostname
        and not url.username
    ):
        raise ValueError("下载地址必须是站内路径或 HTTPS 地址")
    if url.query or url.fragment or "\\" in value or ".." in url.path.split("/"):
        raise ValueError("非法下载地址")
    return value.rstrip("/")


class LocalFileStorage:
    def __init__(self, root: Path, public_base_url="/files", retries=2):
        self.root = Path(root).resolve()
        self.base = base_url(public_base_url)
        if retries < 0:
            raise ValueError("重试次数不得为负")
        self.retries = retries

    def _path(self, key):
        path = self.root
        for part in safe_key(key).split("/"):
            path = path / part
            if path.is_symlink():
                raise ValueError("存储路径禁止符号链接")
        return path

    def put_file(self, local_path, key, expected_sha256):
        path = self._path(key)
        for attempt in range(self.retries + 1):
            try:
                if path.exists():
                    if self.verify(key, expected_sha256):
                        return
                    raise ValueError("已有对象 SHA-256 不匹配，拒绝覆盖")
                with temporary_file(path) as stream, Path(local_path).open("rb") as source:
                    shutil.copyfileobj(source, stream, length=1024 * 1024)
                    stream.flush()
                    os.fsync(stream.fileno())
                    if sha256(Path(stream.name)) != expected_sha256:
                        raise ValueError("原文件 SHA-256 与审批清单不符")
                    # link publishes a complete object and never replaces an existing key.
                    os.link(stream.name, path)
                return
            except OSError:
                if attempt >= self.retries:
                    raise
                time.sleep(0.05 * 2**attempt)

    def exists(self, key):
        return self._path(key).is_file()

    def verify(self, key, expected_sha256):
        return self.exists(key) and sha256(self._path(key)) == expected_sha256

    def delete(self, key):
        self._path(key).unlink(missing_ok=True)

    def public_url(self, key):
        return f"{self.base}/{safe_key(key)}"


class CloudflareR2Storage:
    def __init__(self, dry_run=False):
        self.dry_run = dry_run
        self.bucket = os.getenv("R2_BUCKET_NAME")
        self.base = base_url(os.getenv("R2_PUBLIC_BASE_URL") or "/r2-preview")
        self.preview = {}
        if dry_run:
            return
        endpoint = os.getenv("R2_ENDPOINT_URL")
        required = [
            "R2_BUCKET_NAME",
            "R2_ACCESS_KEY_ID",
            "R2_SECRET_ACCESS_KEY",
            "R2_PUBLIC_BASE_URL",
        ]
        if not endpoint:
            required.append("R2_ACCOUNT_ID")
        missing = [name for name in required if not os.getenv(name)]
        if missing:
            raise ValueError("R2 缺少配置：" + ", ".join(missing))
        try:
            import boto3
        except ImportError as exc:
            raise ValueError("请先安装 R2 依赖：uv sync --extra r2") from exc
        if endpoint and not endpoint.startswith("https://"):
            raise ValueError("R2_ENDPOINT_URL 必须使用 HTTPS")
        self.client = boto3.client(
            "s3",
            region_name="auto",
            endpoint_url=endpoint
            or f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
            aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        )

    def exists(self, key):
        if self.dry_run:
            return safe_key(key) in self.preview
        try:
            self.client.head_object(Bucket=self.bucket, Key=safe_key(key))
            return True
        except self.client.exceptions.ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
                return False
            raise

    def put_file(self, local_path, key, expected_sha256):
        if sha256(Path(local_path)) != expected_sha256:
            raise ValueError("原文件 SHA-256 与审批清单不符")
        if self.dry_run:
            self.preview[safe_key(key)] = expected_sha256
            return
        with Path(local_path).open("rb") as stream:
            self.client.put_object(
                Bucket=self.bucket,
                Key=safe_key(key),
                Body=stream,
                IfNoneMatch="*",
                Metadata={"sha256": expected_sha256},
            )

    def verify(self, key, expected_sha256):
        if self.dry_run:
            return self.preview.get(safe_key(key)) == expected_sha256
        if not self.exists(key):
            return False
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        digest = hashlib.sha256()
        with closing(response["Body"]) as stream:
            for chunk in stream.iter_chunks(chunk_size=1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest() == expected_sha256

    def delete(self, key):
        if self.dry_run:
            self.preview.pop(safe_key(key), None)
        else:
            self.client.delete_object(Bucket=self.bucket, Key=safe_key(key))

    def public_url(self, key):
        return f"{self.base}/{safe_key(key)}"
