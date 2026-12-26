"""按解码显示顺序采样。评分和 PNG 输出始终使用同一流里的同一帧序号。"""

import json
import math
import subprocess
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from davinci_ai_cut.common.errors import ExternalToolError, InputMediaError
from davinci_ai_cut.common.frame_selection import frame_selector
from davinci_ai_cut.common.outputs import check_paths, json_text, write_outputs
from davinci_ai_cut.common.time_math import format_fraction
from davinci_ai_cut.cover_extract.ranking import rank, score
from davinci_ai_cut.video_probe import VideoMetadata, probe_video
from davinci_ai_cut.video_transcribe import snapshot_source_file, verify_source_snapshot_unchanged


@dataclass(frozen=True)
class CoverConfig:
    start: Fraction = Fraction(0)
    end: Fraction | None = None
    interval: Fraction = Fraction(1, 2)
    count: int = 5
    min_gap: Fraction = Fraction(1, 2)
    duplicate_threshold: float = 2.0
    similarity_threshold: float = 0.97

    def bounds(self, duration: Fraction) -> tuple[Fraction, Fraction]:
        end = self.end if self.end is not None else duration
        if not 0 <= self.start < end <= duration or self.interval <= 0:
            raise InputMediaError("要求 0 ≤ 起点 < 终点 ≤ 视频时长，采样间隔须为正数。")
        if self.min_gap < 0 or not 0 <= self.duplicate_threshold <= 255:
            raise InputMediaError("最小时间间距须非负，近似重复灰度阈值须在 0–255 之间。")
        if not 0 < self.similarity_threshold <= 1:
            raise InputMediaError("视觉相似度阈值须大于 0 且不超过 1。")
        if not 1 <= self.count <= 32:
            raise InputMediaError("PNG 候选数量应在 1–32 之间。")
        if math.ceil((end - self.start) / self.interval) > 1000:
            raise InputMediaError("采样区间超过 1000 个，请缩短范围或增大采样间隔。")
        return self.start, end


def _run(*args: str) -> bytes:
    try:
        result = subprocess.run(args, capture_output=True, timeout=600, check=True)
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.decode(errors="replace").strip()[-1000:]
        raise ExternalToolError(f"{args[0]} 抽帧失败：{message}") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ExternalToolError(f"无法完成 {args[0]} 抽帧：{exc}") from exc
    return result.stdout


def _frame_times(meta: VideoMetadata) -> list[Fraction]:
    # 对 VFR 与 B 帧也按显示时间采样，不依赖 avg_frame_rate 推算帧号。
    raw = _run(
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        str(meta.video_stream_index),
        "-show_entries",
        "stream=time_base:frame=best_effort_timestamp",
        "-of",
        "json",
        meta.path,
    )
    try:
        data = json.loads(raw)
        tick = Fraction(data["streams"][0]["time_base"])
        pts = [int(f["best_effort_timestamp"]) for f in data["frames"]]
    except (ValueError, ZeroDivisionError, KeyError, IndexError, TypeError) as exc:
        raise ExternalToolError("无法取得视频帧的显示时间。") from exc
    if not pts or tick <= 0 or any(b <= a for a, b in zip(pts, pts[1:], strict=False)):
        raise InputMediaError("视频帧的显示时间为空或不严格递增。")
    return [(p - pts[0]) * tick for p in pts]


def _sample(times: list[Fraction], start: Fraction, end: Fraction, interval: Fraction) -> list[int]:
    """各半开采样窗口只选首个实际显示帧。空窗口不复制临近帧。"""
    selected: list[int] = []
    last = -1
    for index, time in enumerate(times):
        if time < start:
            continue
        if time >= end:
            break
        window = (time - start) // interval
        if window != last:
            selected.append(index)
            last = window
    if not selected:
        raise InputMediaError("指定区间内没有可用的显示帧。")
    return selected


def _decode(meta: VideoMetadata, indices: list[int], filters: str, *output: str) -> bytes:
    # 去掉没有命中采样点的帧之后才缩放。passthrough 禁止合成或删除帧。
    select = frame_selector(indices)
    return _run(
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
        f"select='{select}'{filters}",
        "-fps_mode",
        "passthrough",
        "-frames:v",
        str(len(indices)),
        *output,
    )


def _pngs(meta: VideoMetadata, indices: list[int]) -> dict[int, bytes]:
    with TemporaryDirectory(prefix="davinci-cover-") as tmp:
        _decode(meta, indices, "", "-c:v", "png", "-f", "image2", str(Path(tmp) / "%d.png"))
        paths = [Path(tmp) / f"{i + 1}.png" for i in range(len(indices))]
        if any(not path.is_file() or not path.stat().st_size for path in paths):
            raise ExternalToolError("PNG 解码数量不足，已停止输出。")
        return {i: p.read_bytes() for i, p in zip(indices, paths, strict=True)}


