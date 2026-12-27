"""Small, opt-in OneBot v11 HTTP client. No redirects, proxies or credential logging."""

import json
import time
import urllib.request
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit


class OneBotError(RuntimeError):
    """Sanitized error: neither signed download URLs nor OneBot responses are public."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _http_url(url):
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
        raise ValueError("仅支持无内嵌凭据的 HTTP(S) 地址")
    return parsed


class OneBotV11Client:
    def __init__(self, base_url="", token="", *, enabled=False, timeout=20, retries=2):
        if timeout <= 0 or retries < 0:
            raise ValueError("超时应为正数，重试次数不能为负")
        self.base_url = (base_url or "").strip().rstrip("/")
        self.enabled = enabled
        self.token = token
        self.timeout = timeout
        self.retries = retries
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def _check_enabled(self):
        if self.enabled is not True or not self.base_url:
            raise PermissionError("OneBot 未显式启用或缺少 base_url")
        parsed = _http_url(self.base_url)
        if parsed.query or parsed.fragment:
            raise ValueError("OneBot 地址不能包含查询参数或片段")

    def _post(self, action, **params):
        self._check_enabled()
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(
            f"{self.base_url}/{action}", json.dumps(params).encode(), headers
        )
        # A lost response does not imply a lost message. Never replay a send.
        attempts = 1 if action == "send_private_msg" else 1 + self.retries
        for attempt in range(attempts):
            try:
                with self._opener.open(req, timeout=self.timeout) as response:
                    result = json.load(response)
                if (
                    isinstance(result, dict)
                    and result.get("status") == "ok"
                    and type(result.get("retcode")) is int
                    and result["retcode"] == 0
                    and isinstance(result.get("data"), dict)
                ):
                    return result["data"]
            except HTTPError as exc:
                exc.close()
                if 400 <= exc.code < 500 and exc.code not in {408, 429}:
                    break
            except (OSError, HTTPException, ValueError):
                pass
            if attempt + 1 < attempts:
                time.sleep(min(0.25 * 2**attempt, 2))
        raise OneBotError(f"OneBot {action} 调用失败或响应无效")

    def get_group_root_files(self, group_id):
        return self._post("get_group_root_files", group_id=group_id)

    def get_group_files_by_folder(self, group_id, folder_id):
        return self._post("get_group_files_by_folder", group_id=group_id, folder_id=folder_id)

    def get_group_file_url(self, group_id, file_id, busid):
        url = self._post("get_group_file_url", group_id=group_id, file_id=file_id, busid=busid).get(
            "url"
        )
        if not isinstance(url, str) or not url:
            raise OneBotError("群文件直链不可用")
        return url

    def send_private_msg(self, user_id, message):
        # Filenames in detail reports are untrusted and may contain CQ codes.
        return self._post("send_private_msg", user_id=user_id, message=message, auto_escape=True)

    def open_download(self, url):
        """Stream a temporary URL without ever forwarding the API Bearer token."""
        self._check_enabled()
        _http_url(url)
        return self._opener.open(urllib.request.Request(url), timeout=self.timeout)
