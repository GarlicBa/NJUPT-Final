"""Stream public HTTP downloads and compare sources without writing any files."""

import argparse
import hashlib
import json
import math
import re
import socket
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from http.client import HTTPException
from time import perf_counter
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


@dataclass
class ProbeResult:
    url: str
    dns_ms: float | None = None
    ttfb_ms: float | None = None
    total_ms: float = 0.0
    bytes_downloaded: int = 0
    speed_kbps: float = 0.0  # Decimal kilobytes per second, including initial latency.
    status_code: int | None = None
    accept_ranges: bool | None = None
    range_supported: bool | None = None
    range_error: str | None = None
    sha256: str | None = None
    sha256_ok: bool | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status_code == 200 and self.error is None

    def as_dict(self) -> dict:
        return {**asdict(self), "ok": self.ok}


def _get(url, timeout, **headers):
    request = Request(url, headers={"Accept-Encoding": "identity", **headers})
    return urlopen(request, timeout=timeout)


def _check_range(result, first_bytes, timeout):
    # Check a nonzero offset where possible. A 200 fallback may be a very large file.
    offset = len(first_bytes) - 1
    span = f"{offset}-{offset}"
    result.range_supported = False
    try:
        with _get(result.url, timeout, Range=f"bytes={span}") as response:
            expected = f"bytes {span}/{result.bytes_downloaded}"
            if response.status != 206:
                result.range_error = f"Range 请求返回 HTTP {response.status}"
            elif response.headers.get("Content-Range", "").lower() != expected:
                result.range_error = "Content-Range 与请求不符"
            elif response.read(2) != first_bytes[offset:]:
                result.range_error = "分段内容不符"
            else:
                result.range_supported = True
    except HTTPError as exc:
        exc.close()
        result.range_error = f"Range 请求返回 HTTP {exc.code}"
    except (OSError, HTTPException, ValueError) as exc:
        result.range_error = str(exc)


def probe_download_url(url, expected_sha256=None, timeout=15.0, check_range=True) -> ProbeResult:
    """Measure a full GET. DNS preflight and optional range GET are timed separately."""
    result = ProbeResult(url)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout 必须是正数")
    if expected_sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ValueError("预期 SHA-256 必须为 64 位十六进制字符串")

    start = None
    first_bytes = b""
    try:
        target = urlsplit(url)
        if (
            target.scheme not in {"http", "https"}
            or not target.hostname
            or target.username is not None
        ):
            raise ValueError("请输入不含凭证的 HTTP(S) 公开下载地址")
        port = target.port or (443 if target.scheme == "https" else 80)
        dns_start = perf_counter()
        try:
            socket.getaddrinfo(target.hostname, port, type=socket.SOCK_STREAM)
        finally:
            result.dns_ms = (perf_counter() - dns_start) * 1000

        digest = hashlib.sha256()
        start = perf_counter()
        with _get(url, timeout) as response:
            result.status_code = response.status
            if response.status != 200:
                raise ValueError(f"完整下载返回 HTTP {response.status}")
            result.accept_ranges = "bytes" in {
                s.strip().lower() for s in response.headers.get("Accept-Ranges", "").split(",")
            }
            chunk = response.read(1)
            result.ttfb_ms = (perf_counter() - start) * 1000
            while chunk:
                if len(first_bytes) < 2:
                    first_bytes += chunk[: 2 - len(first_bytes)]
                digest.update(chunk)
                result.bytes_downloaded += len(chunk)
                chunk = response.read(128 * 1024)
            length = response.headers.get("Content-Length")
            if length is not None and int(length) != result.bytes_downloaded:
                raise ValueError("下载不完整，实际字节数与 Content-Length 不符")
            result.sha256 = digest.hexdigest()
            if expected_sha256 is not None:
                result.sha256_ok = result.sha256 == expected_sha256.lower()
                if not result.sha256_ok:
                    result.error = "SHA-256 不匹配"
    except HTTPError as exc:
        exc.close()
        result.status_code = exc.code
        result.error = f"HTTP {exc.code} {exc.reason}"
    except (OSError, HTTPException, ValueError) as exc:
        result.error = str(exc) or type(exc).__name__
    finally:
        if start is not None:
            result.total_ms = (perf_counter() - start) * 1000
            if result.total_ms > 0:
                result.speed_kbps = result.bytes_downloaded / result.total_ms

    if check_range and result.ok and first_bytes:
        _check_range(result, first_bytes, timeout)
    return result


def probe_urls(
    urls: Iterable[str], expected_sha256=None, timeout=15.0, check_range=True
) -> list[ProbeResult]:
    """Probe replicas sequentially so they do not compete for bandwidth."""
    return [probe_download_url(url, expected_sha256, timeout, check_range) for url in urls]


def format_report(results: Iterable[ProbeResult]) -> str:
    def ms(value):
        return "—" if value is None else f"{value:.1f} ms"

    def flag(value):
        return {None: "未测", True: "是", False: "否"}[value]

    lines = []
    for r in results:
        lines.append(
            f"{r.url}\n  HTTP {r.status_code or '—'} | DNS {ms(r.dns_ms)} | "
            f"TTFB {ms(r.ttfb_ms)} | 总耗时 {ms(r.total_ms)} | "
            f"{r.bytes_downloaded} B | {r.speed_kbps:.1f} KB/s\n"
            f"  声明分段 {flag(r.accept_ranges)} | 断点续传 {flag(r.range_supported)} | "
            f"SHA-256 校验 {flag(r.sha256_ok)}"
            + (f" | 下载失败：{r.error}" if r.error else "")
            + (f" | {r.range_error}" if r.range_error else "")
        )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="顺序测速同一公开文件的主源与镜像")
    parser.add_argument("urls", nargs="+")
    parser.add_argument("--sha256")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--no-range", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        results = probe_urls(args.urls, args.sha256, args.timeout, not args.no_range)
    except ValueError as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps([r.as_dict() for r in results], ensure_ascii=False, indent=2))
    else:
        print(format_report(results))
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
