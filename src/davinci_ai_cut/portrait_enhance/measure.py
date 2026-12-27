"""Local-only measurements on upright frames of the admitted video stream."""

import json
import subprocess
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.plan import segments
from davinci_ai_cut.smart_reframe.track import run, subject


def metadata(bundle, tm):
    index = tm.source["video_stream_index"]
    tags = json.loads(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                str(index),
                "-show_entries",
                "stream=index,width,height,color_space,color_range,color_transfer,color_primaries,pix_fmt",
                "-of",
                "json",
                str(bundle["video"]),
            ]
        )
    )["streams"]
    require(len(tags) == 1 and tags[0]["index"] == index, "测量主流不符")
    return {k: v for k, v in tags[0].items() if k != "side_data_list"}


def _source(bundle, tm):
    return [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(bundle["video"]),
        "-map",
        f"0:{tm.source['video_stream_index']}",
    ]


def detect(bundle, tm):
    """Check every retained frame, including both sides of a cut."""
    spans = segments(tm)
    require(0 < spans[-1][1] <= 12000, "逐帧视觉测量超限")
    expr = "+".join(f"between(n\\,{src}\\,{src + b - a - 1})" for a, b, src in spans)
    result = []
    with TemporaryDirectory() as folder:
        run(
            [
                *_source(bundle, tm),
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
        require(len(files) == spans[-1][1], "保留段视觉采样缺帧")
        for i in range(0, len(files), 384):
            out = run(
                [
                    "/usr/bin/swift",
                    str(Path(__file__).with_name("observe.swift")),
                    *map(str, files[i : i + 384]),
                ]
            )
            for line in out.splitlines():
                faces, hands = json.loads(line)
                result.append(
                    dict(
                        faces=[[round(x, 5) for x in face] for face in faces],
                        hands=[[round(x, 5) for x in hand] for hand in hands],
                    )
                )
    require(len(result) == len(files), "人脸/手势帧数不符")
    return result


# Measurements in 8-bit display RGB. The detector and FFmpeg both see the
# upright image. No estimate of illuminant Kelvin or biometric identity.
W, H = 270, 480


def _sample(img, x, y):
    k = (y * W + x) * 3
    return tuple(img[k : k + 3])


def _stats(pixels):
    def triple(rgb):
        r, g, b = rgb
        return (54 * r + 183 * g + 19 * b) // 256, r - g, g - b

    def quantiles(vals):
        vals = sorted(vals)
        return [vals[round((len(vals) - 1) * p)] for p in (0.05, 0.5, 0.95)]

    return [quantiles(v) for v in zip(*(triple(p) for p in pixels), strict=True)]


def patches(img, box):
    x, y, u, v = box
    w, h = (u - x) * W, (v - y) * H
    cx, cy = (x + u) * W / 2, (1 - (y + v) / 2) * H
    pixels = []
    texture = []
    zones = []
    # Small inner patches only, avoiding eyes, glasses, lips and contour.
    for dx, dy in ((0, 0.46), (-0.27, -0.14), (0.27, -0.14)):
        a, b = round(cx + dx * w), round(cy - dy * h)
        n = len(pixels)
        for j in range(b - 3, b + 4):
            for i in range(a - 3, a + 4):
                r, g, blue = rgb = _sample(img, i, j)
                if 28 < g < 246 and 2 < r - g < 90 and -7 < g - blue < 75 and r < 254:
                    pixels.append(rgb)
                    texture.append(abs(g - _sample(img, i + 1, j)[1]))
        zones.append(len(pixels) - n)
    out = dict(valid=round(len(pixels) / 147, 4), zones=zones)
    if pixels:
        out.update(distribution=_stats(pixels), gradient=round(sum(texture) / len(texture), 3))
    # Approximate hairline against the measured upper background, fall
    # back to a conservative face-box margin in low contrast scenes.
    top = round((1 - v) * H)

    def level(row):
        return median(_sample(img, round(cx + dx * w), row)[1] for dx in (-0.12, 0, 0.12))

    edges = [
        (level(j - 2) - level(j + 2), j)
        for j in range(max(2, top - round(h * 0.8)), top - round(h * 0.13))
    ]
    contrast, edge = max(edges, default=(0, 0))
    out["headroom"] = round(edge / H, 5) if contrast > 45 else None
    return out


def sample(img, obs):
    grid = [_sample(img, x, y) for x in range(5, W, 10) for y in range(5, H, 10)]
    back = [
        _sample(img, x, y)
        for x in range(10, W, 10)
        for y in range(20, 200, 10)
        if x < W * 0.23 or x > W * 0.77 or y < H * 0.2
    ]
    neutral = [p for p in back if min(p) > 95 and max(p) < 249 and max(p) - min(p) < 24]
    obs.update(
        levels=_stats(grid),
        background=_stats(back),
        neutral_count=len(neutral),
        neutral=[median(s) for s in zip(*neutral, strict=True)] if len(neutral) > 16 else None,
    )
    face = subject([f[:5] for f in obs["faces"]])
    if face and min(face) > 0.08 and max(face) < 0.92:
        obs["skin"] = patches(img, face)


def collect(bundle, tm):
    detections = detect(bundle, tm)
    spans = segments(tm)
    lookup = {src + i - a: i for a, b, src in spans for i in range(a, b)}
    require(len(lookup) == len(detections), "原片帧映射冲突")
    args = [
        *_source(bundle, tm),
        "-vf",
        f"scale={W}:{H}:flags=area",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            for source in range(max(lookup) + 1):
                img = proc.stdout.read(W * H * 3)
                require(len(img) == W * H * 3, "测量解码缺帧")
                if source in lookup:
                    f = lookup[source]
                    detections[f].update(frame=f, source=source)
                    sample(img, detections[f])
            while proc.stdout.read(65536):
                pass
            require(proc.wait() == 0, "测量解码失败")
        finally:
            if proc.poll() is None:
                proc.terminate()
    return detections
