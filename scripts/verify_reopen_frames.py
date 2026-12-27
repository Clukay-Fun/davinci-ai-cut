"""Read-only motion and timestamp audit of a native render and its reopened copy.

Choose an unchanged region free of effects and titles. Matches are decoded frame
ordinals, independently of timestamps. Low-motion and ambiguous points abstain.
"""

import argparse
import re
import subprocess
from bisect import bisect_right
from collections import Counter
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from davinci_ai_cut.edit_orchestrator.baseline import digest, fingerprint, load, require
from davinci_ai_cut.edit_orchestrator.plan import segments
from davinci_ai_cut.edit_orchestrator.store import current, publish
from davinci_ai_cut.edit_orchestrator.verify import decoded_audio, video_selector
from davinci_ai_cut.fcpxml_builder import TimelineMap

ROI = (0.14, 0.34, 0.72, 0.28)
WIDTH, HEIGHT = 96, 80
# Conservative 8-bit luma gates for the downsampled region, not a perceptual score.
MIN_RANGE, MIN_PIXELS = 12, 12
MAX_ERROR, MIN_MARGIN, MAX_RATIO = 7, 1.5, 0.7


class Video(NamedTuple):
    frames: list[bytes]
    pts: list[int]
    time_base: Fraction


def decode(path, roi, index=None, *, detail=False, spatial=None):
    x, y, w, h = roi
    require(0 <= x < x + w <= 1 and 0 <= y < y + h <= 1, "无效的归一化检查区域")
    width, height = (2 * WIDTH, 2 * HEIGHT) if detail else (WIDTH, HEIGHT)
    pixels = width * height
    pre = post = ""
    if spatial:
        from davinci_ai_cut.reference_style.calibration import balance_filter, framing_filter

        pre = framing_filter(spatial["crop"])
        if spatial["balance"]:
            post = balance_filter(spatial["balance"])
    filters = (
        f"showinfo=checksum=0,{pre}crop=iw*{w}:ih*{h}:iw*{x}:ih*{y},"
        f"scale={width}:{height}:flags=area,{post}format=gray"
    )
    # Read PTS from the same decode that supplies the pictures. Do not interpolate,
    # pad, force a frame rate or count packets in decode rather than display order.
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-xerror",
        "-nostats",
        "-copyts",
        "-threads",
        "4",
        "-filter_threads",
        "1",
        "-i",
        str(path),
        "-map",
        video_selector(index),
        "-vf",
        filters,
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-",
    ]
    result = subprocess.run(cmd, capture_output=True)
    log = result.stderr.decode(errors="replace")
    require(not result.returncode, log[-300:] or "视频解码失败")
    base = re.findall(r"\[Parsed_showinfo_[^]]+\] config in time_base: (\d+/\d+)", log)
    require(len(base) == 1 and Fraction(base[0]) > 0, "视频时基未知或发生改变")
    pts = []
    for i, ts in re.findall(r"\[Parsed_showinfo_[^]]+\] n:\s*(\d+) pts:\s*(-?\d+)", log):
        require(int(i) == len(pts), "解码帧编号有缺口")
        pts.append(int(ts))
    data = result.stdout
    require(pts and len(pts) * pixels == len(data), "时间戳与画面帧数不符")
    require(all(a < b for a, b in pairwise(pts)), "视频 PTS 未严格递增")
    return Video(
        [data[i : i + pixels] for i in range(0, len(data), pixels)], pts, Fraction(base[0])
    )


def match_window(ref, center, radius, lo=0, hi=None):
    """Use the same source-motion mask for every competing offset and every render."""
    indices = range(
        max(lo, center - radius), min(len(ref) if hi is None else hi, center + radius + 1)
    )
    candidates = [ref[i] for i in indices]
    if len(candidates) < 2:
        return [], "short"
    active = [
        i
        for i, values in enumerate(zip(*candidates, strict=True))
        if max(values) - min(values) >= MIN_RANGE
    ]
    if len(active) < MIN_PIXELS:
        return [], "low_motion"
    return [
        (i - center, im, sum(im) / len(im)) for i, im in zip(indices, candidates, strict=True)
    ], active


