import hashlib
import uuid
from pathlib import Path

from ..files import atomic_write, disjoint, encode, now, read_json, sha256
from ..models import public_index, read_public
from ..sources import LocalInboxAdapter
from .batch import batches, refresh, save, selected
from .classifier import catalog, classify, normalize
from .extractor import extract


def inspect_file(path, relative, courses, threshold, cache, context):
    key = hashlib.sha256(str(relative).encode()).hexdigest()
    checkpoint = cache / f"{key}.json"

    def fingerprint():
        stat = path.stat()
        return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, context]

    before = fingerprint()
    if checkpoint.exists():
        prior = read_json(checkpoint)
        if prior["fingerprint"] == before:
            return prior["item"]
    digest = sha256(path)
    fmt = path.suffix[1:].lower()
    if fmt == "jpeg":
        fmt = "jpg"
    fields = classify(relative, extract(path, fmt), courses, threshold)
    if before != fingerprint():
        raise ValueError("扫描时原文件发生变化，请重试")
    item = dict(
        id="item-" + key[:12],
        relative=str(relative),
        sha256=digest,
        size=before[2],
        format=fmt,
        excluded=False,
        **fields,
    )
    atomic_write(checkpoint, encode({"fingerprint": before, "item": item}))
    return item


def link_existing_topics(items, materials):
    """Reuse a pre-pipeline ID only for an unambiguous exact title match."""
    legacy = {}
    for row in materials:
        if row["id"].startswith("mat-") or row.get("isSample"):
            continue
        for slug in row["courses"]:
            key = (slug, row["type"], row.get("examYear"), normalize(row["title"]))
            legacy.setdefault(key, []).append(row["id"])
    for item in items:
        if not item["title"] or item["sample"] or not item["generic_topic"]:
            continue
        key = (item["course"], item["type"], item["year"], normalize(item["title"]))
        matches = legacy.get(key, [])
        if len(matches) == 1:
            item["topic"] = matches[0]


def scan(inbox: Path, state: Path, public: Path, threshold=0.7, *, paths=None, web_data_dir=None):
    if not 0 <= threshold <= 1:
        raise ValueError("置信度阈值应在 0 至 1 之间")
    disjoint(inbox, state, public)
    source = LocalInboxAdapter(inbox)
    data = read_public(public, fallback=web_data_dir)
    hashes, topics = public_index(data)
    courses = catalog(data["courses"])
    # The private manifests are also the library of reserved/published digests.
    reviewed = set()
    for prior in batches(state):
        if prior["status"] in {"pending_review", "approved", "published"}:
            if paths is not None and prior["inbox"] == str(source.root):
                reviewed.update((i["relative"], i["sha256"]) for i in prior["items"])
            for i in selected(prior):
                hashes.add(i["sha256"])
                if prior["status"] != "published":
                    topics.setdefault(i["topic"], None)
    rules = sorted(
        (slug, c["name"], c["pinyin"], sorted(set(c["aliases"]) - {c["name"]}))
        for slug, c in courses.items()
    )
    context = hashlib.sha256(encode([3, str(source.root), rules, threshold])).hexdigest()
    cache = state / "checkpoints" / hashlib.sha256(str(source.root).encode()).hexdigest()
    files = source.files() if paths is None else (source.checked(name) for name in paths)
    items = [
        inspect_file(p, p.relative_to(source.root), courses, threshold, cache, context)
        for p in files
    ]
    if paths is not None:
        items = [i for i in items if (i["relative"], i["sha256"]) not in reviewed]
        if all(i["sha256"] in hashes for i in items):
            return None
    link_existing_topics(items, data["materials"])
    batch_id = f"batch-{now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"
    batch = {
        "id": batch_id,
        "inbox": str(source.root),
        "public": str(public.resolve()),
        "status": "pending_review",
        "log": [],
        "items": items,
        "catalog": courses,
        "known_hashes": sorted(hashes.intersection(i["sha256"] for i in items)),
        "known_topics": topics,
    }
    refresh(batch)
    save(state, batch, "scan")
    return batch
