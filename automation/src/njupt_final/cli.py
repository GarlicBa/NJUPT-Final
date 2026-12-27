import argparse
import os
import sys
from pathlib import Path

from jsonschema import ValidationError

from .files import ROOT, disjoint, locked
from .pipeline import batch, publisher, scanner
from .pipeline.classifier import TYPES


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
    publish.add_argument("batch_id")
    publish.add_argument("--dry-run", action="store_true")
    publish.add_argument("--public-dir", type=Path)
    publish.add_argument("--readme", type=Path, default=ROOT / "README.md")
    publish.add_argument("--changelog", type=Path, default=ROOT / "CHANGELOG.md")
    publish.add_argument(
        "--storage-dir",
        type=Path,
        default=ROOT / os.getenv("NJUPT_LOCAL_STORAGE_DIR", "data/storage"),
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


def main(argv=None):
    args = parser().parse_args(argv)
    state = args.state_dir.resolve()
    try:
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
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"操作失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
