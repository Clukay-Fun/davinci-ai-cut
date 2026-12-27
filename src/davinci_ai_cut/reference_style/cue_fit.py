"""Measure caption wraps and yellow phrase timing in the reference, not speech timestamps."""

import subprocess
from statistics import median
from unicodedata import east_asian_width

from davinci_ai_cut.common.time_math import nearest_frame
from davinci_ai_cut.edit_orchestrator.baseline import digest, require
from davinci_ai_cut.edit_orchestrator.plan import _check
from davinci_ai_cut.edit_orchestrator.verify import video_selector

WIDTH, HEIGHT = 540, 960
# Include the translucent beginning of a yellow phrase. Reject faint noise per glyph below.
MASKS = (
    bytes(int(x > 122) for x in range(256)),
    bytes(int(x >= 126) for x in range(256)),
    bytes(int(x < 85) for x in range(256)),
)


def _runs(hits):
    """Keep only the longest run per glyph, rejecting adjacent cue bleed."""
    peak = max(hits, default=0)
    if peak < 25:
        return set()
    best = set()
    current = set()
    for i, count in enumerate(hits):
        if count >= max(15, peak * 0.40):
            current.add(i)
            if len(current) > len(best):
                best = current
        else:
            current = set()
    return best


def _phrases(series):
    # A single token may straddle both rows. Require simultaneous colour evidence.
    spans = []
    for j, column in enumerate(zip(*series, strict=True)):
        hit = _runs(column)
        if not hit:
            return []
        if spans and (common := spans[-1][1] & hit):
            spans[-1] = j + 1, common
        elif spans and min(hit) <= max(spans[-1][1]):
            return []
        else:
            spans.append((j + 1, hit))
    if len(spans) < 2:
        return []
    return [dict(end=end, first=min(hit), stop=max(hit) + 1) for end, hit in spans]


def _rows(cue, sample):
    cap = sample["caption"]
    if not cap or cap["similarity"] < 0.78 or cap["min_ocr_confidence"] < 0.3:
        return []
    text = cue.text.replace("\n", "")
    if not text or len(text) > 128:
        return []
    if len(cap["boxes"]) == 1:
        # Use the exact admitted text even when OCR skips a character.
        return [text]
    if len(cap["boxes"]) == 2:
        parts = cap.get("text", "").splitlines()
        if len(parts) == 2 and all(parts) and "".join(parts) == text:
            return parts
        # Strip only OCR artefacts if the admitted sentence itself is alphanumeric.
        # Never use recognition output as a replacement for original punctuation.
        clean = ["".join(c for c in row if c.isalnum()) for row in parts]
        if len(clean) == 2 and all(clean) and "".join(clean) == text:
            return clean
    return []


def _cells(rows, boxes):
    cells = []
    for row, (left, top, right, bottom) in zip(rows, boxes, strict=True):
        require(0 <= left < right <= 1 and 0 <= top < bottom <= 1, "字幕定位越界")
        # Discard top/bottom OCR padding. Only count the centre of each character cell.
        center = round((top + bottom) * HEIGHT / 2)
        radius = round((bottom - top) * HEIGHT * 0.4)
        weights = [1 if east_asian_width(c) in "WFA" else 0.58 for c in row]
        pos = round(left * WIDTH)
        unit = (round(right * WIDTH) - pos) / sum(weights)
        for weight in weights:
            end = pos + unit * weight
            cells.append((round(pos + 1), round(end - 1), center - radius, center + radius))
            pos = end
    return cells


def _observe(path, stream, rows):
    if not rows:
        return
    top = min(c[2] for r in rows for c in r["cells"])
    end = max(c[3] for r in rows for c in r["cells"])
    size = WIDTH * (end - top)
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
        f"scale={WIDTH}:{HEIGHT}:flags=area,format=rgb24,crop=iw:{end - top}:0:{top}",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-",
    ]
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            frame = 0
            for row in rows:
                for i in range(frame, row["stop"]):
                    raw = proc.stdout.read(size * 3)
                    require(len(raw) == size * 3, "参考字幕缺帧")
                    if i < row["first"]:
                        continue
                    r, g, b = (
                        int.from_bytes(raw[k::3].translate(mask), "little")
                        for k, mask in enumerate(MASKS)
                    )
                    mask = (r & g & b).to_bytes(size, "little")
                    row["hits"].append(
                        [
                            sum(
                                mask[j * WIDTH + x : j * WIDTH + y].count(1)
                                for j in range(t - top, u - top)
                            )
                            for x, y, t, u in row["cells"]
                        ]
                    )
                frame = row["stop"]
            while proc.stdout.read(65536):
                pass
            require(proc.wait() == 0, "参考字幕解码失败")
        finally:
            if proc.poll() is None:
                proc.terminate()


