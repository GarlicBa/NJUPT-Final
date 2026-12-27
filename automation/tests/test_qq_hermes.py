"""Offline OneBot integration with synthetic IDs, loopback HTTP and real tmp_path publishing."""

import json
import runpy
import secrets
import shutil
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zipfile import ZipFile

import pytest

from njupt_final.files import read_json, sha256
from njupt_final.qq.approval_bridge import FallbackNotifier, QQApprovalBridge, QQPrivateNotifier
from njupt_final.qq.collector import QQGroupFileCollector
from njupt_final.qq.onebot_client import OneBotError, OneBotV11Client

GROUP, ADMIN, OTHER = 1, 2, 3


class MockOneBot(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, data, code=200):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        api = self.server
        name = self.path[1:]
        args = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        api.calls[name] += 1
        if self.headers.get("Authorization") != f"Bearer {api.token}":
            return self.respond(b"", 401)
        if api.failures:
            return self.respond(api.failures.pop(0))
        if name == "send_private_msg":
            api.messages.append(args)
            data = {"message_id": len(api.messages)}
        elif args["group_id"] != GROUP:
            return self.respond(b"", 403)
        elif name == "get_group_root_files":
            data = api.listings["root"]
        elif name == "get_group_files_by_folder":
            data = api.listings[args["folder_id"]]
        elif name == "get_group_file_url" and args["busid"] == 9:
            key = args["file_id"]
            if key in api.expired:
                api.expired.remove(key)
                key = "expired"
            data = {"url": f"{api.url}/{key}"}
        else:
            return self.respond(b"", 404)
        self.respond({"status": "ok", "retcode": 0, "data": data})

    def do_GET(self):
        key = self.path[1:]
        self.server.gets.append((key, self.headers.get("Authorization")))
        if key == "expired":
            return self.respond(b"", 403)
        self.respond(self.server.contents[key])


@pytest.fixture
def api():
    with ThreadingHTTPServer(("127.0.0.1", 0), MockOneBot) as server:
        server.url = f"http://127.0.0.1:{server.server_port}"
        server.token = secrets.token_hex(16)
        server.client = OneBotV11Client(
            server.url, server.token, enabled=True, retries=1, timeout=3
        )
        server.listings = {"root": {"files": [], "folders": []}}
        server.calls = Counter()
        server.contents = {}
        server.expired = set()
        server.gets, server.messages, server.failures = [], [], []
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def add_file(api, key, name, folder="root"):
    api.contents[key] = f"[示例] {key}".encode()
    entry = {
        "file_id": key,
        "file_name": name,
        "busid": 9,
        "file_size": len(api.contents[key]),
        "modify_time": 1,
    }
    api.listings[folder]["files"].append(entry)
    return entry


def add_folder(api, parent, key, name):
    api.listings[parent]["folders"].append({"folder_id": key, "folder_name": name})
    api.listings.setdefault(key, {"files": [], "folders": []})


def bridge(box, api, notifier=None):
    return QQApprovalBridge(
        box.state,
        str(ADMIN),
        notifier or QQPrivateNotifier(api.client, ADMIN),
        readme=box.readme,
        changelog=box.changelog,
        storage_dir=box.storage,
    )


def event(message, mid, sender=ADMIN, kind="private"):
    return {
        "post_type": "message",
        "message_type": kind,
        "user_id": sender,
        "message_id": mid,
        "message": message,
    }


def test_client_opt_in_and_bearer(api):
    for client in (
        OneBotV11Client(api.url),
        OneBotV11Client(enabled=True),
        OneBotV11Client(api.url, enabled="false"),
    ):
        with pytest.raises(PermissionError):
            client.get_group_root_files(GROUP)
        with pytest.raises(PermissionError):
            client.open_download(api.url)
        with pytest.raises(PermissionError):
            client.send_private_msg(ADMIN, "拒绝发送")
    assert not api.calls and not api.gets
    with pytest.raises(OneBotError):
        OneBotV11Client(api.url, enabled=True).get_group_root_files(GROUP)
    with pytest.raises(ValueError):
        api.client.open_download("file:///invalid")


@pytest.mark.parametrize(
    "bad",
    [
        {"status": "failed", "retcode": 0, "data": {}},
        {"status": "ok", "retcode": 1, "data": {}},
        {"status": "ok", "data": {}},
        b"invalid JSON",
    ],
)
def test_client_validates_and_retries(api, bad):
    api.failures = [bad]
    assert api.client.get_group_root_files(GROUP) == api.listings["root"]
    assert api.calls["get_group_root_files"] == 2
    api.failures = [bad, bad]
    with pytest.raises(OneBotError):
        api.client.get_group_root_files(GROUP)


