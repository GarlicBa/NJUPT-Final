"""Exercise signed loopback events, a synthetic OneBot peer and isolated local releases."""

import hmac
import json
import os
import secrets
import shutil
import subprocess
import threading
from contextlib import contextmanager
from http.client import HTTPConnection

import pytest
from test_qq_hermes import ADMIN, GROUP, OTHER, add_file, add_folder, event
from test_qq_hermes import api as api  # noqa: PLC0414 - share the loopback pytest fixture

from njupt_final import cli
from njupt_final.files import ROOT, read_json
from njupt_final.models import NAMES, read_public
from njupt_final.pipeline import batch, publisher
from njupt_final.qq.approval_bridge import QQApprovalBridge, QQPrivateNotifier
from njupt_final.qq.collector import QQGroupFileCollector
from njupt_final.qq.webhook_server import OneBotWebhookServer


def make_bridge(box, api, push=False):
    return QQApprovalBridge(
        box.state,
        ADMIN,
        QQPrivateNotifier(api.client, ADMIN),
        readme=box.readme,
        changelog=box.changelog,
        public_dir=box.public,
        web_data_dir=box.root / "web/src/data",
        storage_dir=box.storage,
        repo_root=box.root,
        auto_git_push=push,
    )


@contextmanager
def running(box, api, *, push=False):
    bridge = make_bridge(box, api, push)
    collector = QQGroupFileCollector(api.client, box.inbox, box.state)
    with OneBotWebhookServer(
        bridge, collector=collector, group_id=GROUP, port=0, secret=secrets.token_hex()
    ) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def hook(box, api):
    with running(box, api) as server:
        yield server


def post(server, message, signature="valid", *, wait=True):
    body = (
        message if isinstance(message, bytes) else json.dumps(message, ensure_ascii=False).encode()
    )
    if signature == "valid":
        signature = "sha1=" + hmac.digest(server.secret, body, "sha1").hex()
    headers = {"X-Signature": signature} if signature is not None else {}
    conn = HTTPConnection(*server.server_address, timeout=3)
    try:
        conn.request("POST", "/", body, headers)
        status = conn.getresponse().status
        if wait:
            server.jobs.join()
        return status
    finally:
        conn.close()


@pytest.mark.parametrize("secret", ["", "  "])
def test_fail_closed(box, api, secret, monkeypatch):
    bridge = make_bridge(box, api)
    monkeypatch.setenv("ONEBOT_WEBHOOK_SECRET", secret)
    with pytest.raises(ValueError, match="SECRET"):
        OneBotWebhookServer(bridge, port=0)
    with pytest.raises(ValueError, match="回环"):
        OneBotWebhookServer(bridge, secret=secrets.token_hex(), host="0.0.0.0", port=0)


@pytest.mark.parametrize("signature", [None, "sha1=" + "0" * 40, "sha256=wrong", "sha1=x"])
def test_signature_before_json_and_private_audit(hook, api, box, signature, caplog):
    assert post(hook, b"private-text", signature) == 403
    audit = box.state / "qq_security.jsonl"
    assert audit.stat().st_mode & 0o077 == 0
    assert "signature" in json.loads(audit.read_text())["event"]
    for value in ("private-text", hook.secret.decode(), api.token):
        assert value not in audit.read_text() + caplog.text
    assert not api.calls and not (box.state / "qq_receipts").exists()


@pytest.mark.parametrize("body", [b"{", b"[]", b"null", event("帮助", None), event("状态", True)])
def test_invalid_signed_payload(hook, api, body):
    assert post(hook, body) == 400
    assert not api.calls


@pytest.mark.parametrize(
    "extra",
    [
        {"user_id": OTHER},
        {"message_type": "group"},
        {"group_id": GROUP},
        {"self_id": ADMIN},
        {"sender": {"user_id": OTHER}},
    ],
)
def test_ignore_unauthorized_without_claiming_id(hook, api, box, extra):
    assert post(hook, {**event("扫描群文件", 1), **extra}) == 200
    assert post(hook, {**event("帮助", 1), "post_type": "message_sent"}) == 200
    assert not api.calls
    audit = (box.state / "qq_security.jsonl").read_text()
    assert "denied" in audit and "扫描群文件" not in audit
    assert post(hook, event("状态", 1, str(ADMIN))) == 200
    assert len(api.messages) == 1


