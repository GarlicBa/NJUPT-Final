"""Incremental, read-only remote collection into the existing local scanner's inbox."""

import hashlib
import logging
import os
import re
from collections import deque
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError

from ..files import atomic_write, disjoint, encode, locked, now, read_json, sha256
from .onebot_client import OneBotError, OneBotV11Client

logger = logging.getLogger(__name__)


def _component(value):
    # One remote name always maps to one visible, portable path component.
    value = re.sub(r'[/\\:*?"<>|]', "_", value)
    name = "".join(c if c.isprintable() else "_" for c in value).strip(" .")
    if len(name.encode()) > 220:
        suffix = Path(name).suffix
        if len(suffix.encode()) > 30:
            suffix = ""
        name = name.encode()[:170].decode(errors="ignore") + suffix
    return name or "_"


def _destination(root, relative):
    path = root
    if relative.is_absolute() or not relative.parts:
        raise ValueError("收件路径无效")
    for part in relative.parts:
        path /= part
        if part.startswith(".") or path.is_symlink():
            raise ValueError("收件路径不安全，拒绝写入")
    return path


class QQGroupFileCollector:
    def __init__(
        self, client: OneBotV11Client, inbox_dir, state_dir, *, max_depth=32, download_retries=2
    ):
        if max_depth < 0 or download_retries < 0:
            raise ValueError("深度和重试次数不能为负")
        self.client = client
        self.inbox = Path(inbox_dir).resolve()
        self.state = Path(state_dir).resolve()
        disjoint(self.inbox, self.state)
        self.state_path = self.state / "qq_sync_state.json"
        self.max_depth = max_depth
        self.download_retries = download_retries
        self.synced_paths = ()

    def _walk(self, group_id, folder_filter):
        queue = deque([(None, Path())])
        visited = set()
        while queue:
            folder_id, relative = queue.popleft()
            listing = (
                self.client.get_group_root_files(group_id)
                if folder_id is None
                else self.client.get_group_files_by_folder(group_id, folder_id)
            )
            # These actions have no portable pagination cursor. Never assume a partial
            # response is a complete snapshot, or truncate the returned array locally.
            if (
                not isinstance(listing.get("files"), list)
                or not isinstance(listing.get("folders"), list)
                or listing.get("has_more")
                or listing.get("next_token")
                or listing.get("is_end") is False
                or listing.get("isEnd") is False
            ):
                raise OneBotError("目录清单不完整，请检查协议端分页支持")
            filtering_root = folder_id is None and folder_filter is not None
            if not filtering_root:
                for file in listing["files"]:
                    yield file, relative / _component(file["file_name"])
            for folder in listing["folders"]:
                if filtering_root and folder["folder_name"] != folder_filter:
                    continue
                fid = folder["folder_id"]
                if not fid:
                    raise OneBotError("缺少文件夹标识")
                if fid in visited:
                    continue
                if len(relative.parts) >= self.max_depth:
                    raise OneBotError("超过目录深度限制，本轮不标记缺失")
                visited.add(fid)
                queue.append((fid, relative / _component(folder["folder_name"])))

    def _download(self, group_id, file, target):
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        expected = file["file_size"]
        for _ in range(self.download_retries + 1):
            # Each retry obtains a fresh signed URL. Failed writes remain invisible
            # to LocalInboxAdapter, and never replace a previously verified file.
            with NamedTemporaryFile(dir=target.parent, prefix=".qq-", delete=False) as temp:
                try:
                    url = self.client.get_group_file_url(group_id, file["file_id"], file["busid"])
                    digest = hashlib.sha256()
                    with self.client.open_download(url) as stream:
                        while chunk := stream.read(1024 * 256):
                            if temp.tell() + len(chunk) > expected:
                                break
                            temp.write(chunk)
                            digest.update(chunk)
                        else:
                            if temp.tell() == expected:
                                temp.flush()
                                os.fsync(temp.fileno())
                                os.replace(temp.name, target)
                                return digest.hexdigest()
                except HTTPError as exc:
                    exc.close()
                except (OSError, HTTPException, OneBotError):
                    pass
                finally:
                    Path(temp.name).unlink(missing_ok=True)
        raise OneBotError("群文件下载失败或大小不符")

    def sync(self, group_id, folder_filter: str | None = None):
        """Return per-run counts. Use a positive integer group ID from trusted config."""
        self.synced_paths = ()
        if type(group_id) is not int or group_id <= 0:
            raise ValueError("群标识无效")
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
        with locked(self.state):
            records = read_json(self.state_path) if self.state_path.exists() else {}
            seen = set()
            counts = {"downloaded": 0, "skipped": 0, "removed": 0}
            try:
                for file, relative in self._walk(group_id, folder_filter):
                    if (
                        not file["file_id"]
                        or type(file["file_size"]) is not int
                        or file["file_size"] < 0
                    ):
                        raise OneBotError("群文件标识或大小无效")
                    key = f"{group_id}:{file['file_id']}"
                    if key in seen:
                        continue
                    seen.add(key)
                    current = {
                        "group_id": group_id,
                        "file_id": file["file_id"],
                        "modify_time": file["modify_time"],
                        "file_size": file["file_size"],
                    }
                    old = records.get(key)
                    if old:
                        target = _destination(self.inbox, Path(old["local_filename"]))
                        if target.exists():
                            if (
                                target.stat().st_size != old["file_size"]
                                or sha256(target) != old["sha256"]
                            ):
                                raise ValueError("收件文件有本地改动，拒绝覆盖")
                            if all(old[k] == v for k, v in current.items()):
                                old.pop("removed_at", None)
                                counts["skipped"] += 1
                                continue
                    else:
                        target = _destination(self.inbox, relative)
                        if target.exists():
                            # Preserve manual imports, same-name files and sanitized collisions.
                            tag = hashlib.sha256(key.encode()).hexdigest()[:12]
                            target = _destination(
                                self.inbox, relative.with_stem(f"{relative.stem}-{tag}")
                            )
                            if target.exists():
                                raise ValueError("收件文件重名，拒绝覆盖")
                    digest = self._download(group_id, file, target)
                    records[key] = dict(
                        **current, sha256=digest, local_filename=str(target.relative_to(self.inbox))
                    )
                    counts["downloaded"] += 1

                # Feed only this snapshot to the scanner, even when remote names
                # collide after sanitization or a file has moved between folders.
                self.synced_paths = tuple(sorted(records[k]["local_filename"] for k in seen))
                if folder_filter is not None:
                    return counts

                # Only a complete walk can establish an absence. This is a tombstone,
                # never an instruction to delete an inbox file or a public object.
                for key, row in records.items():
                    if row["group_id"] == group_id and key not in seen and "removed_at" not in row:
                        row["removed_at"] = now().isoformat()
                        counts["removed"] += 1
                        logger.info("QQ 群文件已缺失，保留本地与公开副本 sha256=%s", row["sha256"])
            finally:
                atomic_write(self.state_path, encode(records))
            return counts
