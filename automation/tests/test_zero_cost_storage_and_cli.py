"""All remote calls use in-memory HTTP responses and synthetic credentials."""

import hashlib
import io
import json
import os
import socket
import urllib.request
from base64 import b64decode
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.parse import quote

import pytest

from njupt_final import probe
from njupt_final.cli import main
from njupt_final.files import read_json, sha256
from njupt_final.storage import (
    CloudflareR2Storage,
    GitHubReleasesStorage,
    HuggingFaceDatasetStorage,
    LocalFileStorage,
    MirrorStorage,
    _http,
    create_storage_from_env,
)

KEY = "materials/高数/[示例] 复习#1.pdf"
REPO = "example/materials"
DATA = b"[sample] " * 100
SHA = hashlib.sha256(DATA).hexdigest()
REMOTE = [GitHubReleasesStorage, HuggingFaceDatasetStorage]


def response(body=b"", status=200, **headers):
    stream = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    stream.status = status
    stream.headers = headers
    return stream


def missing():
    return HTTPError("https://example.org", 404, "missing", {}, io.BytesIO())


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("R2_", "GITHUB_", "HF_", "MIRROR_", "ONEBOT_", "QQ_", "NJUPT_")):
            monkeypatch.delenv(name)
    monkeypatch.delenv("ADMIN_QQ_ID", raising=False)
    monkeypatch.setenv("GITHUB_REPO", REPO)
    monkeypatch.setenv("HF_DATASET_REPO", REPO)
    monkeypatch.setattr(socket, "getaddrinfo", Mock(side_effect=AssertionError("unexpected DNS")))
    monkeypatch.setattr(_http, "urlopen", Mock(side_effect=AssertionError("unexpected HTTP")))
    monkeypatch.setattr(_http.time, "sleep", Mock())


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "[示例]材料.pdf"
    path.write_bytes(DATA)
    return path


@pytest.mark.parametrize("cls", REMOTE)
def test_preview_and_no_credentials(cls, sample, monkeypatch):
    store = cls(dry_run=True)
    assert not store.exists(KEY)
    store.put_file(sample, KEY, SHA)
    assert store.exists(KEY) and store.verify(KEY, SHA)
    assert not store.verify(KEY, "0" * 64)
    sample.write_bytes(b"other")
    with pytest.raises(ValueError, match="拒绝覆盖"):
        store.put_file(sample, KEY, sha256(sample))
    store.delete(KEY)
    assert not store.exists(KEY)
    real = cls()
    with pytest.raises(ValueError, match=cls.token_name):
        real.put_file(sample, KEY, SHA)
    with pytest.raises(ValueError, match=cls.token_name):
        real.delete(KEY)
    monkeypatch.setenv(cls.token_name, "mock-token")
    with pytest.raises(ValueError, match="SHA-256"):
        real.put_file(sample, KEY, SHA)
    _http.urlopen.assert_not_called()


@pytest.mark.parametrize("cls", REMOTE)
@pytest.mark.parametrize(
    "key",
    [
        "secret",
        "staging/x",
        "private/x",
        "materials/../x",
        "materials/a%2fx",
        "materials//x",
        "materials/\\x",
    ],
)
def test_public_prefix_before_io(cls, key, sample):
    store = cls()
    for method, args in [
        (store.put_file, (sample, key, SHA)),
        (store.delete, (key,)),
        (store.exists, (key,)),
        (store.verify, (key, SHA)),
        (store.public_url, (key,)),
    ]:
        with pytest.raises(ValueError, match="materials/"):
            method(*args)
    _http.urlopen.assert_not_called()


@pytest.mark.parametrize("cls", REMOTE)
def test_origin_only_anonymous_reads_and_retry(cls, monkeypatch):
    monkeypatch.setenv("GITHUB_MIRROR_PREFIX", "https://mirror.example.org/")
    monkeypatch.setenv("HF_PUBLIC_BASE_URL", "https://mirror.example.org")
    opener = Mock(
        side_effect=[
            missing(),
            response(),
            missing(),
            TimeoutError(),
            response(DATA),
            response(b"wrong"),
            response(status=403),
        ]
    )
    store = cls(opener=opener)
    assert not store.exists(KEY) and store.exists(KEY)
    assert not store.verify(KEY, SHA)
    assert store.verify(KEY, SHA) and not store.verify(KEY, SHA)
    with pytest.raises(OSError, match="403"):
        store.exists(KEY)
    assert opener.call_count == 7
    for call in opener.call_args_list:
        req = call.args[0]
        assert req.get_header("Authorization") is None
        assert req.host in {"github.com", "huggingface.co"}
    _http.time.sleep.assert_called_once_with(0.1)


