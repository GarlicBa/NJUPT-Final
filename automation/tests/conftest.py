import re

import pytest

from njupt_final.cli import main
from njupt_final.files import read_json
from njupt_final.pipeline.batch import load


class Sandbox:
    def __init__(self, root, capsys):
        self.root = root
        self.capsys = capsys
        self.state = root / "private"
        self.public = root / "public"
        self.storage = root / "storage"
        self.inbox = root / "inbox"
        self.inbox.mkdir()
        self.readme = root / "README.md"
        self.changelog = root / "CHANGELOG.md"
        self.changelog.write_text("# 历史日志\n")
        sections = [
            f"<!-- AUTO:{k}:START -->\r\n原内容\r\n<!-- AUTO:{k}:END -->"
            for k in ("STATS", "COURSES", "UPDATES")
        ]
        self.readme.write_bytes(("\r\n手工行\r\n".join(["# [示例]", *sections, "末尾"])).encode())

    def add(self, name, content="[示例] 复习材料"):
        path = self.inbox / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def run(self, *args, ok=True):
        code = main([*map(str, args), "--state-dir", str(self.state)])
        out, err = self.capsys.readouterr()
        assert code == (0 if ok else 1), out + err
        return out + err

    def scan(self, *options):
        text = self.run("scan", "--inbox", self.inbox, "--public-dir", self.public, *options)
        assert "等待管理员确认" in text and "拟上传" in text
        return re.search("batch-[0-9a-f-]+", text)[0]

    def batch(self, bid):
        return load(self.state, bid)

    def items(self, bid):
        return self.batch(bid)["items"]

    def approve(self, bid, admin="GarlicBa", ok=True):
        return self.run("batch", "approve", bid, "--admin", admin, ok=ok)

    def publish(self, bid, *options, ok=True):
        return self.run(
            "publish",
            bid,
            "--readme",
            self.readme,
            "--changelog",
            self.changelog,
            "--storage-dir",
            self.storage,
            "--public-dir",
            self.public,
            *options,
            ok=ok,
        )

    def materials(self):
        return read_json(self.public / "materials.json")

    def snapshot(self):
        return {
            str(p.relative_to(self.root)): p.read_bytes() if p.is_file() else None
            for p in self.root.rglob("*")
        }


@pytest.fixture
def box(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("NJUPT_STORAGE_BACKEND", "local")
    monkeypatch.delenv("NJUPT_PUBLIC_BASE_URL", raising=False)
    return Sandbox(tmp_path, capsys)
