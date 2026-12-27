"""No credentials, SDK, external DNS, or HTTP server required."""

import hashlib
import io
import json
import os
import socket
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.parse import quote

import pytest

from njupt_final import probe, storage
from njupt_final.files import sha256
from njupt_final.storage import CloudflareR2Storage, MirrorStorage

KEY = "materials/数学/复习 #1+2?.pdf"
PUBLIC = "https://dl.example.com"
MIRROR = "https://mirror.example.com"
DATA = b"sample" * 50000
DIGEST = hashlib.sha256(DATA).hexdigest()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("R2_", "MIRROR_")):
            monkeypatch.delenv(name)
    monkeypatch.setattr(socket, "getaddrinfo", Mock(return_value=[]))
    monkeypatch.setattr(probe, "urlopen", Mock(side_effect=AssertionError("unexpected HTTP")))


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("R2_BUCKET_NAME", "public-bucket")
    monkeypatch.setenv("R2_PRIVATE_BUCKET_NAME", "private-bucket")
    monkeypatch.setenv("R2_PUBLIC_BASE_URL", PUBLIC)
    monkeypatch.setenv("MIRROR_PUBLIC_BASE_URL", MIRROR + "/")
    return Mock()


def test_hot_switch_and_escaping(monkeypatch):
    store = CloudflareR2Storage(dry_run=True)
    assert store.public_url(KEY) == "/r2-preview/" + quote(KEY)
    monkeypatch.setenv("R2_PUBLIC_BASE_URL", "/files/")
    assert store.public_url(KEY) == "/files/" + quote(KEY)
    monkeypatch.setenv("R2_PUBLIC_BASE_URL", PUBLIC + "/archive%20one/")
    assert store.public_url(KEY) == PUBLIC + "/archive%20one/" + quote(KEY)
    monkeypatch.setenv("R2_PUBLIC_BASE_URL", MIRROR)
    assert store.public_url(KEY) == MIRROR + "/" + quote(KEY)


@pytest.mark.parametrize(
    "base",
    [
        "http://dl.example.com",
        "//dl.example.com",
        "/%2e%2e/secret",
        "https://user@dl.example.com",
        PUBLIC + "/%2e%2e",
        PUBLIC + "/%252f",
        PUBLIC + "#fragment",
        PUBLIC + "?query",
        PUBLIC + ":bad-port",
    ],
)
def test_bad_public_base_fails_before_upload(monkeypatch, base):
    monkeypatch.setenv("R2_PUBLIC_BASE_URL", base)
    with pytest.raises(ValueError, match="R2_PUBLIC_BASE_URL"):
        CloudflareR2Storage(dry_run=True)


def test_private_and_public_buckets_never_mix(configured, box, monkeypatch):
    private = CloudflareR2Storage(private=True, client=configured)
    public = CloudflareR2Storage(client=configured)
    path = box.add("[示例]笔记.txt")
    digest = sha256(path)
    private.put_file(path, "staging/draft.txt", digest)
    args = configured.put_object.call_args.kwargs
    assert (args["Bucket"], args["Key"]) == ("private-bucket", "staging/draft.txt")
    public.put_file(path, "legacy", digest)
    args = configured.put_object.call_args.kwargs
    assert (args["Bucket"], args["Key"]) == ("public-bucket", "materials/legacy")
    with pytest.raises(ValueError, match="私有"):
        private.public_url("staging/draft.txt")
    with pytest.raises(ValueError):
        private.put_file(path, KEY, digest)
    with pytest.raises(ValueError):
        MirrorStorage(private).public_url(KEY)
    monkeypatch.setenv("R2_PRIVATE_BUCKET_NAME", "public-bucket")
    with pytest.raises(ValueError, match="必须与公开桶"):
        CloudflareR2Storage(private=True, client=configured)


