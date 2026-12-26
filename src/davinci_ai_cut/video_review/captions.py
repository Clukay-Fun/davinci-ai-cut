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
from statistics import median
from tempfile import TemporaryDirectory

from davinci_ai_cut.common import format_fraction
from davinci_ai_cut.common.frame_selection import frame_selector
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


def _valid_box(box: Box) -> bool:
    return 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1


def match_caption(text: str, lines: list[dict]) -> dict | None:
    """只将中下部、足够大且与对应文案吻合的一到两行文字作为候选。"""
    target = _normalize(text)
    if len(target) < 2:
        return None
    candidates = []
    for line in lines:
        x0, y0, x1, y1 = line["box"]
        if (
            _valid_box(line["box"])
            and (y0 + y1) / 2 >= 0.32
            and y1 - y0 >= 0.022
            and line["confidence"] >= 0.3
        ):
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


def _observations(
    meta: VideoMetadata, indices: list[int], *, filters: str | None = None
) -> dict[int, dict]:
    # 第二次按同一视频流解码，用显示帧序号选中上一遍已定位的 PTS，避免逐条 seek 偏差。
    expr = frame_selector(indices)
    scale = min(1, 1280 / max(meta.display_width, meta.display_height))
    w, h = (max(2, round(scale * x / 2) * 2) for x in (meta.display_width, meta.display_height))
    filters = filters or f"scale={w}:{h}"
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
                f"select='{expr}',{filters}",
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
        rows = []
        # 限制每次 Swift 的参数长度和识别批量。
        for start in range(0, len(images), 200):
            result = subprocess.run(
                ["swift", Path(__file__).with_name("vision.swift"), *images[start : start + 200]],
                check=True,
                capture_output=True,
                timeout=300,
            )
            rows.extend(json.loads(row) for row in result.stdout.splitlines())
        return dict(zip(indices, rows, strict=True))


_PHASES = (30, 50, 65, 75, 85, 90)