def measure(frame, window):
    candidates, active = window
    if not candidates:
        return {"reason": active}
    # Remove a small uniform luma shift from range/codec conversion. Keep local
    # changes and require a large lead over the next-best distinct candidate.
    avg = sum(frame) / len(frame)
    scores = []
    for offset, image, ref_avg in candidates:
        bias = ref_avg - avg
        error = sum(abs((image[i] - frame[i]) - bias) for i in active) / len(active)
        scores.append((error, offset))
    (error, delta), (runner, _) = sorted(scores)[:2]
    record = dict(pixels=len(active), error=round(error, 4), runner=round(runner, 4))
    if error >= MAX_ERROR:
        return record | dict(reason="poor_match")
    if runner - error < MIN_MARGIN or error > MAX_RATIO * runner:
        return record | dict(reason="ambiguous")
    return record | dict(offset=delta)


def summarize(matches):
    counts = Counter(m["offset"] for m in matches if "offset" in m)
    unclear = Counter(m["reason"] for m in matches if "reason" in m)
    status = "insufficient"
    if any(delta != 0 for delta in counts):
        status = "shift" if any(n >= 3 for k, n in counts.items() if k) else "suspect"
    elif counts[0] >= min(3, len(matches)) and counts[0] > 0:
        status = "sampled_aligned"
    return dict(
        status=status, offsets={str(k): v for k, v in counts.items()}, unknown=dict(unclear)
    )


def evidence(spans, fps, videos, radius):
    require(1 <= radius <= 6, "比较半径应为 1–6 帧")
    source = videos["source"]
    origin = source.pts[0] * source.time_base
    pts_errors = {}
    for name in ("before", "after", "copy"):
        video = videos[name]
        require(len(video.frames) == spans[-1][1], "成片解码帧数不符合时间映射")
        pts_errors[name] = [
            i
            for i, t in enumerate(video.pts)
            if abs(t * video.time_base - i / fps) > video.time_base / 2
        ]
    ranges = []
    rows = []
    leaks = []
    for start, stop, src in spans:
        require(
            start == len(rows) and 0 < stop - start <= len(source.frames) - src and src >= 0,
            "区间不符",
        )
        for i in range(start, stop):
            expected = src + i - start
            tick = (origin + expected / fps) / source.time_base
            prev = bisect_right(source.pts, tick) - 1
            near = min(
                (j for j in (prev, prev + 1) if j < len(source.pts)),
                key=lambda j: abs(source.pts[j] - tick),
            )
            window = match_window(source.frames, expected, radius)
            values = {k: measure(videos[k].frames[i], window) for k in ("before", "after", "copy")}
            for name, match in values.items():
                if "offset" not in match:
                    continue
                chosen = expected + match["offset"]
                match.update(index=chosen, pts=source.pts[chosen])
                if not src <= chosen < src + stop - start:
                    leaks.append(dict(render=name, frame=i, index=chosen, expected=expected))
            # The direct comparison cannot match across a cut. The independent
            # source search may discover a leaked frame outside the retained span.
            if any(
                "index" in values[key] and not src <= values[key]["index"] < src + stop - start
                for key in ("after", "copy")
            ):
                # The best reference picture is missing here. A constrained
                # search would misleadingly pick a retained boundary frame.
                values["copy_vs_after"] = dict(reason="outside_span")
            else:
                same = match_window(videos["after"].frames, i, radius, start, stop)
                values["copy_vs_after"] = measure(videos["copy"].frames[i], same)
            rows.append(
                dict(
                    frame=i,
                    source_index=expected,
                    source_pts=source.pts[expected],
                    preceding=prev,
                    nearest=near,
                    **values,
                )
            )
        ranges.append(
            dict(
                start=start,
                end=stop,
                source_start=src,
                **{
                    key: summarize([row[key] for row in rows[start:stop]])
                    for key in ("before", "after", "copy", "copy_vs_after")
                },
            )
        )
    # Direct matching is undefined on a one-frame shot. Require independent
    # source matches for both versions even in this case.
    statuses = {r[key]["status"] for r in ranges for key in ("before", "after", "copy")}
    statuses.update(r["copy_vs_after"]["status"] for r in ranges if r["end"] - r["start"] > 1)
    status = next(
        v for v in ("shift", "suspect", "insufficient", "sampled_aligned") if v in statuses
    )
    if any(pts_errors.values()):
        status = "pts_mismatch"
    return dict(
        status=status,
        outside_span=leaks,
        pts_errors=pts_errors,
        segments=ranges,
        rows=rows,
        presentation={k: dict(time_base=str(v.time_base), pts=v.pts) for k, v in videos.items()},
    )


