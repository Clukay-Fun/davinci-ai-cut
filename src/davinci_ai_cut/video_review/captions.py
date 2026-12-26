"""成片字幕抽查。SRT 只作检索证据，位置来自同帧的本机 Vision 结果。"""

import json
import shutil
import subprocess
import sys
import unicodedata
from bisect import bisect_right
from difflib import SequenceMatcher
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from davinci_ai_cut.common import format_fraction
from davinci_ai_cut.common.srt import Cue
from davinci_ai_cut.video_probe import VideoMetadata

from .frames import issue

type Box = tuple[float, float, float, float]


def safe_area(width: int, height: int) -> Box:
    """视频号参考边距，左上原点，坐标归一化。"""
    if width > height:
        return (96 / 1920, 60 / 1080, 1824 / 1920, 1020 / 1080)
    return (60 / 1080, 170 / 1920, 960 / 1080, 1520 / 1920)


def _outside(box: Box, area: Box) -> bool:
    # Vision 单精度坐标可能在恰好贴边时引入小于一个像素的浮点尾差。
    return max(area[0] - box[0], area[1] - box[1], box[2] - area[2], box[3] - area[3]) > 1e-6


def _area(box: Box) -> float:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _intersection(a: Box, b: Box) -> Box:
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def face_overlap(face: Box, boxes: list[Box]) -> float:
    """最多两行。扣掉交集，避免将行间相叠的部分重复计入遮挡。"""
    covered = [_intersection(b, face) for b in boxes]
    total = sum(map(_area, covered))
    if len(covered) == 2:
        total -= _area(_intersection(*covered))
    return total / _area(face)


def _normalize(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def match_caption(text: str, lines: list[dict]) -> dict | None:
    """只将中下部、足够大且与对应文案吻合的一到两行文字作为候选。"""
    target = _normalize(text)
    if len(target) < 2:
        return None
    candidates = []
    for line in lines:
        x0, y0, x1, y1 = line["box"]
        if (y0 + y1) / 2 >= 0.32 and y1 - y0 >= 0.022 and x1 > x0 and line["confidence"] >= 0.3:
            candidates.append(line)
    candidates.sort(key=lambda item: item["box"][1])
    best = None
    for i, row in enumerate(candidates):
        variants = [[row]]
        if i + 1 < len(candidates):
            below = candidates[i + 1]
            _, top, _, bottom = row["box"]
            _, y0, _, y1 = below["box"]
            if (
                top < y0
                and abs(y0 - bottom) < (bottom - top) * 0.8
                and (0.5 <= (y1 - y0) / (bottom - top) <= 2)
            ):
                variants.append([row, below])
        for variant in variants:
            raw = "\n".join(item["text"] for item in variant)
            visible = _normalize(raw)
            similarity = SequenceMatcher(None, target, visible, autojunk=False).ratio()
            if similarity < 0.78 or (best and best["similarity"] >= similarity):
                continue
            best = {
                "text": raw,
                "similarity": similarity,
                "possible_missing_edge": len(visible) < len(target)
                and (target.startswith(visible) or target.endswith(visible)),
                "boxes": [item["box"] for item in variant],
                "min_ocr_confidence": min(item["confidence"] for item in variant),
            }
    return best


def _selector(indices: list[int]) -> str:
    """用平衡分支限制 FFmpeg 表达式深度，避免长片逐项相加触及解析限制。"""
    if len(indices) <= 8:
        return "+".join(f"eq(n,{i})" for i in indices)
    mid = len(indices) // 2
    return f"if(lt(n,{indices[mid]}),{_selector(indices[:mid])},{_selector(indices[mid:])})"


def _observations(meta: VideoMetadata, indices: list[int]) -> dict[int, dict]:
    # 第二次按同一视频流解码，用显示帧序号选中上一遍已定位的 PTS，避免逐条 seek 偏差。
    expr = _selector(indices)
    scale = min(1, 1280 / max(meta.display_width, meta.display_height))
    w, h = (max(2, round(scale * x / 2) * 2) for x in (meta.display_width, meta.display_height))
    with TemporaryDirectory(prefix="davinci-review-") as directory:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-xerror",
                "-i",
                meta.path,
                "-map",
                f"0:{meta.video_stream_index}",
                "-vf",
                f"select='{expr}',scale={w}:{h}",
                "-fps_mode",
                "passthrough",
                "-q:v",
                "2",
                str(Path(directory) / "%06d.jpg"),
            ],
            check=True,
            capture_output=True,
            timeout=600,
        )
        images = sorted(Path(directory).glob("*.jpg"))
        if len(images) != len(indices):
            raise ValueError("抽帧数量不符")
        result = subprocess.run(
            ["swift", Path(__file__).with_name("vision.swift"), *images],
            check=True,
            capture_output=True,
            timeout=300,
        )
        return dict(
            zip(indices, (json.loads(row) for row in result.stdout.splitlines()), strict=True)
        )