@pytest.mark.parametrize("name", ["GITHUB_MIRROR_PREFIX", "HF_API_BASE_URL", "HF_PUBLIC_BASE_URL"])
@pytest.mark.parametrize("url", ["http://mirror.test", "https://x:y@mirror.test", "https://m/?k=s"])
def test_unsafe_endpoints(name, url, monkeypatch):
    monkeypatch.setenv(name, url)
    with pytest.raises(ValueError, match=name):
        (GitHubReleasesStorage if name.startswith("GITHUB") else HuggingFaceDatasetStorage)()


def test_github_asset_mapping_retry_and_paginated_delete(monkeypatch, sample):
    monkeypatch.setenv("GITHUB_TOKEN", "mock-token")
    monkeypatch.setenv("GITHUB_RELEASE_TAG", "v2")
    asset = "materials-" + hashlib.sha256(KEY.encode()).hexdigest() + ".pdf"
    api = f"https://api.github.com/repos/{REPO}/releases"
    attempts = []

    def open_request(req, timeout):
        assert req.get_header("Authorization") == "Bearer mock-token"
        assert "Authorization" not in req.headers  # stripped on redirects
        if req.full_url == f"{api}/tags/v2":
            return response({"id": 73})
        if req.get_method() == "POST":
            assert (
                req.full_url
                == f"https://uploads.github.com/repos/{REPO}/releases/73/assets?name={asset}"
            )
            assert int(req.get_header("Content-length")) == len(DATA)
            attempts.append(req.data.read())
            return response(status=503 if len(attempts) == 1 else 201)
        if req.full_url == f"{api}/73/assets?per_page=100&page=1":
            return response([{"name": "unrelated"}] * 100)
        if req.full_url == f"{api}/73/assets?per_page=100&page=2":
            return response([{"name": asset, "id": 19}])
        assert req.get_method() == "DELETE" and req.full_url == f"{api}/assets/19"
        return response(status=204)

    opener = Mock(side_effect=open_request)
    store = GitHubReleasesStorage(opener=opener)
    origin = f"https://github.com/{REPO}/releases/download/v2/{asset}"
    assert store.public_url(KEY) == origin
    assert store.public_url(KEY.replace("1", "2")) != origin
    monkeypatch.setenv("GITHUB_MIRROR_PREFIX", "https://mirror.test/proxy/")
    assert store.public_url(KEY) == "https://mirror.test/proxy/" + origin
    store.put_file(sample, KEY, SHA)
    assert attempts == [DATA, DATA]
    store.delete(KEY)
    assert opener.call_count == 6
    monkeypatch.delenv("GITHUB_MIRROR_PREFIX")
    assert store.public_url(KEY) == origin


def test_hf_regular_create_delete_and_conflict(monkeypatch, sample):
    monkeypatch.setenv("HF_TOKEN", "mock-token")
    monkeypatch.setenv("HF_API_BASE_URL", "https://hub.example.org/")
    opener = Mock(
        side_effect=[
            response({"sha": "abc"}),
            missing(),
            response({"files": [{"path": KEY, "uploadMode": "regular"}]}),
            response(status=409),
            response({"sha": "def"}),
            response(),
            response({"sha": "def"}),
            response(),
            response(),
            response({"sha": "ghi"}),
            missing(),
        ]
    )
    store = HuggingFaceDatasetStorage(opener=opener)
    suffix = f"/datasets/{REPO}/resolve/main/{quote(KEY)}"
    assert store.public_url(KEY) == "https://hf-mirror.com" + suffix
    monkeypatch.setenv("HF_PUBLIC_BASE_URL", "https://downloads.test")
    assert store.public_url(KEY) == "https://downloads.test" + suffix
    with pytest.raises(OSError, match="409"):
        store.put_file(sample, KEY, SHA)
    with pytest.raises(ValueError, match="拒绝覆盖"):
        store.put_file(sample, KEY, SHA)
    store.delete(KEY)
    store.delete(KEY)
    reqs = [call.args[0] for call in opener.call_args_list]
    assert all(req.host == "hub.example.org" for req in reqs)
    assert reqs[0].full_url.endswith(f"/api/datasets/{REPO}/revision/main")
    assert reqs[1].full_url.endswith("/resolve/abc/" + quote(KEY))
    assert reqs[2].full_url.endswith("/preupload/main")
    assert b64decode(json.loads(reqs[2].data)["files"][0]["sample"]) == DATA[:512]
    assert reqs[3].get_header("Content-type") == "application/x-ndjson"
    assert reqs[3].get_header("Authorization") == "Bearer mock-token"
    header, op = map(json.loads, reqs[3].data.splitlines())
    assert header["value"]["parentCommit"] == "abc"
    assert op["key"] == "file" and b64decode(op["value"]["content"]) == DATA
    header, op = map(json.loads, reqs[8].data.splitlines())
    assert header["value"]["parentCommit"] == "def"
    assert op == {"key": "deletedFile", "value": {"path": KEY}}
    assert len(reqs) == 11


