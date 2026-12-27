"""Bind human observations to V1 evidence. Only bounded style values may leave the machine."""

import subprocess
from collections import Counter
from fractions import Fraction
from pathlib import Path
from statistics import median

from davinci_ai_cut.common.srt import parse_srt
from davinci_ai_cut.common.time_math import format_fraction
from davinci_ai_cut.edit_orchestrator.baseline import (
    digest,
    fingerprint,
    load,
    require,
    verified_bytes,
)
from davinci_ai_cut.edit_orchestrator.model import fields, many, number, string
from davinci_ai_cut.edit_orchestrator.plan import _check
from davinci_ai_cut.edit_orchestrator.verify import video_selector

from .calibration import CALIBRATION, projection

UNIT = number(0, 1)
RGB = string("#[0-9A-Fa-f]{6}")
FONT = string("sans|serif|handwritten|unknown")
PARAMETERS = fields(
    subtitles=fields(
        font_style=FONT,
        weight=string("regular|medium|bold|unknown"),
        fill=RGB,
        accent=RGB,
        outline=string("dark|light|none|unknown"),
        shadow=number(0, 1, "integer"),
        center_y=UNIT,
        glyph_height=number(0.005, 0.2),
        max_rows=number(1, 4, "integer"),
        reveal=string("progressive|static|unknown"),
        emphasis=string("active_word|last_word|semantic|none|unknown"),
    ),
    title=fields(
        mode=string("persistent|none|intermittent"),
        rows=number(0, 3, "integer"),
        ink=RGB,
        center_y=UNIT,
        backdrop=string("band|local|none"),
        opacity=UNIT,
        font_style=FONT,
    ),
    cards=fields(
        mode=string("context|none"),
        anchor=string("lower|upper|side"),
        max_ratio=UNIT,
        entrance=string("slide_up|cut|unknown"),
    ),
    framing=fields(
        movement=string("locked|dynamic|unknown"),
        face_width=UNIT,
        headroom=UNIT,
    ),
    color=fields(
        temperature=string("neutral|warm|cool|unknown"),
        contrast=string("low|medium|high|unknown"),
        saturation=string("low|medium|high|unknown"),
    ),
    portrait=fields(
        lighting=string("soft|hard|mixed|unknown"),
        texture=string("preserved|smoothed|unknown"),
    ),
    transitions=fields(
        primary=string("cuts|dissolves|mixed|unknown"),
        overlay_curve=string("ease_out|linear|unknown"),
        overlay_seconds=number(0, 3),
    ),
    audio=fields(
        focus=string("speech|music|unknown"),
        music=string("audible|not_observed|unknown"),
        effects=string("audible|not_observed|unknown"),
    ),
    structure=fields(
        intro=string("cold_open|cover|none|unknown"),
        progression=string("case_advice|explanation|comparison|unknown"),
        ending=string("end_card|speaker|fade|unknown"),
    ),
)
FRAME = number(0, 2**31 - 1, "integer")
IDENTITY = fields(size=number(1, 2**53 - 1, "integer"), sha256=string("[0-9a-f]{64}"))
SECTION = fields(
    ranges=many(fields(start=FRAME, end=FRAME, observed=string()), 64) | dict(minItems=1),
    applicability=string(),
    native=string(),
    limits=string(),
    check=string(),
)
ANNOTATIONS = fields(
    schema_version=dict(const="1.0"),
    video=IDENTITY,
    srt=IDENTITY,
    parameters=PARAMETERS,
    sections=fields(**dict.fromkeys(PARAMETERS["properties"], SECTION)),
)


CALIBRATED = fields(
    **(ANNOTATIONS["properties"] | dict(schema_version=dict(const="1.1"), calibration=CALIBRATION))
)


def _validate(notes, frames):
    if isinstance(notes, dict) and notes.get("schema_version") == "1.1":
        _check(notes, CALIBRATED, "style")
        projection(notes, {})
    else:
        _check(notes, ANNOTATIONS, "style")
    for name, section in notes["sections"].items():
        for row in section["ranges"]:
            require(row["start"] < row["end"] <= frames, f"参考时间越界 {name}")
            require(row["observed"].strip(), "缺少参考画面依据")
        require(all(section[k].strip() for k in section if k != "ranges"), "风格说明为空")
    title = notes["parameters"]["title"]
    require((title["mode"] == "none") == (title["rows"] == 0), "参考标题策略冲突")


