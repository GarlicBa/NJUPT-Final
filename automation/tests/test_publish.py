import json
import re
from zipfile import ZipFile

import pytest
from jsonschema import Draft202012Validator

from njupt_final.files import ROOT, read_json, sha256
from njupt_final.models import NAMES, projected
from njupt_final.pipeline import publisher
from njupt_final.storage import LocalFileStorage


def test_approval_gates_and_idempotency(box):
    box.add("线代笔记.md")
    bid = box.scan()
    assert "未审批" in box.publish(bid, ok=False)
    box.publish(bid, "--dry-run", ok=False)
    box.approve(bid, "guest", ok=False)
    assert not box.public.exists() and not box.storage.exists()
    box.approve(bid)
    before = box.snapshot()
    box.approve(bid)
    assert box.snapshot() == before
    assert [l["event"] for l in box.batch(bid)["log"]] == ["scan", "approve"]
    box.publish(bid)
    published = box.snapshot()
    assert "已发布" in box.publish(bid, ok=False)
    box.run("batch", "cancel", bid, ok=False)
    box.run("batch", "modify", bid, "--exclude-format", "zip", ok=False)
    assert box.snapshot() == published


def test_modify_resets_approval_and_filters(box):
    box.add("大物笔记.txt", "[示例] 1")
    box.add("线代笔记.txt", "[示例] 2")
    box.add("未知.md", "[示例] 3")
    with ZipFile(box.inbox / "线代课件.zip", "w") as z:
        z.writestr("a.txt", "[示例]")
    bid = box.scan()
    ids = {i["relative"]: i["id"] for i in box.items(bid)}
    box.approve(bid)
    for args in [
        ("--exclude-format", "zip"),
        ("--exclude-item", ids["线代笔记.txt"]),
        (
            "--reclassify",
            ids["未知.md"],
            "--course",
            "linear-algebra",
            "--type",
            "课程笔记",
            "--title",
            "线性代数矩阵笔记",
        ),
        ("--only-course", "linear-algebra"),
    ]:
        assert "等待管理员确认" in box.run("batch", "modify", bid, *args)
        assert box.batch(bid)["status"] == "pending_review" and "approval" not in box.batch(bid)
        box.publish(bid, ok=False)
        box.approve(bid)
    box.publish(bid)
    assert [m["title"] for m in box.materials()] == ["线性代数矩阵笔记"]


def test_dry_run_does_not_write_and_rechecks_source(box):
    path = box.add("通原习题.txt")
    bid = box.scan()
    box.approve(bid)
    before = box.snapshot()
    report = box.publish(bid, "--dry-run")
    assert all(n in report for n in ("SHA-256", "materials.json", "README.md", "CHANGELOG.md"))
    assert box.snapshot() == before
    path.write_text("[示例] changed")
    assert "SHA-256" in box.publish(bid, "--dry-run", ok=False)
    assert "SHA-256" in box.publish(bid, ok=False)
    assert not box.storage.exists() and not box.public.exists()


def outside_blocks(data):
    return re.sub(
        rb"(<!-- AUTO:(\w+):START -->).*?(<!-- AUTO:\2:END -->)", rb"\1\3", data, flags=re.DOTALL
    )


def test_end_to_end_whitelist_and_exact_rollback(box):
    original = box.add("上传者_QQ群_线代_2024_笔记.md", "[示例] private-fragment")
    skipped = box.add("unconfirmed.txt", "[示例] not-reviewed")
    forbidden = box.add("计网笔记.sh", "[示例] never run")
    before = box.snapshot()
    bid = box.scan()
    box.approve(bid)
    box.publish(bid)
    assert box.batch(bid)["status"] == "published"
    assert outside_blocks(box.readme.read_bytes()) == outside_blocks(before["README.md"])
    assert "原内容" not in box.readme.read_text() and "linear-algebra/" in box.readme.read_text()
    assert box.changelog.read_bytes().startswith(before["CHANGELOG.md"])
    assert bid in box.changelog.read_text()
    assert sorted(p.stem for p in box.public.iterdir()) == sorted(NAMES)
    for name in NAMES:
        path = box.public / f"{name}.json"
        Draft202012Validator(read_json(ROOT / "schemas" / f"{name}.schema.json")).validate(
            read_json(path)
        )
        for token in (
            "QQ",
            "上传者",
            "private-fragment",
            str(box.root),
            "local_path",
            "approval_log",
            "GarlicBa",
            "unconfirmed",
            "needs_review",
            sha256(skipped),
            sha256(forbidden),
        ):
            assert token not in path.read_text()
    (row,) = box.materials()
    assert (
        row["examYear"] == 2024
        and row["reviewStatus"] == "approved"
        and row["publishStatus"] == "published"
    )
    assert row["sha256"] == sha256(original) == sha256(box.storage / row["storageKey"])
    assert row["sizeBytes"] == original.stat().st_size
    assert row["downloadPath"].endswith(row["storageKey"])
    assert len([f for f in box.storage.rglob("*") if f.is_file()]) == 1
    box.run("rollback", bid)
    assert box.batch(bid)["log"][-1]["event"] == "rollback"
    assert box.batch(bid)["status"] == "rolled_back"
    for name, data in before.items():
        if data is not None:
            assert (box.root / name).read_bytes() == data
    assert not list(box.public.glob("*.json"))
    assert not (box.storage / row["storageKey"]).exists()
    box.run("rollback", bid, ok=False)
    assert "new" in {i["status"] for i in box.items(box.scan())}