@pytest.mark.parametrize("multipart", [False, True])
def test_hf_lfs_signed_upload_and_verify(monkeypatch, sample, multipart):
    monkeypatch.setenv("HF_TOKEN", "mock-token")
    obj = {"size": len(DATA), "oid": SHA}
    upload = {"href": "https://upload.test/signed?signature=sample"}
    if multipart:
        upload["header"] = {
            "chunk_size": "500",
            "1": "https://upload.test/1",
            "2": "https://upload.test/2",
        }
    actions = {"upload": upload, "verify": {"href": "https://huggingface.co/verify"}}
    parts = []

    def open_request(req, timeout):
        if req.host == "upload.test":
            assert req.get_header("Authorization") is None
            if req.get_method() == "PUT":
                parts.append(req.data if multipart else req.data.read())
                return response(ETag="part" + str(len(parts)))
            assert json.loads(req.data)["parts"] == [
                {"partNumber": 1, "etag": "part1"},
                {"partNumber": 2, "etag": "part2"},
            ]
            return response()
        if req.get_method() == "HEAD":
            raise missing()
        assert req.get_header("Authorization") == "Bearer mock-token"
        if req.full_url.endswith("/revision/main"):
            return response({"sha": "abc"})
        if req.full_url.endswith("/preupload/main"):
            return response({"files": [{"path": KEY, "uploadMode": "lfs"}]})
        if req.full_url.endswith(f"/datasets/{REPO}.git/info/lfs/objects/batch"):
            assert json.loads(req.data)["objects"] == [obj]
            return response({"objects": [{**obj, "actions": actions}]})
        if req.full_url.endswith("/verify"):
            assert json.loads(req.data) == obj
            return response()
        assert req.full_url.endswith("/commit/main")
        assert json.loads(req.data.splitlines()[1]) == {
            "key": "lfsFile",
            "value": {"path": KEY, "algo": "sha256", **obj},
        }
        return response()

    opener = Mock(side_effect=open_request)
    HuggingFaceDatasetStorage(opener=opener).put_file(sample, KEY, SHA)
    assert b"".join(parts) == DATA
    assert opener.call_count == (9 if multipart else 7)


@pytest.mark.parametrize(
    "kind,cls",
    [
        ("local", LocalFileStorage),
        ("r2", CloudflareR2Storage),
        ("github-releases", GitHubReleasesStorage),
        ("hf-dataset", HuggingFaceDatasetStorage),
    ],
)
def test_factory_and_failover(kind, cls, monkeypatch, tmp_path):
    monkeypatch.setenv("NJUPT_STORAGE_BACKEND", kind)
    assert isinstance(create_storage_from_env(dry_run=True), cls)
    monkeypatch.setenv("MIRROR_PUBLIC_BASE_URL", "https://mirror.test")
    store = create_storage_from_env(storage_dir=tmp_path, dry_run=True)
    assert isinstance(store, MirrorStorage) and isinstance(store.primary, cls)
    key = "materials/test/sample.pdf"
    assert store.public_url(key) == store.primary.public_url(key)
    store.set_health(primary=False, mirror=True)
    assert store.public_url(key) == f"https://mirror.test/{key}"
    with pytest.raises(ValueError, match="未知存储后端"):
        create_storage_from_env("other")


