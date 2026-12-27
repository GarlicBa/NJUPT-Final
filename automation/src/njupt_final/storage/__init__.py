"""Immutable content-addressed storage. No client is created on a dry run."""

import hashlib
import os
import re
import shutil
import time
from contextlib import closing
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, unquote, urlsplit

from ..files import sha256, temporary_file


class StorageBackend(Protocol):
    def put_file(self, local_path: Path, key: str, expected_sha256: str) -> None: ...
    def exists(self, key: str) -> bool: ...
    def verify(self, key: str, expected_sha256: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def public_url(self, key: str) -> str: ...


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


def _url_base(value: str, name: str, *, allow_relative=False) -> str:
    """Validate an HTTPS origin and normalize an optional, already escaped path."""
    try:
        url = urlsplit(value)
        if not value.isprintable() or value != value.strip() or any(c in value for c in "?#\\"):
            raise ValueError
        if allow_relative and value.startswith("/") and not value.startswith("//"):
            origin = ""
        else:
            if url.scheme != "https" or not url.hostname or url.username is not None:
                raise ValueError
            host = url.hostname.encode("idna").decode("ascii")
            if ":" in host:  # urlsplit has validated the IPv6 literal
                host = f"[{host}]"
            elif not re.fullmatch(r"[a-zA-Z0-9.-]+", host):
                raise ValueError
            if url.port == 0 or url.netloc.endswith(":"):
                raise ValueError
            origin = f"https://{host}" + (f":{url.port}" if url.port else "")
        parts = url.path.rstrip("/").split("/")[1:]
        parts = [unquote(part, errors="strict") for part in parts]
        if any(
            part in {"", ".", ".."} or not part.isprintable() or re.search(r"[/\\%]", part)
            for part in parts
        ):
            raise ValueError
        return origin + "".join("/" + quote(part) for part in parts)
    except ValueError as exc:
        kind = "HTTPS 地址或站内路径" if allow_relative else "HTTPS 地址"
        raise ValueError(f"{name} 必须是有效{kind}，不能包含凭证、查询或片段") from exc


def _object_key(key: str, private: bool = False) -> str:
    # Legacy simple names are always scoped, never written at the public bucket root.
    if not private and "/" not in key and key not in {"private", "staging", "materials"}:
        key = "materials/" + safe_key(key)
    prefix = "staging/" if private else "materials/"
    if (
        not key.startswith(prefix)
        or any(part in {"", ".", ".."} for part in key.split("/"))
        or not key.isprintable()
        or "\\" in key
        or re.search(r"%[0-9a-fA-F]{2}", key)
    ):
        raise ValueError(f"非法存储对象路径，必须使用 {prefix} 前缀和未转义的对象名")
    return key


def _status(exc):
    response = getattr(exc, "response", None) or {}
    return response.get("ResponseMetadata", {}).get("HTTPStatusCode")


class CloudflareR2Storage:
    """One instance owns one bucket. Only public objects have a download URL."""

    def __init__(self, dry_run=False, *, private=False, retries=2, client=None):
        if not isinstance(retries, int) or retries < 0:
            raise ValueError("重试次数必须是非负整数")
        self.retries = retries
        self.dry_run = dry_run
        self.private = private
        self.preview = {}
        bucket_name = "R2_PRIVATE_BUCKET_NAME" if private else "R2_BUCKET_NAME"
        self.bucket = os.getenv(bucket_name)
        public_bucket = os.getenv("R2_BUCKET_NAME")
        private_bucket = os.getenv("R2_PRIVATE_BUCKET_NAME")
        if private_bucket and private_bucket.strip() == (public_bucket or "").strip():
            raise ValueError("R2_PRIVATE_BUCKET_NAME 必须与公开桶 R2_BUCKET_NAME 不同")
        if dry_run:
            if not private:
                self._public_base()
            return

        required = ["R2_BUCKET_NAME", "R2_PRIVATE_BUCKET_NAME" if private else "R2_PUBLIC_BASE_URL"]
        endpoint = os.getenv("R2_ENDPOINT_URL")
        if client is None:
            required.extend(["R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"])
            if not endpoint:
                required.append("R2_ACCOUNT_ID")
        missing = [name for name in required if not os.getenv(name, "").strip()]
        if missing:
            raise ValueError("R2 缺少配置：" + ", ".join(missing))
        if not private:
            self._public_base()
        if client is not None:
            self.client = client
            return
        if endpoint:
            endpoint = _url_base(endpoint, "R2_ENDPOINT_URL")
        else:
            account = os.environ["R2_ACCOUNT_ID"]
            if not re.fullmatch(r"[a-zA-Z0-9-]+", account):
                raise ValueError("R2_ACCOUNT_ID 格式错误")
            endpoint = f"https://{account}.r2.cloudflarestorage.com"
        try:
            import boto3
        except ImportError as exc:
            raise ValueError("请先安装 R2 依赖：uv sync --extra r2") from exc
        self.client = boto3.client(
            "s3",
            region_name="auto",
            endpoint_url=endpoint,
            aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        )

    def _public_base(self):
        if self.private:
            raise ValueError("私有暂存对象禁止生成公开地址")
        value = os.getenv("R2_PUBLIC_BASE_URL")
        if not value and self.dry_run:
            return "/r2-preview"
        return _url_base(value or "", "R2_PUBLIC_BASE_URL", allow_relative=True)

    @property
    def base(self):
        return self._public_base()

    def _retry(self, operation):
        for attempt in range(self.retries + 1):
            try:
                return operation()
            except Exception as exc:
                # The SDK is optional. Its transport exceptions derive from
                # BotoCoreError, while S3 service errors expose an HTTP status.
                transient = (
                    _status(exc) in (408, 429, 500, 502, 503, 504)
                    or isinstance(exc, (ConnectionError, TimeoutError))
                    or type(exc) is OSError
                    or type(exc).__name__
                    in {
                        "EndpointConnectionError",
                        "ConnectTimeoutError",
                        "ReadTimeoutError",
                        "ConnectionClosedError",
                        "ResponseStreamingError",
                        "IncompleteReadError",
                    }
                )
                if not transient or attempt == self.retries:
                    raise
                time.sleep(min(0.1 * 2**attempt, 5.0))

    def exists(self, key):
        key = _object_key(key, self.private)
        if self.dry_run:
            return key in self.preview
        try:
            self._retry(lambda: self.client.head_object(Bucket=self.bucket, Key=key))
            return True
        except Exception as exc:
            if _status(exc) == 404:
                return False
            raise

    def put_file(self, local_path, key, expected_sha256):
        key = _object_key(key, self.private)
        path = Path(local_path)
        if sha256(path) != expected_sha256:
            raise ValueError("原文件 SHA-256 与审批清单不符")
        if self.dry_run:
            if self.preview.setdefault(key, expected_sha256) != expected_sha256:
                raise ValueError("已有对象 SHA-256 不匹配，拒绝覆盖")
            return

        def upload():
            # Reopen on every retry, even if the previous request consumed the body.
            with path.open("rb") as stream:
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=stream,
                    IfNoneMatch="*",
                    Metadata={"sha256": expected_sha256},
                )

        try:
            self._retry(upload)
        except Exception as exc:
            if _status(exc) == 412:
                # The publisher's rollback must not claim another writer's object.
                raise ValueError("已有对象，拒绝覆盖；请核对 SHA-256 后重新发布") from exc
            raise

    def verify(self, key, expected_sha256):
        key = _object_key(key, self.private)
        if self.dry_run:
            return key in self.preview and self.preview[key] == expected_sha256

        def download():
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            digest = hashlib.sha256()
            with closing(response["Body"]) as stream:
                for chunk in stream.iter_chunks(chunk_size=1024 * 1024):
                    digest.update(chunk)
            return digest.hexdigest() == expected_sha256

        try:
            return self._retry(download)
        except Exception as exc:
            if _status(exc) == 404:
                return False
            raise

    def delete(self, key):
        key = _object_key(key, self.private)
        if self.dry_run:
            self.preview.pop(key, None)
        else:
            self._retry(lambda: self.client.delete_object(Bucket=self.bucket, Key=key))

    def public_url(self, key):
        return f"{self.base}/{quote(_object_key(key))}"