def _consistent(notes, facts):
    """Reject contradictions, but do not infer a missing effect from a failed detection."""
    style = notes["parameters"]
    text, title = style["subtitles"], style["title"]
    if facts["matched"] >= 3:
        require(abs(text["center_y"] - facts["center_y"]) <= 0.04, "字幕位置与 OCR 不符")
        require(abs(text["glyph_height"] - facts["glyph_height"]) <= 0.018, "字高与 OCR 不符")
        require(text["max_rows"] >= max(map(int, facts["rows"])), "字幕行数与 OCR 不符")
        require(not (facts["progressive"] >= 3 and text["reveal"] == "static"), "逐字证据冲突")
    if facts["face_samples"] >= 3:
        require(abs(style["framing"]["face_width"] - facts["face_width"]) < 0.08, "人物大小冲突")
    # Earlier profiles have only V1 OCR and luminance measurements.
    probes = facts.get("typography", {})
    if band := probes.get("dark_band"):
        require(title["backdrop"] == "band", "持续深色横带与标注冲突")
        require(abs(title["center_y"] - band["center_y"]) <= 0.04, "主题位置与横带不符")
        require(abs(title["opacity"] - band["estimated_opacity"]) < 0.15, "衬色深度与横带不符")
    for key, color in (
        ("title_yellow", title["ink"]),
        ("subtitle_yellow", text["accent"]),
        ("subtitle_white", text["fill"]),
    ):
        if observed := probes.get(key):
            rgb = bytes.fromhex(color[1:])
            require(
                max(abs(x - y) for x, y in zip(observed, rgb, strict=True)) <= 35,
                f"字色与取样不符 {key}",
            )


def load_profile(path: Path, identity: dict | None = None, *, inputs=None) -> dict:
    """Validate the local report, then project only whitelisted parameters for the model."""
    path = path.absolute()
    actual = fingerprint(path)
    require(actual["size"] <= 2_000_000, "风格记录过大")
    data = load(path, identity=actual if identity is None else identity)
    require(
        type(data) is dict and set(data) == {"annotations", "evidence", "measurements", "digest"},
        "风格报告字段错误",
    )
    expected = data.pop("digest")
    require(expected == digest(data), "风格报告摘要变化")
    _check(data["evidence"], fields(reference=IDENTITY, review=IDENTITY, annotation=IDENTITY))
    facts = data["measurements"]
    require(type(facts) is dict and type(facts.get("frames")) is int, "缺少参考帧数")
    notes = data["annotations"]
    _validate(notes, facts["frames"])
    try:
        _consistent(notes, facts)
    except (TypeError, KeyError, IndexError) as exc:
        raise ValueError("风格测量字段错误") from exc
    result = {k: notes[k] for k in ("schema_version", "parameters")}
    if "calibration" in notes:
        from .cue_fit import project

        inputs = inputs or {}
        result.update(projection(notes, inputs))
        result["cue_fit"] = project(facts["cue_fit"])
        # Identical wording on a different take may have very different pacing.
        # Keep the measured wraps, but let current speech tokens drive the reveal.
        if "registered" not in result or inputs.get("script") != notes["srt"]:
            for sample in result["cue_fit"]["samples"]:
                sample["groups"] = []
    return result


def _ocr(samples, cues):
    require(len(samples) == len(cues), "参考字幕数量不一致")
    positions, heights, widths, gaps = [], [], [], []
    rows = Counter()
    for s, cue in zip(samples, cues, strict=True):
        require(
            s["cue_index"] == cue.index
            and s["expected"] == cue.text
            and Fraction(s["start"]) == cue.start
            and Fraction(s["end"]) == cue.end
            and cue.start <= Fraction(s["time"]) < cue.end,
            "参考字幕正文或时间与成片检查不符",
        )
        if len(s["face_boxes"]) == 1:
            left, _, right, _ = s["face_boxes"][0]
            widths.append(right - left)
        cap = s["caption"]
        if not cap or cap["similarity"] < 0.78 or cap["min_ocr_confidence"] < 0.3:
            continue
        boxes = sorted(cap["boxes"], key=lambda b: b[1])
        rows[len(boxes)] += 1
        positions.append(1 - (min(b[1] for b in boxes) + max(b[3] for b in boxes)) / 2)
        heights.extend(b[3] - b[1] for b in boxes)
        if len(boxes) == 2:
            gaps.append((boxes[1][1] + boxes[1][3] - boxes[0][1] - boxes[0][3]) / 2)
    return dict(
        captions=len(cues),
        median_duration=format_fraction(median(c.end - c.start for c in cues)),
        matched=len(positions),
        rows={str(k): v for k, v in rows.items()},
        progressive=sum(s["display_state"] == "progressive_reveal" for s in samples),
        center_y=round(median(positions), 5) if positions else None,
        glyph_height=round(median(heights), 5) if heights else None,
        baseline_gap=round(median(gaps), 5) if gaps else None,
        face_width=round(median(widths), 5) if widths else None,
        face_samples=len(widths),
    )


