import hashlib
import re
from collections import Counter

from ..files import atomic_write, encode, now, read_json
from .classifier import TYPES, describe, safe_title, title_for, topic_id

PUBLISHABLE = {"new", "version_update"}


def manifest_path(state, batch_id):
    if not re.fullmatch(r"batch-\d{8}-\d{6}-[0-9a-f]{8}", batch_id):
        raise ValueError("批次号格式错误")
    return state / "batches" / f"{batch_id}.json"


def load(state, batch_id):
    path = manifest_path(state, batch_id)
    if not path.is_file():
        raise ValueError("找不到批次")
    batch = read_json(path)
    if batch["id"] != batch_id:
        raise ValueError("批次号不符")
    return batch


def batches(state):
    for path in sorted((state / "batches").glob("batch-*.json"), reverse=True):
        yield load(state, path.stem)


def save(state, batch, event, **details):
    batch["log"].append(dict(event=event, time=now().isoformat(), **details))
    atomic_write(manifest_path(state, batch["id"]), encode(batch))


def selected(batch):
    return [
        i
        for i in batch["items"]
        if not i["excluded"] and i["status"] in PUBLISHABLE and i["ready"] and not i["blocked"]
    ]


def refresh(batch):
    hashes = set(batch["known_hashes"])
    topics = set(batch["known_topics"])
    # Prefer a usable copy even when an unknown filename sorts before it.
    for item in sorted(batch["items"], key=lambda i: not i["ready"] or i["blocked"]):
        if item["sha256"] in hashes:
            item["status"] = "duplicate"
        elif not item["ready"] or item["blocked"]:
            item["status"] = "needs_review"
            if not item["excluded"]:
                hashes.add(item["sha256"])
        else:
            item["status"] = "version_update" if item["topic"] in topics else "new"
            if not item["excluded"]:
                topics.add(item["topic"])
                hashes.add(item["sha256"])


def signature(batch):
    payload = {
        key: batch[key] for key in ("id", "inbox", "public", "items", "catalog", "known_topics")
    }
    return hashlib.sha256(encode(payload)).hexdigest()


def modify(state, batch, args):
    if batch["status"] not in {"pending_review", "approved"}:
        raise ValueError("当前批次不可修改")
    if not any([args.exclude_item, args.exclude_format, args.only_course, args.reclassify]):
        raise ValueError("请指定修改条件")
    items = {i["id"]: i for i in batch["items"]}
    catalog = batch["catalog"]
    if args.only_course and args.only_course not in catalog:
        raise ValueError("未知课程")
    if args.exclude_item and args.exclude_item not in items:
        raise ValueError("条目不存在")
    if args.reclassify:
        item = items.get(args.reclassify)
        if not item or args.course not in catalog:
            raise ValueError("条目不存在或缺少有效的 --course")
        if item["blocked"]:
            raise ValueError("受限文件不能发布，请更换安全格式后重新扫描")
        kind = args.type or item["type"]
        if kind not in TYPES:
            raise ValueError("请用 --type 指定资料类型")
        title = (
            safe_title(args.title)
            if args.title is not None
            else title_for(catalog[args.course], kind, item["year"])
        )
        item.update(
            course=args.course,
            type=kind,
            title=title,
            warning="",
            ready=True,
            manual=True,
            **describe(catalog[args.course], kind, item["year"], item["concepts"]),
            topic=topic_id(
                args.course,
                kind,
                item["year"],
                ("示例" if item["sample"] else "") + (args.title or ""),
            ),
        )
    elif args.course or args.type or args.title:
        raise ValueError("请指定 --reclassify")
    for item in items.values():
        if (
            item["id"] == args.exclude_item
            or item["format"] == args.exclude_format
            or args.only_course
            and item["course"] != args.only_course
        ):
            item["excluded"] = True
    refresh(batch)
    batch["status"] = "pending_review"
    batch.pop("approval", None)
    save(
        state,
        batch,
        "modify",
        item=args.reclassify,
        exclude=args.exclude_item,
        format=args.exclude_format,
        only_course=args.only_course,
    )


def approve(state, batch, admin):
    if admin != "GarlicBa":
        raise PermissionError("仅授权管理员 GarlicBa 可审批")
    if batch["status"] == "approved" and batch["approval"] == signature(batch):
        return
    if batch["status"] != "pending_review":
        raise ValueError("当前状态无法审批")
    chosen = selected(batch)
    if not chosen:
        raise ValueError("没有可批准的条目，请先人工修正或取消批次")
    batch.update(status="approved", approval=signature(batch))
    save(state, batch, "approve", admin=admin, items=[i["id"] for i in chosen])


def cancel(state, batch):
    if batch["status"] not in {"pending_review", "approved"}:
        raise ValueError("当前状态无法取消")
    batch.update(status="cancelled")
    batch.pop("approval", None)
    save(state, batch, "cancel")


def report(batch, verbose=False):
    items = [i for i in batch["items"] if not i["excluded"]]
    counts = Counter(i["status"] for i in items)
    courses = Counter(i["course"] or "未识别" for i in items)
    chosen = selected(batch)
    print(batch["id"], batch["status"])
    print(
        f"新增 {counts['new']}，重复 {counts['duplicate']}，版本更新 {counts['version_update']}，"
        f"待人工判断 {counts['needs_review']}，排除 {len(batch['items']) - len(items)}"
    )
    for slug, n in courses.items():
        print(f"  {batch['catalog'].get(slug, {}).get('name', '未识别')} ({slug})：{n}")
    if verbose:
        for i in batch["items"]:
            print(
                i["id"],
                "已排除" if i["excluded"] else i["status"],
                i["course"],
                i["title"],
                i["summary"],
                i["format"],
                i["size"],
                "字节",
                i["confidence"],
                i["warning"],
                ascii(i["relative"]) if not i["relative"].isprintable() else i["relative"],
            )
    print(
        f"拟上传 {len(chosen)} 个文件，共 {sum(i['size'] for i in chosen)} 字节。"
        "重复、排除和待人工判断条目均跳过。"
    )
    if batch["status"] == "pending_review":
        print("等待管理员确认。请逐项核实公开授权、文件内容和隐私。")