@pytest.mark.parametrize("kind", ["github-releases", "hf-dataset"])
def test_publish_and_rollback_target_pinned(kind, box, monkeypatch):
    path = box.add("[示例]线代笔记.md")
    bid = box.scan()
    box.approve(bid)
    before = box.snapshot()
    options = ("--storage-backend", kind)
    assert "dry-run" in box.publish(bid, *options, "--dry-run")
    assert box.snapshot() == before
    _http.urlopen.assert_not_called()
    key = f"materials/linear-algebra/{sha256(path)}.md"
    store = create_storage_from_env(kind)
    url = store.public_url(key)
    monkeypatch.setenv(store.token_name, "mock-write-secret")
    if kind == "github-releases":
        setting = "GITHUB_REPO"
        responses = [
            missing(),
            response({"id": 5}),
            response(status=201),
            response(path.read_bytes()),
            response({"id": 5}),
            response([{"name": url.split("/")[-1], "id": 9}]),
            response(status=204),
        ]
    else:
        setting = "HF_DATASET_REPO"
        responses = [
            missing(),
            response({"sha": "abc"}),
            missing(),
            response({"files": [{"path": key, "uploadMode": "regular"}]}),
            response(),
            response(path.read_bytes()),
            response({"sha": "def"}),
            response(),
            response(),
        ]
    opener = Mock(side_effect=responses)
    monkeypatch.setattr(_http, "urlopen", opener)
    assert "发布成功" in box.publish(bid, *options)
    assert os.environ["NJUPT_STORAGE_BACKEND"] == "local"
    assert box.materials()[0]["downloadPath"] == url
    assert all(b"mock-write-secret" not in (v or b"") for v in box.snapshot().values())
    monkeypatch.setenv(setting, "example/other")
    assert "原备份不符" in box.run("rollback", bid, ok=False)
    assert box.materials()
    monkeypatch.setenv(setting, REPO)
    assert "回滚成功" in box.run("rollback", bid)
    assert not list(box.public.glob("*.json"))
    assert opener.call_count == len(responses)


def test_probe_cli_multiple_urls_and_failure(monkeypatch, capsys):
    monkeypatch.setattr(socket, "getaddrinfo", Mock(return_value=[]))
    opener = Mock(
        side_effect=[
            response(DATA),
            response(DATA[1:2], 206, **{"Content-Range": f"bytes 1-1/{len(DATA)}"}),
            response(b"bad"),
        ]
    )
    monkeypatch.setattr(probe, "urlopen", opener)
    args = ["probe-download", "--expected-sha256", SHA, "--url", "https://a.test"]
    assert main([*args, "--url", "https://b.test"]) == 1
    out = capsys.readouterr().out
    assert all(x in out for x in ("TTFB", "KB/s", "断点续传 是", "SHA-256 校验 是", "不匹配"))
    assert out.index("a.test") < out.index("b.test")
    opener.side_effect = [response(DATA), response(status=200)]
    assert main(args) == 0


@pytest.fixture
def onebot(monkeypatch):
    monkeypatch.setenv("ONEBOT_BASE_URL", "http://localhost:9999")
    monkeypatch.setenv("ONEBOT_TOKEN", "mock-bot-token")
    monkeypatch.setenv("ADMIN_QQ_ID", "1")
    messages = []

    def open_request(req, timeout):
        assert req.get_header("Authorization") == "Bearer mock-bot-token"
        args = json.loads(req.data)
        if req.full_url.endswith("/get_group_root_files"):
            assert args == {"group_id": 2}
            data = {"files": [], "folders": []}
        else:
            assert req.full_url.endswith("/send_private_msg")
            assert args["user_id"] == 1 and args["auto_escape"]
            messages.append(args["message"])
            data = {"message_id": len(messages)}
        return response({"status": "ok", "retcode": 0, "data": data})

    opener = Mock()
    opener.open.side_effect = open_request
    monkeypatch.setattr(urllib.request, "build_opener", Mock(return_value=opener))
    return messages


def test_sync_opt_in_only(box, onebot, monkeypatch):
    args = ("qq-sync", "--group-id", 2, "--inbox", box.inbox)
    monkeypatch.setenv("QQ_SYNC_ENABLED", "true")  # Hermes scheduler flag is distinct.
    assert "QQ_COLLECTOR_ENABLED=true" in box.run(*args, ok=False)
    urllib.request.build_opener.assert_not_called()
    assert not box.state.exists()
    monkeypatch.setenv("QQ_COLLECTOR_ENABLED", "true")
    assert "下载 0" in box.run(*args)
    assert read_json(box.state / "qq_sync_state.json") == {}


