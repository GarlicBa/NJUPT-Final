"""Prepare and validate every output before touching storage or the public tree."""

import hashlib
import os
from pathlib import Path

from .. import readme_sync
from ..files import atomic_write, disjoint, encode, now, read_json, sha256
from ..models import NAMES, projected, public_index, read_public
from ..sources import LocalInboxAdapter
from ..storage import StorageBackend, create_storage_from_env
from ..storage.huggingface import HF_ORIGIN
from .batch import save, selected, signature


def backend(config, dry_run=False) -> StorageBackend:
    kind = config["kind"]
    if kind != "local" and config != storage_config(None, kind):
        raise ValueError(f"{kind} 存储配置与原备份不符，拒绝操作")
    return create_storage_from_env(kind, storage_dir=config.get("root"), dry_run=dry_run)


def storage_config(storage, kind=None):
    # Persist only the write target. Credentials and download mirrors may rotate.
    kind = kind or os.getenv("NJUPT_STORAGE_BACKEND") or "local"
    if kind == "github-releases":
        return {
            "kind": kind,
            "repo": os.getenv("GITHUB_REPO"),
            "tag": os.getenv("GITHUB_RELEASE_TAG") or "materials-public",
        }
    if kind == "hf-dataset":
        return {
            "kind": kind,
            "repo": os.getenv("HF_DATASET_REPO"),
            "endpoint": (os.getenv("HF_API_BASE_URL") or HF_ORIGIN).rstrip("/"),
        }
    if kind == "r2":
        return {
            "kind": kind,
            "bucket": os.getenv("R2_BUCKET_NAME"),
            "endpoint": os.getenv("R2_ENDPOINT_URL") or os.getenv("R2_ACCOUNT_ID"),
        }
    if kind == "local":
        return {"kind": kind, "root": str(storage.resolve())}
    raise ValueError("未知存储后端")


def material(item, course, previous, date, key, url):
    history = []
    if previous:
        history = list(previous.get("versions", []))
        history.append({k: previous[k] for k in ("version", "sha256", "updatedAt", "sizeBytes")})
    kind = item["type"]
    sample = item["sample"]
    prefix = "[示例] " if sample else ""
    return {
        "id": item["topic"],
        "title": prefix + item["title"],
        "courses": [course["slug"]],
        "courseAliases": course["aliases"],
        "type": kind,
        "examYear": item["year"],
        "keywords": item["keywords"],
        "summary": prefix + item["summary"],
        "format": item["format"],
        "sizeBytes": item["size"],
        "sha256": item["sha256"],
        "storageKey": key,
        # The Astro url() helper adds BASE_URL to every site-relative path.
        "downloadPath": url.removeprefix("/NJUPT-Final")
        if url.startswith("/NJUPT-Final/")
        else url,
        "previewable": item["format"] in {"pdf", "jpg", "png"},
        "publicFilename": f"{prefix}{item['topic']}.{item['format']}",
        "version": previous["version"] + 1 if previous else 1,
        "versions": history,
        "createdAt": previous["createdAt"] if previous else date,
        "updatedAt": date,
        "source": "示例资料" if sample else "管理员审核收录",
        "licenseStatus": "sample-demo" if sample else "contributor-authorized",
        "reviewStatus": "approved",
        "publishStatus": "published",
        "isSample": sample,
    }


def prepare(batch, public, readme, changelog, store, *, web_data_dir=None):
    data = read_public(public, fallback=web_data_dir)
    hashes, topics = public_index(data)
    courses = {c["slug"]: c for c in data["courses"]}
    materials = {m["id"]: m for m in data["materials"]}
    source = LocalInboxAdapter(batch["inbox"])
    date = now().date().isoformat()
    uploads = []
    changed_courses, changed_ids = {}, {}
    for item in selected(batch):
        slug, mid, digest = item["course"], item["topic"], item["sha256"]
        if digest in hashes or topics.get(mid) != batch["known_topics"].get(mid):
            raise ValueError("公开索引已变化，存在重复或版本冲突，请取消后重新扫描")
        path = source.checked(item["relative"])
        if path.stat().st_size != item["size"] or sha256(path) != digest:
            raise ValueError("原文件已改变，SHA-256 校验失败，请重新扫描")
        key = f"materials/{slug}/{digest}.{item['format']}"
        if store.exists(key):
            if not store.verify(key, digest):
                raise ValueError("已有存储对象 SHA-256 校验失败")
        else:
            uploads.append((path, key, digest))
        hashes.add(digest)
        course = {**batch["catalog"][slug], "updatedAt": date}
        courses[slug] = course
        data["aliases"][slug] = {
            "courseSlug": slug,
            "canonicalName": course["name"],
            "aliases": course["aliases"],
            "pinyin": course["pinyin"],
            "initials": course["initials"],
        }
        materials[mid] = material(
            item, course, materials.get(mid), date, key, store.public_url(key)
        )
        changed_courses[slug] = True
        changed_ids[mid] = True
    if not changed_ids:
        raise ValueError("没有已审核资料")
    data["courses"] = list(courses.values())
    data["materials"] = list(materials.values())
    samples = sum(i["sample"] for i in selected(batch))
    summary = f"更新 {len(changed_courses)} 门课程的 {len(selected(batch))} 份资料。"
    if samples:
        summary += f"其中 {samples} 份为[示例]。"
    data["updates"].insert(
        0,
        {
            "id": batch["id"],
            "date": date,
            "summary": summary,
            "courseSlugs": list(changed_courses),
            "materialIds": list(changed_ids),
            "isSample": samples == len(selected(batch)),
        },
    )
    outputs = {public / f"{name}.json": encode(projected(name, data[name])) for name in NAMES}
    if web_data_dir is not None:
        for path, content in list(outputs.items()):
            target = web_data_dir / path.name
            if target.is_symlink():
                raise ValueError("前端索引禁止使用符号链接")
            outputs[target] = content
    outputs[readme] = readme_sync.render(readme.read_bytes(), data)
    old_log = changelog.read_bytes() if changelog.exists() else b""
    outputs[changelog] = old_log + f"\n## {date} · {batch['id']}\n\n- {summary}\n".encode()
    return outputs, uploads