def _cores(rgb):
    # High-luminance cores only. Do not count dark outlines as foreground ink.
    yellow, white = [], []
    for r, g, b in zip(rgb[::3], rgb[1::3], rgb[2::3], strict=True):
        if r > 205 and g >= 180 and b < 75:
            yellow.append((r, g, b))
        elif min(r, g, b) > 230:
            white.append((r, g, b))
    return yellow, white


def _rgb_center(pixels):
    return [round(median(c)) for c in zip(*pixels, strict=True)]


def _typography(path, stream, fps, samples):
    """Probe mixed pixels at OCR times, without using any annotated position or colour."""
    boxes = {
        int(Fraction(s["time"]) * fps): s["caption"]["boxes"]
        for s in samples
        if s["caption"]
        and s["caption"]["similarity"] >= 0.78
        and s["caption"]["min_ocr_confidence"] >= 0.3
    }
    indices = sorted(boxes)
    if not indices:
        return {}
    if len(indices) > 24:
        indices = [indices[round(i * (len(indices) - 1) / 23)] for i in range(24)]
    select = "+".join(f"eq(n,{f})" for f in indices)
    width, height = 540, 960
    stride = width * 3
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(path),
        "-map",
        video_selector(stream),
        "-vf",
        f"select='{select}',scale={width}:{height}:flags=area",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    colors = dict(title_yellow=[], subtitle_yellow=[], subtitle_white=[])
    bands = []
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            for index in indices:
                frame = proc.stdout.read(stride * height)
                require(len(frame) == stride * height, "参考字色采样不足")
                # Background level from both margins. Ignore edges touching the frame
                # and require an actual brightness step relative to the surrounding wall.
                edge = [
                    median(frame[j + 46 : j + 154 : 3] + frame[j + 1441 : j + 1549 : 3])
                    for j in range(0, stride * height // 4, stride)
                ]
                dark = [y for y, v in enumerate(edge) if v < 125]
                if dark and dark[0] > 5 and dark[-1] < len(edge) - 5 and len(dark) > 30:
                    top, end = dark[0], dark[-1] + 1
                    wall = median(edge[:top] + edge[end:])
                    if wall >= 175 and len(dark) >= 0.95 * (end - top):
                        bands.append((top / height, end / height, 1 - median(edge[top:end]) / wall))
                        yellow, _ = _cores(frame[stride * top : stride * end])
                        if len(yellow) > 250:
                            colors["title_yellow"].append(_rgb_center(yellow))
                for box in boxes[index]:
                    require(
                        len(box) == 4 and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1,
                        "OCR 区域越界",
                    )
                yellow, white = [], []
                for x, y, u, v in boxes[index]:
                    crop = b"".join(
                        frame[i + int(x * width) * 3 : i + int(u * width) * 3]
                        for i in range(int(y * height) * stride, int(v * height) * stride, stride)
                    )
                    a, b = _cores(crop)
                    yellow.extend(a)
                    white.extend(b)
                if len(yellow) > 80:
                    colors["subtitle_yellow"].append(_rgb_center(yellow))
                if len(white) > 300:
                    colors["subtitle_white"].append(_rgb_center(white))
            require(not proc.stdout.read(1) and proc.wait() == 0, "字色解码失败")
        finally:
            if proc.poll() is None:
                proc.terminate()
    threshold = max(3, len(indices) * 0.7)
    band = None
    if len(bands) >= threshold:
        top, end, alpha = [median(c) for c in zip(*bands, strict=True)]
        band = dict(
            top=round(top, 4),
            bottom=round(end, 4),
            center_y=round(1 - (top + end) / 2, 4),
            estimated_opacity=round(alpha, 3),
        )
    return dict(
        frames=indices,
        dark_band=band,
        band_samples=len(bands),
        color_samples={k: len(v) for k, v in colors.items()},
        basis="RGB 540×960 取样，顶部两侧绿色通道和 OCR 框内黄白亮核，"
        "至少三帧且覆盖七成才给估计。底色按相邻亮墙和黑色底板估算，其他配色未知。",
        **{k: _rgb_center(v) if len(v) >= threshold else None for k, v in colors.items()},
    )


def _picture(path, stream, count, indices):
    """Small portrait-normalized grid. Bright areas are indicators, not semantic detections."""
    width, height = 180, 320
    white = bytes(int(i > 218) for i in range(256))
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(path),
        "-map",
        video_selector(stream),
        "-vf",
        f"scale={width}:{height}:flags=area",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "-",
    ]
    hits, levels = [], []
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            for i in range(count):
                frame = proc.stdout.read(width * height)
                require(len(frame) == width * height, "参考画面解码不足")
                if i in indices:
                    levels.append(round(sum(frame) / len(frame), 2))
                region = frame[width * 201 :].translate(white)
                top = next(
                    (y for y in range(119) if sum(region[y * width : (y + 1) * width]) > 84), None
                )
                if top is None:
                    continue
                if not hits or hits[-1]["end"] != i:
                    hits.append(dict(start=i, end=i, top_samples=[]))
                hit = hits[-1]
                hit["end"] = i + 1
                if len(hit["top_samples"]) < 15:
                    hit["top_samples"].append(round((201 + top) / height, 5))
            require(not proc.stdout.read(1) and proc.wait() == 0, "参考视频帧数变化")
        finally:
            if proc.poll() is None:
                proc.terminate()
    return dict(
        sampled_mean_gray=levels,
        sample_frames=sorted(indices),
        lower_bright_runs=[v for v in hits if v["end"] - v["start"] >= 3][:128],
        basis="180×320 灰度，下方 119 行每行超过 84 个像素大于 218。"
        "仅记连续至少三帧的前 128 段及各段前 15 帧上缘，需对照原画判别。",
    )


