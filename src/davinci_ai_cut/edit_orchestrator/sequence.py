"""Composite native plans. Rebuild all actions from constrained decisions on resume."""

from davinci_ai_cut.smart_reframe.moves import plan_moves, screen
from davinci_ai_cut.smart_reframe.track import frames, locate
from davinci_ai_cut.subtitle_style.captions import design

from .baseline import canonical, require


def compose(bundle, tm, run, baseline, intent, track=None):
    require(
        type(intent) is dict
        and set(intent) == {"style", "moves"}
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
    return plan


def validate_sequence(plan, bundle, tm, run, baseline):
    expected = compose(bundle, tm, run, baseline, plan["intent"], plan["tracks"])
    require(canonical(plan) == canonical(expected), "合成指令或轨迹改变")
    return plan


def enrich(q, plan):
    q["moves"] = [{k: m[k] for k in ("start", "segment", "pivot", "keys")} for m in plan["moves"]]


def readback(q, r):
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
