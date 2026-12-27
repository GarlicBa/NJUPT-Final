"""One opt-in collection and report, for a local scheduler. No event listener or publication."""

import os
from pathlib import Path

from njupt_final.files import disjoint, locked
from njupt_final.pipeline import scanner
from njupt_final.qq.approval_bridge import QQApprovalBridge, QQPrivateNotifier
from njupt_final.qq.collector import QQGroupFileCollector
from njupt_final.qq.onebot_client import OneBotV11Client


def main():
    if os.getenv("SCHEDULE_ENABLED") != "true" or os.getenv("QQ_SYNC_ENABLED") != "true":
        print("定时采集未启用。")
        return
    root = Path(__file__).resolve().parents[2]
    inbox, state, public = (root / "data" / name for name in ("inbox", "private", "public"))
    disjoint(inbox, state, public)
    token = os.environ["ONEBOT_TOKEN"]
    if not token.strip():
        raise ValueError("请配置 OneBot 访问令牌")
    client = OneBotV11Client(os.environ["ONEBOT_BASE_URL"], token, enabled=True)
    admin = os.environ["ADMIN_QQ_ID"]
    bridge = QQApprovalBridge(state, admin, QQPrivateNotifier(client, admin))
    counts = QQGroupFileCollector(client, inbox, state).sync(int(os.environ["QQ_GROUP_ID"]))
    if not counts["downloaded"]:
        print("本轮无新增或更新的下载。")
        return
    with locked(state):
        manifest = scanner.scan(inbox, state, public)
    bridge.notify_batch(manifest["id"])
    print(manifest["id"], "已发送待审批清单。")


if __name__ == "__main__":
    main()