def test_status_and_cross_command_replay_after_restart(api, box):
    box.add("[示例]高数笔记.md")
    box.scan()
    with running(box, api) as server:
        assert server.server_address[0] == "127.0.0.1"
        for mid, text in enumerate(("帮助", "状态")):
            assert post(server, event([{"type": "text", "data": {"text": text}}], mid)) == 200
            reply = api.messages[-1]
            assert reply["user_id"] == ADMIN
            assert all(
                s in reply["message"] for s in ("待审批批次 1", "local", "扫描群文件", "确认发布")
            )
    with running(box, api) as server:
        assert post(server, event("取消此次更新", "0")) == 200
        assert post(server, event("扫描群文件", "1")) == 200
        assert len(server.bridge.pending()) == 1 and len(api.messages) == 2
        assert not api.calls["get_group_root_files"]


def test_pilot_filter_excludes_old_inbox_and_unvisited_records(hook, api, box):
    add_folder(api, "root", "other", "通原A")
    add_folder(api, "root", "pilot", "通原")
    add_folder(api, "pilot", "nested", "笔记")
    add_file(api, "a", "[示例]高数笔记.md")
    add_file(api, "b", "[示例]线代总结.md", "other")
    assert hook.collector.sync(GROUP)["downloaded"] == 2
    api.listings["root"]["files"].clear()
    api.listings["other"]["files"].clear()
    box.add("通原/[示例]手工导入.md")
    add_file(api, "c", "[示例]课堂笔记.md", "nested")
    add_file(api, "d", "[示例]大物笔记.md")
    api.calls.clear()
    assert post(hook, event("扫描群文件 通原", 1)) == 200
    assert api.calls["get_group_files_by_folder"] == 2
    assert api.calls["get_group_file_url"] == 1
    assert "审批清单" in api.messages[-1]["message"]
    (manifest,) = batch.batches(box.state)
    assert [i["relative"] for i in manifest["items"]] == ["通原/笔记/[示例]课堂笔记.md"]
    for mid, text in enumerate(("扫一下群文件 通原", "检查新资料 其他"), 2):
        assert post(hook, event(text, mid)) == 200
        assert "本次未发现新增或变更文件" in api.messages[-1]["message"]
    assert len(list(batch.batches(box.state))) == 1
    rows = read_json(hook.collector.state_path)
    assert len(rows) == 3 and all("removed_at" not in row for row in rows.values())
    assert hook.collector.sync(GROUP)["removed"] == 2


def test_http_never_waits_for_slow_job_and_worker_recovers(hook, api, monkeypatch, caplog):
    started, release = threading.Event(), threading.Event()

    def blocked(*args, **kwargs):
        started.set()
        release.wait(timeout=8)
        raise RuntimeError(api.token)

    monkeypatch.setattr(hook.collector, "sync", blocked)
    try:
        assert post(hook, event("扫一下群文件", 1), wait=False) == 200
        assert started.wait(timeout=2)
        assert post(hook, event("状态", 2), wait=False) == 200
        assert not api.messages
    finally:
        release.set()
    hook.jobs.join()
    assert len(api.messages) == 2 and "出错" in api.messages[0]["message"]
    assert "待审批" in api.messages[1]["message"]
    assert api.token not in str(api.messages) + caplog.text


@pytest.mark.parametrize("publish", ["确认发布", "好的，发布吧"])
def test_publication_preserves_website_and_rolls_back(hook, api, box, monkeypatch, publish):
    def forbidden(*args, **kwargs):
        pytest.fail("automatic push should be disabled")

    monkeypatch.setattr(subprocess, "run", forbidden)
    web = hook.bridge.web_data_dir
    shutil.copytree(ROOT / "web/src/data", web)
    before = {p.name: p.read_bytes() for p in web.glob("*.json")}
    old = read_public(web)
    add_file(api, "new", "[示例]高数笔记_上传者.md")
    add_file(api, "other", "[示例]线代总结.md")
    for mid, text in enumerate(
        ("检查新资料", "查看详细清单", "先只更新高数资料", "压缩包暂时不要上传")
    ):
        assert post(hook, event(text, mid)) == 200
    assert "详细清单" in api.messages[1]["message"]
    assert "拟上传 1" in api.messages[-1]["message"]
    (manifest,) = batch.batches(box.state)
    assert not box.public.exists()
    assert post(hook, event(publish, 10)) == 200
    assert (
        "发布成功" in api.messages[-1]["message"]
        and "未启用自动推送" in api.messages[-1]["message"]
    )
    assert box.batch(manifest["id"])["status"] == "published"
    assert len(read_public(web)["materials"]) == len(old["materials"]) + 1
    for name in NAMES:
        path = web / f"{name}.json"
        assert path.read_bytes() == (box.public / path.name).read_bytes()
        assert all(
            t not in path.read_text()
            for t in ("上传者", str(box.root), api.token, "local_filename")
        )
    snapshot = box.snapshot()
    assert post(hook, event(publish, 10)) == 200
    assert box.snapshot() == snapshot and len(api.messages) == 5
    publisher.rollback(box.state, box.batch(manifest["id"]))
    assert {p.name: p.read_bytes() for p in web.glob("*.json")} == before
    assert not list(box.public.glob("*.json"))