def test_qq_notify_and_reply_authorization_replay_and_publish(box, onebot):
    box.add("[示例]高数笔记.md")
    bid = box.scan()
    assert "已私聊发送" in box.run("qq-notify", bid)
    assert bid in onebot[0] and "拟上传 1" in onebot[0]
    assert "仅允许" in box.run("qq-reply", "--sender-qq", 3, "--text", "确认发布", ok=False)
    assert len(onebot) == 1 and box.batch(bid)["status"] == "pending_review"
    args = ("qq-reply", "--sender-qq", 1, "--text")
    assert "详细清单" in box.run(*args, "查看详细清单", "--message-id", 11)
    assert "重复消息" in box.run(*args, "确认发布", "--message-id", 11)
    assert not box.public.exists()
    target = box.root / "custom-public"
    assert "发布成功" in box.run(
        *args,
        f"{bid} 确认发布",
        "--public-dir",
        target,
        "--readme",
        box.readme,
        "--changelog",
        box.changelog,
        "--storage-dir",
        box.storage,
    )
    row = read_json(target / "materials.json")[0]
    assert sha256(box.storage / row["storageKey"]) == row["sha256"]
    assert "发布成功" in onebot[-1] and not box.public.exists()
    assert bid in box.changelog.read_text()
    box.run("rollback", bid)


def test_notify_failure_no_receipt_or_token_in_logs(box, onebot):
    box.add("[示例]计网笔记.md")
    bid = box.scan()
    urllib.request.build_opener.return_value.open.side_effect = TimeoutError("mock-bot-token")
    result = box.run("qq-notify", bid, ok=False)
    assert "OneBot" in result and "mock-bot-token" not in result
    assert not (box.state / "qq_reports").exists()


@pytest.mark.parametrize("cls", REMOTE)
def test_mirror_keeps_strict_namespace_and_retries_are_bounded(cls, sample):
    opener = Mock(side_effect=TimeoutError("sensitive-url"))
    store = MirrorStorage(cls(opener=opener, retries=1), "https://mirror.test")
    with pytest.raises(ValueError, match="materials/"):
        store.put_file(sample, "draft", SHA)
    opener.assert_not_called()
    with pytest.raises(OSError, match="连接失败") as exc:
        store.verify(KEY, SHA)
    assert "sensitive-url" not in str(exc.value)
    assert opener.call_count == 2


@pytest.mark.parametrize("kind", ["github-releases", "hf-dataset"])
def test_failed_verification_removes_only_new_object(box, monkeypatch, kind):
    path = box.add("[示例]线代笔记.md")
    bid = box.scan()
    box.approve(bid)
    before = box.readme.read_bytes()
    monkeypatch.setenv("NJUPT_STORAGE_BACKEND", kind)
    store = create_storage_from_env()
    monkeypatch.setenv(store.token_name, "mock-token")
    key = f"materials/linear-algebra/{sha256(path)}.md"
    if kind == "github-releases":
        asset = store.public_url(key).split("/")[-1]
        responses = [
            missing(),
            response({"id": 3}),
            response(status=201),
            response(b"corrupt"),
            response([{"name": "other", "id": 5}, {"name": asset, "id": 8}]),
            response(status=204),
        ]
    else:
        responses = [
            missing(),
            response({"sha": "abc"}),
            missing(),
            response({"files": [{"path": key, "uploadMode": "regular"}]}),
            response(),
            response(b"corrupt"),
            response({"sha": "def"}),
            response(),
            response(),
        ]
    opener = Mock(side_effect=responses)
    monkeypatch.setattr(_http, "urlopen", opener)
    assert "上传后 SHA-256 校验失败" in box.publish(bid, ok=False)
    assert box.batch(bid)["status"] == "approved"
    assert not box.public.exists() and box.readme.read_bytes() == before
    last = opener.call_args.args[0]
    if kind == "github-releases":
        assert last.get_method() == "DELETE" and last.full_url.endswith("/assets/8")
    else:
        assert json.loads(last.data.splitlines()[1]) == {
            "key": "deletedFile",
            "value": {"path": key},
        }
