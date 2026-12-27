"""Vision operates on local, display-oriented frames. Coordinates start at lower left."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.plan import segments
from davinci_ai_cut.edit_orchestrator.verify import video_selector


def frames(tm):
    step = max(1, int(tm.fps / 5))
    return {
        f: src + f - a for a, b, src in segments(tm) for f in sorted({*range(a, b, step), b - 1})
    }


def run(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=240)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("人脸定位超时") from exc
    require(result.returncode == 0, f"人脸定位失败 {result.stderr[:600]}")
    return result.stdout


def _sum(terms):
    if len(terms) <= 20:
        return "(" + "+".join(terms) + ")"
    mid = len(terms) // 2
    return "(" + _sum(terms[:mid]) + "+" + _sum(terms[mid:]) + ")"


def locate(path, targets, stream_index=None):
    require(targets and len(targets) <= 12000, "采样范围异常")
    found = {}
    with TemporaryDirectory() as folder:
        pairs = sorted(targets.items(), key=lambda x: x[1])
        expr = _sum([f"eq(n\\,{i})" for _, i in pairs])
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-xerror",
                "-i",
                str(path),
                "-map",
                video_selector(stream_index),
                "-vf",
                f"select={expr},scale=400:-2:flags=area",
                "-fps_mode",
                "passthrough",
                "-q:v",
                "2",
                folder + "/%06d.jpg",
            ]
        )
        files = sorted(Path(folder).glob("*.jpg"))
        require(len(files) == len(pairs), "人脸采样缺帧")
        for offset in range(0, len(files), 512):
            batch = files[offset : offset + 512]
            out = run(
                ["/usr/bin/swift", str(Path(__file__).with_name("faces.swift")), *map(str, batch)]
            )
            for (f, _), row in zip(pairs[offset : offset + 512], out.splitlines(), strict=True):
                found[str(f)] = [[round(x, 5) for x in face] for face in json.loads(row)]
    return found


def subject(faces):
    if len(faces) != 1:
        return None
    x, y, u, v, c = faces[0]
    if c < 0.7 or not (
        0 <= x < u <= 1 and 0 <= y < v <= 1 and 0.12 < u - x < 0.78 and 0.06 < v - y < 0.7
    ):
        return None
    return [x, y, u, v]
