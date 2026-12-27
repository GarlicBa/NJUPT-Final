"""GitHub Releases asset API. Only public download URLs may use a proxy."""

import hashlib
import json
import os
import re
from pathlib import PurePosixPath

from ._http import PublicHTTPStorage, public_key, repository
from ._keys import _url_base


def _asset_name(key):
    # A Release is flat. Hash the full UTF-8 key (including course and version
    # digest), retaining only a safe extension so GitHub won't rename the asset.
    suffix = PurePosixPath(key).suffix
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,12}", suffix):
        suffix = ""
    return "materials-" + hashlib.sha256(key.encode()).hexdigest() + suffix


class GitHubReleasesStorage(PublicHTTPStorage):
    token_name = "GITHUB_TOKEN"

    def __init__(self, dry_run=False, *, retries=2, opener=None):
        super().__init__(dry_run, retries, opener)
        self.repo = repository("GITHUB_REPO", dry_run)
        self.tag = os.getenv("GITHUB_RELEASE_TAG") or "materials-public"
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", self.tag):
            raise ValueError("GITHUB_RELEASE_TAG 必须为简单标签名")
        self.api = f"https://api.github.com/repos/{self.repo}/releases"
        self._release_id = None
        self._prefix()

    @staticmethod
    def _prefix():
        prefix = os.getenv("GITHUB_MIRROR_PREFIX")
        return _url_base(prefix, "GITHUB_MIRROR_PREFIX") + "/" if prefix else ""

    def _origin(self, key):
        return f"https://github.com/{self.repo}/releases/download/{self.tag}/{_asset_name(key)}"

    def public_url(self, key):
        return self._prefix() + self._origin(public_key(key))

    def _release(self):
        if self._release_id is None:
            info = self._request("GET", f"{self.api}/tags/{self.tag}", auth=True, read=json.load)
            if info.get("draft") or info.get("immutable"):
                raise ValueError("需要已发布且允许修改的 GitHub Release")
            self._release_id = int(info["id"])
        return self._release_id

    def _upload(self, stream, key, digest):
        # GitHub atomically rejects a duplicate asset name (HTTP 422). Never
        # replace or claim an asset created by another publisher.
        base = f"https://uploads.github.com/repos/{self.repo}/releases/{self._release()}"
        self._request(
            "POST",
            f"{base}/assets?name={_asset_name(key)}",
            data=stream,
            content_type="application/octet-stream",
            auth=True,
        )

    def _delete(self, key):
        name = _asset_name(key)
        page = 1
        while True:
            url = f"{self.api}/{self._release()}/assets?per_page=100&page={page}"
            assets = self._request("GET", url, auth=True, read=json.load)
            for asset in assets:
                if asset["name"] == name:
                    self._request(
                        "DELETE", f"{self.api}/assets/{int(asset['id'])}", auth=True, missing=True
                    )
                    return
            if len(assets) < 100:
                return
            page += 1