@pytest.mark.parametrize(
    "key",
    [
        "private/x",
        "staging/x",
        "other/x",
        "materials/",
        "materials/../x",
        "materials//x",
        "materials/%2e%2e/x",
        "materials/x%2fy",
        "materials/\\x",
        "materials/x\nx",
    ],
)
def test_illegal_keys_never_reach_sdk(configured, key, box):
    store = CloudflareR2Storage(client=configured)
    path = box.add("[示例]笔记.txt")
    for method, args in [
        (store.put_file, (path, key, sha256(path))),
        (store.verify, (key, "0" * 64)),
        (store.exists, (key,)),
        (store.delete, (key,)),
        (store.public_url, (key,)),
        (MirrorStorage(store).public_urls, (key,)),
    ]:
        with pytest.raises(ValueError):
            method(*args)
    assert configured.mock_calls == []


def test_dry_run_and_mirror_health(configured, box):
    store = CloudflareR2Storage(dry_run=True, client=configured)
    mirror = MirrorStorage(store)
    path = box.add("[示例]笔记.txt")
    digest = sha256(path)
    mirror.put_file(path, KEY, digest)
    assert mirror.exists(KEY) and mirror.verify(KEY, digest)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="原文件"):
        mirror.put_file(path, KEY, digest)
    with pytest.raises(ValueError, match="拒绝覆盖"):
        mirror.put_file(path, KEY, sha256(path))
    assert mirror.public_urls(KEY) == (PUBLIC + "/" + quote(KEY), MIRROR + "/" + quote(KEY))
    assert mirror.public_url(KEY).startswith(PUBLIC)
    mirror.set_health(primary=False, mirror=True)
    assert mirror.public_url(KEY).startswith(MIRROR)
    mirror.set_health(primary=True, mirror=True)
    assert mirror.public_url(KEY).startswith(PUBLIC)
    mirror.set_health(primary=False, mirror=False)
    with pytest.raises(ValueError, match="暂停发布"):
        mirror.public_url(KEY)
    mirror.delete(KEY)
    assert not store.exists(KEY) and configured.mock_calls == []


class S3Error(Exception):
    def __init__(self, code):
        self.response = {"ResponseMetadata": {"HTTPStatusCode": code}}


def test_retry_rewinds_and_checks_remote_bytes(configured, monkeypatch, tmp_path):
    path = tmp_path / "sample"
    path.write_bytes(DATA)
    sleeps = []
    monkeypatch.setattr(storage.time, "sleep", sleeps.append)
    store = CloudflareR2Storage(client=configured)

    def upload(**kwargs):
        assert kwargs["IfNoneMatch"] == "*" and kwargs["Body"].read() == DATA
        if configured.put_object.call_count < 3:
            raise S3Error(503)

    configured.put_object.side_effect = upload
    store.put_file(path, KEY, DIGEST)
    assert sleeps == [0.1, 0.2]
    body = SimpleNamespace(iter_chunks=lambda chunk_size: [b"corrupt"], close=Mock())
    configured.get_object.side_effect = [
        TimeoutError(),
        {"Body": body, "Metadata": {"sha256": DIGEST}},
        S3Error(404),
    ]
    assert not store.verify(KEY, DIGEST)
    body.close.assert_called_once()
    assert not store.verify(KEY, DIGEST)
    assert sleeps == [0.1, 0.2, 0.1]
    configured.put_object.side_effect = S3Error(412)
    with pytest.raises(ValueError, match="拒绝覆盖"):
        store.put_file(path, KEY, DIGEST)
    assert configured.put_object.call_count == 4


def test_retry_limit_and_permanent_failure(configured, monkeypatch):
    monkeypatch.setattr(storage.time, "sleep", Mock())
    store = CloudflareR2Storage(client=configured, retries=1)
    configured.head_object.side_effect = S3Error(403)
    with pytest.raises(S3Error):
        store.exists(KEY)
    assert configured.head_object.call_count == 1
    configured.delete_object.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        store.delete(KEY)
    assert configured.delete_object.call_count == 2


def response(data=DATA, status=200, **headers):
    stream = io.BytesIO(data)
    stream.headers = headers
    stream.status = status
    return stream


