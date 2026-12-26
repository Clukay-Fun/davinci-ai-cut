"""An explicit local illustration allowlist. No network fetching or supplied code."""

import os
import re
import subprocess
import tempfile
from pathlib import Path

from davinci_ai_cut.edit_orchestrator.baseline import fingerprint, load, require
from davinci_ai_cut.edit_orchestrator.store import publish

BUILTIN = ("phone", "message")


def catalog(assets):
    result = {
        name: dict(source="project", rights="local illustration", path=name) for name in BUILTIN
    }
    require(type(assets) is dict, "图源清单无效")
    for key, entry in assets.items():
        require(
            re.fullmatch("[A-Za-z0-9_-]{1,50}", key)
            and key not in result
            and set(entry) == {"path", "source", "rights", "sha256", "approved"}
            and entry["approved"] is True
            and entry["source"].strip()
            and entry["rights"].strip(),
            "插图须有授权和出处",
        )
        path = Path(entry["path"])
        require(
            path.resolve() == path
            and path.suffix.lower() == ".png"
            and path.stat().st_size <= 20_000_000
            and fingerprint(path)["sha256"] == entry["sha256"],
            "插图身份异常",
        )
        with path.open("rb") as stream:
            header = stream.read(24)
        require(
            header[:8] == b"\x89PNG\r\n\x1a\n"
            and header[12:16] == b"IHDR"
            and all(0 < int.from_bytes(header[i : i + 4], "big") <= 8192 for i in (16, 20)),
            "插图格式或尺寸无效",
        )
        result[key] = entry
    return result


def stage(folder, plan, tm):
    if not plan.get("cards"):
        return
    sources = catalog(plan["intent"].get("images", {}))
    ids = {c["asset"] for c in plan["cards"] if c["asset"]}
    alt = plan["intent"].get("replace_image")
    if alt:
        ids.add(alt)
    if not ids:
        return
    index = folder / "illustrations.json"
    if not index.exists():
        entries = {}
        for key in sorted(ids):
            path = folder / ("art-" + key + ".png")
            source = sources[key]
            with tempfile.TemporaryDirectory(dir=folder) as d:
                tmp = Path(d) / "asset.png"
                if source["source"] == "project" and key in BUILTIN:
                    src = key
                else:
                    src = str(Path(d) / "input.png")
                    Path(src).write_bytes(Path(source["path"]).read_bytes())
                    require(
                        fingerprint(Path(src))["sha256"] == source["sha256"], "图源在复制中改变"
                    )
                res = subprocess.run(
                    [
                        "/usr/bin/swift",
                        str(Path(__file__).with_name("illustration.swift")),
                        str(tm.source["display_width"]),
                        str(tm.source["display_height"]),
                        src,
                        str(tmp),
                    ],
                    capture_output=True,
                )
                require(not res.returncode and tmp.is_file(), "插图合成失败")
                if not path.exists():
                    os.link(tmp, path)
                require(fingerprint(path) == fingerprint(tmp), "插图目标冲突")
                entries[key] = fingerprint(path)
        publish(index, entries)
    entries = load(index)
    require(
        not index.is_symlink()
        and set(entries) == ids
        and all(fingerprint(folder / ("art-" + k + ".png")) == v for k, v in entries.items()),
        "本机插图产物改变",
    )
