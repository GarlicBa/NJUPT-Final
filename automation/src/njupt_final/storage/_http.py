"""Shared HTTP operations for public, immutable material repositories."""

import hashlib
import os
import re
import time
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryFile
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from ._keys import _object_key


def public_key(key):
    if not key.startswith("materials/"):
        raise ValueError("公开存储仅接受 materials/ 前缀")
    return _object_key(key)


def repository(name, dry_run):
    repo = os.getenv(name) or ("preview/materials" if dry_run else "")
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*", repo):
        raise ValueError(f"请将 {name} 设置为 owner/repo")
    return repo


def _digest(response):
    digest = hashlib.sha256()
    while chunk := response.read(1024 * 1024):
        digest.update(chunk)
    return digest.hexdigest()


class PublicHTTPStorage:
    token_name: str

    def __init__(self, dry_run, retries, opener):
        if not isinstance(retries, int) or retries < 0:
            raise ValueError("重试次数必须是非负整数")
        self.retries = retries
        self.dry_run = dry_run
        self.preview = {}
        opener = opener or urlopen
        self.open = opener if callable(opener) else opener.open

    def _token(self):
        token = os.getenv(self.token_name, "").strip()
        if not token or not token.isascii() or not token.isprintable():
            raise ValueError(f"写入或删除需要有效的 {self.token_name}")
        return token

    def _request(
        self,
        method,
        url,
        *,
        data=None,
        content_type=None,
        accept=None,
        auth=False,
        missing=False,
        read=lambda response: True,
    ):
        headers = {"Accept-Encoding": "identity"}
        if accept:
            headers["Accept"] = accept
        if content_type:
            headers["Content-Type"] = content_type
        if hasattr(data, "seek"):
            headers["Content-Length"] = str(os.fstat(data.fileno()).st_size)
        request = Request(url, data=data, headers=headers, method=method)
        if auth:
            # Never propagate a repository credential to a redirect target or CDN.
            request.add_unredirected_header("Authorization", "Bearer " + self._token())
        for attempt in range(self.retries + 1):
            try:
                if hasattr(data, "seek"):
                    data.seek(0)
                with self.open(request, timeout=60) as response:
                    if not 200 <= response.status < 300:
                        raise HTTPError(url, response.status, "", {}, None)
                    return read(response)
            except HTTPError as exc:
                exc.close()
                if missing and exc.code == 404:
                    return None
                if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == self.retries:
                    raise OSError(f"存储请求 {method} 失败，HTTP {exc.code}") from None
            except (OSError, HTTPException):
                if attempt == self.retries:
                    raise OSError(f"存储请求 {method} 连接失败") from None
            time.sleep(min(0.1 * 2**attempt, 5))

    def _origin(self, key):
        raise NotImplementedError

    def _upload(self, stream, key, digest):
        raise NotImplementedError

    def _delete(self, key):
        raise NotImplementedError

    def exists(self, key):
        key = public_key(key)
        if self.dry_run:
            return key in self.preview
        return bool(self._request("HEAD", self._origin(key), missing=True))

    def verify(self, key, expected_sha256):
        key = public_key(key)
        if self.dry_run:
            return key in self.preview and self.preview[key] == expected_sha256
        actual = self._request("GET", self._origin(key), missing=True, read=_digest)
        return actual is not None and actual == expected_sha256

    def put_file(self, local_path, key, expected_sha256):
        key = public_key(key)
        # Snapshot what was approved. A concurrent inbox edit must never change
        # the bytes exposed publicly, including on a retry after a partial send.
        with Path(local_path).open("rb") as source:
            if self.dry_run:
                if _digest(source) != expected_sha256:
                    raise ValueError("原文件 SHA-256 与审批清单不符")
                if self.preview.setdefault(key, expected_sha256) != expected_sha256:
                    raise ValueError("已有对象 SHA-256 不匹配，拒绝覆盖")
                return
            self._token()
            with TemporaryFile() as stream:
                digest = hashlib.sha256()
                while chunk := source.read(1024 * 1024):
                    stream.write(chunk)
                    digest.update(chunk)
                if digest.hexdigest() != expected_sha256:
                    raise ValueError("原文件 SHA-256 与审批清单不符")
                stream.seek(0)
                self._upload(stream, key, expected_sha256)

    def delete(self, key):
        key = public_key(key)
        if self.dry_run:
            self.preview.pop(key, None)
            return
        self._token()
        self._delete(key)
