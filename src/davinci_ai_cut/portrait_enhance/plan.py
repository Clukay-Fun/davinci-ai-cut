from pathlib import Path
from statistics import median

from davinci_ai_cut.edit_orchestrator.baseline import load, require
from davinci_ai_cut.edit_orchestrator.plan import _check

SCHEMA = load(Path(__file__).with_name("portrait.schema.json"))
LIMIT = {"light": 0.55, "tone": 0.55, "soften": 0.28}


def geometry(box):
    x, y, u, v = box
    return [(u + x) / 2, (y + v) / 2, u - x, v - y]


def track(screen, a, b):
    points = sorted((int(f), box) for f, box in screen.items() if a <= int(f) < b)
    if len(points) < 4 or any(not box for _, box in points):
        return []
    keys = []
    for f, box in points:
        p = geometry(box)
        if not (0.14 < p[2] < 0.46 and 0.075 < p[3] < 0.30 and box[3] < 0.93 and box[1] > 0.18):
            return []
        if keys and max(abs(x - y) for x, y in zip(p, keys[-1][1:], strict=True)) > 0.041:
            return []
        keys.append([f, *[round(x, 5) for x in p]])
    widths = [k[3] for k in keys]
    if max(widths) / min(widths) > 1.23:
        return []
    return keys


def build(plan, request):
    _check(request, SCHEMA, "portrait")
    cues = {v["cue"]: v for v in plan["operations"]}
    ops = []
    skipped = []
    for v in request:
        effect = v["effect"]
        first, last = v["first"], v["last"]
        require(first <= last and first in cues and last in cues, "人像效果字幕引用无效")
        a, b = cues[first]["start"], cues[last]["end"]
        require(a < b and cues[first]["segment"] == cues[last]["segment"], "人像区间越过剪口")
        require(v["mix"] <= LIMIT[effect], "人像强度过高")
        require(
            not any(o["kind"] == effect and o["start"] < b and o["end"] > a for o in ops),
            "重复人像效果",
        )
        keys = track(plan["screen"], a, b)
        if not keys:
            skipped.append(dict(effect=effect, start=a, end=b, reason="unreliable_portrait_track"))
            continue
        # Limit the effect to the tracked interval. No extrapolation beyond observations.
        ops.append(
            dict(
                id=f"portrait-{first}-{effect}",
                action="fusion.portrait",
                kind=effect,
                segment=cues[first]["segment"],
                start=keys[0][0],
                end=keys[-1][0] + 1,
                keys=keys,
                width=round(median(k[3] for k in keys), 5),
                height=round(median(k[4] for k in keys), 5),
                mix=v["mix"],
                reason=v["reason"],
                depends_on=[m["id"] for m in plan["moves"] if m["start"] < b and m["end"] > a],
                expected="localized_edit",
                on_failure="remove_portrait",
            )
        )
    return ops, skipped
