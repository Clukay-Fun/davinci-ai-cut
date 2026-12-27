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
        <= {
            "style",
            "moves",
            "crop",
            "skin_fit",
            "transfer",
            "assembly",
            "portrait",
            "test_portrait",
            "grades",
            "cards",
            "images",
            "replace_image",
            "motion",
            "sound",
            "art",
            "protocol",
            "accents",
            "sizes",
        }
        and "revision" not in intent["style"],
        "不支持的联合计划",
    )
    from .protocol import validate_intent

    local = validate_intent(intent)
    make = design
    if local:
        from functools import partial

        from davinci_ai_cut.subtitle_style.local import design as local_design

        make = partial(
            local_design,
            speech="caption_source" in intent["protocol"],
            reflow_ids=intent.get("assembly", {}).get("reflow", []),
        )

    plan = make(bundle, tm, run, baseline, intent["style"])
    if "sizes" in intent:
        changes = intent["sizes"]
        require(type(changes) is dict and 1 <= len(changes) <= 2, "局部字号次数无效")
        for cue, size in changes.items():
            alt = make(bundle, tm, run, baseline, intent["style"] | dict(size=size))
            match = [c for c in alt["operations"] if str(c["cue"]) == cue and not c["review"]]
            original = [c for c in plan["operations"] if str(c["cue"]) == cue and not c["review"]]
            require(len(match) == len(original) == 1, "无法独立调整字号")
            if local:
                from davinci_ai_cut.subtitle_style.breaks import minimum

                require(
                    all(
                        original[0][k] == match[0][k]
                        for k in ("span_ids", "token_ids", "start", "end")
                    )
                    and min(layer["size"] for layer in match[0]["layers"])
                    >= minimum(intent["style"]),
                    "局部字号改变分页或低于原样片可读下限",
                )
                original[0]["evidence_frames"] = match[0]["evidence_frames"]
            original[0]["layers"] = match[0]["layers"]
    if "accents" in intent:
        import re

        changes = intent["accents"]
        require(type(changes) is dict and 1 <= len(changes) <= 2, "局部强调次数异常")
        for cue, color in changes.items():
            layers = [
                v
                for c in plan["operations"]
                if str(c["cue"]) == cue and not c["review"]
                for v in c["layers"]
                if v["highlight"]
            ]
            require(
                len(layers) == 1 and re.fullmatch("#[a-fA-F0-9]{6}", color), "强调对象或颜色异常"
            )
            layers[0]["fill"] = color
    sample = frames(tm)
    transfer = intent.get("transfer")
    if transfer is not None:
        require(
            local
            and "adaptation" in intent["protocol"]
            and not {"crop", "skin_fit", "test_portrait"} & intent.keys()
            and not any(intent[k] for k in ("moves", "portrait", "grades")),
            "视觉适配不允许叠加或降级替换",
        )
        require(track is None or track == transfer["track"], "人像轨迹与当期测量不符")
        track = transfer["track"]
    if track is None:
        track = locate(bundle["video"], sample, tm.source["video_stream_index"])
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
    if transfer is not None:
        from .adaptation import apply
        from .repair_plan import controls

        apply(plan, controls(intent), tm)
    if "skin_fit" in intent:
        require(intent["skin_fit"] == "zones.1" and "crop" in intent, "人像配准模式无效")
    if "crop" in intent:
        from davinci_ai_cut.reference_style.calibration import project_screen

        project_screen(plan, intent["crop"])
    if transfer is None and ("portrait" in intent or "grades" in intent):
        from davinci_ai_cut.color_grade.grade import operations
        from davinci_ai_cut.portrait_enhance.plan import build

        portrait, omitted = build(plan, intent.get("portrait", []))
        grades = operations(tm, run, dict(grades=intent["grades"])) if intent.get("grades") else []
        plan.update(schema_version="2.4", portrait=portrait, colors=grades)
        skipped.extend(omitted)
    if "assembly" in intent:
        from .director import check_lower_margin
        from .repair_plan import select

        select(plan)
        check_lower_margin(plan["operations"], tm)
    if "test_portrait" in intent:
        require(intent["test_portrait"] is True and plan.get("portrait"), "无可对照的人像效果")
        ranges = sorted((o["start"], o["end"]) for o in plan["portrait"])
        require(
            all(b <= x for (_, b), (x, _) in zip(ranges, ranges[1:], strict=False)),
            "单项对照必须分段",
        )
    if {"cards", "images", "replace_image"} & set(intent):
        from davinci_ai_cut.visual_insert.cards import cards

        require("cards" in intent and "test_portrait" not in intent, "图卡复验不可混入人像复验")
        items, omitted = cards(plan, tm)
        plan.update(schema_version="2.5", cards=items)
        skipped.extend(omitted)
    if "motion" in intent:
        from davinci_ai_cut.motion_effects.plan import build as motion

        require(
            "replace_image" not in intent and "test_portrait" not in intent, "动效与单项复验冲突"
        )
        effects, omitted = motion(plan, tm)
        plan.update(schema_version="2.6", motion=effects)
        skipped.extend(omitted)
    if "sound" in intent:
        from davinci_ai_cut.audio_mix.plan import spec

        require(not {"replace_image", "test_portrait"} & set(intent), "声音与单项复验冲突")
        plan.update(schema_version="2.7", sound=spec(intent["sound"], plan["operations"], tm))
    if "art" in intent:
        from .visual import apply

        apply(plan, tm, intent["art"])
        if local:
            plan["schema_version"] = "2.9"
    return plan