def test_recursive_sync_refresh_update_publish_and_remote_removal(api, box, caplog):
    add_folder(api, "root", "first", "课程")
    add_folder(api, "first", "second", "高数")
    add_folder(api, "second", "first", "循环")
    add_file(api, "a", "[示例]线代总结.md")
    item = add_file(api, "b", "[示例]笔记.md", "second")
    api.expired.add("b")
    sync = QQGroupFileCollector(api.client, box.inbox, box.state)
    assert sync.sync(GROUP) == {"downloaded": 2, "skipped": 0, "removed": 0}
    assert api.calls["get_group_files_by_folder"] == 2
    assert api.calls["get_group_file_url"] == 3
    assert api.gets == [("a", None), ("expired", None), ("b", None)]
    target = box.inbox / "课程/高数/[示例]笔记.md"
    assert target.read_bytes() == api.contents["b"]
    state = read_json(sync.state_path)
    assert state[f"{GROUP}:b"] == {
        "file_id": "b",
        "group_id": GROUP,
        "modify_time": 1,
        "file_size": item["file_size"],
        "sha256": sha256(target),
        "local_filename": str(target.relative_to(box.inbox)),
    }
    assert api.token not in str(state) and api.url not in str(state)
    sync = QQGroupFileCollector(api.client, box.inbox, box.state)
    assert sync.sync(GROUP)["skipped"] == 2
    assert len(api.gets) == 3
    api.contents["b"] = api.contents["b"].replace(b"b", b"c")
    item["modify_time"] += 1
    assert sync.sync(GROUP)["downloaded"] == 1
    assert target.read_bytes() == api.contents["b"]
    api.contents["b"] += b"!"
    item["file_size"] += 1
    add_file(api, "c", "[示例]大学英语习题.md")
    assert sync.sync(GROUP)["downloaded"] == 2
    assert target.read_bytes() == api.contents["b"]
    bid = box.scan()
    box.approve(bid)
    box.publish(bid)
    assert len(box.materials()) == 3
    before = box.snapshot()
    api.listings["second"]["files"].clear()
    with caplog.at_level("INFO"):
        assert sync.sync(GROUP)["removed"] == 1
        assert sync.sync(GROUP)["removed"] == 0
    assert "保留本地与公开副本" in caplog.text
    assert read_json(sync.state_path)[f"{GROUP}:b"]["removed_at"]
    assert {p: v for p, v in box.snapshot().items() if p != "private/qq_sync_state.json"} == {
        p: v for p, v in before.items() if p != "private/qq_sync_state.json"
    }


def test_partial_listing_depth_and_bad_sizes_preserve_prior_files(api, box):
    entry = add_file(api, "a", "[示例]笔记.md")
    sync = QQGroupFileCollector(api.client, box.inbox, box.state, max_depth=0, download_retries=1)
    sync.sync(GROUP)
    before = box.snapshot()
    for invalid in (b"x", b"x" * 100):
        api.contents["a"] = invalid
        entry["modify_time"] += 1
        with pytest.raises(OneBotError, match="大小"):
            sync.sync(GROUP)
        assert box.snapshot() == before
    api.listings["root"] = {"files": [], "folders": [], "has_more": True}
    with pytest.raises(OneBotError, match="清单不完整"):
        sync.sync(GROUP)
    del api.listings["root"]["has_more"]
    add_folder(api, "root", "first", "目录")
    with pytest.raises(OneBotError, match="深度"):
        sync.sync(GROUP)
    assert box.snapshot() == before


def test_large_directory_no_truncation_and_collision_isolation(api, box):
    manual = box.add("[示例]笔记.md")
    old = manual.read_bytes()
    add_file(api, "first", manual.name)
    for i in range(125):
        add_file(api, str(i), f"[示例]笔记-{i}.md")
    add_folder(api, "root", "folder", "../../危险")
    add_file(api, "weird", r"..\../[示例]笔记.md", "folder")
    sync = QQGroupFileCollector(api.client, box.inbox, box.state)
    assert sync.sync(GROUP)["downloaded"] == 127
    assert manual.read_bytes() == old
    assert sync.sync(GROUP)["skipped"] == 127
    for row in read_json(sync.state_path).values():
        target = box.inbox / row["local_filename"]
        assert target.resolve().is_relative_to(box.inbox.resolve())
        assert target.read_bytes() == api.contents[row["file_id"]]