def analyze(
    video: Path, srt: Path, reference_report: Path, review_report: Path, annotations: Path
) -> dict:
    """Re-use matched V1 reports; local observations are explicit inputs, not model prompts."""
    paths = [p.absolute() for p in (video, srt, reference_report, review_report, annotations)]
    before = [fingerprint(p) for p in paths]
    video_id, srt_id, ref_id, review_id, annotation_id = before
    ref, review, notes = [load(p, identity=v) for p, v in zip(paths[2:], before[2:], strict=True)]
    require(ref["schema_version"] == review["schema_version"] == "1.0", "参考证据版本错误")
    source = ref["source"]
    require(
        source["source_file_sha256"] == video_id["sha256"]
        and source["file_size_bytes"] == video_id["size"]
        and all(
            source[k] == review["source"][k]
            for k in (
                "source_file_sha256",
                "file_size_bytes",
                "video_stream_index",
                "display_width",
                "display_height",
                "duration",
            )
        ),
        "参考报告指向其他样片",
    )
    fps = Fraction(source["frame_rate"])
    frames = ref["scene_detection"]["frame_count"]
    require(
        source["vfr_status"] == "cfr"
        and fps > 0
        and frames > 0
        and review["analysis"]["frame_count"] == frames
        and Fraction(source["duration"]) * fps == frames,
        "参考样片时基不符，当前只支持完整 CFR 证据",
    )
    _validate(notes, frames)
    require(notes["video"] == video_id and notes["srt"] == srt_id, "风格标注与参考输入不符")
    cues = parse_srt(verified_bytes(paths[1], srt_id).decode("utf-8-sig"))
    stats = _ocr(review["caption_samples"], cues)
    envelope = ref["loudness_envelope"]
    windows = envelope.get("windows", [])
    rms = [w["rms_dbfs"] for w in windows if w["rms_dbfs"] is not None]
    stats.update(
        frames=frames,
        fps=format_fraction(fps),
        width=source["display_width"],
        height=source["display_height"],
        visual_changes=[
            dict(frame=c["frame_index"], kind=c["classification"])
            for c in ref["scene_detection"]["cuts"]
        ],
        audio=dict(
            windows=len(windows),
            ms=envelope.get("requested_window_ms"),
            median_dbfs=round(median(rms), 2) if rms else None,
            max_dbfs=round(max(rms), 2) if rms else None,
        ),
        picture=_picture(
            paths[0],
            source["video_stream_index"],
            frames,
            {int(Fraction(s["time"]) * fps) for s in review["caption_samples"]},
        ),
        typography=_typography(
            paths[0], source["video_stream_index"], fps, review["caption_samples"]
        ),
    )
    if "calibration" in notes:
        from .cue_fit import measure

        require((stats["width"], stats["height"]) == (1080, 1920), "校准仅验证 1080×1920")
        stats["cue_fit"] = measure(
            paths[0], source["video_stream_index"], fps, review["caption_samples"], cues
        )
    _consistent(notes, stats)
    require([fingerprint(p) for p in paths] == before, "参考文件测量中变化")
    data = dict(
        annotations=notes,
        measurements=stats,
        evidence=dict(reference=ref_id, review=review_id, annotation=annotation_id),
    )
    return dict(data, digest=digest(data))
