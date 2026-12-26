"""Composite native plans. Rebuild all actions from constrained decisions on resume."""

from davinci_ai_cut.smart_reframe.moves import plan_moves, screen
from davinci_ai_cut.smart_reframe.track import frames, locate
from davinci_ai_cut.subtitle_style.captions import design

from .baseline import canonical, require


def compose(bundle, tm, run, baseline, intent, track=None):
    require(
        type(intent) is dict
        and {"style", "moves"}
        <= set(intent)
        <= {"style", "moves", "portrait", "test_portrait", "grades"}
        and "revision" not in intent["style"],
        "不支持的联合计划",
    )
    plan = design(bundle, tm, run, baseline, intent["style"])
    sample = frames(tm)
    if track is None:
        track = locate(bundle["video"], sample)
    require(set(track) == set(map(str, sample)), "人脸采样覆盖不一致")
    moves, skipped = plan_moves(plan["operations"], track, intent["moves"], tm)
    plan.update(
        schema_version="2.3",
        intent=intent,
        tracks=track,
        moves=moves,
        screen=screen(track, moves),
        skipped=skipped,
    )
    if "portrait" in intent or "grades" in intent:
        from davinci_ai_cut.color_grade.grade import operations
        from davinci_ai_cut.portrait_enhance.plan import build

        portrait, omitted = build(plan, intent.get("portrait", []))
        grades = operations(tm, run, dict(grades=intent["grades"])) if intent.get("grades") else []
        plan.update(schema_version="2.4", portrait=portrait, colors=grades)
        skipped.extend(omitted)
    if "test_portrait" in intent:
        require(intent["test_portrait"] is True and plan.get("portrait"), "无可对照的人像效果")
        ranges = sorted((o["start"], o["end"]) for o in plan["portrait"])
        require(
            all(b <= x for (_, b), (x, _) in zip(ranges, ranges[1:], strict=False)),
            "单项对照必须分段",
        )
    return plan


def validate_sequence(plan, bundle, tm, run, baseline):
    expected = compose(bundle, tm, run, baseline, plan["intent"], plan["tracks"])
    require(canonical(plan) == canonical(expected), "合成指令或轨迹改变")
    return plan


def enrich(q, plan):
    q["moves"] = [{k: m[k] for k in ("start", "segment", "pivot", "keys")} for m in plan["moves"]]

    if plan.get("portrait"):
        q["portraits"] = [
            {k: o[k] for k in ("start", "end", "segment", "kind", "width", "height", "mix", "keys")}
            for o in plan["portrait"]
        ]
        q["testPortrait"] = plan["intent"].get("test_portrait", False)
    if plan.get("colors") and q["step"] != "apply":
        q["colors"] = [
            dict(index=v["segment"] + 1, label=v["label"], **v["params"]) for v in plan["colors"]
        ]


def readback(q, r):
    if "portraits" in q:
        require(int(r["portraits"]) == len(q["portraits"]), "人像对象回读不完整")
    require(int(r["moves"]) == len(q["moves"]), "构图节点数量不符")


def preview(folder, tm, plan):
    from davinci_ai_cut.smart_reframe.check import edges_and_returns, inspect
    from davinci_ai_cut.subtitle_style.evidence import preview as caption_preview

    proof = caption_preview(folder, tm, plan)
    return dict(
        **proof,
        **edges_and_returns(
            folder / "before.mp4", folder / "after.mp4", proof["frames"], plan["moves"]
        ),
        framing=inspect(folder / "after.mp4", tm, plan),
    )
