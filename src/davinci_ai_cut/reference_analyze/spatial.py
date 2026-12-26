"""对场景分数突变处做低分辨率空间核对，原片和声音均不改动。"""

import subprocess
from collections.abc import Iterator
from itertools import batched

from davinci_ai_cut.common.errors import ExternalToolError
from davinci_ai_cut.common.frame_selection import frame_selector
from davinci_ai_cut.video_probe import VideoMetadata

# 只比较归一化覆盖面积，不据此输出原图坐标。每格含 12×12 个灰度像素。
SIDE = 96
GRID = 8
LOOKAHEAD = 3
PIXEL_DELTA = 20


def _frames(meta: VideoMetadata, indices: list[int]) -> dict[int, bytes]:
    # select 以解码显示序号取帧，避免对 VFR 做基于平均帧率的 seek。
    select = frame_selector(indices)
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        meta.path,
        "-map",
        f"0:{meta.video_stream_index}",
        "-vf",
        f"select='{select}',scale={SIDE}:{SIDE}:flags=area,format=gray",
        "-fps_mode",
        "passthrough",
        "-frames:v",
        str(len(indices)),
        "-f",
        "rawvideo",
        "-",
    ]
    try:
        data = subprocess.run(command, capture_output=True, check=True, timeout=600).stdout
    except subprocess.CalledProcessError as exc:
        reason = exc.stderr.decode(errors="replace")[-1000:]
        raise ExternalToolError(f"视觉变化邻帧提取失败：{reason}") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ExternalToolError(f"FFmpeg 无法提取视觉变化邻帧：{exc}") from exc
    size = SIDE * SIDE
    if len(data) != size * len(indices):
        raise ExternalToolError("视觉变化邻帧数量与场景扫描不一致。")
    return {i: data[k * size : (k + 1) * size] for k, i in enumerate(indices)}


def _changed(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) >= PIXEL_DELTA for x, y in zip(a, b, strict=True)) / len(a)


def _classify(earlier: bytes | None, before: bytes, after: bytes, later: bytes | None) -> dict:
    """只描述可观测的空间范围、持续性与极端亮度占比，不确认换镜。"""
    block = SIDE // GRID
    counts = [0] * (GRID * GRID)
    for i, (a, b) in enumerate(zip(before, after, strict=True)):
        if abs(a - b) >= PIXEL_DELTA:
            row, col = divmod(i, SIDE)
            counts[row // block * GRID + col // block] += 1
    changed = sum(counts) / len(after)
    active = [divmod(i, GRID) for i, n in enumerate(counts) if n >= 0.4 * block**2]
    box = None
    inside = outside = area = 0.0
    if active:
        rows, cols = zip(*active, strict=True)
        left, top, right, bottom = min(cols), min(rows), max(cols) + 1, max(rows) + 1
        box = [v / GRID for v in (left, top, right, bottom)]
        area = (right - left) * (bottom - top) / len(counts)
        contained = sum(
            counts[y * GRID + x] for y in range(top, bottom) for x in range(left, right)
        )
        inside = contained / (area * len(after))
        if area < 1:
            outside = (sum(counts) - contained) / ((1 - area) * len(after))

    # 全局突变也可能是短闪、黑场或片头片尾。持续观察不足时只报画面变化。
    persisted = _changed(before, later) if later is not None else None
    prior_change = _changed(earlier, after) if earlier is not None else None
    dark = [sum(x <= 16 for x in frame) / len(frame) for frame in (before, after)]
    bright = [sum(x >= 239 for x in frame) / len(frame) for frame in (before, after)]
    status = "unconfirmed"
    if changed >= 0.60 and len(active) >= 0.75 * len(counts):
        classification = "global_visual_change"
        if max(*dark, *bright) >= 0.70:
            reason = "全域变化，前后至少一帧由近黑或近白主导，可能有图卡或黑白场。"
        elif persisted is None or prior_change is None or min(prior_change, persisted) < 0.60:
            reason = "全域变化，持续性证据不足，可能是短暂闪变。"
        else:
            classification = "suspected_shot_change"
            status = "suspected"
            reason = "变化覆盖全域且后续帧仍明显区别于原画面，疑似换镜。"
    elif 0 < area <= 0.60 and inside >= 0.60 and outside <= 0.08:
        classification = "local_overlay_change"
        reason = "变化集中在矩形区域且周围稳定，疑似局部叠加元素变化。"
    else:
        classification = "visual_change"
        reason = "变化分布不足以区分叠加、运动或镜头切换。"
    return {
        "classification": classification,
        "shot_change_status": status,
        "reason": reason,
        "evidence": {
            "changed_ratio": round(changed, 6),
            "active_tiles": len(active),
            "active_box": box,
            "inside_changed_ratio": round(inside, 6) if box else None,
            "outside_changed_ratio": round(outside, 6) if box and area < 1 else None,
            "earlier_vs_after_changed_ratio": None
            if prior_change is None
            else round(prior_change, 6),
            "before_vs_later_changed_ratio": None if persisted is None else round(persisted, 6),
            "near_black_before_after": [round(x, 6) for x in dark],
            "near_white_before_after": [round(x, 6) for x in bright],
        },
    }


def classify_changes(meta: VideoMetadata, indices: list[int], frame_count: int) -> Iterator[dict]:
    """按批限制命令长度与内存。比较相邻两帧，并分别向外再取三帧核对闪变。"""
    for batch in batched(indices, 128):
        requested = {
            j
            for i in batch
            for j in (i - 1 - LOOKAHEAD, i - 1, i, i + LOOKAHEAD)
            if 0 <= j < frame_count
        }
        frames = _frames(meta, sorted(requested))
        for i in batch:
            yield _classify(
                frames.get(i - 1 - LOOKAHEAD), frames[i - 1], frames[i], frames.get(i + LOOKAHEAD)
            )
