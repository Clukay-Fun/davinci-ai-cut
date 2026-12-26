"""Measure localized change on an alternate render. Never infer user perception."""

import subprocess
from contextlib import contextmanager
from statistics import fmean, median

from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.verify import decoded_audio
from davinci_ai_cut.smart_reframe.track import _sum


@contextmanager
def _read(path, targets):
    expr = _sum([f"eq(n\\,{n})" for n in targets])
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(path),
        "-vf",
        f"select={expr}",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "yuv444p",
        "-f",
        "rawvideo",
        "-",
    ]
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            yield proc.stdout
            require(not proc.stdout.read(1) and proc.wait() == 0, "对照帧数异常")
        finally:
            if proc.poll() is None:
                proc.terminate()


def region(image, w, h, x, y, r):
    cx, cy = round(x * w), round((1 - y) * h)
    require(r >= 4 and r <= cx < w - r and r <= cy < h - r, "人像采样越界")
    return tuple(
        b"".join(
            image[i * w + cx - r : i * w + cx + r] for i in range(cy - r + k * h, cy + r + k * h)
        )
        for k in range(3)
    )


def gradient(pixels, width):
    return fmean(
        abs(v - u) for i, (u, v) in enumerate(zip(pixels, pixels[1:], strict=False), 1) if i % width
    )


def metrics(before, after, w, h, key):
    _, x, y, bw, bh = key
    r = max(4, round(min(bw * w, bh * h) * 0.044))
    samples = []
    for dx, dy in ((0, 0.46), (-0.27, -0.14), (0.27, -0.14)):
        old, new = (region(img, w, h, x + dx * bw, y + dy * bh, r) for img in (before, after))
        change = [
            fmean(abs(a - b) for a, b in zip(p, q, strict=True))
            for p, q in zip(old, new, strict=True)
        ]
        diffs = [gradient(q, 2 * r) - gradient(p, 2 * r) for p, q in zip(old, new, strict=True)]
        samples.append(
            dict(
                light=fmean(new[0]) - fmean(old[0]),
                texture=diffs[0],
                chroma=fmean(diffs[1:]),
                mae=fmean(change),
                chroma_mae=fmean(change[1:]),
                texture_before=gradient(old[0], 2 * r),
                texture_after=gradient(new[0], 2 * r),
            )
        )
    # Two far patches control for independent encoder noise, not a full matte.
    bg = []
    for xx in (0.08, 0.92):
        a, b = (region(img, w, h, xx, 0.78, r) for img in (before, after))
        bg.append(fmean(abs(i - j) for i, j in zip(b"".join(a), b"".join(b), strict=True)))
    return {k: fmean(row[k] for row in samples) for k in samples[0]} | dict(background=fmean(bg))


def evidence(kind, rows):
    values = {k: median(row[k] for row in rows) for k in rows[0]}
    bound = values["background"] < 2 and values["mae"] < 12
    signal = {
        "light": values["light"] > 0.5,
        "tone": values["chroma_mae"] > values["background"] and values["chroma"] < 0,
        "soften": values["texture"] < 0 and values["mae"] > values["background"],
    }
    return dict(
        samples=len(rows),
        median=values,
        signal="measured" if bound and signal[kind] else "inconclusive",
        naturalness="pending",
        occlusion="not_tested",
    )


def compare_portrait(folder, bundle, tm, plan, proof):
    w, h = (tm.source[k] for k in ("display_width", "display_height"))
    count = w * h * 3
    off, on = folder / "restored.mp4", folder / "after.mp4"
    require(decoded_audio(off, tm, proof["frames"]) == proof["audio"], "旁路后原声异常")
    sample = {k[0]: (op, k) for op in plan["portrait"] for k in op["keys"][1:-1]}
    rows = {op["id"]: [] for op in plan["portrait"]}
    targets = sorted(sample)
    with _read(off, targets) as before, _read(on, targets) as after:
        for f in targets:
            op, key = sample[f]
            a, b = before.read(count), after.read(count)
            require(len(a) == len(b) == count, "人像对照缺帧")
            rows[op["id"]].append(metrics(a, b, w, h, key))
    summary = {op["id"]: evidence(op["kind"], rows[op["id"]]) for op in plan["portrait"]}
    require(all(v["median"]["background"] < 2 for v in summary.values()), "人像背景异常")
    return proof | dict(portrait=summary, reopen="strength_zero_readback_and_render")
