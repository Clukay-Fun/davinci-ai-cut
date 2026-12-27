"""Measure actual face movement and margins in the decoded output."""

import subprocess
from statistics import median

from davinci_ai_cut.edit_orchestrator.baseline import require

from .moves import caption_top, project, safe, zoom
from .track import locate, subject


def evaluate(move, source, rendered, top):
    peak = max(p[1] for p in move["keys"])
    ratios, errors = [], []
    for f in sorted({int(f) for f in source if move["start"] <= int(f) < move["end"]}):
        original = subject(source[str(f)])
        observed = subject(rendered[str(f)])
        require(original and observed and safe(observed, top), "构图后人脸缺失或余量不足")
        expected = project(original, move, f)
        error = max(abs(x - y) for x, y in zip(expected, observed, strict=True))
        require(error < 0.044, "实际构图偏离计划")
        errors.append(error)
        if zoom(move, f) >= peak - 0.005:
            ratios.append((observed[2] - observed[0]) / (original[2] - original[0]))
    require(
        ratios and abs(median(ratios) - peak) < min(0.055, (peak - 1) * 0.68),
        "未看到预期的主体缩放",
    )
    return dict(
        id=move["id"],
        samples=len(errors),
        max_error=max(errors),
        expected_scale=peak,
        observed_scale=median(ratios),
    )


def edges(image, width):
    return image[:width], image[-width:], image[::width], image[width - 1 :: width]


def check_frame(a, b, width, f, reset, card=False):
    for old, new in zip(edges(a, width), edges(b, width), strict=True):
        require(not (sum(new) < len(new) * 9 and sum(old) > len(old) * 28), f"构图出现新暗边 {f}")
    if reset:
        # Compare the upper half above the caption band at both neutral endpoints.
        n = len(a) // 2
        start = len(a) // 4 if card else 0
        diff = sum(abs(x - y) for x, y in zip(a[start:n], b[start:n], strict=True)) / (n - start)
        require(diff < 3.0, f"构图复位偏差 {f}")
        return diff


def edges_and_returns(a, b, frames, moves, cards=()):
    endpoints = {frame for m in moves for frame in (m["start"], m["end"] - 1)}
    reset = {}
    width, height = 144, 256
    size = width * height
    filters = (
        ";".join(
            f"[{i}:v]scale={width}:{height}:flags=area,format=gray,setpts=PTS-STARTPTS[v{i}]"
            for i in range(2)
        )
        + ";[v0][v1]vstack=shortest=1"
    )
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(a),
        "-i",
        str(b),
        "-filter_complex",
        filters,
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "-",
    ]
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            for f in range(frames):
                old, new = proc.stdout.read(size), proc.stdout.read(size)
                require(len(old) == len(new) == size, "边界检查缺帧")
                error = check_frame(
                    old,
                    new,
                    width,
                    f,
                    f in endpoints,
                    f in endpoints and any(c["start"] <= f < c["end"] for c in cards),
                )
                if error is not None:
                    reset[str(f)] = error
            require(not proc.stdout.read(1) and proc.wait() == 0, "边界帧数异常")
        finally:
            if proc.poll() is None:
                proc.terminate()
    return dict(edge_frames=frames, reset_errors=reset)


def inspect(path, tm, plan):
    aspect = tm.source["display_width"] / tm.source["display_height"]
    targets = {int(f): int(f) for f in plan["tracks"]}
    observed = locate(path, targets)
    moves = []
    for move in plan["moves"]:
        top = caption_top(
            [
                c
                for c in plan["operations"]
                if move["start"] < c["end"] and move["end"] > c["start"]
            ],
            aspect,
        )
        moves.append(evaluate(move, plan["tracks"], observed, top))
    uncovered = []
    for f, row in observed.items():
        box = subject(row)
        if not box:
            uncovered.append(int(f))
            continue
        active = [c for c in plan["operations"] if c["start"] <= int(f) < c["end"]]
        require(not active or box[1] > caption_top(active, aspect), "人脸与字幕保护区重叠")
    proof = dict(samples=len(observed), unlocated=uncovered, moves=moves)
    if "transfer" in plan.get("intent", {}):
        proof["current"] = current_framing(plan, observed, aspect)
    return proof


def current_framing(plan, observed, aspect):
    """Compare actual post-render boxes to the projection, not to source coordinates."""
    rows = []
    missing = []
    for f, expected in plan["screen"].items():
        if not expected:
            continue
        actual = subject(observed.get(f, []))
        if not actual:
            missing.append(int(f))
            continue
        active = [c for c in plan["operations"] if c["start"] <= int(f) < c["end"]]
        margin = actual[1] - caption_top(active, aspect)
        rows.append(
            dict(
                frame=int(f),
                width=actual[2] - actual[0],
                center=(actual[2] + actual[0]) / 2,
                face_top=1 - actual[3],
                safe=safe(actual, 0) and margin > 0,
                caption_gap=margin if active else None,
                error=max(abs(a - b) for a, b in zip(actual, expected, strict=True)),
            )
        )
    return dict(
        samples=rows,
        missing=missing,
        face_width=median(r["width"] for r in rows) if rows else None,
        max_error=max((r["error"] for r in rows), default=None),
    )
