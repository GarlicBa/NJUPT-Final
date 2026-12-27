import re
from urllib.parse import quote, unquote, urlsplit


def safe_key(key: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*(?:/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)*", key):
        raise ValueError("非法存储对象路径")
    return key


def _url_base(value: str, name: str, *, allow_relative=False) -> str:
    """Validate an HTTPS origin and normalize an optional, already escaped path."""
    try:
        url = urlsplit(value)
        if not value.isprintable() or value != value.strip() or any(c in value for c in "?#\\"):
            raise ValueError
        if allow_relative and value.startswith("/") and not value.startswith("//"):
            origin = ""
        else:
            if url.scheme != "https" or not url.hostname or url.username is not None:
                raise ValueError
            host = url.hostname.encode("idna").decode("ascii")
            if ":" in host:  # urlsplit has validated the IPv6 literal
                host = f"[{host}]"
            elif not re.fullmatch(r"[a-zA-Z0-9.-]+", host):
                raise ValueError
            if url.port == 0 or url.netloc.endswith(":"):
                raise ValueError
            origin = f"https://{host}" + (f":{url.port}" if url.port else "")
        parts = url.path.rstrip("/").split("/")[1:]
        parts = [unquote(part, errors="strict") for part in parts]
        if any(
            part in {"", ".", ".."} or not part.isprintable() or re.search(r"[/\\%]", part)
            for part in parts
        ):
            raise ValueError
        return origin + "".join("/" + quote(part) for part in parts)
    except ValueError as exc:
        kind = "HTTPS 地址或站内路径" if allow_relative else "HTTPS 地址"
        raise ValueError(f"{name} 必须是有效{kind}，不能包含凭证、查询或片段") from exc


def _object_key(key: str, private: bool = False) -> str:
    # Legacy simple names are always scoped, never written at the public bucket root.
    if not private and "/" not in key and key not in {"private", "staging", "materials"}:
        key = "materials/" + safe_key(key)
    prefix = "staging/" if private else "materials/"
    if (
        not key.startswith(prefix)
        or any(part in {"", ".", ".."} for part in key.split("/"))
        or not key.isprintable()
        or "\\" in key
        or re.search(r"%[0-9a-fA-F]{2}", key)
    ):
        raise ValueError(f"非法存储对象路径，必须使用 {prefix} 前缀和未转义的对象名")
    return key
