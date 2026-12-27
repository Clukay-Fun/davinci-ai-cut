"""Decoded checks for the native caption proof and its one-word alternate."""

import subprocess
from contextlib import contextmanager

from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.plan import segments
from davinci_ai_cut.edit_orchestrator.verify import decoded_audio

from .captions import advance_width

W, H = 144, 256


@contextmanager
def _diff(a, b, *, transform=""):
    filters = (
        ";".join(
            f"[{i}:v]{transform if i == 0 else ''}"
            f"scale={W}:{H}:flags=area,format=gbrp,setpts=PTS-STARTPTS[p{i}]"
            for i in range(2)
        )
        + ";[p0][p1]blend=all_mode=difference:shortest=1"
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
        "gbrp",
        "-f",
        "rawvideo",
        "-",
    ]
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            yield proc.stdout
            require(proc.wait() == 0, "对照解码失败")
        finally:
            if proc.poll() is None:
                proc.terminate()


def _read(stream):
    frame = stream.read(W * H * 3)
    require(len(frame) == W * H * 3, "预览缺帧")
    return frame


def _bounds(layer):
    half = advance_width("字", layer["size"]) * layer["zoom"] / 2
    dx = max(half, advance_width(layer["text"], layer["size"]) * layer["zoom"] / 2)
    dy = half * W / H
    return (
        max(0, int(W * (layer["x"] - dx)) - 2),
        max(0, int(H * (1 - layer["y"] - dy)) - 2),
        min(W, int(W * (layer["x"] + dx)) + 3),
        min(H, int(H * (1 - layer["y"] + dy)) + 3),
    )


def _count(frame, box):
    x0, y0, x1, y1 = box
    region = b"".join(
        frame[y * W + x0 : y * W + x1]
        for plane in (0, H, 2 * H)
        for y in range(plane + y0, plane + y1)
    )
    return sum(region.translate(ABOVE))


ABOVE = bytes(int(x > 36) for x in range(256))


def _band_box(bg):
    y = 1 - bg["center_y"]
    dy = bg["height"] / 2
    return 0, max(0, int(H * (y - dy)) - 1), W, min(H, int(H * (y + dy)) + 2)


def _band_ink(path, lines, box, frames):
    """Require ink in each line separately. A changed background is insufficient."""
    _, top, _, bottom = box
    # Downsample at a higher resolution than the diff, preserving fine strokes.
    width, height = W * 3, H * 3
    size = width * (bottom - top) * 3 * 3
    areas = []
    for line in lines:
        x, y = line["x"], 1 - line["y"]
        dx = advance_width(line["text"], line["size"]) / 2
        dy = 0.15 * line["size"]
        left, right = max(0, int((x - dx) * width)), min(width, int((x + dx) * width) + 1)
        a = max(0, int((y - dy) * height) - top * 3)
        b = min((bottom - top) * 3, int((y + dy) * height) - top * 3 + 1)
        masks = [
            bytes(int(abs(x - channel) <= 65) for x in range(256))
            for channel in bytes.fromhex(line["ink"][1:])
        ]
        areas.append((a, b, left, right, masks))
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-xerror",
        "-nostdin",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-vf",
        f"scale={width}:{height}:flags=area,format=rgb24,crop=iw:{(bottom - top) * 3}:0:{top * 3}",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    minima = [size] * len(lines)
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            for frame in range(frames):
                image = proc.stdout.read(size)
                require(len(image) == size, "标题字色测量缺帧")
                for n, (a, b, left, right, masks) in enumerate(areas):
                    pixels = b"".join(
                        image[(i * width + left) * 3 : (i * width + right) * 3] for i in range(a, b)
                    )
                    r, g, blue = (
                        int.from_bytes(pixels[k::3].translate(mask), "little")
                        for k, mask in enumerate(masks)
                    )
                    count = (r & g & blue).bit_count()
                    require(count >= 12, f"标题第 {n + 1} 行缺少字色证据，帧 {frame}")
                    minima[n] = min(minima[n], count)
            require(not proc.stdout.read(1) and proc.wait() == 0, "标题字色测量帧数异常")
        finally:
            if proc.poll() is None:
                proc.terminate()
    return dict(frames=frames, min_pixels_per_line=minima, width=width, height=height)