def measure(path, stream, fps, samples, cues):
    """Store only local, reproducible visual observations. No text is copied to an edit."""
    rows = []
    widths = []
    limits = []
    steps = []
    for cue, sample in zip(cues, samples, strict=True):
        parts = _rows(cue, sample)
        first, stop = nearest_frame(cue.start, fps), nearest_frame(cue.end, fps)
        if (
            not parts
            or first < 0
            or not 3 <= stop - first <= 600
            or (rows and first < rows[-1]["stop"])
            or len(rows) >= 500
        ):
            continue
        boxes = sorted(sample["caption"]["boxes"], key=lambda b: b[1])
        cells = _cells(parts, boxes)
        if any(x >= y or t >= u or t < 0 or u > HEIGHT for x, y, t, u in cells):
            continue
        if len(parts) == 2:
            a, b = boxes
            limits.append(sum(1 if east_asian_width(c) in "WFA" else 0.62 for c in parts[0]))
            steps.append((b[1] + b[3] - a[1] - a[3]) / 2)
        widths.extend(b[2] - b[0] for b in boxes)
        rows.append(
            dict(
                cue=cue.index,
                signature=digest("".join(parts)),
                first=first,
                stop=stop,
                length=len(cells),
                line_break=len(parts[0]) if len(parts) == 2 else 0,
                cells=cells,
                hits=[],
            )
        )
    _observe(path, stream, rows)
    for row in rows:
        row.pop("cells")
        row["phrases"] = _phrases(row.pop("hits"))
    return dict(
        samples=rows,
        write_on="interior",
        max_width=round(max(widths), 6) if widths else None,
        line_step=round(median(steps), 6) if steps else None,
        wrap_em=round(max(limits), 3) if limits else None,
        basis="OCR 框按全角和数字估宽分格，540×960 下取每格黄核峰值 40% 以上的最长连续区间。"
        "跨格同时显黄视作同组，first/stop 是相对句首的可见帧，停留计至末词黄核消失。"
        "含淡入误差，非语音定位，不反推原工程曲线。",
    )


def validate_fit(fit):
    """Reject malformed phrase geometry, even if the source sentence changed."""
    entries = {s["cue"]: s for s in fit["samples"]}
    require(len(entries) == len(fit["samples"]), "参考字幕编号重复")
    for entry in entries.values():
        groups = entry["groups"]
        require(entry["line_break"] < entry["length"], "样片换行越界")
        if groups:
            require(
                len(groups) > 1
                and groups[0]["progress"] == 0
                and groups[-1]["end"] == entry["length"]
                and all(
                    a["end"] < b["end"] and a["progress"] < b["progress"]
                    for a, b in zip(groups, groups[1:], strict=False)
                ),
                "样片分组边界错误",
            )
    return entries


def project(facts):
    """Normalize phrase onsets to basis points. Absolute source frame numbers stay local."""
    from davinci_ai_cut.subtitle_style.captions import STYLE

    samples = []
    require(facts["samples"], "样片字幕缺少可核实的排版依据")
    for row in facts["samples"]:
        length = row["stop"] - row["first"]
        require(type(length) is int and 3 <= length <= 600, "参考句区间错误")
        groups = []
        previous = 0
        for phrase in row["phrases"]:
            start, end = phrase["first"], phrase["stop"]
            require(
                type(start) is int and type(end) is int and previous <= start < end <= length,
                "黄字帧证据越界",
            )
            progress = round(10000 * start / length) if groups else 0
            groups.append(dict(end=phrase["end"], progress=progress))
            previous = end
        samples.append(
            dict(
                cue=row["cue"],
                signature=row["signature"],
                length=row["length"],
                line_break=row["line_break"],
                groups=groups,
            )
        )
    fit = dict(
        version="1.0",
        samples=samples,
        max_width=facts["max_width"],
        line_step=facts["line_step"] or 0,
        wrap_em=facts["wrap_em"] or 0,
    )
    if "write_on" in facts:
        fit["write_on"] = facts["write_on"]
    _check(fit, STYLE["properties"]["cue_fit"], "cue_fit")
    validate_fit(fit)
    return fit
