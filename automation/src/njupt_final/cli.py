import argparse
import os
import sys
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from jsonschema import ValidationError

from . import probe
from .files import ROOT, disjoint, locked
from .pipeline import batch, publisher, scanner
from .pipeline.classifier import TYPES
from .qq.approval_bridge import QQApprovalBridge, QQPrivateNotifier
from .qq.collector import QQGroupFileCollector
from .qq.onebot_client import OneBotError, OneBotV11Client
from .qq.webhook_server import OneBotWebhookServer
from .storage import BACKENDS


def parser():
    cli = argparse.ArgumentParser(prog="njupt-final", description="邮你复习 · 本地资料审批")
    state = argparse.ArgumentParser(add_help=False)
    state.add_argument("--state-dir", type=Path, default=ROOT / "data/private")
    commands = cli.add_subparsers(dest="cmd", required=True)
    scan = commands.add_parser("scan", parents=[state])
    scan.add_argument("--inbox", type=Path, default=ROOT / "data/inbox")
    scan.add_argument("--public-dir", type=Path, default=ROOT / "data/public")
    scan.add_argument("--threshold", type=float, default=0.7)
    actions = commands.add_parser("batch").add_subparsers(dest="action", required=True)
    actions.add_parser("list", parents=[state])
    for name in ("show", "modify", "approve", "cancel"):
        action = actions.add_parser(name, parents=[state])
        action.add_argument("batch_id")
        if name == "approve":
            action.add_argument(
                "--admin", required=True, help="确认授权、隐私与版权后填写 GarlicBa"
            )
        if name == "modify":
            action.add_argument("--exclude-format", type=str.lower)
            action.add_argument("--exclude-item")
            action.add_argument("--only-course")
            action.add_argument("--reclassify")
            action.add_argument("--course")
            action.add_argument("--type", choices=list(TYPES))
            action.add_argument("--title")
    publish = commands.add_parser("publish", parents=[state])
    publish.add_argument(
        "--storage-backend", choices=BACKENDS, default=os.getenv("NJUPT_STORAGE_BACKEND") or "local"
    )
    publish.add_argument("batch_id")
    publish.add_argument("--dry-run", action="store_true")
    download = commands.add_parser("probe-download", help="顺序测速并校验公开下载源")
    download.add_argument("--url", action="append", required=True)
    download.add_argument("--expected-sha256")
    sync = commands.add_parser("qq-sync", parents=[state], help="增量采集已授权的群文件")
    sync.add_argument("--group-id", type=int, required=True)
    sync.add_argument("--inbox", type=Path, required=True)
    serve = commands.add_parser("qq-serve", help="监听 OneBot v11 签名私聊事件")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, help="默认 ONEBOT_WEBHOOK_PORT 或 8765")
    serve.add_argument("--repo-root", type=Path, help="仓库根目录，自动推送时须显式指定")
    serve.add_argument("--allow-non-loopback", action="store_true", help="允许监听非回环地址")
    notify = commands.add_parser("qq-notify", parents=[state], help="私聊发送批次审批清单")
    notify.add_argument("batch_id")
    reply = commands.add_parser("qq-reply", parents=[state], help="处理已验证的管理员私聊回复")
    reply.add_argument("--sender-qq", required=True)
    reply.add_argument("--text", required=True)
    reply.add_argument("--message-id", help="自动接入时传原始消息 ID 去重，手工调用默认每次一条")
    for command in (publish, reply):
        command.add_argument("--public-dir", type=Path)
        command.add_argument("--readme", type=Path, default=ROOT / "README.md")
        command.add_argument("--changelog", type=Path, default=ROOT / "CHANGELOG.md")
        command.add_argument(
            "--storage-dir",
            type=Path,
            default=ROOT / (os.getenv("NJUPT_LOCAL_STORAGE_DIR") or "data/storage"),
        )
    commands.add_parser("rollback", parents=[state]).add_argument("batch_id")
    return cli


def run(args, state):
    if args.cmd == "scan":
        manifest = scanner.scan(args.inbox, state, args.public_dir, args.threshold)
        batch.report(manifest)
        return
    if args.cmd == "batch" and args.action == "list":
        for manifest in batch.batches(state):
            print(manifest["id"], manifest["status"], len(manifest["items"]))
        return
    manifest = batch.load(state, args.batch_id)
    if args.cmd == "publish":
        publisher.publish(
            state,
            manifest,
            (args.public_dir or Path(manifest["public"])).resolve(),
            args.readme.absolute(),
            args.changelog.absolute(),
            args.storage_dir,
            args.dry_run,
            storage_backend=args.storage_backend,
        )
    elif args.cmd == "rollback":
        publisher.rollback(state, manifest)
    else:
        if args.action == "approve":
            batch.approve(state, manifest, args.admin)
        elif args.action == "modify":
            batch.modify(state, manifest, args)
        elif args.action == "cancel":
            batch.cancel(state, manifest)
        batch.report(manifest, verbose=args.action == "show")


