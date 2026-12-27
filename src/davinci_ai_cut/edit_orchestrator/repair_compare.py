"""Strict decoded equality, separating stream identity, presentation times and pixels."""

import json
import re
from dataclasses import dataclass
from fractions import Fraction

from .baseline import digest, require
from .repair import check_scopes
from .store import current
from .verify import tool

PICTURE = (
    "width",
    "height",
    "sample_aspect_ratio",
    "pix_fmt",
    "color_range",
    "color_space",
    "color_transfer",
    "color_primaries",
    "chroma_location",
)
STREAM = (
    "codec_name",
    "profile",
    "level",
    "field_order",
    "time_base",
    "start_pts",
    "nb_frames",
    "avg_frame_rate",
    "r_frame_rate",
    *PICTURE,
)
FRAME = ("pts", "best_effort_timestamp", "duration", "interlaced_frame", *PICTURE)


@dataclass(frozen=True)
class Decoded:
    format: dict
    timing: tuple[tuple[int, int], ...]
    pixels: tuple[str, ...]


def validate_probe(data, n):
    """Check the MP4 sample timeline before rawvideo can rescale timestamps."""
    require(
        len(data["streams"]) == 1 and len(data["frames"]) == n and n > 0, "视频流或解码帧数错误"
    )
    s = data["streams"][0]
    require(
        all(k in s and s[k] not in (None, "unknown", "N/A", "unspecified", "") for k in STREAM),
        "视频格式或色彩标记缺失",
    )
    require(
        s["codec_name"] == "h264"
        and s["pix_fmt"] == "yuv420p"
        and s["field_order"] == "progressive"
        and type(s["start_pts"]) is int
        and int(s["nb_frames"]) == n
        and all(type(s[k]) is int and s[k] > 0 and s[k] % 2 == 0 for k in ("width", "height")),
        "非受检 H.264 逐行 YUV420P 输出或帧数错误",
    )
    require(
        not any(
            side.get("side_data_type") == "Display Matrix" for side in s.get("side_data_list", [])
        ),
        "禁止隐式显示变换",
    )
    rate = Fraction(s["avg_frame_rate"])
    tick = Fraction(s["time_base"])
    require(tick > 0 and rate > 0 and rate == Fraction(s["r_frame_rate"]), "视频时基或帧率异常")
    timeline = []
    for i, f in enumerate(data["frames"]):
        require(
            f.get("interlaced_frame") == 0 and all(f.get(k) == s[k] for k in PICTURE),
            "解码帧尺寸、像素格式或色彩改变",
        )
        pts, duration = f.get("pts"), f.get("duration")
        require(
            type(pts) is int
            and type(duration) is int
            and f.get("best_effort_timestamp") == pts
            and duration * tick * rate == 1
            and pts == s["start_pts"] + i * duration,
            "视频帧时间戳缺失或时序不连续",
        )
        timeline.append((pts, duration))
    return {k: s[k] for k in STREAM}, tuple(timeline)


def parse(raw, fmt, timing):
    """Require a single raw stream. Whitespace is not part of a picture digest."""
    width, height = fmt["width"], fmt["height"]
    header = {}
    pixels = []
    for line in raw.decode("ascii").splitlines():
        if line.startswith("#"):
            key, sep, value = line[1:].partition(":")
            if sep:
                require(key not in header, "framehash 重复元数据")
                header[key] = value.strip()
            continue
        parts = [s.strip() for s in line.split(",")]
        require(
            len(parts) == 6
            and parts[0] == "0"
            and all(re.fullmatch(r"-?\d+", v) for v in parts[1:5])
            and re.fullmatch("[a-f0-9]{64}", parts[5]) is not None,
            "framehash 行无效",
        )
        dts, pts, duration, size = map(int, parts[1:5])
        require(
            len(pixels) < len(timing)
            and dts == pts
            and timing[len(pixels)] == (pts, duration)
            and size == width * height * 3 // 2,
            "framehash 时间或字节数异常",
        )
        pixels.append(parts[5])
    expected = {
        "format": "frame checksums",
        "version": "2",
        "hash": "SHA256",
        "tb 0": fmt["time_base"],
        "media_type 0": "video",
        "codec_id 0": "rawvideo",
        "dimensions 0": f"{width}x{height}",
        "sar 0": fmt["sample_aspect_ratio"].replace(":", "/"),
    }
    require(
        len(pixels) == len(timing) and all(header.get(k) == v for k, v in expected.items()),
        "framehash 头、时基或帧数异常",
    )
    return Decoded(fmt, timing, tuple(pixels))


