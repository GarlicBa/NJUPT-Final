"""Signed OneBot v11 HTTP events. Only the queue worker touches the pipeline."""

import hmac
import ipaddress
import json
import logging
import os
import re
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Full, Queue
from threading import Thread

from ..files import disjoint, locked
from ..pipeline import scanner
from .approval_bridge import QQApprovalBridge, message_text, security_log
from .collector import QQGroupFileCollector

logger = logging.getLogger(__name__)
_SCAN = re.compile(r"(?:扫描群文件|扫一下群文件|检查新资料)(?:[ \t]+(.+))?")
_HELP = (
    "可发送“帮助”“状态”“扫描群文件 [一级目录名]”（或“扫一下群文件”“检查新资料”）、"
    "“查看详细清单”“先只更新高数资料”“压缩包暂时不要上传”“取消此次更新”。"
    "核实授权与隐私后回复“确认发布”或“好的，发布吧”。多批次请在指令前加批次号和空格。"
)


class _Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        # Never echo request lines, paths, bodies or signatures to the access log.
        pass

    def respond(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_body(self, limit=1024 * 1024):
        te = self.headers.get_all("Transfer-Encoding", [])
        lengths = self.headers.get_all("Content-Length", [])
        if te:
            if len(te) != 1 or te[0].strip().lower() != "chunked" or lengths:
                return None, 400
            chunks = []
            total = 0
            while True:
                line = self.rfile.readline(64)
                if not line or not line.endswith(b"\n"):
                    return None, 400
                size_hex = line.split(b";", 1)[0].strip()
                if not re.fullmatch(rb"[0-9a-fA-F]{1,8}", size_hex):
                    return None, 400
                chunk_len = int(size_hex, 16)
                if chunk_len == 0:
                    while True:
                        trailer = self.rfile.readline(1024)
                        if trailer in (b"", b"\r\n", b"\n"):
                            break
                    break
                total += chunk_len
                if total > limit:
                    return None, 413
                data = self.rfile.read(chunk_len)
                if len(data) != chunk_len:
                    return None, 400
                crlf = self.rfile.read(2)
                if crlf != b"\r\n":
                    return None, 400
                chunks.append(data)
            return b"".join(chunks), 200
        if len(lengths) != 1 or not re.fullmatch("[0-9]{1,9}", lengths[0]):
            return None, 400
        size = int(lengths[0])
        if size > limit:
            return None, 413
        raw = self.rfile.read(size)
        if len(raw) != size:
            return None, 400
        return raw, 200

    def do_POST(self):
        state = self.server.bridge.state
        signatures = self.headers.get_all("X-Signature", [])
        if len(signatures) != 1 or not re.fullmatch(r"sha1=[0-9a-fA-F]{40}", signatures[0]):
            security_log(state, "invalid_signature" if signatures else "missing_signature")
            return self.respond(403)
        raw, status = self._read_body()
        if raw is None:
            return self.respond(status)
        expected = hmac.digest(self.server.secret, raw, "sha1")
        if not hmac.compare_digest(expected, bytes.fromhex(signatures[0][5:])):
            security_log(state, "invalid_signature")
            return self.respond(403)
        try:
            event = json.loads(raw)
        except (ValueError, RecursionError):
            return self.respond(400)
        if not isinstance(event, dict):
            return self.respond(400)
        if event.get("post_type") != "message":
            return self.respond(200)
        try:
            self.server.bridge.authorize(event)
        except PermissionError:
            return self.respond(200)
        mid = event.get("message_id")
        if type(mid) not in (str, int) or not str(mid).strip():
            security_log(state, "invalid_message_id")
            return self.respond(400)
        try:
            self.server.jobs.put_nowait(event)
        except Full:
            return self.respond(503)
        self.respond(200)


class OneBotWebhookServer(ThreadingHTTPServer):
    # Join all short-lived HTTP handlers before draining the queue on close.
    daemon_threads = False

    def __init__(
        self,
        bridge: QQApprovalBridge,
        *,
        collector: QQGroupFileCollector | None = None,
        group_id: int | None = None,
        secret: str | None = None,
        host="127.0.0.1",
        port=8765,
        allow_non_loopback=False,
    ):
        secret = os.getenv("ONEBOT_WEBHOOK_SECRET", "") if secret is None else secret
        if not secret.strip():
            raise ValueError("请配置非空 ONEBOT_WEBHOOK_SECRET")
        self.secret = secret.encode()
        address = ipaddress.ip_address("127.0.0.1" if host == "localhost" else host)
        if not address.is_loopback and allow_non_loopback is not True:
            raise ValueError("默认仅允许绑定回环地址")
        if address.version == 6:
            self.address_family = socket.AF_INET6
        if not 0 <= port <= 65535:
            raise ValueError("Webhook 端口超出范围")
        if collector is not None:
            if group_id is None or type(group_id) is not int or group_id <= 0:
                raise ValueError("请配置 QQ_GROUP_ID")
            if bridge.public is None or bridge.state != collector.state:
                raise ValueError("请指定公开目录，并为采集与审批使用同一私有目录")
            paths = [collector.inbox, bridge.state, bridge.public, bridge.storage]
            if bridge.web_data_dir is not None:
                paths.append(bridge.web_data_dir)
            disjoint(*paths)
        self.bridge = bridge
        self.collector = collector
        self.group_id = group_id
        self.jobs = Queue(maxsize=128)
        super().__init__((str(address), port), _Handler)
        self.worker = Thread(target=self._work, name="onebot-worker", daemon=True)
        self.worker.start()

    def server_close(self):
        super().server_close()
        if getattr(self, "worker", None) and self.worker.is_alive():
            self.jobs.put(None)
            self.worker.join()

    def _work(self):
        while True:
            event = self.jobs.get()
            try:
                if event is None:
                    return
                self._dispatch(event)
            except Exception as exc:  # noqa: BLE001 - isolate each job in the sole worker
                # Third-party errors may include URLs, credentials or filenames.
                logger.error("QQ 指令处理异常 (%s)", type(exc).__name__)
                try:
                    self.bridge.notifier.send("处理指令时出错，请检查本机日志与批次状态。")
                except Exception:  # noqa: BLE001 - notifier failures cannot stop the queue
                    logger.error("QQ 私聊通知失败")
            finally:
                self.jobs.task_done()

    def _dispatch(self, event):
        bridge = self.bridge
        text = message_text(event)
        scan = _SCAN.fullmatch(text)
        if not scan and text not in {"帮助", "状态"}:
            return bridge.handle_event(event)
        with locked(bridge.state):
            if not bridge.claim(event):
                return
            if not scan:
                count = len(bridge.pending())
        if not scan:
            backend = os.getenv("NJUPT_STORAGE_BACKEND") or "local"
            return bridge.notifier.send(f"待审批批次 {count}，存储后端 {backend}。\n{_HELP}")
        if self.collector is None:
            return bridge.notifier.send("采集未开启，请配置 QQ_COLLECTOR_ENABLED 和 QQ_GROUP_ID。")
        self.collector.sync(self.group_id, folder_filter=scan[1])
        with locked(bridge.state):
            manifest = scanner.scan(
                self.collector.inbox,
                bridge.state,
                bridge.public,
                paths=self.collector.synced_paths,
                web_data_dir=bridge.web_data_dir,
            )
        if manifest is None:
            return bridge.notifier.send("本次未发现新增或变更文件。")
        return bridge.notify_batch(manifest["id"])