def _unverified(reason: str) -> dict:
    return {
        name: {"status": "unverified", "reason": reason}
        for name in ("subtitle_safe_area", "subtitle_truncation", "face_overlap")
    }


def caption_checks(
    meta: VideoMetadata, times: list[Fraction], cues: list[Cue], limit: int
) -> tuple[dict, list[dict], list[dict]]:
    if not cues:
        return _unverified("未提供成片配套 SRT，无法可靠区分字幕、标题和图卡文字。"), [], []
    if sys.platform != "darwin" or not shutil.which("swift"):
        return _unverified("缺少 macOS Vision 或 Swift 工具链。"), [], []

    sampled = (
        cues
        if len(cues) <= limit
        else [cues[(2 * i + 1) * len(cues) // (2 * limit)] for i in range(limit)]
    )
    # 中点可能仍在逐字显现，末段可能已经淡出。保留文字证据更完整的一帧。
    planned = []
    for cue in sampled:
        indices = set()
        for phase in (Fraction(1, 2), Fraction(9, 10)):
            t = cue.start + (cue.end - cue.start) * phase
            i = bisect_right(times, t) - 1
            if i >= 0 and t < Fraction(meta.duration) and cue.start <= times[i] < cue.end:
                indices.add(i)
        if indices:
            planned.append((cue, sorted(indices)))
    if not planned:
        return _unverified("抽样字幕没有可定位的画面，请检查成片与 SRT 时间基准。"), [], []
    try:
        observations = _observations(meta, sorted({i for _, group in planned for i in group}))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return _unverified(f"本机抽帧或 Vision 识别失败（{type(exc).__name__}）。"), [], []

    safe = safe_area(meta.display_width, meta.display_height)
    issues, samples = [], []
    matched = with_face = 0
    for cue, group in planned:
        matches = {i: match_caption(cue.text, observations[i]["lines"]) for i in group}
        i = max(group, key=lambda j: ((matches[j] or {}).get("similarity", 0), j))
        faces = [box for box in observations[i]["faces"] if _area(box) > 0]
        match = matches[i]
        data = {
            "cue_index": cue.index,
            "time": format_fraction(times[i]),
            "sampled_times": [format_fraction(times[j]) for j in group],
            "expected": cue.text,
            "caption": match,
            "face_boxes": faces,
        }
        samples.append(data)
        if not match:
            data["reason"] = "未在中下部可靠匹配到对应字幕，图卡遮盖、换行或识别错误均有可能。"
            continue
        matched += 1
        end = times[i + 1] if i + 1 < len(times) else Fraction(meta.duration)
        boxes = match["boxes"]
        if any(_outside(b, safe) for b in boxes):
            issues.append(
                issue(
                    "subtitle_outside_safe_area",
                    times[i],
                    end,
                    "warning",
                    data.copy(),
                    "视频号参考安全区与 OCR 框的交界可能有像素误差，越界不代表字幕已截断。",
                )
            )
        if match["possible_missing_edge"] or any(
            _outside(b, (0.005, 0.005, 0.995, 0.995)) for b in boxes
        ):
            issues.append(
                issue(
                    "subtitle_truncation_candidate",
                    times[i],
                    end,
                    "warning",
                    data.copy(),
                    "抽样字幕接近画面边缘或 OCR 未识别出首尾文字，逐字显现或识别遗漏也可能命中。",
                )
            )
        if faces:
            with_face += 1
            ratio = max(face_overlap(face, boxes) for face in faces)
            data["max_face_overlap"] = ratio
            if ratio > 0.25:
                issues.append(
                    issue(
                        "face_overlap",
                        times[i],
                        end,
                        "warning",
                        data.copy(),
                        "字幕外框覆盖人脸框超过 25%，框内留白与检测误差会影响判断。",
                    )
                )

    def coverage(count: int) -> dict:
        return {
            "status": "unverified" if not count else "sampled" if count == len(cues) else "partial",
            "checked_cues": count,
            "total_cues": len(cues),
            "sample_count": len(samples),
            "limitation": "从 50% 与 90% 处选最吻合的一帧。未匹配、缺检测框或未抽到处未验证。",
        }

    return (
        {
            "subtitle_safe_area": {
                **coverage(matched),
                "safe_box": safe,
                "method": "Vision 中下部一到两行 OCR，按成片 SRT 匹配，使用视频号参考边距。",
            },
            "subtitle_truncation": {**coverage(matched), "method": "检查首尾缺字线索和贴屏边缘。"},
            "face_overlap": {
                **coverage(with_face),
                "threshold": 0.25,
                "method": "同帧字幕外框与人脸框交集占人脸框面积比例。",
            },
        },
        samples,
        issues,
    )