def _plan(times: list[Fraction], duration: Fraction, cues: list[Cue], limit: int) -> dict:
    positions = (
        range(len(cues))
        if len(cues) <= limit
        else [(2 * i + 1) * len(cues) // (2 * limit) for i in range(limit)]
    )
    plan = {}
    for pos in positions:
        cue = cues[pos]
        indices = set()
        for percent in _PHASES:
            t = cue.start + (cue.end - cue.start) * percent / 100
            i = bisect_right(times, t) - 1
            if i >= 0 and t < duration and cue.start <= times[i] < cue.end:
                indices.add(i)
        plan[pos] = sorted(indices)
    return plan


def _band_lines(lines: list[dict], top: int, height: int, meta: VideoMetadata) -> list[dict]:
    """整宽原生分辨率补查。拒绝触及裁框的文字，映回原显示画面坐标。"""
    mapped = []
    for line in lines:
        x0, y0, x1, y1 = line["box"]
        if min(y0, 1 - y1) * height < 1 or min(x0, 1 - x1) * meta.display_width < 1:
            continue
        mapped.append(
            {
                **line,
                "box": [
                    x0,
                    (top + y0 * height) / meta.display_height,
                    x1,
                    (top + y1 * height) / meta.display_height,
                ],
            }
        )
    return mapped


def _retry_region(
    meta: VideoMetadata, cues: list[Cue], plan: dict[int, list[int]], matches: dict[int, dict]
) -> dict[int, str]:
    """在邻近字幕位置稳定且整帧识别失配时，隔离图卡干扰再查。"""
    anchors = {}
    for pos, group in matches.items():
        exact = [m for m in group.values() if m["similarity"] == 1]
        if len(exact) >= 2:
            anchors[pos] = median(
                (min(b[1] for b in m["boxes"]) + max(b[3] for b in m["boxes"])) / 2 for m in exact
            )

    # 用一致的邻近行中心估算单行基线，保留向上换行的空间。
    regions = {}
    reasons = {}
    h = meta.display_height
    height = int(h * 0.10) // 2 * 2
    if height < 20:
        return reasons
    for pos, indices in plan.items():
        if any(m["similarity"] == 1 for m in matches[pos].values()) or len(indices) < 3:
            continue
        centers = [anchors[k] for k in range(pos - 3, pos + 4) if k in anchors]
        if len(centers) < 2 or max(centers) - min(centers) > 0.04:
            reasons[pos] = "全帧字幕失配，未取得一致的邻近字幕位置。"
            continue
        center = round(median(centers), 2)
        top = max(0, min(h - height, int(h * (center - 0.07)))) // 2 * 2
        regions.setdefault(top, []).append(pos)

    for top, positions in regions.items():
        for mode in ("native", "high_contrast"):
            pending = [
                p for p in positions if not any(m["similarity"] == 1 for m in matches[p].values())
            ]
            if not pending:
                break
            indices = sorted({i for p in pending for i in plan[p][1:]})
            filters = f"crop=iw:{height}:0:{top}"
            if mode == "high_contrast":
                filters += ",format=gray,lut=y='if(gte(val,164),255,0)'"
            try:
                rows = _observations(meta, indices, filters=filters)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                for pos in pending:
                    reasons[pos] = f"全帧字幕失配，局部识别失败（{type(exc).__name__}）。"
                break
            for pos in pending:
                exact = {}
                for i in plan[pos][1:]:
                    lines = _band_lines(rows[i].get("lines", []), top, height, meta)
                    m = match_caption(cues[pos].text, lines)
                    if m and m["similarity"] == 1:
                        exact[i] = {
                            **m,
                            "region_retry": mode,
                            "region_y_pixels": [top, top + height],
                        }
                if len(exact) >= 2:
                    matches[pos].update(exact)
                else:
                    reasons[pos] = "局部补查未得到两帧完整匹配。"
    return reasons


def _display_state(cue: Cue, times: list[Fraction], matches: dict) -> str:
    """先找完整显示证据。单帧欠字、贴边和离场时消失都不能证明截断。"""
    complete = [i for i, m in matches.items() if m["similarity"] == 1]
    if complete:
        reveal = any(i < max(complete) and m["possible_missing_edge"] for i, m in matches.items())
        return "progressive_reveal" if reveal else "complete"
    if not matches:
        return "unlocalized"
    # 保留多帧连续缺同一端文字的线索。末段必须仍可见，且没有更完整的其它读数。
    last = max(matches)
    target = matches[last]
    if target["possible_missing_edge"] and target["similarity"] == max(
        m["similarity"] for m in matches.values()
    ):
        span = cue.end - cue.start
        stable = [
            i
            for i, m in matches.items()
            if times[i] >= cue.start + span * Fraction(2, 5)
            and _normalize(m["text"]) == _normalize(target["text"])
            and m["min_ocr_confidence"] >= 0.5
        ]
        if (
            len(stable) >= 2
            and last in stable
            and times[last] >= cue.start + span * Fraction(7, 10)
            and times[last] - times[min(stable)] >= span / 10
        ):
            return "persistent_missing_edge"
    return "inconclusive"


def _coverage(cues, reasons: dict[int, str], sampled: int) -> dict:
    total = len(cues)
    count = total - len(reasons)
    return {
        "status": "unverified" if not count else "sampled" if count == total else "partial",
        "total_cues": total,
        "checked_cues": count,
        "sample_count": sampled,
        "unverified_count": len(reasons),
        "coverage_ratio": count / total if total else None,
        "unverified_cues": [
            {
                "cue_index": cues[i].index,
                "start": format_fraction(cues[i].start),
                "end": format_fraction(cues[i].end),
                "reason": reason,
            }
            for i, reason in sorted(reasons.items())
        ],
        "limitation": "按整条字幕统计抽查覆盖率，不代表逐帧验证或画面质量合格。",
    }


def _unverified(cues, reason: str):
    info = _coverage(cues, dict.fromkeys(range(len(cues)), reason), 0)
    return (
        {
            name: {**info, "reason": reason}
            for name in (
                "subtitle_detection",
                "face_detection",
                "subtitle_safe_area",
                "subtitle_truncation",
                "face_overlap",
            )
        },
        [],
        [],
    )


def caption_checks(
    meta: VideoMetadata, times: list[Fraction], cues: list[Cue], limit: int
) -> tuple[dict, list[dict], list[dict]]:
    if not cues:
        return _unverified(cues, "未提供成片配套 SRT，无法可靠区分字幕、标题和图卡文字。")
    if sys.platform != "darwin" or not shutil.which("swift"):
        return _unverified(cues, "缺少 macOS Vision 或 Swift 工具链。")
    duration = Fraction(meta.duration)
    plan = _plan(times, duration, cues, limit)
    indices = sorted({i for group in plan.values() for i in group})
    if not indices:
        return _unverified(cues, "抽样字幕没有可定位的画面，请检查成片与 SRT 时间基准。")
    try:
        obs = _observations(meta, indices)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return _unverified(cues, f"本机抽帧或 Vision 识别失败（{type(exc).__name__}）。")

    matches = {
        pos: {i: m for i in group if (m := match_caption(cues[pos].text, obs[i].get("lines", [])))}
        for pos, group in plan.items()
    }
    retry_reasons = _retry_region(meta, cues, plan, matches)
    faces = {i: [box for box in obs[i].get("faces", []) if _valid_box(box)] for i in indices}
    safe = safe_area(meta.display_width, meta.display_height)
    issues, samples = [], []
    skipped = {
        p: "超出抽样条数上限。" if p not in plan else "字幕区间没有可用视频帧。"
        for p in range(len(cues))
        if not plan.get(p)
    }
    missing_text, missing_face, missing_pair, missing_state = (skipped.copy() for _ in range(4))

    def flag(kind, i, limitation, *, data, hits):
        evidence = {
            **data,
            "time": format_fraction(times[i]),
            "caption": hits[i],
            "face_boxes": faces[i],
        }
        end = times[i + 1] if i + 1 < len(times) else duration
        issues.append(issue(kind, times[i], end, "warning", evidence, limitation))

    for pos, group in plan.items():
        if not group:
            continue
        cue = cues[pos]
        hits = matches[pos]
        best = max(group, key=lambda j: (hits.get(j, {}).get("similarity", 0), j))
        state = _display_state(cue, times, hits)
        with_face = [i for i in group if faces[i]]
        data = {
            "cue_index": cue.index,
            "expected": cue.text,
            "start": format_fraction(cue.start),
            "end": format_fraction(cue.end),
            "time": format_fraction(times[best]),
            "caption": hits.get(best),
            "face_boxes": faces[best],
            "display_state": state,
            "face_detection_time": format_fraction(times[with_face[-1]]) if with_face else None,
            "sampled_times": [format_fraction(times[j]) for j in group],
            "observations": [
                {
                    "time": format_fraction(times[j]),
                    "matched_text": hits.get(j, {}).get("text"),
                    "ocr_source": hits[j].get("region_retry", "full") if j in hits else None,
                    "ocr_confidence": hits.get(j, {}).get("min_ocr_confidence"),
                    "text_request_failed": "text_error" in obs[j],
                    "face_request_failed": "face_error" in obs[j],
                    "face_count": len(faces[j]),
                }
                for j in group
            ],
        }
        samples.append(data)
        if not with_face:
            missing_face[pos] = (
                "人脸检测请求失败。"
                if all("face_error" in obs[i] for i in group)
                else "抽样帧未检出有效人脸框。"
            )
        if not hits:
            reason = retry_reasons.get(pos, "没有可靠匹配到中下部字幕。")
            if all("text_error" in obs[i] for i in group):
                reason = "文字识别请求失败。"
            data["reason"] = reason
            missing_text[pos] = missing_state[pos] = missing_pair[pos] = reason
            continue

        if any(_outside(b, safe) for b in hits[best]["boxes"]):
            flag(
                "subtitle_outside_safe_area",
                best,
                "视频号参考安全区与 OCR 框的交界可能有像素误差，越界不代表字幕已截断。",
                data=data,
                hits=hits,
            )
        if state == "persistent_missing_edge":
            flag(
                "subtitle_truncation_candidate",
                best,
                "多帧至显示后段持续缺少同一端文字。仍需排除文案不一致、逐字显现及识别遗漏。",
                data=data,
                hits=hits,
            )
        elif state == "inconclusive":
            missing_state[pos] = (
                "缺少完整显示或持续缺字证据，不能判断是否截断。" + retry_reasons.get(pos, "")
            )

        overlaps = {
            i: max(face_overlap(face, m["boxes"]) for face in faces[i])
            for i, m in hits.items()
            if faces[i]
        }
        if not overlaps:
            missing_pair[pos] = missing_face.get(pos, "人脸与字幕未在同一帧可靠定位。")
        else:
            worst = max(overlaps, key=overlaps.get)
            data["max_face_overlap"] = overlaps[worst]
            data["overlap_time"] = format_fraction(times[worst])
            if overlaps[worst] > 0.25:
                flag(
                    "face_overlap",
                    worst,
                    "同帧字幕外框覆盖人脸框超过 25%，框内留白与检测误差会影响判断。",
                    data=data,
                    hits=hits,
                )

    def coverage(reasons):
        return _coverage(cues, reasons, len(samples))

    return (
        {
            "subtitle_detection": {
                **coverage(missing_text),
                "sample_percentages": list(_PHASES),
                "method": "中下部 OCR 匹配 SRT。无完整匹配时尝试按邻近位置补查，需两帧完整匹配。",
            },
            "face_detection": {
                **coverage(missing_face),
                "method": "逐条独立统计，任一全帧检出有效人脸框。",
            },
            "subtitle_safe_area": {
                **coverage(missing_text),
                "safe_box": safe,
                "method": "按每条最吻合的字幕外框检查视频号参考边距。",
            },
            "subtitle_truncation": {
                **coverage(missing_state),
                "method": "逐条比较相邻采样，有完整显示证据时不以短暂缺字报截断。",
            },
            "face_overlap": {
                **coverage(missing_pair),
                "threshold": 0.25,
                "method": "仅同帧成对证据，取字幕外框与人脸框交集占人脸框面积最大值。",
            },
        },
        samples,
        issues,
    )