def test_failed_web_sync_restores_local_transaction(hook, api, box, monkeypatch):
    add_file(api, "new", "[示例]高数笔记.md")
    post(hook, event("扫描群文件", 1))
    original = publisher.atomic_write

    def fail(path, data):
        if path == hook.bridge.web_data_dir / "materials.json":
            raise OSError("simulated storage failure")
        original(path, data)

    monkeypatch.setattr(publisher, "atomic_write", fail)
    post(hook, event("确认发布", 2))
    (manifest,) = batch.batches(box.state)
    assert manifest["status"] == "approved"
    assert not list(box.public.glob("*.json")) and not list(hook.bridge.web_data_dir.glob("*.json"))
    assert "出错" in api.messages[-1]["message"]
    post(hook, event("取消此次更新", 3))
    assert box.batch(manifest["id"])["status"] == "cancelled"


@pytest.mark.parametrize("failure", [None, "commit", "push", "branch", "ahead", "staged"])
def test_git_whitelist_and_post_publish_failures(api, box, monkeypatch, failure):
    box.public = box.root / "data/public"
    box.public.mkdir(parents=True)
    (box.public / "unrelated.json").write_text("{}")
    calls = []

    def git(args, **kwargs):
        assert args[0] == "git" and kwargs["cwd"] == box.root and kwargs["check"]
        calls.append(args)
        stdout = b""
        if args[1] == "branch":
            stdout = b"feature" if failure == "branch" else b"main"
        elif args[1] == "rev-parse":
            stdout = b"new" if failure == "ahead" and args[2] == "HEAD" else b"old"
        elif args[1] == "diff" and failure == "staged":
            stdout = b"README.md"
        elif args[1] == failure:
            raise subprocess.CalledProcessError(1, args, stderr=api.token)
        return subprocess.CompletedProcess(args, 0, stdout=stdout)

    monkeypatch.setattr(subprocess, "run", git)
    with running(box, api, push=True) as server:
        add_file(api, "new", "[示例]高数笔记.md")
        post(server, event("扫描群文件", 1))
        assert not calls
        post(server, event("确认发布", 2))
        (manifest,) = batch.batches(box.state)
        assert manifest["status"] == "published" and len(box.materials()) == 1
        assert read_public(server.bridge.web_data_dir) == read_public(box.public)
        reply = api.messages[-1]["message"]
        assert "发布成功" in reply and api.token not in reply
        assert ("自动推送失败" if failure else "已推送至 origin/main") in reply
        actions = [args[1] for args in calls]
        if failure in {"branch", "ahead", "staged"}:
            assert not {"add", "commit", "push"}.intersection(actions)
            return
        paths = {
            "README.md",
            "CHANGELOG.md",
            *(
                f"{folder}/{name}.json"
                for folder in ("data/public", "web/src/data")
                for name in NAMES
            ),
        }
        for action in ("add", "commit"):
            args = calls[actions.index(action)]
            assert set(args[args.index("--") + 1 :]) == paths
        assert "--only" in calls[actions.index("commit")]
        if failure == "commit":
            assert "push" not in actions
        else:
            assert calls[-1] == ["git", "push", "origin", "main"]
        previous = calls.copy()
        post(server, event("确认发布", 2))
        post(server, event("确认发布", 3))
        assert calls == previous