def serve_qq(args, root, client, admin, notifier):
    state = root / "data/private"
    bridge = QQApprovalBridge(
        state,
        admin,
        notifier,
        readme=root / "README.md",
        changelog=root / "CHANGELOG.md",
        storage_dir=root / (os.getenv("NJUPT_LOCAL_STORAGE_DIR") or "data/storage"),
        public_dir=root / "data/public",
        web_data_dir=root / "web/src/data",
        repo_root=args.repo_root,
        auto_git_push=os.getenv("AUTO_GIT_PUSH") == "true",
    )
    collector = group_id = None
    if os.getenv("QQ_COLLECTOR_ENABLED") == "true":
        group_id = int(os.getenv("QQ_GROUP_ID") or 0)
        collector = QQGroupFileCollector(client, root / "data/inbox", state)
    port = args.port if args.port is not None else int(os.getenv("ONEBOT_WEBHOOK_PORT") or 8765)
    with OneBotWebhookServer(
        bridge,
        collector=collector,
        group_id=group_id,
        host=args.host,
        port=port,
        allow_non_loopback=args.allow_non_loopback,
    ) as server:
        print(f"OneBot Webhook 正在监听 {args.host}:{server.server_port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("停止监听，等待已接收的指令执行完毕。")


def run_qq(args):
    if args.cmd == "qq-serve":
        root = (args.repo_root or ROOT).resolve()
        load_dotenv(root / ".env", override=False, interpolate=False)
    # The collector and bridge already hold the state lock for each operation.
    if args.cmd == "qq-sync" and os.getenv("QQ_COLLECTOR_ENABLED") != "true":
        raise PermissionError("QQ 采集未开启，授权后请设置 QQ_COLLECTOR_ENABLED=true")
    base = os.getenv("ONEBOT_BASE_URL", "").strip()
    token = os.getenv("ONEBOT_TOKEN", "").strip()
    if not base or not token:
        raise ValueError("请配置 ONEBOT_BASE_URL 与 ONEBOT_TOKEN")
    client = OneBotV11Client(base, token, enabled=True)
    if args.cmd == "qq-sync":
        disjoint(args.inbox, args.state_dir, ROOT / "data/public")
        counts = QQGroupFileCollector(client, args.inbox, args.state_dir).sync(args.group_id)
        print("同步完成，下载 {downloaded}，跳过 {skipped}，标记缺失 {removed}。".format(**counts))
        return
    admin = os.getenv("ADMIN_QQ_ID")
    if not admin:
        raise ValueError("请配置 ADMIN_QQ_ID")
    notifier = QQPrivateNotifier(client, admin)
    if args.cmd == "qq-serve":
        return serve_qq(args, root, client, admin, notifier)
    if args.cmd == "qq-notify":
        QQApprovalBridge(args.state_dir, admin, notifier).notify_batch(args.batch_id)
        print("已私聊发送审批清单", args.batch_id)
        return
    bridge = QQApprovalBridge(
        args.state_dir,
        admin,
        notifier,
        readme=args.readme,
        changelog=args.changelog,
        storage_dir=args.storage_dir,
        public_dir=args.public_dir,
    )
    # This is a trusted local adapter, not an unauthenticated webhook.
    result = bridge.handle_event(
        {
            "post_type": "message",
            "message_type": "private",
            "user_id": args.sender_qq,
            "message_id": args.message_id if args.message_id is not None else uuid4().hex,
            "message": args.text,
        }
    )
    print(result)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.cmd == "probe-download":
            results = probe.probe_urls(args.url, args.expected_sha256)
            print(probe.format_report(results))
            return 0 if all(r.ok for r in results) else 1
        if args.cmd.startswith("qq-"):
            run_qq(args)
            return 0
        state = args.state_dir.resolve()
        if args.cmd == "scan":
            disjoint(args.inbox, state, args.public_dir)
            state.mkdir(mode=0o700, parents=True, exist_ok=True)
        elif not state.is_dir():
            if args.cmd == "batch" and args.action == "list":
                return 0
            raise ValueError("私有状态目录不存在")
        with locked(state):
            run(args, state)
    except ValidationError as exc:
        print(f"公开数据未通过 Schema 校验：{exc.json_path}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, OneBotError) as exc:
        print(f"操作失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