def test_symlink_and_local_edits_never_overwritten(api, box):
    add_file(api, "new", "[示例]笔记.md")
    sync = QQGroupFileCollector(api.client, box.inbox, box.state)
    sync.sync(GROUP)
    path = box.add("[示例]笔记.md", "[示例] 手动更改")
    with pytest.raises(ValueError, match="本地改动"):
        sync.sync(GROUP)
    path.unlink()
    path.symlink_to(box.readme)
    with pytest.raises(ValueError, match="路径不安全"):
        sync.sync(GROUP)


def test_private_report_filters_reapproval_publish_and_replay(api, box):
    box.add("[示例]高数笔记.md")
    box.add("[示例]线代总结.md", "[示例]矩阵")
    with ZipFile(box.inbox / "[示例]高数习题.zip", "w") as archive:
        archive.writestr("[示例]习题.md", "[示例]")
    bid = box.scan()
    ops = bridge(box, api)
    report = ops.notify_batch(bid)
    assert api.messages == [{"user_id": ADMIN, "message": report, "auto_escape": True}]
    for phrase in (
        bid,
        "新增 3",
        "重复 0",
        "版本更新 0",
        "待人工判断 0",
        "高等数学",
        "拟上传 3",
        "字节",
        "确认发布",
    ):
        assert phrase in report
    details = ops.handle_event(event([{"type": "text", "data": {"text": "查看详细清单"}}], 1))
    for phrase in ("[示例]高数笔记.md", "calculus", "课程笔记", "置信度", "状态", "new"):
        assert phrase in details
    for mid, command in enumerate(["压缩包暂时不要上传", "先只更新高数资料"], 2):
        box.approve(bid)
        response = ops.handle_event(event(command, mid))
        assert "重新确认" in response and bid in response and f"拟上传 {4 - mid}" in response
        assert box.batch(bid)["status"] == "pending_review"
        assert "approval" not in box.batch(bid)
        assert not box.public.exists()
    assert [i["relative"] for i in box.items(bid) if not i["excluded"]] == ["[示例]高数笔记.md"]
    confirm = event("好的，发布吧", 4)
    assert "发布成功" in ops.handle_event(confirm)
    assert box.batch(bid)["status"] == "published"
    assert len(box.materials()) == 1 and box.materials()[0]["courses"] == ["calculus"]
    before = box.snapshot()
    assert "重复消息" in bridge(box, api).handle_event(confirm)
    assert before == box.snapshot()
    assert "不会重复执行" in ops.handle_event(event("好的，发布吧", 5))
    assert "不会重复执行" in ops.handle_event(event(f"{bid} 确认发布", 6))
    assert sum(e["event"] == "publish" for e in box.batch(bid)["log"]) == 1
    assert all(m["user_id"] == ADMIN for m in api.messages)
    box.add("[示例]大物笔记.md", "[示例]物理")
    box.capsys.readouterr()  # Discard the previous publisher output before parsing the new ID.
    next_bid = box.scan()
    ops.notify_batch(next_bid)
    assert "重复消息" in ops.handle_event(confirm)
    assert box.batch(next_bid)["status"] == "pending_review"


def test_reject_spoofed_or_nonprivate_commands(api, box, caplog):
    box.add("[示例]高数笔记.md")
    bid = box.scan()
    ops = bridge(box, api)
    for attempt in (
        event("确认发布", 1, OTHER),
        event("取消此次更新", 2, ADMIN, "group"),
        {**event("确认发布", 3), "sender": {"user_id": OTHER}},
        {**event("确认发布", 4), "post_type": "message_sent"},
        {**event("确认发布", 5), "group_id": GROUP},
    ):
        with pytest.raises(PermissionError):
            ops.handle_event(attempt)
    audit = (box.state / "qq_security.jsonl").read_text()
    assert audit.count("denied") == 5 and "确认发布" not in audit
    assert "拒绝" in caplog.text and not api.messages
    for mid, text in enumerate(
        ["不要确认发布", "确认发布？", "取消此次更新，确认发布", f"{bid} 确认发布 {bid}"], 6
    ):
        assert "无法识别" in ops.handle_event(event(text, mid))
    assert box.batch(bid)["status"] == "pending_review"
    assert not box.public.exists()


