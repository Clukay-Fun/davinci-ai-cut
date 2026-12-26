"""Use reliable tracks to bound each director move and the final overlay layout."""

from bisect import bisect_right
from pathlib import Path
from statistics import median

from davinci_ai_cut.edit_orchestrator.baseline import load, require
from davinci_ai_cut.edit_orchestrator.plan import _check

from .track import subject

SCHEMA = load(Path(__file__).with_name("move.schema.json"))


def zoom(move, frame):
    if not move or not move["start"] <= frame < move["end"]:
        return 1.0
    pts = move["keys"]
    i = bisect_right(pts, frame, key=lambda pt: pt[0])
    if i == len(pts):
        return pts[-1][1]
    a, v = pts[i - 1]
    b, w = pts[i]
    return v + (w - v) * (frame - a) / (b - a)


def project(box, move, frame):
    if not move:
        return box
    k = zoom(move, frame)
    return [round(p + (v - p) * k, 6) for p, v in zip(move["pivot"] * 2, box, strict=True)]


def safe(box, bottom):
    x, y, u, v = box
    # Vision locates the face oval, not the top of the hair.
    return x > 0.05 and u < 0.95 and v + 0.55 * (v - y) < 0.97 and y > bottom + 0.025


def caption_top(cues, aspect):
    return max(
        (
            layer["y"] + 0.6 * layer["size"] * aspect * layer["zoom"] + 0.015
            for c in cues
            for layer in c["layers"]
        ),
        default=0,
    )


def curve(a, b, ramp, k):
    points = {}
    for j in range(5):
        t = j / 4
        size = round(1 + (k - 1) * t * t * (3 - 2 * t), 6)
        d = round(t * ramp)
        points[a + d] = points[b - 1 - d] = size
    return [[f, points[f]] for f in sorted(points)]


def plan_moves(cues, track, requests, tm):
    _check(requests, SCHEMA, "moves")
    by_id = {c["cue"]: c for c in cues}
    aspect = tm.source["display_width"] / tm.source["display_height"]
    result = []
    skipped = []
    for req in requests:
        first, last = req["first"], req["last"]
        require(first <= last and first in by_id and last in by_id, "构图引用无效字幕")
        c, d = by_id[first], by_id[last]
        a, b = c["start"], d["end"]
        require(c["segment"] == d["segment"] and a < b, "构图跨越剪口")
        require(not any(a < m["end"] and b > m["start"] for m in result), "构图区间重叠")
        region = [o for o in cues if o["start"] < b and a < o["end"]]
        boundary = caption_top(region, aspect)
        rows = [(int(f), subject(v)) for f, v in track.items() if a <= int(f) < b]
        rows.sort()
        skip = dict(first=first, last=last, start=a, end=b)
        if b - a <= 2 * req["ramp"] + 1 or len(rows) < 3:
            skipped.append(skip | dict(reason="insufficient_duration"))
            continue
        if any(box is None for _, box in rows) or any(
            max(abs(x - y) for x, y in zip(p, q, strict=True)) > 0.095
            for (_, p), (_, q) in zip(rows, rows[1:], strict=False)
        ):
            skipped.append(skip | dict(reason="unreliable_subject"))
            continue
        pivot = [round(median((v[i] + v[i + 2]) / 2 for _, v in rows), 5) for i in (0, 1)]
        move = dict(
            id=f"push-{first}",
            action="fusion.reframe",
            start=a,
            end=b,
            segment=c["segment"],
            pivot=pivot,
            reason=req["reason"],
            depends_on=[],
            expected="visible_push_return",
            on_failure="preserve_framing",
        )
        # Test the whole sampled movement envelope at maximum scale.
        corners = [
            coord + (x - coord) * req["scale"]
            for _, v in rows
            for coord, x in zip(pivot * 2, v, strict=True)
        ]
        if any(not safe(corners[j : j + 4], boundary) for j in range(0, len(corners), 4)):
            skipped.append(skip | dict(reason="face_or_caption_margin"))
            continue
        move["keys"] = curve(a, b, req["ramp"], req["scale"])
        result.append(move)
    return sorted(result, key=lambda v: v["start"]), skipped


def screen(track, moves):
    return {
        f: project(box, next((m for m in moves if m["start"] <= int(f) < m["end"]), None), int(f))
        if (box := subject(v))
        else None
        for f, v in track.items()
    }