def backup(folder, outputs, config):
    files = []
    for index, (path, content) in enumerate(outputs.items()):
        snapshot = str(index) if path.exists() else None
        if snapshot:
            atomic_write(folder / snapshot, path.read_bytes())
        files.append(
            {
                "path": str(path),
                "snapshot": snapshot,
                "after": hashlib.sha256(content).hexdigest(),
                "before": sha256(folder / snapshot) if snapshot else None,
            }
        )
    journal = {"storage": config, "files": files, "created": []}
    atomic_write(folder / "transaction.json", encode(journal))
    return journal


def restore(folder, journal, store, *, partial=False):
    # Check every destination and backup before rolling anything back. This also
    # prevents reverting an older batch over more recent changes.
    for entry in journal["files"]:
        target = Path(entry["path"])
        current = sha256(target) if target.exists() else None
        if current != entry["after"] and not (partial and current == entry["before"]):
            raise ValueError("公开文件已变更，请先回滚后续批次或检查手工改动")
        if entry["snapshot"] and sha256(folder / entry["snapshot"]) != entry["before"]:
            raise ValueError("备份校验失败")
    for entry in journal["files"]:
        target = Path(entry["path"])
        if entry["snapshot"]:
            if not target.exists() or sha256(target) != entry["before"]:
                atomic_write(target, (folder / entry["snapshot"]).read_bytes())
        else:
            target.unlink(missing_ok=True)
    for key in journal["created"]:
        store.delete(key)


def publish(
    state,
    batch,
    public,
    readme,
    changelog,
    storage,
    dry_run=False,
    *,
    storage_backend=None,
    web_data_dir=None,
):
    if batch["status"] == "published":
        raise ValueError("已发布，拒绝重复执行")
    if batch["status"] != "approved" or batch.get("approval") != signature(batch):
        raise ValueError("未审批或清单已变更，禁止发布")
    destinations = [state, public, readme, changelog, storage, Path(batch["inbox"])]
    if web_data_dir is not None:
        destinations.append(web_data_dir)
    disjoint(*destinations)
    if readme.is_symlink() or changelog.is_symlink():
        raise ValueError("文档禁止使用符号链接")
    config = storage_config(storage, storage_backend)
    store = backend(config, dry_run)
    outputs, uploads = prepare(batch, public, readme, changelog, store, web_data_dir=web_data_dir)
    print(f"拟上传并校验 {len(uploads)} 个新对象，复用 {len(selected(batch)) - len(uploads)} 个。")
    for _, key, _ in uploads:
        print("  SHA-256", key)
    print("备份并更新", "、".join(p.name for p in outputs))
    if dry_run:
        print("dry-run 模拟完成，未写入任何文件。")
        return
    folder = state / "backups" / batch["id"]
    journal = backup(folder, outputs, config)
    batch["status"] = "publishing"
    save(state, batch, "publish_start")
    try:
        for path, key, digest in uploads:
            store.put_file(path, key, digest)
            journal["created"].append(key)
            atomic_write(folder / "transaction.json", encode(journal))
            if not store.verify(key, digest):
                raise ValueError("上传后 SHA-256 校验失败")
        for path, content in outputs.items():
            atomic_write(path, content)
        batch["status"] = "published"
        save(state, batch, "publish")
    except BaseException:
        restore(folder, journal, store, partial=True)
        batch["status"] = "approved"
        save(state, batch, "publish_failed")
        raise
    print("发布成功", batch["id"])


def rollback(state, batch):
    if batch["status"] not in {"published", "publishing", "rolling_back"}:
        raise ValueError("批次不可回滚")
    folder = state / "backups" / batch["id"]
    journal = read_json(folder / "transaction.json")
    store = backend(journal["storage"])
    partial = batch["status"] != "published"
    if not partial:
        for entry in journal["files"]:
            path = Path(entry["path"])
            if not path.exists() or sha256(path) != entry["after"]:
                raise ValueError("请先回滚后续批次或检查手工改动")
        batch["status"] = "rolling_back"
        save(state, batch, "rollback_start")
    restore(folder, journal, store, partial=partial)
    batch["status"] = "rolled_back"
    save(state, batch, "rollback")
    print("回滚成功", batch["id"])