def test_multiple_batches_require_id_and_cancel(api, box):
    box.add("[示例]高数笔记.md")
    first = box.scan()
    box.add("[示例]线代课件.md", "[示例]矩阵")
    second = box.scan()
    ops = bridge(box, api)
    ops.notify_batch(first)
    ops.notify_batch(second)
    reply = ops.handle_event(event("确认发布", 1))
    assert "请指定批次号" in reply and first in reply and second in reply
    assert not box.public.exists()
    assert "已取消" in ops.handle_event(event(f"取消此次更新 {second}", 2))
    assert box.batch(second)["status"] == "cancelled"
    assert "发布成功" in ops.handle_event(event(f"{first} 确认发布", 3))
    assert len(box.materials()) == 1


def test_changed_or_unsent_report_needs_fresh_confirmation(api, box):
    box.add("[示例]高数笔记.md")
    box.add("[示例]线代课件.md", "[示例]矩阵")
    bid = box.scan()
    ops = bridge(box, api)
    assert "重新确认" in ops.handle_event(event("确认发布", 1))
    box.run("batch", "modify", bid, "--only-course", "calculus")
    assert "重新确认" in ops.handle_event(event("确认发布", 2))
    assert box.batch(bid)["status"] == "pending_review" and not box.public.exists()
    assert "发布成功" in ops.handle_event(event("确认发布", 3))


def test_notification_fallback(api, box):
    class Backup:
        def __init__(self):
            self.messages = []

        def send(self, text):
            self.messages.append(text)

    backup = Backup()
    notifier = FallbackNotifier(QQPrivateNotifier(api.client, ADMIN), backup)
    ops = bridge(box, api, notifier)
    box.add("[示例]高数笔记.md")
    bid = box.scan()
    api.failures = [{"status": "failed", "retcode": 1}]
    report = ops.notify_batch(bid)
    assert backup.messages == [report] and bid in report
    assert api.calls["send_private_msg"] == 1
    ops.notify_batch(bid)
    assert len(api.messages) == 1 and len(backup.messages) == 1


def test_hermes_daily_script_requires_both_flags_and_never_publishes(api, tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[2] / "integrations/hermes/daily_scan.py"
    script = tmp_path / "integrations/hermes/daily_scan.py"
    script.parent.mkdir(parents=True)
    shutil.copyfile(source, script)
    main = runpy.run_path(str(script))["main"]
    monkeypatch.setenv("ONEBOT_BASE_URL", api.url)
    monkeypatch.setenv("ONEBOT_TOKEN", api.token)
    monkeypatch.setenv("QQ_GROUP_ID", str(GROUP))
    monkeypatch.setenv("ADMIN_QQ_ID", str(ADMIN))
    monkeypatch.setenv("NJUPT_STORAGE_BACKEND", "local")
    add_file(api, "sample", "[示例]高数笔记.md")
    for schedule, sync in [("false", "false"), ("true", "false"), ("false", "true")]:
        monkeypatch.setenv("SCHEDULE_ENABLED", schedule)
        monkeypatch.setenv("QQ_SYNC_ENABLED", sync)
        main()
    data = tmp_path / "data"
    assert not api.calls and not data.exists()
    monkeypatch.setenv("SCHEDULE_ENABLED", "true")
    main()
    main()
    assert len(api.gets) == len(api.messages) == 1
    (path,) = (data / "private/batches").glob("batch-*.json")
    assert read_json(path)["status"] == "pending_review"
    assert path.stem in api.messages[0]["message"]
    assert not (data / "public").exists() and not (data / "storage").exists()


def test_notification_must_match_current_administrator(api, box):
    box.add("[示例]高数笔记.md")
    bid = box.scan()
    with pytest.raises(ValueError, match="管理员不一致"):
        bridge(box, api, QQPrivateNotifier(api.client, OTHER))
    bridge(box, api).notify_batch(bid)
    replacement = QQApprovalBridge(
        box.state,
        OTHER,
        QQPrivateNotifier(api.client, OTHER),
        readme=box.readme,
        changelog=box.changelog,
        storage_dir=box.storage,
    )
    assert "重新确认" in replacement.handle_event(event("确认发布", 1, OTHER))
    assert api.messages[-1]["user_id"] == OTHER
    assert box.batch(bid)["status"] == "pending_review" and not box.public.exists()
