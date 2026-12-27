"""Bind current-source evidence before director selection, independently of captions."""

from collections import Counter
from pathlib import Path

from davinci_ai_cut.portrait_enhance import measure, transfer

from .baseline import digest, fingerprint, load, require
from .store import publish


def prepare(root, req, config, bundle, tm, profile, *, create=False):
    if "visual_transfer" not in config or req["registered"]:
        return req
    require(
        config["visual_transfer"] == transfer.VERSION and "speech" in req["content"],
        "视觉迁移协议无效",
    )
    targets = {k: profile["parameters"][k] for k in ("color", "portrait", "framing", "subtitles")}
    identity = dict(
        schema="adaptation.1",
        algorithm=transfer.VERSION,
        job=req["job"],
        source=req["sources"]["video"],
        timeline=req["sources"]["timeline"],
        stream=req["stream"],
        rotation=tm.source.get("rotation"),
        size=req["dimensions"],
        fps=req["fps"],
        profile=req["profile"],
        targets=targets,
    )
    path = root / "adaptation.json"
    require(not path.is_symlink(), "适配记录不允许链接")
    if not path.exists() and create:
        require(not (root / "requirements.json").exists(), "已有任务丢失当期测量")
        tags = measure.metadata(bundle, tm)
        require(tags.get("color_transfer") not in ("smpte2084", "arib-std-b67"), "HDR 适配未验证")
        require(req["dimensions"] == [1080, 1920], "视觉迁移仅验证 1080×1920 竖屏")
        rows = measure.collect(bundle, tm)
        controls = transfer.fit(rows, tm, targets)
        require(fingerprint(Path(bundle["video"])) == identity["source"], "测量期间原片改变")
        publish(path, dict(identity=identity, tags=tags, observations=rows, controls=controls))
    evidence = load(path)
    require(
        evidence["identity"] == identity and evidence["tags"]["index"] == identity["stream"],
        "当期视觉适配来源不符",
    )
    controls = evidence["controls"]
    require(controls == transfer.fit(evidence["observations"], tm, targets), "当期适配与测量不符")
    return req | dict(visual=dict(evidence=digest(evidence), controls=controls))


def briefing(root, data):
    req = load(root / "requirements.json")
    if "visual" in req:
        controls = req["visual"]["controls"]
        data["current_visual"] = dict(
            framing=controls["framing"],
            crop=controls["crop"],
            segments=controls["segments"],
            local_layers=len(controls["portrait"]),
            skipped=dict(Counter(item["reason"] for item in controls["skipped"])),
        )
    return data


def apply(plan, controls, tm):
    from davinci_ai_cut.color_grade.grade import operations
    from davinci_ai_cut.reference_style.calibration import project_screen
    from davinci_ai_cut.smart_reframe.moves import caption_top, safe, screen

    require(len(controls["portrait"]) <= 48, "局部窗口超限")
    if controls["moves"]:
        plan["moves"] = controls["moves"]
        plan["screen"] = screen(plan["tracks"], plan["moves"])
    elif controls["crop"]["scale"] > 1:
        project_screen(plan, controls["crop"])
    for f, rect in plan["screen"].items():
        if rect:
            layers = [op for op in plan["operations"] if op["start"] <= int(f) < op["end"]]
            require(
                safe(
                    rect,
                    caption_top(layers, tm.source["display_width"] / tm.source["display_height"]),
                ),
                "人脸与字幕或头部安全区冲突",
            )
    grades = controls["grades"]
    plan.update(
        portrait=controls["portrait"],
        colors=operations(tm, plan["run_id"], dict(grades=grades)) if grades else [],
    )
    plan["skipped"].extend(controls["skipped"])