def validate_sequence(plan, bundle, tm, run, baseline):
    expected = compose(bundle, tm, run, baseline, plan["intent"], plan["tracks"])
    require(canonical(plan) == canonical(expected), "合成指令或轨迹改变")
    return plan


def enrich(q, plan):
    if plan.get("schema_version") == "2.9":
        q["verifyText"] = True
    q["moves"] = [{k: m[k] for k in ("start", "segment", "pivot", "keys")} for m in plan["moves"]]

    if "crop" in plan:
        q["crop"] = plan["crop"]
        q["skinFit"] = plan["intent"].get("skin_fit") == "zones.1"
    if printing := plan.get("intent", {}).get("art", {}).get("typography"):
        q["printing"] = printing
    if plan.get("motion"):
        q["motion"] = [
            {k: v[k] for k in ("segment", "kind", "start", "end", "keys", "width", "color")}
            for v in plan["motion"]
        ]
    if plan.get("portrait"):
        q["portraits"] = [
            {k: o[k] for k in ("start", "end", "segment", "kind", "width", "height", "mix", "keys")}
            for o in plan["portrait"]
        ]
        if "transfer" in plan["intent"]:
            q["currentFit"] = True
            for op, layer in zip(plan["portrait"], q["portraits"], strict=True):
                layer["value"] = op["value"]
        q["testPortrait"] = plan["intent"].get("test_portrait", False)
    if plan.get("colors") and q["step"] != "apply":
        q["colors"] = [
            dict(index=v["segment"] + 1, label=v["label"], **v["params"]) for v in plan["colors"]
        ]


def readback(q, r):
    if q.get("verifyText"):
        from .protocol import readback_matches

        require(
            readback_matches(q["captions"], q.get("headline", {}).get("lines", []), r),
            "原生字幕或标题逐层回读不符",
        )
    if "crop" in q:
        require(int(r.get("registered", 0)) == len(q["spans"]), "构图校准回读不完整")
    if "headline" in q:
        from .headline import verify_identity

        verify_identity(q, r)
    if "sound" in q:
        identities = r["audio"].split(",")
        require(
            len(identities) == 2 * len(q["sound"])
            and len(set(identities[::2])) == len(q["sound"])
            and r["audio"] == q.get("audioIdentity", r["audio"]),
            "声音片段身份异常",
        )
    if "motion" in q:
        require(int(r["motion"]) == len(q["motion"]), "动效回读缺失")
    if "cards" in q:
        require(int(r["cards"]) == len(q["cards"]), "图卡回读缺失")
    if "images" in q:
        require(
            len(r["pictures"].split(",")) == 2 * len(q["images"])
            and r["pictures"] == q.get("imageIdentity", r["pictures"]),
            "插图对象身份改变",
        )
    if "portraits" in q:
        require(int(r["portraits"]) == len(q["portraits"]), "人像对象回读不完整")
    require(int(r["moves"]) == len(q["moves"]), "构图节点数量不符")


def preview(folder, tm, plan):
    from davinci_ai_cut.smart_reframe.check import edges_and_returns, inspect
    from davinci_ai_cut.subtitle_style.evidence import preview as caption_preview

    proof = caption_preview(folder, tm, plan)
    if "transfer" in plan.get("intent", {}):
        from davinci_ai_cut.portrait_enhance.comparison import compare

        proof.update(compare(folder, tm, plan, proof))
    if plan.get("sound"):
        from davinci_ai_cut.audio_mix.check import compare

        proof["mix"] = compare(folder, tm, plan, proof["frames"])
    if plan.get("motion"):
        from davinci_ai_cut.motion_effects.check import measure

        proof["motion"] = measure(folder, plan["motion"], proof["frames"])
    if plan.get("cards"):
        from davinci_ai_cut.visual_insert.check import visible

        proof["cards"] = visible(
            folder / "before.mp4", folder / "after.mp4", proof["frames"], plan["cards"]
        )
    # A graded endpoint is not a geometric reset control. Check the same
    # endpoint with the CDL disabled, then check the final export for dark edges.
    moves = plan["moves"]
    overlays = [*plan.get("cards", ()), *plan.get("headlines", ())]
    if moves and "noGrade" in proof.get("visual_passes", []):
        reset = edges_and_returns(
            folder / "before.mp4", folder / "noGrade.mp4", proof["frames"], moves, overlays
        )
        borders = edges_and_returns(
            folder / "before.mp4", folder / "after.mp4", proof["frames"], []
        )
        borders.update(reset_errors=reset["reset_errors"], reset_control="noGrade")
    else:
        borders = edges_and_returns(
            folder / "before.mp4", folder / "after.mp4", proof["frames"], moves, overlays
        )
    return dict(
        **proof,
        **borders,
        framing=inspect(folder / "after.mp4", tm, plan),
    )
