"""Compare required occurrences to the bound native version before asking a critic."""

from fractions import Fraction
from statistics import pstdev

from . import protocol, quality
from .baseline import digest, load, require
from .repair_plan import reliable
from .revision import objects

INSTRUCTIONS = """
audit.expected 给出全部应有口播页、实测人像窗口和标题。actual 为整版对象索引，receipt 是原生
回读摘要，gate 是先于本次审片的技术判定。对照未生成项和实际采样，禁止用画面核实语音事实。
absent 是计划缺项，unknown 是缺少实帧证据，二者不得混同。可引用采样覆盖的缺项 ID。
仅对可见技术问题提议 revise，不输出参数或指令。允许按原锚点补页、重排完整态、锁字调标题、
补建实测局部层、减弱局部效果。keep 不解除任何确定性问题。"""
LISTEN = {
    "UNVERIFIED_AUDIO",
    "UNVERIFIED_FACT",
    "QUALIFIER_CONTINUATION",
    "SPEECH_FACT_DIFFERENCE",
    "UNKNOWN_SPEECH",
}


def tone_windows(plan, proof):
    """Supplementary evidence only. Neither sample schedule can overrule the other."""
    result = {}
    for op in plan.get("portrait", []):
        if op["kind"] != "tone":
            continue
        info = proof.get("portrait", {}).get(op["id"], {})
        rows = info.get("frames", [])
        dense = info.get("interior_signal")
        sparse = info.get("sparse", {}).get("signal")
        if not rows or not (dense and sparse):
            reason = "missing_samples"
        elif any(r["clipped"] or r["background"] >= 2 for r in rows):
            reason = "unsafe"
        elif dense != sparse:
            reason = "sampling_disagreement"
        elif info.get("signal") == "measured":
            reason = "measured"
        else:
            reason = "insufficient_signal"
        result[op["id"]] = dict(
            reason=reason,
            dense=dense,
            sparse=sparse,
            region=op["keys"],
            width=op["width"],
            height=op["height"],
            samples=rows,
            temporal_sd={
                k: pstdev(r[k] for r in rows)
                for k in (
                    "light",
                    "chroma_mae",
                    "spread_delta",
                    "texture_before",
                    "texture_after",
                    "noise",
                    "noise_chroma",
                )
                if rows
            },
        )
    return result


def inventory(req, plan):
    tokens = {t["id"]: t for t in req["content"]["tokens"]}
    result = {}
    for p in protocol.expected_cues(req, plan):
        result[f"cue-{p['index']}"] = dict(
            segment=p["segment_index"],
            start=p["start"],
            end=p["end"],
            copy=p["script"],
            tokens=p["token_ids"],
            safe=reliable(p, tokens),
            kind="caption",
        )
    fit = req.get("visual", {}).get("controls", {})
    for move in fit.get("moves", []):
        result[move["id"]] = {k: move[k] for k in ("segment", "start", "end")} | dict(
            kind="framing", parameters=digest(move)
        )
    for grade in fit.get("grades", []):
        segment = grade["segment"]
        start, end, _ = req["spans"][segment]
        result[f"grade-{segment}"] = dict(
            segment=segment, start=start, end=end, kind="grade", parameters=digest(grade)
        )
    for p in fit.get("portrait", []):
        result[p["id"]] = {k: p[k] for k in ("segment", "start", "end", "kind")} | dict(
            safe=True, parameters=digest(p)
        )
    if req["title"]["required"]:
        result["headline"] = dict(
            start=0, end=req["spans"][-1][1], kind="title", copy=req["title"]["expected"]
        )
    return result