def check_passes(req, plan, state, issue):
    """Native identity and enabled/disabled receipts, independent of model verdicts."""
    from davinci_ai_cut.color_grade.grade import NEUTRAL, verify_readback
    from davinci_ai_cut.portrait_enhance.comparison import gap_frames, grade_frames, matches

    from .driver import PROBES, passes
    from .protocol import readback_matches
    from .repair_plan import controls as effective

    controls = req["visual"]["controls"]
    allowed = effective(plan["intent"]) if plan["intent"].get("transfer") == controls else controls

    expected = passes(plan)
    if (
        plan["intent"].get("transfer") != controls
        or plan["portrait"] != allowed["portrait"]
        or plan["tracks"] != controls["track"]
        or plan["moves"] != allowed["moves"]
        or len(controls["segments"]) != len(req["spans"])
        or [(o["segment"], o["params"]) for o in plan["colors"]]
        != [(g["segment"], {k: g[k] for k in NEUTRAL}) for g in controls["grades"]]
        or plan.get("crop", dict(scale=1.0, x=0.0, y=0.0)) != controls["crop"]
    ):
        issue("H", "VISUAL_PLAN_CONFLICT", "当期适配对象与实测授权范围不符")
        return False
    if controls["skipped"] or controls["framing"] not in ("target", "dynamic"):
        issue("W", "FIT_LIMITS", "部分区间或效果受限，见当期适配处置记录")
    if any(
        r["reason"] in ("neutral_unavailable", "unstable_or_over_budget")
        for r in controls["skipped"]
    ):
        issue("U", "FIT_PARTIAL", "当期中性参考或稳定跟踪不足，需核对受限区间")
    if state["proof"].get("visual_passes") != expected or not expected:
        issue("U", "FIT_EVIDENCE", "缺少同版本分层成像")
        return False
    after = state["receipts"]["after"]
    jobs = {after["job"]}
    rows = [v for h in plan["headlines"] for v in h["lines"]]
    for step in expected:
        r = state["receipts"].get(step, {})
        if not (
            step in state["artifacts"]
            and r.get("step") == step
            and r.get("status") == "ok"
            and r.get("render") == "Complete"
            and r.get("visualOff") == PROBES[step]
            and r.get("job")
            and r["job"] not in jobs
            and all(
                r.get(k) == after.get(k)
                for k in (
                    "project",
                    "run",
                    "plan",
                    "timeline",
                    "objects",
                    "theme",
                    "frames",
                    "moves",
                    "registered",
                    "portraits",
                )
            )
            and readback_matches(plan["operations"], rows, r)
        ):
            issue("H", "FIT_RECEIPT", "旁路对象、版本或开关回执冲突")
            return False
        jobs.add(r["job"])
        if plan["colors"]:
            colors = [
                dict(index=o["segment"] + 1, label=o["label"], **o["params"])
                for o in plan["colors"]
            ]
            try:
                verify_readback(
                    dict(colors=colors, enabled=step != "noGrade"), r, r["objects"].split(",")
                )
            except (KeyError, ValueError, IndexError, TypeError):
                issue("H", "FIT_GRADE_RECEIPT", "逐段调色开关回读不符")
                return False
    for grade in plan["colors"]:
        samples = state["proof"].get("grade_comparison", {}).get(grade["id"], [])
        if [r["frame"] for r in samples] != grade_frames(grade) or not all(
            r["delta"] > r["noise"] + 0.5 for r in samples
        ):
            issue("U", "GRADE_UNVERIFIED", "当期调色缺少高于噪声的对照")
    for op in plan["portrait"]:
        if not matches(op, state["proof"].get("portrait", {}).get(op["id"], {})):
            issue("U", "FIT_WINDOW", "单层同帧采样缺失或与预期区间不符")
            return False
    gaps = state["proof"].get("gate_comparison", {})
    keys = {PROBES[s] for s in expected if s != "noGrade"}
    if sorted(map(int, gaps)) != gap_frames(plan) or any(
        row.keys() != keys or row["none"] > 1 or max(row.values()) > row["none"] + 0.5
        for row in gaps.values()
    ):
        issue("U", "FIT_GATE", "失锁或效果边界旁路缺少证据或残差过大")
    framing = state["proof"].get("framing", {}).get("current", {})
    rows = framing.get("samples", [])
    if (
        not rows
        or framing.get("missing")
        or sorted(r["frame"] for r in rows)
        != sorted(int(f) for f, box in plan["screen"].items() if box)
        or any(not r["safe"] or r["error"] >= 0.044 for r in rows)
    ):
        issue("U", "FIT_FRAMING", "实际构图与当期投影不符或缺少帧证据")
    return True
