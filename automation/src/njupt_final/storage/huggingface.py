"""Hugging Face Hub Dataset HTTP commit and Git LFS upload protocols."""

import json
import os
from base64 import b64encode
from urllib.parse import quote, urlsplit

from ._http import PublicHTTPStorage, public_key, repository
from ._keys import _url_base

HF_ORIGIN = "https://huggingface.co"
_LFS = "application/vnd.git-lfs+json"


def _action_url(url):
    # LFS upload URLs commonly contain signed query parameters.
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None:
        raise ValueError("无效的 LFS 操作地址")
    return url


class HuggingFaceDatasetStorage(PublicHTTPStorage):
    token_name = "HF_TOKEN"

    def __init__(self, dry_run=False, *, retries=2, opener=None):
        super().__init__(dry_run, retries, opener)
        self.repo = repository("HF_DATASET_REPO", dry_run)
        self.base = _url_base(os.getenv("HF_API_BASE_URL") or HF_ORIGIN, "HF_API_BASE_URL")
        self.api = f"{self.base}/api/datasets/{self.repo}"
        self._public_base()

    @staticmethod
    def _public_base():
        return _url_base(
            os.getenv("HF_PUBLIC_BASE_URL") or "https://hf-mirror.com", "HF_PUBLIC_BASE_URL"
        )

    def _resolve(self, base, key, revision="main"):
        return f"{base}/datasets/{self.repo}/resolve/{revision}/{quote(key)}"

    def _origin(self, key):
        return self._resolve(self.base, key)

    def public_url(self, key):
        return self._resolve(self._public_base(), public_key(key))

    def _snapshot(self, key):
        # Check this exact revision, then pin the same parent on commit. A
        # concurrent writer will cause a conflict, never an unapproved overwrite.
        info = self._request("GET", f"{self.api}/revision/main", auth=True, read=json.load)
        if info.get("private") or info.get("gated"):
            raise ValueError("需要公开且无需申请访问的 Dataset")
        parent = info["sha"]
        url = self._resolve(self.base, key, quote(parent, safe=""))
        return parent, bool(self._request("HEAD", url, missing=True))

    def _commit(self, parent, operation, value):
        header = {"summary": "Update approved material", "parentCommit": parent}
        body = b"".join(
            json.dumps({"key": op, "value": payload}).encode() + b"\n"
            for op, payload in (("header", header), (operation, value))
        )
        self._request(
            "POST",
            f"{self.api}/commit/main",
            data=body,
            content_type="application/x-ndjson",
            auth=True,
        )

    def _delete(self, key):
        parent, exists = self._snapshot(key)
        if exists:
            self._commit(parent, "deletedFile", {"path": key})

    def _upload(self, stream, key, digest):
        parent, exists = self._snapshot(key)
        if exists:
            raise ValueError("已有对象，拒绝覆盖")
        size = os.fstat(stream.fileno()).st_size
        sample = b64encode(stream.read(512)).decode()
        stream.seek(0)
        info = {"path": key, "sample": sample, "size": size}
        response = self._request(
            "POST",
            f"{self.api}/preupload/main",
            auth=True,
            read=json.load,
            data=json.dumps({"files": [info]}).encode(),
            content_type="application/json",
        )
        (file,) = response["files"]
        if file["path"] != key or file.get("shouldIgnore"):
            raise ValueError("Dataset 未接受该文件路径")
        if file["uploadMode"] == "regular" or size == 0:
            self._commit(
                parent,
                "file",
                {"path": key, "encoding": "base64", "content": b64encode(stream.read()).decode()},
            )
        elif file["uploadMode"] == "lfs":
            obj = {"oid": digest, "size": size}
            self._lfs_upload(stream, obj)
            self._commit(parent, "lfsFile", {"path": key, "algo": "sha256", **obj})
        else:
            raise ValueError("此 Dataset 要求不支持的上传协议，请使用 Git LFS 兼容仓库")

    def _lfs_upload(self, stream, obj):
        batch = {
            "operation": "upload",
            "objects": [obj],
            "transfers": ["basic", "multipart"],
            "hash_algo": "sha256",
            "ref": {"name": "main"},
        }
        response = self._request(
            "POST",
            f"{self.base}/datasets/{self.repo}.git/info/lfs/objects/batch",
            data=json.dumps(batch).encode(),
            content_type=_LFS,
            accept=_LFS,
            auth=True,
            read=json.load,
        )
        (entry,) = response["objects"]
        if "error" in entry or any(entry[k] != v for k, v in obj.items()):
            raise ValueError("LFS 拒绝上传或对象信息不符")
        actions = entry.get("actions")
        if not actions:  # Content already exists in the Hub's LFS store.
            return
        url = _action_url(actions["upload"]["href"])
        headers = actions["upload"].get("header") or {}
        if "chunk_size" in headers:
            self._multipart(stream, obj, url, headers)
        else:
            self._request("PUT", url, data=stream, content_type="application/octet-stream")
        if "verify" in actions:
            verify = _action_url(actions["verify"]["href"])
            self._request(
                "POST",
                verify,
                auth=verify.startswith(self.base + "/"),
                data=json.dumps(obj).encode(),
                content_type="application/json",
            )

    def _multipart(self, stream, obj, url, headers):
        size = int(headers["chunk_size"])
        if size <= 0:
            raise ValueError("LFS 分片大小无效")
        parts = []
        while chunk := stream.read(size):
            number = len(parts) + 1
            etag = self._request(
                "PUT",
                _action_url(headers[str(number)]),
                data=chunk,
                content_type="application/octet-stream",
                read=lambda r: r.headers.get("ETag"),
            )
            if not etag:
                raise ValueError("LFS 分片缺少 ETag")
            parts.append({"partNumber": number, "etag": etag})
        self._request(
            "POST",
            url,
            data=json.dumps({"oid": obj["oid"], "parts": parts}).encode(),
            content_type=_LFS,
            accept=_LFS,
        )