def audit(cut, copy, roi=ROI, radius=2, *, detail=False):
    state = current(cut)
    inputs = load(cut / "inputs.json")
    hashes = load(cut / "fingerprints.json")
    require(digest([inputs, hashes]) == state["baseline"], "源文件与准入记录不符")
    tm = TimelineMap.from_dict(load(Path(inputs["timeline"]), identity=hashes["timeline"]))
    paths = dict(
        source=Path(inputs["video"]), before=cut / "before.mp4", after=cut / "after.mp4", copy=copy
    )
    ids = {k: fingerprint(p) for k, p in paths.items()}
    require(
        ids["source"] == hashes["video"]
        and ids["source"]["sha256"] == tm.source["source_file_sha256"]
        and ids["source"]["size"] == tm.source["file_size_bytes"]
        and all(ids[k] == state["artifacts"][k] for k in ("before", "after")),
        "原片或基准渲染被替换",
    )
    require(all(not copy.samefile(paths[k]) for k in ("source", "before", "after")), "需独立重渲染")
    spans = segments(tm)
    idx = tm.source["video_stream_index"]
    plan = load(cut / "edit-plan.json")
    require(digest(plan) == state["plan"], "工程计划指纹不符")
    spatial = None
    if "crop" in plan:
        # Apply the bound *spatial* projection to both controls. Never shift
        # a time or fit the crop anew to whichever candidate happens to win.
        colors = plan.get("colors", [])
        balance = None
        if len(colors) == len(spans) and all(v["params"] == colors[0]["params"] for v in colors):
            balance = colors[0]["params"]
        spatial = dict(crop=plan["crop"], balance=balance)
    pictures = {
        k: decode(
            p,
            roi,
            idx if k == "source" else None,
            detail=detail,
            spatial=spatial if k in ("source", "before") else None,
        )
        for k, p in paths.items()
    }
    report = evidence(spans, tm.fps, pictures, radius)
    pcm = {k: decoded_audio(paths[k], tm, spans[-1][1]) for k in ("before", "after", "copy")}
    require(ids == {k: fingerprint(p) for k, p in paths.items()}, "检查期间素材改变")
    if not pcm["before"] == pcm["after"] == pcm["copy"]:
        report["status"] = "audio_mismatch"
    return report | dict(
        identities=ids,
        plan=state["plan"],
        fps=str(tm.fps),
        video_stream_index=idx,
        pcm=pcm,
        roi=roi,
        spatial_control=spatial,
        radius=radius,
        sample_size=[2 * WIDTH, 2 * HEIGHT] if detail else [WIDTH, HEIGHT],
        gates=dict(
            min_range=MIN_RANGE,
            min_pixels=MIN_PIXELS,
            max_error=MAX_ERROR,
            min_margin=MIN_MARGIN,
            max_ratio=MAX_RATIO,
        ),
        method="零基帧号。offset 为匹配帧号减预期帧号。未知点不计为对齐。"
        "前后三版与原片按主流显示顺序比较，copy_vs_after 仅比较同保留段。"
        "preceding 与 nearest 分别给出名义时刻不晚于和最近的原片 PTS 索引。",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cut", type=Path)
    parser.add_argument("copy", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--roi", nargs=4, type=float, metavar=("X", "Y", "WIDTH", "HEIGHT"), default=ROI
    )
    parser.add_argument("--radius", type=int, default=2)
    parser.add_argument("--detail", action="store_true", help="以双倍宽高复查微小运动")
    args = parser.parse_args()
    path = args.output.absolute()
    require(
        path.resolve() == path and path.suffix == ".json" and not path.exists(),
        "需要未占用的 JSON 路径",
    )
    result = audit(
        args.cut.absolute(), args.copy.absolute(), args.roi, args.radius, detail=args.detail
    )
    publish(path, result)
    print(result["status"], path)
    return 0 if result["status"] == "sampled_aligned" else 1


if __name__ == "__main__":
    raise SystemExit(main())
