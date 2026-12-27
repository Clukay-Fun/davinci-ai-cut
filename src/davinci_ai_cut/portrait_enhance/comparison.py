"""One native bypass at a time. Distinguish a measured signal from acceptance."""

from collections import defaultdict
from contextlib import ExitStack
from statistics import fmean

from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.driver import PROBES, passes
from davinci_ai_cut.edit_orchestrator.verify import decoded_audio

from .check import _read, evidence, gradient, metrics, region


def _samples(op):
    usable = op["keys"][1:-1]
    for p in sorted({round((len(usable) - 1) * i / 4) for i in range(5)}):
        yield usable[p]


def _keys(op):
    return op["keys"][1:-1] if op["kind"] == "tone" else list(_samples(op))


def grade_frames(op):
    return sorted({op["start"], (op["start"] + op["end"]) // 2, op["end"] - 1})


def gap_frames(plan):
    """Check mask gates at lock boundaries, without extrapolating a missing face."""
    frames = {f for op in plan["portrait"] for f in (op["start"], op["end"] - 1)}
    for span in plan["intent"]["transfer"]["skipped"]:
        if span["effect"] == "portrait":
            frames.update(grade_frames(span))
    # Bound decoder filter size on heavily fragmented footage.
    return sorted(frames)[:: max(1, (len(frames) + 239) // 240)] if plan["portrait"] else []


def _residual(images, w, h):
    # A sparse grid over the full image avoids assuming where a lost face went.
    def grid(image):
        return [image[i * w : (i + 1) * w : 10] for i in range(0, 3 * h, 10)]

    reference = grid(images["after"])

    def change(frame):
        return fmean(
            abs(a - b)
            for row, ref in zip(grid(frame), reference, strict=True)
            for a, b in zip(row, ref, strict=True)
        )

    return {k: change(v) for k, v in images.items() if k not in ("after", "grade")}


def matches(op, proof):
    """A bare signal flag cannot replace same-window, same-frame evidence."""
    rows = proof.get("frames", [])
    return [p[0] for p in _keys(op)] == [r["frame"] for r in rows] and proof == window(op, rows)


def _detail(a, b, w, h, key):
    row = metrics(a, b, w, h, key)
    _, x, y, bw, bh = key
    radius = max(5, round(0.05 * bw * w))

    def stats(frame):
        patches = [
            region(frame, w, h, x + dx * bw, y + dy * bh, radius)
            for dx, dy in ((0, 0.46), (-0.27, -0.14), (0.27, -0.14))
        ]
        spread = fmean(
            fmean(abs(v - fmean_p) for v in p)
            for patch in patches
            for p in patch[1:]
            for fmean_p in [fmean(p)]
        )
        peak = max(max(p[0]) for p in patches)
        eye = region(frame, w, h, x - 0.20 * bw, y + 0.1 * bh, radius)
        return spread, peak, gradient(eye[0], 2 * radius)

    spread, peak, edge = stats(a)
    new, high, sharp = stats(b)
    return row | dict(
        spread_delta=new - spread,
        peak=high,
        clipped=int(high >= 235 and high > peak),
        edge_ratio=(sharp + 0.1) / (edge + 0.1),
    )


def conclude(kind, rows):
    result = evidence(kind, rows)
    values = result["median"]
    delta = values["mae"] - values["noise"]
    safe = all(r["background"] < 2 and not r["clipped"] for r in rows)
    if kind == "light":
        direction = values["light"] > values["noise"] + 0.5
    elif kind == "tone":
        direction = values["spread_delta"] < 0 and values["chroma_mae"] > values["noise_chroma"]
    else:
        direction = (
            0.72 * values["texture_before"] <= values["texture_after"]
            and values["edge_ratio"] >= 0.85
        )
    if not (safe and direction and delta > 0.02):
        result["signal"] = "inconclusive"
    return result | dict(frames=rows)


def window(op, rows):
    result = conclude(op["kind"], rows)
    if op["kind"] == "tone":
        # Very small chroma changes can reverse sign with the sampling schedule.
        # Keep both observations; a favorable subset cannot certify a window.
        selected = {k[0] for k in _samples(op)}
        sparse = conclude("tone", [r for r in rows if r["frame"] in selected])
        result["interior_signal"] = result["signal"]
        result["sparse"] = sparse
        if sparse["signal"] != "measured":
            result["signal"] = "inconclusive"
    return result


def compare(folder, tm, plan, proof):
    names = passes(plan)
    w, h = tm.source["display_width"], tm.source["display_height"]
    layers = {}
    grades = {}
    for name in names:
        path = folder / (name + ".mp4")
        require(decoded_audio(path, tm, proof["frames"]) == proof["audio"], "逐层开关改变原声")
    by_frame = defaultdict(list)
    for op in plan["portrait"]:
        for key in _keys(op):
            by_frame[key[0]].append((op, key))
    for op in plan["colors"]:
        for f in grade_frames(op):
            by_frame[f].append((op, None))
    gaps = {}
    checks = set(gap_frames(plan))
    targets = sorted(by_frame.keys() | checks)
    if targets:
        count = w * h * 3
        with ExitStack() as stack:
            pipes = {
                k: stack.enter_context(_read(folder / (k + ".mp4"), targets))
                for k in ["after", *names]
            }
            for f in targets:
                images = {PROBES.get(k, k): v.read(count) for k, v in pipes.items()}
                require(all(len(data) == count for data in images.values()), "局部旁路对照缺帧")
                on, control = images["after"], images["none"]
                if f in checks:
                    gaps[str(f)] = _residual(images, w, h)
                for op, key in by_frame[f]:
                    if key is None:

                        def wall(frame):
                            return [fmean(p) for p in region(frame, w, h, 0.14, 0.70, 16)]

                        neutral, base, current = map(wall, (images["grade"], control, on))
                        noise = max(abs(x - y) for x, y in zip(current, base, strict=True))
                        change = max(abs(x - y) for x, y in zip(current, neutral, strict=True))
                        grades.setdefault(op["id"], []).append(
                            dict(frame=f, off=neutral, on=current, noise=noise, delta=change)
                        )
                    else:
                        data = _detail(images[op["kind"]], on, w, h, key)
                        noise = metrics(control, on, w, h, key)
                        layers.setdefault(op["id"], []).append(
                            data
                            | dict(frame=f, noise=noise["mae"], noise_chroma=noise["chroma_mae"])
                        )
    return dict(
        portrait={o["id"]: window(o, layers[o["id"]]) for o in plan["portrait"]},
        grade_comparison=grades,
        gate_comparison=gaps,
        visual_passes=names,
    )