def hashes(path, n, *, exclude_title=False):
    probe = tool(
        [
            "ffprobe",
            "-v",
            "error",
            "-threads",
            "1",
            "-select_streams",
            "v",
            "-show_streams",
            "-show_frames",
            "-show_entries",
            "stream="
            + ",".join(STREAM)
            + ":stream_side_data=side_data_type:frame="
            + ",".join(FRAME),
            "-of",
            "json",
            str(path),
        ]
    )
    fmt, timing = validate_probe(json.loads(probe), n)
    filters = []
    if exclude_title:
        top = fmt["height"] * 3 // 20 * 2
        fmt = fmt | dict(height=fmt["height"] - top)
        filters = ["-vf", f"crop=iw:{fmt['height']}:0:{top}"]
    # The '+' prefix rejects conversion and automatic filter insertion.
    raw = tool(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-xerror",
            "-copyts",
            "-noautorotate",
            "-hwaccel",
            "none",
            "-threads:v",
            "1",
            "-c:v",
            "h264",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            *filters,
            "-fps_mode",
            "passthrough",
            "-enc_time_base",
            "demux",
            "-c:v",
            "rawvideo",
            "-threads:v",
            "1",
            "-pix_fmt",
            "+yuv420p",
            "-f",
            "framehash",
            "-hash",
            "sha256",
            "-",
        ]
    )
    return parse(raw, fmt, timing)


def stats(before, after, scopes):
    require(before.format == after.format, "修订改变视频格式、时基或色彩")
    require(before.timing == after.timing, "修订改变画面时间或尺寸")
    n = len(before.timing)
    require(len(before.pixels) == len(after.pixels) == n and n > 0, "解码帧数不匹配")
    changed = [0] * len(scopes)
    outside = []
    for i, (a, b) in enumerate(zip(before.pixels, after.pixels, strict=True)):
        if a == b:
            continue
        for j, s in enumerate(scopes):
            if s["start"] <= i < s["end"]:
                changed[j] += 1
                break
        else:
            outside.append(i)
    return dict(
        frames=n,
        format=before.format,
        timing=digest(before.timing),
        inside_changed=changed,
        outside_changed=outside,
        outside=n - sum(s["end"] - s["start"] for s in scopes),
        parent=digest(before.pixels),
        candidate=digest(after.pixels),
    )


def compare(parent, child, scopes):
    check_scopes(scopes)
    a, b = current(parent), current(child)
    n = a["proof"]["frames"]
    require(n == b["proof"]["frames"], "修订改变时间线长度")
    require(all(s["end"] <= n for s in scopes), "修订超出时间线")
    require("after" in a["artifacts"] and "after" in b["artifacts"], "修订缺少口播版")
    pcm = a["proof"]["audio"]
    identical = pcm == b["proof"]["audio"]
    title = any(s["id"] == "headline" for s in scopes)
    require(title or sum(s["end"] - s["start"] for s in scopes) < n, "不能豁免全片")
    streams = {}
    for name in ("after", "mixed"):
        require((name in a["artifacts"]) == (name in b["artifacts"]), "修订改变交付轨道")
        if name not in a["artifacts"]:
            continue
        left, right = (cut / (name + ".mp4") for cut in (parent, child))
        row = stats(hashes(left, n), hashes(right, n), scopes)
        if title:
            row["outside_band_equal"] = hashes(left, n, exclude_title=True) == hashes(
                right, n, exclude_title=True
            )
        if name == "mixed":

            def audio(path):
                return tool(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-xerror",
                        "-i",
                        str(path),
                        "-map",
                        "0:a:0",
                        "-f",
                        "s16le",
                        "-",
                    ]
                )

            identical &= audio(left) == audio(right)
        streams[name] = row
    return dict(
        scopes=digest(scopes),
        pcm=pcm,
        candidate_pcm=b["proof"]["audio"],
        audio_equal=identical,
        streams=streams,
        localized=identical
        and bool(streams)
        and all(
            all(row["inside_changed"])
            and not row["outside_changed"]
            and row.get("outside_band_equal", True)
            for row in streams.values()
        ),
    )