def test_versions_keep_history_dedupe_and_rollback_in_order(box):
    releases = []
    for version in range(1, 4):
        box.add(f"计网_2025_笔记_v{version}.md", f"[示例] revision {version}")
        bid = box.scan()
        releases.append(bid)
        assert [i["status"] for i in box.items(bid)] == ["duplicate"] * (version - 1) + [
            "new" if version == 1 else "version_update"
        ]
        box.approve(bid)
        box.publish(bid)
        (row,) = box.materials()
        assert row["version"] == version
        assert [v["version"] for v in row["versions"]] == list(range(1, version))
        if version == 2:
            old = {p: p.read_bytes() for p in [*box.public.iterdir(), box.readme, box.changelog]}
    assert "后续批次" in box.run("rollback", releases[0], ok=False)
    # A fresh private library must still detect historical digests from the public index.
    state = box.state
    box.state = box.root / "fresh"
    assert all(i["status"] == "duplicate" for i in box.items(box.scan()))
    box.state = state
    box.run("rollback", releases[-1])
    assert all(p.read_bytes() == data for p, data in old.items())
    assert not (box.storage / row["storageKey"]).exists()
    assert (box.storage / box.materials()[0]["storageKey"]).exists()


def test_distinct_topics_same_course_and_sample_labels(box):
    for i, name in enumerate(("高数上", "高数下", "高数_矩阵", "高数_积分")):
        box.add(f"[示例]{name}_笔记.md", f"[示例] {i}")
    bid = box.scan()
    assert all(i["status"] == "new" for i in box.items(bid))
    box.approve(bid)
    box.publish(bid)
    assert len(box.materials()) == 4
    assert all(
        m["isSample"] and m["title"].startswith("[示例]") and m["licenseStatus"] == "sample-demo"
        for m in box.materials()
    )


@pytest.mark.parametrize("failure", ["upload", "verify", "json"])
def test_failure_restores_old_files_and_removes_partial_objects(box, monkeypatch, failure):
    box.add("大物课件.txt")
    initial = box.scan()
    box.approve(initial)
    box.publish(initial)
    old = {p: p.read_bytes() for p in [*box.public.iterdir(), box.readme, box.changelog]}
    stored = {p for p in box.storage.rglob("*") if p.is_file()}
    box.add("计网笔记.txt", "[示例] another")
    box.add("线代习题.md", "[示例] second")
    bid = box.scan()
    box.approve(bid)
    put = LocalFileStorage.put_file
    write = publisher.atomic_write
    count = 0

    def fail_second(self, *args):
        nonlocal count
        count += 1
        if count == 2:
            raise OSError("upload failed")
        put(self, *args)

    def fail_write(path, data):
        if path == box.public / "updates.json":
            raise OSError("disk error")
        write(path, data)

    if failure == "upload":
        monkeypatch.setattr(LocalFileStorage, "put_file", fail_second)
    elif failure == "verify":
        monkeypatch.setattr(LocalFileStorage, "verify", lambda *_: False)
    else:
        monkeypatch.setattr(publisher, "atomic_write", fail_write)
    box.publish(bid, ok=False)
    assert all(p.read_bytes() == data for p, data in old.items())
    assert {p for p in box.storage.rglob("*") if p.is_file()} == stored
    assert box.batch(bid)["status"] == "approved"


def test_preexisting_object_survives_rollback(box):
    path = box.add("线代笔记.md")
    bid = box.scan()
    box.approve(bid)
    key = f"materials/linear-algebra/{sha256(path)}.md"
    LocalFileStorage(box.storage).put_file(path, key, sha256(path))
    box.publish(bid)
    box.run("rollback", bid)
    assert sha256(box.storage / key) == sha256(path)


def test_tampering_titles_and_path_safety(box):
    box.add("线代笔记.md")
    bid = box.scan()
    item = box.items(bid)[0]
    for title in ("QQ群联系方式", "../private", "api_token", "a\nb"):
        box.run(
            "batch",
            "modify",
            bid,
            "--reclassify",
            item["id"],
            "--course",
            "physics",
            "--title",
            title,
            ok=False,
        )
    box.approve(bid)
    box.publish(bid, "--storage-dir", box.inbox, ok=False)
    box.run("batch", "show", "../README", ok=False)
    box.readme.write_text("missing markers")
    assert "标记" in box.publish(bid, ok=False)
    manifest = box.batch(bid)
    manifest["items"][0]["title"] = "unauthorized edit"
    (box.state / "batches" / f"{bid}.json").write_text(json.dumps(manifest))
    assert "变更" in box.publish(bid, ok=False)
    assert not box.storage.exists()