def snapshot(req, plan, state, gate):
    expected = inventory(req, plan)
    actual = objects(plan)
    checks = gate["checks"]
    receipt = {
        name: {
            k: r[k]
            for k in ("captions", "layers", "portraits", "titleRows", "frames", "status")
            if k in r
        }
        | dict(identity=digest(r), objects=digest(r["objects"]))
        for name in ("after", "backup")
        for r in [state["receipts"][name]]
    }
    details = {"technical": [], "evidence": [], "listen": [], "warning": []}
    for issue in gate["issues"]:
        code = issue["code"]
        group = {"H": "technical", "W": "warning", "U": "evidence"}[issue["severity"]]
        if code in LISTEN or code in req["content"]["speech"].get("conflicts", []):
            group = "listen"
        if code not in details[group]:
            details[group].append(code)
    return dict(
        expected=expected,
        actual={
            k: dict(start=o["start"], end=o["end"], identity=digest(o)) for k, o in actual.items()
        },
        absent=sorted(expected.keys() - actual.keys()),
        unknown=[o["id"] for o in plan["operations"] if o["cue"] not in checks["visible"]],
        listen=[t["id"] for t in req["content"]["tokens"] if t["listen_required"]],
        receipt=receipt,
        native=checks["native"],
        gate=details,
        decision=gate["decision"],
        requirements=digest(req),
        assessment=digest(gate),
    )


def prepare(cut, evidence, plan, state, video):
    req = load(cut.parent / "requirements.json")
    gate = quality.evaluate(
        req, plan, state, video, dict(version=state["plan"], verdict="not_run", findings=[])
    )
    quality.checkpoint(evidence / "technical-quality.json", gate)
    require(gate["checks"]["native"], "版本或原生回执冲突，禁止自动修订")
    audit = snapshot(req, plan, state, gate)
    windows = tone_windows(plan, state["proof"])
    tone_samples(cut, windows, req["dimensions"])
    quality.checkpoint(evidence / "tone-windows.json", windows)
    audit["tone"] = {k: v["reason"] for k, v in windows.items()}
    return audit


def intervals(plan, audit, ranges):
    # Reserve critical samples before spreading the remaining budget across cuts.
    if ranges:
        return ranges
    actual = objects(plan)
    spans = []
    for target in audit["absent"] + audit["unknown"]:
        row = audit["expected"].get(target, actual.get(target))
        spans.append([row["start"], row["end"]])
    return spans[:4]


def short_hold(op, fps):
    # Trigger a trial only. Never used to lower the independent visibility threshold.
    hold = op["end"] - op["evidence_frames"][0]
    return (
        len(op["token_ids"]) >= 10
        and hold < Fraction(fps) / 4
        and hold * 100 < 15 * (op["end"] - op["start"])
    )


def tone_samples(cut, windows, dimensions):
    """Raw YUV patch observations. Kept local, separate from the unchanged C proof."""
    from contextlib import ExitStack
    from statistics import fmean

    from davinci_ai_cut.portrait_enhance.check import _read, gradient, region

    w, h = dimensions
    targets = {}
    for window in windows.values():
        keys = {k[0]: k for k in window["region"]}
        for row in window["samples"]:
            frame = row["frame"]
            targets.setdefault(frame, []).append((window, keys[frame]))
    if not targets:
        return
    with ExitStack() as stack:
        pipes = {
            k: stack.enter_context(_read(cut / (k + ".mp4"), sorted(targets)))
            for k in ("after", "noTone", "checkOn")
        }
        size = w * h * 3
        for frame, items in sorted(targets.items()):
            data = {k: stream.read(size) for k, stream in pipes.items()}
            require(all(len(v) == size for v in data.values()), "均肤原始帧不完整")
            for window, (_, x, y, bw, bh) in items:
                r = max(4, round(min(bw * w, bh * h) * 0.044))
                points = []
                for dx, dy in ((0, 0.46), (-0.27, -0.14), (0.27, -0.14)):
                    u, v = x + dx * bw, y + dy * bh
                    point = dict(center=[round(u * w), round((1 - v) * h)], radius=r)
                    for k, image in data.items():
                        patch = region(image, w, h, u, v, r)
                        point[k] = dict(
                            yuv=list(map(fmean, patch)), texture=gradient(patch[0], 2 * r)
                        )
                    points.append(point)
                window.setdefault("raw", []).append(dict(frame=frame, patches=points))