@pytest.mark.parametrize("flags", [[], ["--port", "0"]])
def test_serve_cli_dotenv_and_process_precedence(box, api, monkeypatch, flags):
    # dotenv loads into the process. Use an isolated environment for this invocation.
    monkeypatch.setattr(os, "environ", {"ADMIN_QQ_ID": str(ADMIN)})
    secret = secrets.token_hex()
    (box.root / ".env").write_text(
        f"ONEBOT_BASE_URL={api.url}\nONEBOT_TOKEN={api.token}\n"
        f"ADMIN_QQ_ID={OTHER}\nONEBOT_WEBHOOK_SECRET='{secret}'\n"
        "ONEBOT_WEBHOOK_PORT=0\nQQ_COLLECTOR_ENABLED=true\n"
        f"QQ_GROUP_ID={GROUP}\nAUTO_GIT_PUSH=false\n"
    )
    if flags:
        monkeypatch.setenv("ONEBOT_WEBHOOK_PORT", "invalid")
    seen = []

    def inspect(server):
        seen.append(server)
        assert server.bridge.admin_qq_id == ADMIN and server.secret == secret.encode()
        assert server.group_id == GROUP and server.collector.inbox == box.root / "data/inbox"
        assert server.bridge.public == box.root / "data/public"
        assert server.bridge.web_data_dir == box.root / "web/src/data"
        assert server.bridge.push_root is None
        assert server.server_address[0] == "127.0.0.1" and server.server_port > 0

    monkeypatch.setattr(OneBotWebhookServer, "serve_forever", inspect)
    assert cli.main(["qq-serve", "--repo-root", str(box.root), *flags]) == 0
    assert len(seen) == 1 and not seen[0].worker.is_alive()


def test_serve_cli_rejects_implicit_push_and_missing_secret(box, api, monkeypatch, capsys):
    monkeypatch.setattr(cli, "ROOT", box.root)
    monkeypatch.setattr(
        os,
        "environ",
        {
            "ONEBOT_BASE_URL": api.url,
            "ONEBOT_TOKEN": api.token,
            "ADMIN_QQ_ID": str(ADMIN),
            "AUTO_GIT_PUSH": "true",
        },
    )
    assert cli.main(["qq-serve", "--port", "0"]) == 1
    assert "显式指定仓库" in capsys.readouterr().err
    monkeypatch.setenv("AUTO_GIT_PUSH", "false")
    assert cli.main(["qq-serve", "--port", "0"]) == 1
    assert "ONEBOT_WEBHOOK_SECRET" in capsys.readouterr().err


def test_disabled_collection_still_allows_status(box, api):
    with OneBotWebhookServer(make_bridge(box, api), secret=secrets.token_hex(), port=0) as server:
        server.jobs.put(event("扫描群文件", 1))
        server.jobs.put(event("帮助", 2))
    assert not api.calls["get_group_root_files"]
    assert "采集未开启" in api.messages[0]["message"]
    assert "待审批" in api.messages[1]["message"]


def test_git_commit_leaves_unrelated_staged_work_untouched(tmp_path, monkeypatch):
    """Run actual local Git plumbing in a disposable repo, with no configured remote."""
    from njupt_final.qq.deploy import push_public

    run = subprocess.run
    monkeypatch.setattr(
        os,
        "environ",
        {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
    )

    def local(*args):
        return run(["git", *args], cwd=tmp_path, check=True, capture_output=True).stdout

    local("init", "-b", "main")
    local("config", "user.name", "Offline Test")
    local("config", "user.email", "offline@example.invalid")
    (tmp_path / "README.md").write_text("[示例]")
    local("add", "README.md")
    local("commit", "-m", "initial")
    local("update-ref", "refs/remotes/origin/main", "HEAD")
    (tmp_path / "private.txt").write_text("[示例] staged")
    local("add", "private.txt")
    paths = {"README.md", "CHANGELOG.md"}
    for folder in ("data/public", "web/src/data"):
        paths.update(f"{folder}/{name}.json" for name in NAMES)
    for name in paths:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}" if name.endswith("aliases.json") else "[]")
    pushed = []

    def offline(args, **kwargs):
        if args[1] == "push":
            pushed.append(args)
            return subprocess.CompletedProcess(args, 0, stdout=b"")
        assert args[1] in {"branch", "rev-parse", "diff", "add", "commit"}
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", offline)
    push_public(tmp_path.resolve(), "batch-example")
    assert pushed == [["git", "push", "origin", "main"]]
    assert set(local("diff", "--name-only", "HEAD^", "HEAD").decode().splitlines()) == paths
    assert local("diff", "--cached", "--name-only") == b"private.txt\n"