def compare(a, b, plan, frames, *, revision=False):
    ops = plan["operations"]
    proof = {}
    active = {}
    for op in ops:
        for n, layer in enumerate(op["layers"]):
            if revision and (
                op["cue"] != plan["style"]["revision"]["cue"] or not layer["highlight"]
            ):
                continue
            key = f"{op['cue']}.{n + 1}"
            first, last = layer["start"], op["end"]
            proof[key] = {"start": first, "end": last, "peak": 0, "stable": 0}
            stable = layer["reveal"][-1][0] if layer["reveal"] else first
            for f in range(first, last):
                active.setdefault(f, []).append((key, _bounds(layer), stable))
    require(proof, "无可验证的字幕目标")
    heads = [] if revision else plan.get("headlines", [])
    lines = [line for head in heads for line in head["lines"]]
    titles = [_bounds(line | dict(zoom=1)) for line in lines]
    bg = lines[0].get("backdrop", {}) if lines else {}
    band = _band_box(bg) if "center_y" in bg else None
    title_hits = [0] * len(titles)
    control = 0
    maximum = 0
    # A registered crop moves every background edge, including the frames
    # without captions. Transform the diagnostic control before differencing.
    transform = ""
    if not revision and plan.get("crop"):
        from davinci_ai_cut.reference_style.calibration import balance_filter, framing_filter

        transform = framing_filter(plan["crop"])
        grades = plan.get("colors", [])
        if grades and all(v["params"] == grades[0]["params"] for v in grades):
            transform += balance_filter(grades[0]["params"])
    with _diff(a, b, transform=transform) if transform else _diff(a, b) as pipe:
        for f in range(frames):
            frame = _read(pipe)
            for n, box in enumerate(titles):
                if _count(frame, box) >= 10:
                    title_hits[n] += 1
            if f in active:
                for key, box, stable in active[f]:
                    changed = _count(frame, box)
                    proof[key]["peak"] = max(proof[key]["peak"], changed)
                    if f >= stable and changed >= 4:
                        proof[key]["stable"] += 1
                if revision:
                    # Compare the rest of the frame outside a small encoding halo.
                    x0, y0, x1, y1 = active[f][0][1]
                    halo = (max(0, x0 - 3), max(0, y0 - 3), min(W, x1 + 3), min(H, y1 + 3))
                    maximum = max(maximum, sum(frame.translate(ABOVE)) - _count(frame, halo))
            elif revision or not any(m["start"] < f < m["end"] - 1 for m in plan.get("moves", ())):
                if not revision and any(
                    m["kind"] == "dip" and m["start"] <= f < m["end"]
                    for m in plan.get("motion", ())
                ):
                    # The paired dip has its own direction and strength check.
                    continue
                changed = sum(frame.translate(ABOVE))
                if not revision and any(c["start"] <= f < c["end"] for c in plan.get("cards", ())):
                    changed -= _count(frame, (0, 0, W, H // 4))
                elif band:
                    changed -= _count(frame, band)
                elif titles:
                    # Remove only measured glyph rectangles, never the full top band.
                    for box in titles:
                        changed -= _count(frame, box)
                maximum = max(maximum, changed)
                control += 1
        require(not pipe.read(1), "额外渲染帧")
    absent = [k for k, d in proof.items() if not d["stable"]]
    require(not absent, f"稳定帧缺少字幕区域差异 {absent}")
    require(maximum < 120, f"字幕或修订区间外变化过大 {maximum}")
    evidence = dict(layers=proof, control_frames=control, control_max=maximum)
    if titles:
        require(all(n == frames for n in title_hits), f"全局标题区域差异缺帧 {title_hits}/{frames}")
        evidence["title_region_frames"] = title_hits
    if band:
        evidence["title_ink"] = _band_ink(b, lines, band, frames)
    return evidence


def preview(folder, tm, plan):
    before, after = folder / "before.mp4", folder / "after.mp4"
    frames = segments(tm)[-1][1]
    audio = decoded_audio(before, tm, frames)
    require(decoded_audio(after, tm, frames) == audio, "原声发生变化")
    return dict(frames=frames, audio=audio, caption_effect=compare(before, after, plan, frames))


def inspect(folder, bundle, tm, plan):
    proof = preview(folder, tm, plan)
    alternate = folder / "restored.mp4"
    require(decoded_audio(alternate, tm, proof["frames"]) == proof["audio"], "修订改变了原声")
    proof["revision"] = compare(
        folder / "after.mp4", alternate, plan, proof["frames"], revision=True
    )
    return proof
