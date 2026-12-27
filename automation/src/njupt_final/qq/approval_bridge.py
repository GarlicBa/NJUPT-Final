"""A deterministic approval boundary for authenticated, incoming OneBot events."""

import hashlib
import json
import logging
import re
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol

from ..files import ROOT, atomic_write, encode, locked, now, read_json
from ..pipeline import batch, publisher
from .onebot_client import OneBotV11Client

logger = logging.getLogger(__name__)


class Notifier(Protocol):
    def send(self, text: str) -> None:
        """Deliver to a preconfigured private destination or raise an exception."""
        ...


def _qq_id(value):
    if type(value) not in (str, int) or not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise ValueError("QQ 身份无效")
    return int(value)


class QQPrivateNotifier:
    def __init__(self, client: OneBotV11Client, admin_qq_id):
        self.client = client
        self.admin_qq_id = _qq_id(admin_qq_id)

    def send(self, text):
        # Keep long itemized reports within a conservative message size.
        for start in range(0, len(text), 1500):
            self.client.send_private_msg(self.admin_qq_id, text[start : start + 1500])


class FallbackNotifier:
    def __init__(self, primary: Notifier, fallback: Notifier):
        self.primary = primary
        self.fallback = fallback

    def send(self, text):
        try:
            self.primary.send(text)
        except Exception:  # noqa: BLE001 - each notifier defines its own transport errors
            logger.warning("主通知失败，切换到备用私密通道")
            self.fallback.send(text)


def render_report(manifest):
    items = [i for i in manifest["items"] if not i["excluded"]]
    counts = Counter(i["status"] for i in items)
    courses = Counter(i["course"] for i in items)
    chosen = batch.selected(manifest)
    lines = [
        f"邮你复习 · 审批清单 {manifest['id']}",
        (
            f"新增 {counts['new']}，重复 {counts['duplicate']}，版本更新 {counts['version_update']}，"
            f"待人工判断 {counts['needs_review']}，已排除 {len(manifest['items']) - len(items)}"
        ),
    ]
    for slug, count in courses.items():
        name = manifest["catalog"].get(slug, {}).get("name", "未识别")
        lines.append(f"{name}（{slug or '待分类'}） {count} 份")
    lines.extend(
        [
            f"拟上传 {len(chosen)} 个文件，共 {sum(i['size'] for i in chosen)} 字节。",
            (
                "请核实授权、隐私及内容安全。可回复“查看详细清单”“先只更新高数资料”"
                "“压缩包暂时不要上传”或“取消此次更新”。"
            ),
            f"核实后回复“{manifest['id']} 确认发布”。多批次时必须带批次号。",
        ]
    )
    return "\n".join(lines)


def _details(manifest):
    lines = [f"{manifest['id']} 详细清单（文件名仅供核对）"]
    for item in manifest["items"]:
        relative = item["relative"]
        name = relative if relative.isprintable() else ascii(relative)
        status = "已排除" if item["excluded"] else item["status"]
        lines.append(
            f"「{name}」 课程 {item['course'] or '未知'}，类型 {item['type'] or '未知'}，"
            f"置信度 {item['confidence']:.0%}，状态 {status}"
        )
    return "\n".join(lines)


_COMMANDS = {
    "好的，发布吧": "publish",
    "好的,发布吧": "publish",
    "确认发布": "publish",
    "先只更新高数资料": "calculus",
    "压缩包暂时不要上传": "zip",
    "查看详细清单": "details",
    "取消此次更新": "cancel",
}
_BATCH_ID = r"batch-[0-9]{8}-[0-9]{6}-[0-9a-f]{8}"
_COMMAND = re.compile(
    rf"(?:(?P<prefix>{_BATCH_ID})\s+)?(?P<command>{'|'.join(map(re.escape, _COMMANDS))})"
    rf"(?:\s+(?P<suffix>{_BATCH_ID}))?[。！!]?"
)
_ACTIVE = {"pending_review", "approved"}


def _text(message):
    if isinstance(message, str):
        return message.strip()
    if isinstance(message, list) and len(message) == 1:
        segment = message[0]
        if isinstance(segment, dict) and segment.get("type") == "text":
            data = segment.get("data")
            if isinstance(data, dict) and isinstance(data.get("text"), str):
                return data["text"].strip()
    return ""


