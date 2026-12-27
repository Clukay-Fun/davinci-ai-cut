"""Verify actual decoded pictures, not just a job state or frame count."""

import hashlib
import json
import math
import subprocess
from array import array
from contextlib import ExitStack, contextmanager
from fractions import Fraction
from pathlib import Path
from statistics import fmean

from .baseline import require
from .plan import segments

PIXELS = 32 * 32


def tool(args):
    result = subprocess.run(args, capture_output=True)
    require(not result.returncode, result.stderr.decode(errors="replace")[-300:] or "解码失败")
    return result.stdout


def decoded_audio(path, tm, frames):
    streams = json.loads(
        tool(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)])
    )["streams"]
    (video,) = [s for s in streams if s["codec_type"] == "video"]
    (audio,) = [s for s in streams if s["codec_type"] == "audio"]
    if "nb_frames" in video:
        require(int(video["nb_frames"]) == frames, "渲染帧数异常")
    require(
        (video["width"], video["height"], Fraction(video["avg_frame_rate"]))
        == (tm.source["display_width"], tm.source["display_height"], tm.fps),
        "渲染格式不符",
    )
    require(
        int(audio["sample_rate"]) == 48000 and audio["channels"] == tm.source["audio_channels"],
        "音轨规格改变",
    )
    require(
        abs(Fraction(video["start_time"]) - Fraction(audio["start_time"])) <= 1 / tm.fps,
        "音画起点异常",
    )
    data = tool(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-map", "0:a:0", "-f", "s16le", "-"]
    )
    samples = len(data) // (audio["channels"] * 2)
    require(abs(samples - frames * 48000 / tm.fps) <= 4096, "音频长度异常")
    require(max(map(abs, array("h", data))) > 8, "音轨无可核对信号")
    return {"samples": samples, "sha256": hashlib.sha256(data).hexdigest()}


def video_selector(index):
    if index is None:
        # Delivered previews are validated separately as single-video renders.
        return "0:v:0"
    require(type(index) is int and index >= 0, "主视频流索引无效")
    return f"0:{index}"


@contextmanager
def decode(path, stream_index=None):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(path),
        "-map",
        video_selector(stream_index),
        "-vf",
        "scale=32:32:flags=area",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            yield proc.stdout
            require(proc.wait() == 0, "视频解码异常")
        finally:
            if proc.poll() is None:
                proc.terminate()


def picture(stream):
    frame = stream.read(PIXELS * 3)
    require(len(frame) == PIXELS * 3, "视频缺帧")
    return frame


def distance(a, b):
    return sum(abs(x - y) for x, y in zip(a, b, strict=True)) / len(a)


def luma(frame):
    # Coarse content check that remains stable across the saturation adjustment.
    return bytes(
        (54 * r + 183 * g + 19 * b) >> 8
        for r, g, b in zip(frame[::3], frame[1::3], frame[2::3], strict=True)
    )


def chroma(frame):
    return (
        sum(max(rgb) - min(rgb) for rgb in zip(frame[0::3], frame[1::3], frame[2::3], strict=True))
        / PIXELS
    )


def check_baseline(path, bundle, tm):
    """Check the raw timeline before accepting effects on top of a wrong picture."""
    index = tm.source["video_stream_index"]
    differences = []
    cursor = 0
    with decode(Path(bundle["video"]), index) as ref, decode(path) as rendered:
        for start, stop, source in segments(tm):
            require(source >= cursor and stop > start, "原片取帧范围错误")
            for _ in range(source - cursor):
                picture(ref)
            for _ in range(start, stop):
                differences.append(distance(picture(ref), picture(rendered)))
            cursor = source + stop - start
        require(not rendered.read(1), "基线渲染存在额外画面")
        while ref.read(65536):
            pass
    peak, mean = max(differences), fmean(differences)
    require(peak < 25 and mean < 10, f"基线与主视频流不符 max={peak:.3f} mean={mean:.3f}")
    return dict(video_stream_index=index, frames=len(differences), max_mae=peak, mean_mae=mean)


def verify(folder, bundle, tm, op):
    paths = [folder / (n + ".mp4") for n in ("before", "after", "restored")]
    spans = segments(tm)
    frames = spans[-1][1]
    audio = [decoded_audio(p, tm, frames) for p in paths]
    require(audio[0] == audio[1] == audio[2], "三个版本的解码音轨不同")
    unchanged, restored, source_diff, affected, ratios = [], [], [], [], []
    luma_diff = []
    with ExitStack() as stack:
        ref = stack.enter_context(decode(Path(bundle["video"]), tm.source["video_stream_index"]))
        outputs = [stack.enter_context(decode(p)) for p in paths]
        cursor = 0
        for start, stop, source in spans:
            for _ in range(source - cursor):
                picture(ref)
            for frame in range(start, stop):
                original = picture(ref)
                old, new, recovered = (picture(stream) for stream in outputs)
                source_diff.append(distance(original, old))
                restored.append(distance(old, recovered))
                if op["start"] <= frame < op["end"]:
                    affected.append(distance(old, new))
                    luma_diff.append(distance(luma(old), luma(new)))
                    c = chroma(old)
                    if c > 4:
                        ratios.append(chroma(new) / c)
                else:
                    unchanged.append(distance(old, new))
            cursor = source + stop - start
        for stream in outputs:
            require(not stream.read(1), "渲染存在额外画面")
        # Consume any partial source tail before checking the decoder exit code.
        while ref.read(65536):
            pass
    stats = {
        "frames": frames,
        "audio": audio[0],
        "changed_frames": len(affected),
        "control_frames": len(unchanged),
        "color_evidence_frames": len(ratios),
        "source_mean_mae": fmean(source_diff),
        "source_max_mae": max(source_diff),
        "control_max_mae": max(unchanged),
        "restored_max_mae": max(restored),
        "target_max_luma_mae": max(luma_diff),
        "target_mean_mae": fmean(affected),
        "chroma_ratio": fmean(ratios) if ratios else None,
    }
    require(max(source_diff) < 25 and fmean(source_diff) < 10, f"源帧差异过大 {stats}")
    require(max(luma_diff) < 25, f"目标片段亮度内容异常 {stats}")
    require(max(unchanged) < 3 and max(restored) < 3, f"未改区或恢复帧异常 {stats}")
    require(
        len(ratios) >= max(1, math.ceil(len(affected) / 2))
        and fmean(affected) > 1
        and abs(fmean(ratios) - op["saturation"]) < 0.15
        and sum(abs(x - op["saturation"]) < 0.2 for x in ratios) >= 0.95 * len(ratios),
        f"无法确认目标片段实际调色 {stats}",
    )
    return stats
