"""Native ASC CDL plans. Measurements describe signal levels, not color temperature."""

import math
from pathlib import Path
from statistics import fmean, median

from davinci_ai_cut.common.time_math import format_fraction
from davinci_ai_cut.edit_orchestrator.baseline import canonical, load, require
from davinci_ai_cut.edit_orchestrator.plan import _check, segments
from davinci_ai_cut.edit_orchestrator.verify import decode, luma, picture

SCHEMA = load(Path(__file__).with_name("grade.schema.json"))
NEUTRAL = {"slope": [1.0] * 3, "offset": [0.0] * 3, "power": [1.0] * 3, "saturation": 1.0}


def measure(frame):
    require(len(frame) == 32 * 32 * 3, "色彩采样帧不完整")
    y = sorted(luma(frame))
    near = [
        rgb
        for rgb in zip(frame[0::3], frame[1::3], frame[2::3], strict=True)
        if max(rgb) - min(rgb) < 24 and min(rgb) > 95 and max(rgb) < 249
    ]
    return dict(
        rgb=[round(fmean(frame[i::3]), 3) for i in range(3)],
        luma=[y[int((len(y) - 1) * p)] for p in (0.05, 0.5, 0.95)],
        bright_neutral_count=len(near),
        neutral_rgb=[round(median(row[i] for row in near), 3) for i in range(3)]
        if len(near) > 16
        else None,
        highlights=sum(x >= 250 for x in y),
        shadows=sum(x <= 5 for x in y),
    )


def analyze(bundle, tm):
    shots = []
    targets = {}
    for i, (a, b, src) in enumerate(segments(tm)):
        require(b > a, "没有完整帧")
        frames = sorted({0, (b - a) // 4, (b - a) // 2, (b - a) * 3 // 4, b - a - 1})
        shots.append(dict(segment=i, start=a, end=b, samples=[]))
        for frame in frames:
            targets[src + frame] = i, a + frame
    with decode(Path(bundle["video"]), tm.source["video_stream_index"]) as stream:
        for n in range(max(targets) + 1):
            frame = picture(stream)
            if n in targets:
                i, t = targets[n]
                shots[i]["samples"].append(dict(source_frame=n, frame=t, **measure(frame)))
        while stream.read(65536):
            pass
    return shots


def _params(g):
    return {
        k: [round(n, 6) for n in g[k]] if isinstance(g[k], list) else round(g[k], 6)
        for k in NEUTRAL
    }


def operations(tm, run, request):
    _check(request, SCHEMA, "color")
    spans = segments(tm)
    seen = set()
    out = []
    for g in request["grades"]:
        i = g["segment"]
        require(i < len(spans) and i not in seen, "调色段越界或重复")
        seen.add(i)
        a, b, _ = spans[i]
        params = _params(g)
        require(b > a and g["reason"].strip(), "无有效调色操作")
        if params == NEUTRAL:
            continue
        out.append(
            dict(
                id=f"grade-{i}",
                action="color.cdl",
                segment=i,
                start=a,
                end=b,
                reason=g["reason"],
                params=params,
                label=f"Balance_{run[:8]}_{i}",
                depends_on=[],
                expected="decoded_color_change",
                on_failure="isolate",
            )
        )
    require(out, "导演保留原貌，无需调色验证")
    return out


def plan_grades(bundle, tm, run, baseline, request):
    ops = operations(tm, run, request)
    return dict(
        schema_version="2.2",
        revision=1,
        run_id=run,
        baseline=baseline,
        fps=format_fraction(tm.fps),
        intent=request,
        operations=ops,
        analysis=analyze(bundle, tm),
    )


def validate_grades(plan, tm, run, baseline):
    expected = dict(
        schema_version="2.2",
        revision=1,
        run_id=run,
        baseline=baseline,
        fps=format_fraction(tm.fps),
        intent=plan["intent"],
        analysis=plan["analysis"],
        operations=operations(tm, run, plan["intent"]),
    )
    require(canonical(plan) == canonical(expected), "调色目标与计划不符")
    return plan


def transform(rgb, params):
    # An approximate direction check in display RGB, not an emulator of Resolve.
    adjusted = [
        max(0, min(1, x / 255 * s + o)) ** p
        for x, s, o, p in zip(rgb, params["slope"], params["offset"], params["power"], strict=True)
    ]
    y = sum(x * w for x, w in zip(adjusted, (0.2126, 0.7152, 0.0722), strict=True))
    return [round(255 * max(0, min(1, y + params["saturation"] * (x - y)))) for x in adjusted]


def correlation(a, b):
    norm = math.sqrt(sum(i * i for i in a) * sum(j * j for j in b))
    return sum(i * j for i, j in zip(a, b, strict=True)) / norm if norm else 0.0


def verify_readback(q, r, ids):
    rows = r["colors"].split(";")
    require(len(rows) == len(q["colors"]), "节点回读数不符")
    for row, item in zip(rows, q["colors"], strict=True):
        uid, label, enabled, slope, offset, power, sat = row.split("|")
        require(
            uid == ids[2 * (item["index"] - 1)]
            and label == item["label"]
            and enabled == str(q["enabled"]).lower(),
            "调色对象、标签或开关错误",
        )
        for field, values in zip(("slope", "offset", "power"), (slope, offset, power), strict=True):
            require([float(x) for x in values.split()] == item[field], "CDL 三通道回读不符")
        require(math.isclose(float(sat), item["saturation"], abs_tol=1e-5), "饱和度回读不符")
