import os

import pytest

from njupt_final.files import sha256
from njupt_final.storage import CloudflareR2Storage, LocalFileStorage


def test_local_atomic_retry_and_immutable_hash(box, monkeypatch):
    path = box.add("线代笔记.txt")
    digest = sha256(path)
    store = LocalFileStorage(box.storage, "https://files.example.org/")
    key = "course/1.txt"
    with pytest.raises(ValueError):
        store.put_file(path, key, "0" * 64)
    assert not store.exists(key)
    link = os.link
    attempts = []

    def flaky(*args):
        attempts.append(args)
        if len(attempts) == 1:
            raise OSError("retry")
        link(*args)

    monkeypatch.setattr(os, "link", flaky)
    store.put_file(path, key, digest)
    assert len(attempts) == 2 and store.verify(key, digest)
    assert store.public_url(key) == "https://files.example.org/course/1.txt"
    with pytest.raises(ValueError):
        store.put_file(path, key, "a" * 64)
    assert store.verify(key, digest)
    store.delete(key)
    assert not store.exists(key)


def test_object_keys_cannot_escape(box):
    store = LocalFileStorage(box.storage)
    box.storage.mkdir()
    (box.storage / "link").symlink_to(box.root)
    for name in ("../README.md", "link/README.md", "/abs", "a//b", "a/./b", "x\\y", "x?y"):
        with pytest.raises(ValueError):
            store.delete(name)
    assert box.readme.exists()


def test_r2_requires_configuration_and_dry_run_is_offline(box, monkeypatch):
    for name in list(os.environ):
        if name.startswith("R2_"):
            monkeypatch.delenv(name)
    with pytest.raises(ValueError, match="R2_ACCESS_KEY_ID"):
        CloudflareR2Storage()
    monkeypatch.setenv("R2_PUBLIC_BASE_URL", "https://example.org")
    store = CloudflareR2Storage(dry_run=True)
    path = box.add("线代笔记.md")
    key = "materials/example.md"
    store.put_file(path, key, sha256(path))
    assert store.verify(key, sha256(path)) and store.public_url(key) == "https://example.org/" + key
    store.delete(key)
    assert not store.exists(key)


def test_r2_s3_contract_without_network(box, monkeypatch):
    import sys
    from types import SimpleNamespace

    class Missing(Exception):
        def __init__(self):
            self.response = {"ResponseMetadata": {"HTTPStatusCode": 404}}

    class FakeS3:
        exceptions = SimpleNamespace(ClientError=Missing)

        def __init__(self):
            self.objects = {}

        def head_object(self, *, Bucket, Key):
            if (Bucket, Key) not in self.objects:
                raise Missing

        def put_object(self, *, Bucket, Key, Body, IfNoneMatch, Metadata):
            assert IfNoneMatch == "*" and Metadata == {"sha256": digest}
            self.objects[Bucket, Key] = Body.read()

        def get_object(self, *, Bucket, Key):
            return {
                "Body": SimpleNamespace(
                    iter_chunks=lambda chunk_size: [self.objects[Bucket, Key]], close=lambda: None
                )
            }

        def delete_object(self, *, Bucket, Key):
            del self.objects[Bucket, Key]

    def client(service, **kwargs):
        assert service == "s3" and kwargs["endpoint_url"] == "https://storage.example.org"
        return FakeS3()

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(client=client))
    for name in ("BUCKET_NAME", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY"):
        monkeypatch.setenv("R2_" + name, "mock")
    monkeypatch.setenv("R2_ENDPOINT_URL", "https://storage.example.org")
    monkeypatch.setenv("R2_PUBLIC_BASE_URL", "https://cdn.example.org")
    path = box.add("笔记.md")
    digest = sha256(path)
    store = CloudflareR2Storage()
    assert not store.exists("object")
    store.put_file(path, "object", digest)
    assert store.verify("object", digest)
    assert not store.verify("object", "0" * 64)
    store.delete("object")
    assert not store.exists("object")