def extract_covers(
    video: Path, output_dir: Path, config: CoverConfig = CoverConfig(), *, overwrite: bool = False
) -> dict:
    """生成 PNG 和 cover_report.json。输出序号对应评分排名，时间从第一帧算起。"""
    video = video.expanduser()
    output_dir = output_dir.expanduser().absolute()
    check_paths([output_dir / "cover_report.json"], inputs=[video], overwrite=overwrite)
    snapshot = snapshot_source_file(video)
    meta = probe_video(snapshot.path)
    start, end = config.bounds(Fraction(meta.duration))
    times = _frame_times(meta)
    centers = _sample(times, start, end, config.interval)
    nearby = {i: sorted({max(0, i - 2), min(len(times) - 1, i + 2)} - {i}) for i in centers}
    indices = sorted({j for i in centers for j in [i, *nearby[i]]})
    ratio = min(Fraction(1), Fraction(192, max(meta.display_width, meta.display_height)))
    width = max(3, round(meta.display_width * ratio))
    height = max(3, round(meta.display_height * ratio))
    size = width * height
    raw = _decode(meta, indices, f",scale={width}:{height},format=gray", "-f", "rawvideo", "-")
    if len(raw) != len(indices) * size:
        raise ExternalToolError("灰度抽帧数量或尺寸不匹配，无法保证与 PNG 一致。")
    pixels = {index: raw[n * size : (n + 1) * size] for n, index in enumerate(indices)}
    del raw
    candidates = [
        score(i, times[i], pixels[i], width, height, [pixels[j] for j in nearby[i]])
        for i in centers
    ]
    ranking = rank(
        candidates,
        config.count,
        config.min_gap,
        config.duplicate_threshold,
        config.similarity_threshold,
    )
    selected = ranking.selected
    threshold = ranking.threshold
    frames = _pngs(meta, sorted(c.frame for c in selected))
    files: dict[Path, bytes | str] = {}
    entries = []
    for order, item in enumerate(selected, 1):
        path = output_dir / f"cover_{order:02d}.png"
        files[path] = frames[item.frame]
        pairs = ranking.comparisons[item.frame]
        low_detail = item.sharpness == 0 or item.sharpness < threshold
        reason = "在质量相近的候选中，与已选画面的最高相似度最低。"
        if order == 1:
            if low_detail:
                reason = "所有采样帧都缺乏细节，仅供参考。"
            elif item.motion is None:
                reason = "唯一可用的画面，未评估动作量。"
            else:
                reason = "达到清晰度门槛且动作量最小。"
        entries.append(
            {
                "rank": order,
                "path": str(path),
                "frame_index": item.frame,
                "time": format_fraction(item.time),
                "sharpness": item.sharpness,
                "motion": item.motion,
                "neighbor_frames": nearby[item.frame],
                "low_detail": low_detail,
                "quality_score": ranking.quality[item.frame] if item.motion is not None else None,
                "selection_reason": reason,
                "max_similarity_to_previous": max((p["similarity"] for p in pairs), default=None),
                "comparisons": pairs,
            }
        )
    warnings = []
    reasons = {
        "low_detail": "画面细节不足",
        "time_gap": "与已选帧时间过近",
        "gray_duplicate": "平均灰度差过小",
        "visual_duplicate": "网格结构近似",
        "count_limit": "已达到请求数量",
    }
    counts = Counter(c["reason"] for c in ranking.discarded)
    if len(entries) < config.count:
        details = "，".join(f"{reasons[key]} {n} 帧" for key, n in counts.items())
        warnings.append(
            f"请求 {config.count} 张，实际采样 {len(candidates)} 帧，"
            f"{details + '，' if details else ''}最终输出 {len(entries)} 张。"
        )
    if not nearby[centers[0]]:
        warnings.append("视频仅一帧，无法测量相邻帧动作量。")
    report = {
        "schema_version": "1.0",
        "source": {
            "video_path": meta.path,
            "video_stream_index": meta.video_stream_index,
            "source_file_sha256": snapshot.sha256,
            "file_size_bytes": snapshot.file_size_bytes,
            "display_width": meta.display_width,
            "display_height": meta.display_height,
            "rotation": meta.rotation,
        },
        "sampling": {
            "start": format_fraction(start),
            "end": format_fraction(end),
            "interval": format_fraction(config.interval),
            "sample_count": len(candidates),
            "requested_count": config.count,
            "min_gap": format_fraction(config.min_gap),
            "duplicate_threshold": config.duplicate_threshold,
            "similarity_threshold": config.similarity_threshold,
            "gray_width": width,
            "gray_height": height,
            "low_detail_threshold": threshold,
        },
        "candidates": entries,
        "selection": {
            "metric": "1 减灰度网格的归一化均方根差，补偿最多 12 级亮度偏移。越近 1 越相似。",
            "policy": (
                "首选清晰稳定帧。与任一已选帧冲突即淘汰。后续在最佳剩余质量的 90% 以上，"
                "优先选择与全部已选帧的最大相似度最低者。未判断表情。"
            ),
            "discarded_basis": (
                "conflicts 列出相对最终入选集合的全部冲突，时间和间隔以秒计。"
                "discarded_counts 按每帧的首要原因统计一次。"
            ),
            "quality": "清晰度相对中位数的比例（上限 1）除以（1 + 动作量）。",
            "reason_labels": reasons,
            "discarded_counts": dict(counts),
            "discarded": ranking.discarded,
        },
        "warnings": warnings,
    }
    files[output_dir / "cover_report.json"] = json_text(report)
    verify_source_snapshot_unchanged(snapshot, video)
    write_outputs(files, inputs=[snapshot.path], overwrite=overwrite)
    return report
