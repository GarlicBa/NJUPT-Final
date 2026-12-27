"""Public output is always projected onto the shared schema, including nested rows."""

from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

from .files import ROOT, read_json

NAMES = ("courses", "materials", "updates", "aliases")


@lru_cache
def schema(name):
    folder = Path(__file__).parent / "schemas"
    if not folder.is_dir():
        folder = ROOT / "schemas"
    return read_json(folder / f"{name}.schema.json")


def projected(name, data):
    spec = schema(name)
    if not isinstance(data, dict if name == "aliases" else list):
        raise TypeError(f"{name} 索引结构不正确")
    if name == "aliases":
        keys = spec["additionalProperties"]["properties"]
        result = {k: {field: v[field] for field in keys if field in v} for k, v in data.items()}
    else:
        keys = spec["items"]["properties"]
        result = [{field: row[field] for field in keys if field in row} for row in data]
        if name == "materials":
            history = keys["versions"]["items"]["properties"]
            for row in result:
                if "versions" in row:
                    row["versions"] = [
                        {k: v[k] for k in history if k in v} for v in row["versions"]
                    ]
    Draft202012Validator(spec).validate(result)
    return result


def read_public(folder, *, fallback=None):
    # A fresh checkout can have only the website snapshot. Never seed a new
    # index from an incomplete set, or write either tree during a scan.
    if fallback is not None:
        if not any((folder / f"{name}.json").exists() for name in NAMES):
            folder = fallback
        count = sum((folder / f"{name}.json").exists() for name in NAMES)
        if count not in (0, len(NAMES)):
            raise ValueError("公开索引不完整，请核对四份 JSON")
    data = {}
    for name in NAMES:
        path = folder / f"{name}.json"
        if path.is_symlink():
            raise ValueError("禁止公开索引使用符号链接")
        value = read_json(path) if path.exists() else ({} if name == "aliases" else [])
        data[name] = projected(name, value)
        if name != "aliases":
            field = "slug" if name == "courses" else "id"
            if len({entry[field] for entry in data[name]}) != len(data[name]):
                raise ValueError(f"{name} 存在重复标识，拒绝覆盖")
    return data


def public_index(data):
    hashes = set()
    topics = {}
    for entry in data["materials"]:
        hashes.add(entry["sha256"])
        hashes.update(v["sha256"] for v in entry.get("versions", []))
        topics[entry["id"]] = entry["sha256"]
    return hashes, topics