def test_stream_timing_range_and_hash(monkeypatch):
    times = iter([0, 0.002, 0.1, 0.105, 1.1])
    monkeypatch.setattr(probe, "perf_counter", lambda: next(times))
    full = response(**{"Accept-Ranges": "bytes", "Content-Length": str(len(DATA))})
    partial = response(DATA[1:2], 206, **{"Content-Range": f"bytes 1-1/{len(DATA)}"})
    probe.urlopen.side_effect = [full, partial]
    result = probe.probe_download_url(PUBLIC, DIGEST.upper(), timeout=3)
    assert result.ok and result.sha256_ok and result.sha256 == DIGEST
    assert result.dns_ms == 2 and result.ttfb_ms == pytest.approx(5)
    assert result.total_ms == 1000 and result.speed_kbps == 300
    assert result.accept_ranges and result.range_supported
    assert result.bytes_downloaded == len(DATA) and full.closed and partial.closed
    assert probe.urlopen.call_args.args[0].get_header("Range") == "bytes=1-1"
    assert probe.urlopen.call_args.kwargs["timeout"] == 3
    assert "断点续传 是" in probe.format_report([result])


@pytest.mark.parametrize(
    "partial",
    [
        response(),
        response(b"x", 206, **{"Content-Range": "bytes 0-0/300000"}),
        response(b"x", 206, **{"Content-Range": "bytes 1-1/300000"}),
        TimeoutError("timeout"),
        HTTPError(PUBLIC, 416, "range", {}, io.BytesIO()),
    ],
)
def test_do_not_trust_accept_ranges(partial):
    probe.urlopen.side_effect = [response(**{"Accept-Ranges": "bytes"}), partial]
    result = probe.probe_download_url(PUBLIC)
    assert result.ok and result.accept_ranges
    assert result.range_supported is False and result.range_error


def test_batch_keeps_failures_and_continues():
    probe.urlopen.side_effect = [
        HTTPError(PUBLIC, 404, "missing", {}, io.BytesIO()),
        response(b"short", **{"Content-Length": "10"}),
        response(b"altered"),
        response(),
    ]
    results = probe.probe_urls([PUBLIC] * 3 + [MIRROR], DIGEST, check_range=False)
    assert [r.ok for r in results] == [False, False, False, True]
    assert results[0].status_code == 404 and "不完整" in results[1].error
    assert results[2].sha256_ok is False and results[3].range_supported is None
    assert "SHA-256 不匹配" in probe.format_report(results)
    assert probe.urlopen.call_count == 4


def test_probe_rejects_bad_inputs_and_handles_dns_failure(capsys):
    with pytest.raises(ValueError, match="SHA-256"):
        probe.probe_download_url(PUBLIC, "bad")
    with pytest.raises(ValueError, match="timeout"):
        probe.probe_download_url(PUBLIC, timeout=0)
    assert not probe.probe_download_url("file:///tmp/x").ok
    socket.getaddrinfo.side_effect = socket.gaierror("DNS failure")
    assert probe.main([PUBLIC, "--json"]) == 1
    result = json.loads(capsys.readouterr().out)[0]
    assert result["error"] == "DNS failure" and not result["ok"]
    probe.urlopen.assert_not_called()


def test_missing_private_config_and_invalid_endpoint(monkeypatch):
    monkeypatch.setenv("R2_BUCKET_NAME", "public-bucket")
    with pytest.raises(ValueError, match="R2_PRIVATE_BUCKET_NAME"):
        CloudflareR2Storage(private=True, client=Mock())
    monkeypatch.setenv("R2_PUBLIC_BASE_URL", PUBLIC)
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "mock")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "mock")
    monkeypatch.setenv("R2_ENDPOINT_URL", "http://invalid.example.com")
    with pytest.raises(ValueError, match="R2_ENDPOINT_URL"):
        CloudflareR2Storage()
    with pytest.raises(ValueError, match="重试"):
        CloudflareR2Storage(retries=-1)
