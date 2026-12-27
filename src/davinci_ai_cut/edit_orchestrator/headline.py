"""A blank local alpha carrier. Only Resolve Text+ paints the headline."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .baseline import digest, fingerprint, load, require
from .store import publish
from .verify import tool


def carrier(folder, plan, tm):
    title = plan["headlines"][0]
    path = folder / "theme-alpha.mov"
    receipt = folder / "theme-alpha.json"
    count = title["end"]
    require(
        (tm.source["display_width"], tm.source["display_height"]) == (1080, 1920),
        "当前全局标题仅验证竖屏 1080×1920",
    )
    if not receipt.exists():
        # Generate no words, active pixels, audio or source content. Resolve needs a
        # duration-bearing video-only item for an editable composition on V2.
        with TemporaryDirectory(dir=folder) as scratch:
            tmp = Path(scratch) / path.name
            tool(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-n",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c=black@0:s=1080x1920:r={tm.fps},format=argb",
                    "-frames:v",
                    str(count),
                    "-an",
                    "-c:v",
                    "qtrle",
                    "-threads",
                    "2",
                    "-map_metadata",
                    "-1",
                    "-fflags",
                    "+bitexact",
                    "-flags:v",
                    "+bitexact",
                    str(tmp),
                ]
            )
            identity = fingerprint(tmp)
            if not path.exists():
                os.link(tmp, path)
            require(fingerprint(path) == identity, "透明层文件冲突")
            publish(receipt, dict(plan=digest(plan), identity=identity))
    return verify_carrier(folder, plan)


def verify_carrier(folder, plan):
    path = folder / "theme-alpha.mov"
    receipt = folder / "theme-alpha.json"
    require(
        receipt.is_file()
        and not receipt.is_symlink()
        and load(receipt) == dict(plan=digest(plan), identity=fingerprint(path)),
        "标题透明载体变化",
    )
    return str(path)


def verify_identity(q, r):
    ids = r["theme"].split(",")
    require(
        len(ids) == 2
        and len(set(ids)) == 2
        and all(ids)
        and not set(ids) & set(r["objects"].split(","))
        and r["theme"] == q.get("themeIdentity", r["theme"])
        and r.get("surfaceMode") == q.get("surfaceMode")
        and int(r["titleRows"]) == len(q["headline"]["lines"]),
        "全局标题回读不符",
    )