class QQApprovalBridge:
    """Caller verifies OneBot transport authenticity before passing the original event."""

    def __init__(
        self,
        state_dir,
        admin_qq_id,
        notifier: Notifier,
        *,
        readme=ROOT / "README.md",
        changelog=ROOT / "CHANGELOG.md",
        storage_dir=ROOT / "data/storage",
        public_dir=None,
    ):
        self.state = Path(state_dir).resolve()
        self.admin_qq_id = _qq_id(admin_qq_id)
        primary = notifier.primary if isinstance(notifier, FallbackNotifier) else notifier
        if isinstance(primary, QQPrivateNotifier) and primary.admin_qq_id != self.admin_qq_id:
            raise ValueError("通知对象与审批管理员不一致")
        self.notifier = notifier
        self.readme = Path(readme).absolute()
        self.changelog = Path(changelog).absolute()
        self.storage = Path(storage_dir).resolve()
        self.public = Path(public_dir).resolve() if public_dir is not None else None
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _report_path(self, manifest):
        return self.state / "qq_reports" / f"{manifest['id']}.json"

    def _report_signature(self, manifest):
        # Changing administrators or reapplying a filter also requires a new review.
        revisions = sum(entry["event"] == "modify" for entry in manifest["log"])
        payload = [self.admin_qq_id, revisions, batch.signature(manifest)]
        return hashlib.sha256(encode(payload)).hexdigest()

    def _send_report(self, manifest, prefix=""):
        if manifest["status"] not in _ACTIVE:
            raise ValueError("此批次已不可审批")
        report = prefix + render_report(manifest)
        self.notifier.send(report)
        atomic_write(self._report_path(manifest), encode(self._report_signature(manifest)))
        return report

    def notify_batch(self, batch_id):
        with locked(self.state):
            return self._send_report(batch.load(self.state, batch_id))

    def _authorize(self, event):
        sender = event.get("user_id")
        if (
            event.get("post_type") != "message"
            or event.get("message_type") != "private"
            or type(sender) not in (int, str)
            or str(sender) != str(self.admin_qq_id)
            or "group_id" in event
            or str(event.get("self_id")) == str(sender)
            or not isinstance(event.get("sender", {}), dict)
            or str(event.get("sender", {}).get("user_id", sender)) != str(sender)
        ):
            # No raw account numbers, message bodies or tokens in the audit trail.
            audit = {
                "time": now().isoformat(),
                "event": "denied",
                "sender_hash": hashlib.sha256(str(sender).encode()).hexdigest()[:16],
            }
            with (self.state / "qq_security.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(audit) + "\n")
            logger.warning("拒绝非管理员或非私聊审批事件")
            raise PermissionError("仅允许管理员大号私聊审批")

    def handle_event(self, event):
        """Process one verified event, send the result privately and return its text."""
        with locked(self.state):
            self._authorize(event)
            message_id = event.get("message_id")
            if type(message_id) not in (int, str) or not str(message_id).strip():
                raise ValueError("缺少有效消息 ID，拒绝审批")
            key = hashlib.sha256(f"{self.admin_qq_id}:{message_id}".encode()).hexdigest()
            receipt = self.state / "qq_receipts" / key
            if receipt.exists():
                return "重复消息，已忽略。"
            # Claim before mutating state. Delivery retries must never hit a later batch.
            atomic_write(receipt, encode(now().isoformat()))
            match = _COMMAND.fullmatch(_text(event.get("message", event.get("raw_message"))))
            if not match or (match["prefix"] and match["suffix"]):
                return self._reply("无法识别唯一指令，请按清单示例回复。")
            action = _COMMANDS[match["command"]]
            bid = match["prefix"] or match["suffix"]
            if bid:
                if not batch.manifest_path(self.state, bid).is_file():
                    return self._reply("找不到指定批次，请核对批次号。")
                manifest = batch.load(self.state, bid)
                if manifest["status"] not in _ACTIVE:
                    return self._reply(f"{bid} 已结束（{manifest['status']}），不会重复执行。")
            else:
                pending = [b for b in batch.batches(self.state) if b["status"] in _ACTIVE]
                if not pending:
                    return self._reply("当前没有待审批批次，不会重复执行。")
                if len(pending) > 1:
                    return self._reply(
                        "有多个待审批批次，请指定批次号。\n" + "\n".join(b["id"] for b in pending)
                    )
                manifest = pending[0]
            return self._apply(manifest, action)

    def _reply(self, text):
        self.notifier.send(text)
        return text

    def _apply(self, manifest, action):
        bid = manifest["id"]
        if action == "details":
            return self._reply(_details(manifest))
        if action == "cancel":
            batch.cancel(self.state, manifest)
            return self._reply(f"{bid} 已取消此次更新。")
        if action in {"zip", "calculus"}:
            args = SimpleNamespace(
                only_course="calculus" if action == "calculus" else None,
                exclude_format="zip" if action == "zip" else None,
                exclude_item=None,
                reclassify=None,
                course=None,
                type=None,
                title=None,
            )
            batch.modify(self.state, manifest, args)
            return self._send_report(manifest, "清单已修改，原审批已撤销，请重新确认。\n")

        if action != "publish":
            raise ValueError("未知审批操作")
        report = self._report_path(manifest)
        if not report.exists() or read_json(report) != self._report_signature(manifest):
            return self._send_report(manifest, "清单尚未发送或已变更，请核对后重新确认。\n")
        if not batch.selected(manifest):
            return self._reply(f"{bid} 没有可发布条目，请人工修正或取消。")
        batch.approve(self.state, manifest, "GarlicBa")
        publisher.publish(
            self.state,
            manifest,
            self.public or Path(manifest["public"]),
            self.readme,
            self.changelog,
            self.storage,
        )
        return self._reply(f"{bid} 发布成功，已校验存储与公开索引。")