def test_nested_projection_strips_private_fields(box):
    box.add("计组笔记.txt")
    bid = box.scan()
    box.approve(bid)
    box.publish(bid)
    (row,) = box.materials()
    row["local_path"] = "secret"
    row["versions"] = [{k: row[k] for k in ("version", "sha256", "updatedAt", "sizeBytes")}]
    row["versions"][0]["approval_log"] = "secret"
    assert "secret" not in str(projected("materials", [row]))
    aliases = read_json(box.public / "aliases.json")
    aliases["computer-organization"]["qq_user_id"] = "secret"
    assert "secret" not in str(projected("aliases", aliases))


def test_reuses_existing_catalog_ids_and_aliases(box):
    path = box.add("计网笔记.md", "[示例] v1")
    bid = box.scan()
    box.approve(bid)
    box.publish(bid)
    # Simulate a catalog created before the batch publisher was installed.
    (row,) = box.materials()
    row["id"] = "legacy-network-notes"
    (box.public / "materials.json").write_text(json.dumps([row]))
    courses = read_json(box.public / "courses.json")
    courses[0]["aliases"].append("网络基础")
    (box.public / "courses.json").write_text(json.dumps(courses))
    path.rename(box.inbox / "网络基础笔记.md").write_text("[示例] v2")
    box.state = box.root / "fresh"
    second = box.scan()
    assert box.items(second)[0]["status"] == "version_update"
    box.approve(second)
    box.publish(second)
    (updated,) = box.materials()
    assert updated["id"] == row["id"] and updated["version"] == 2


def test_invalid_public_data_cannot_be_overwritten(box):
    box.add("大物笔记.md")
    bid = box.scan()
    box.approve(bid)
    box.public.mkdir()
    path = box.public / "materials.json"
    path.write_text('[{"reviewStatus":"pending_review"}]')
    assert "Schema" in box.publish(bid, ok=False)
    assert not box.storage.exists()
    assert "pending_review" in path.read_text()


def test_safe_concepts_and_base_path(box, monkeypatch):
    monkeypatch.setenv("NJUPT_PUBLIC_BASE_URL", "/NJUPT-Final/files")
    box.add("线代笔记.md", "[示例] 不公开原文，仅包含矩阵、特征值。")
    bid = box.scan()
    box.approve(bid)
    box.publish(bid)
    (row,) = box.materials()
    assert "矩阵" in row["keywords"] and "特征值" in row["summary"]
    assert "不公开原文" not in str(row)
    assert row["downloadPath"].startswith("/files/")


def test_interrupted_publish_can_be_rolled_back(box):
    """Recreate a killed process after only the first public file was written."""
    from njupt_final.files import encode
    from njupt_final.pipeline.batch import manifest_path

    box.add("线代笔记.md")
    bid = box.scan()
    box.approve(bid)
    manifest = box.batch(bid)
    config = publisher.storage_config(box.storage)
    backend = publisher.backend(config)
    outputs, uploads = publisher.prepare(manifest, box.public, box.readme, box.changelog, backend)
    backup = box.state / "backups" / bid
    journal = publisher.backup(backup, outputs, config)
    manifest["status"] = "publishing"
    manifest_path(box.state, bid).write_bytes(encode(manifest))
    path, key, digest = uploads[0]
    backend.put_file(path, key, digest)
    journal["created"].append(key)
    (backup / "transaction.json").write_bytes(encode(journal))
    first = next(iter(outputs))
    box.public.mkdir()
    first.write_bytes(outputs[first])
    box.run("rollback", bid)
    assert not first.exists() and not backend.exists(key)
    assert box.batch(bid)["status"] == "rolled_back"


def test_installed_cli_across_processes(box):
    import subprocess

    box.add("[示例]计组笔记.md")

    def cli(*args):
        return subprocess.run(
            ["njupt-final", *map(str, args), "--state-dir", str(box.state)],
            cwd=box.root,
            check=True,
            text=True,
            capture_output=True,
        ).stdout

    output = cli("scan", "--inbox", box.inbox, "--public-dir", box.public)
    bid = output.split()[0]
    assert "pending_review" in cli("batch", "show", bid)
    assert "approved" in cli("batch", "approve", bid, "--admin", "GarlicBa")
    assert "发布成功" in cli(
        "publish",
        bid,
        "--readme",
        box.readme,
        "--changelog",
        box.changelog,
        "--storage-dir",
        box.storage,
    )
    (row,) = box.materials()
    assert row["courses"] == ["computer-organization"]
    assert "回滚成功" in cli("rollback", bid)
    assert not (box.public / "materials.json").exists()