class MirrorStorage:
    """Writes stay on the primary. Only route reads to a verified external copy."""

    def __init__(self, primary: StorageBackend, mirror_base_url: str | None = None):
        self.primary = primary
        self.mirror_base = _url_base(
            mirror_base_url or os.getenv("MIRROR_PUBLIC_BASE_URL", ""), "MIRROR_PUBLIC_BASE_URL"
        )
        self.set_health(primary=True, mirror=False)

    def set_health(self, *, primary: bool, mirror: bool):
        self.primary_healthy = primary
        self.mirror_healthy = mirror

    def public_urls(self, key: str) -> tuple[str, str]:
        key = _object_key(key)
        return self.primary.public_url(key), f"{self.mirror_base}/{quote(key)}"

    def public_url(self, key):
        primary, mirror = self.public_urls(key)
        if self.primary_healthy:
            return primary
        if self.mirror_healthy:
            return mirror
        raise ValueError("主源与备用镜像均不可用，暂停发布")

    def put_file(self, local_path, key, expected_sha256):
        self.primary.put_file(local_path, _object_key(key), expected_sha256)

    def exists(self, key):
        return self.primary.exists(_object_key(key))

    def verify(self, key, expected_sha256):
        return self.primary.verify(_object_key(key), expected_sha256)

    def delete(self, key):
        self.primary.delete(_object_key(key))
