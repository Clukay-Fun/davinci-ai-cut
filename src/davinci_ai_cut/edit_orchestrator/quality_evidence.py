"""Reconcile existing native receipts and decoded evidence without editing the cut."""

from fractions import Fraction
from statistics import median

from . import protocol
from .baseline import digest


def _native(req, plan, state):
    """The existing Lua checks are bound to the whole plan, not OCR of the video."""
    frames = req["spans"][-1][1]
    records = state["receipts"]
    after, backup = records["after"], records["backup"]
    objects = plan["operations"]
    for step, r in (("after", after), ("backup", backup)):
        if plan["schema_version"] == "2.9":
            rows = [row for head in plan["headlines"] for row in head["lines"]]
            if not protocol.readback_matches(objects, rows, r):
                return False
        if not (
            r["step"] == step
            and r["status"] == "ok"
            and r["run"] == plan["run_id"]
            and r["plan"] == state["plan"]
            and r["project"] == records["bind"]["project"]
            and r["timeline"]
            and r["objects"]
            and int(r["frames"]) == frames
            and int(r["captions"]) == len(objects)
            and int(r["layers"]) == sum(len(o["layers"]) for o in objects)
            and int(r.get("portraits", 0)) == len(plan.get("portrait", []))
            and int(r.get("titleRows", 0))
            == sum(len(h["lines"]) for h in plan.get("headlines", []))
        ):
            return False
    proof = state["proof"]
    return (
        after["render"] == "Complete"
        and bool(after["job"])
        and backup["exported"] == "true"
        and backup["drp_timing"]["sha256"] == state["artifacts"]["backup"]["sha256"]
        and backup["drp_timing"]["clips"] == len(req["spans"])
        and all(after.get(k) == backup.get(k) for k in ("objects", "origin", "timeline", "theme"))
        and proof["frames"] == proof["source_picture"]["frames"] == frames
        and proof["source_picture"]["video_stream_index"] == req["stream"]
        and proof["audio"]["samples"] > 0
        and bool(proof["audio"]["sha256"])
    )


def _title(req, plan, state, issue):
    expected = req["title"]
    heads = plan.get("headlines", [])
    if not heads:
        if expected["required"]:
            issue("H", "TITLE_MISSING", "应有标题未生成")
        return dict(count=0, content="missing" if expected["required"] else "not_requested")
    frames = req["spans"][-1][1]
    head = heads[0]
    rows = head["lines"]
    if len(heads) != 1 or (head["start"], head["end"]) != (0, frames) or not rows:
        issue("H", "TITLE_RANGE", "常驻标题轨道或范围异常")
    if expected["rows"] and len(rows) != expected["rows"]:
        issue("H", "TITLE_ROWS", "标题行数与样片要求不符")
    status = "no_independent_text"
    if expected["expected"] is not None:
        # Only an explicit, provenance-checked title can establish a content mismatch.
        actual = "".join(row["text"] for row in rows)
        text = expected["expected"]
        if "source" in expected:
            from .locked_title import display_text

            text = display_text(text)
            if "\n" in expected["expected"] and expected["expected"].splitlines() != [
                r["text"] for r in rows
            ]:
                issue("H", "TITLE_BREAK", "标题原有换行改变")
        status = "match" if actual == text else "mismatch"
        if status == "mismatch":
            issue("H", "TITLE_MISMATCH", "计划标题与独立指定标题逐字不符")
    elif expected["unstructured"]:
        issue("U", "TITLE_UNBOUND", "旧协议的自由偏好不能证明已落实用户指定标题")
    after = state["receipts"]["after"]
    ids = after.get("theme", "").split(",")
    if (
        len(ids) != 2
        or len(set(ids)) != 2
        or not all(ids)
        or set(ids) & set(after["objects"].split(","))
    ):
        issue("H", "TITLE_IDENTITY", "原生标题身份不明")
    evidence = state["proof"]["caption_effect"]
    ink = evidence.get("title_ink", {})
    if evidence.get("title_region_frames") != [frames] * len(rows) or (
        any("center_y" in row.get("backdrop", {}) for row in rows)
        and not (
            ink.get("frames") == frames
            and len(ink.get("min_pixels_per_line", [])) == len(rows)
            and all(n >= 12 for n in ink["min_pixels_per_line"])
        )
    ):
        issue("U", "TITLE_VISIBILITY", "标题逐行画面证据不全")
    return dict(count=len(heads), rows=len(rows), content=status)


def _portrait(req, plan, state, issue):
    ops = plan.get("portrait", [])
    widths = [b[2] - b[0] for b in plan["screen"].values() if b]
    requested = any(v != "unknown" for v in req["portrait"].values())
    measured = state["proof"].get("portrait", {})
    current = False
    if "visual" in req:
        from .adaptation import check_passes

        current = check_passes(req, plan, state, issue)
    results = {}
    for kind in ("light", "tone", "soften"):
        selected = [o for o in ops if o["kind"] == kind]
        proven = [
            o["id"]
            for o in selected
            if (
                current
                or (
                    state["proof"].get("reopen") == "strength_zero_readback_and_render"
                    and "restored" in state["artifacts"]
                )
            )
            and measured.get(o["id"], {}).get("signal") == "measured"
            and measured[o["id"]].get("samples", 0) > 0
        ]
        if current and not selected:
            issue("U", "FIT_LAYER_MISSING", f"{kind} 没有可核验的当期窗口")
        results[kind] = dict(planned=len(selected), measured=proven)
        if len(proven) < len(selected):
            issue("U", "PORTRAIT_UNVERIFIED", f"{kind} 缺少独立开关成像证据")
    if requested and not req["registered"] and not current:
        # A face box or an empty list of effects does not constitute a new-source fit.
        issue("U", "PORTRAIT_FIT_MISSING", "异源人像缺少当期适配测量与处置证据")
    if requested and not ops:
        issue("U", "PORTRAIT_ABSENT", "无局部人像对象，无法用全局调色证明人像适配")
    return dict(
        style_requested=requested,
        registered=req["registered"],
        boxes=len(widths),
        face_width=median(widths) if widths else None,
        objects=len(ops),
        effects=results,
    )


def _observed(cue, op, sample, stable_start, fps):
    """Require independent observations during the fully revealed interval."""
    text = "".join(v["text"] for v in op["layers"])
    if (
        not sample
        or not cue
        or not (
            sample["display_state"] in ("complete", "progressive_reveal")
            and sample["expected"].replace("\n", "") == cue["script"].replace("\n", "") == text
            and Fraction(sample["start"]) == Fraction(cue["start_ms"], 1000)
            and Fraction(sample["end"]) == Fraction(cue["end_ms"], 1000)
            and sample["caption"]
            and sample["caption"]["boxes"]
            and not sample["caption"]["possible_missing_edge"]
            and sample["caption"]["text"].replace("\n", "") == text
            and 0 <= sample.get("max_face_overlap", 1) <= 0.25
        )
    ):
        return False
    frames = set()
    for hit in sample["observations"]:
        frame = int(Fraction(hit["time"]) * fps)
        if (
            stable_start <= frame < op["end"]
            and hit["time"] in sample["sampled_times"]
            and not hit["text_request_failed"]
            and (hit["ocr_confidence"] or 0) >= 0.3
        ):
            if (hit["matched_text"] or "").replace("\n", "") != text:
                # OCR disagreement is unresolved evidence, never proof of truncation.
                return False
            if hit["time"] == sample["time"] and (
                hit["face_request_failed"] or not hit["face_count"]
            ):
                return False
            frames.add(frame)
    return len(frames) >= 2 and int(Fraction(sample["time"]) * fps) in frames


def _captions(req, plan, state, video, native, issue):
    samples = {s["cue_index"]: s for s in video["caption_samples"]}
    cues = {c["index"]: c for c in protocol.expected_cues(req, plan)}
    if len(samples) != len(video["caption_samples"]) or not samples.keys() <= cues.keys():
        issue("H", "OCR_IDENTITY", "实帧检查包含重复或未知位置")
    for key in ("subtitle_safe_area", "subtitle_truncation", "face_overlap"):
        check = video["checks"][key]
        if (
            check["checked_cues"] != len(cues)
            or check["total_cues"] != len(cues)
            or check["unverified_cues"]
        ):
            issue("U", "INCOMPLETE_CHECK", f"{key} 仍有未核字幕")
    layers = state["proof"]["caption_effect"]["layers"]
    visible = []
    fps = Fraction(req["fps"])
    type_fit = req["typography"]
    # Candidate values only prioritize review on the measured portrait layout.
    comparable = bool(
        type_fit
        and req["dimensions"] == [1080, 1920]
        and all(type_fit[k] == plan["style"][k] for k in ("font", "face"))
    )
    for op in plan["operations"]:
        key = op["cue"]
        stable = op["start"]
        complete = bool(op["layers"])
        for n, layer in enumerate(op["layers"], 1):
            start = layer["reveal"][-1][0] if layer["reveal"] else layer["start"]
            stable = max(stable, start)
            proof = layers.get(f"{key}.{n}", {})
            complete &= (
                proof.get("start") == layer["start"]
                and proof.get("end") == op["end"]
                and 0 < proof.get("stable", 0) <= op["end"] - start
            )
        if len({layer["y"] for layer in op["layers"]}) > 2 or stable >= op["end"]:
            issue("H", "CAPTION_LAYOUT", f"字幕 {key} 超过两行或无完整态")
        if comparable:
            if any(layer["size"] < 0.8 * type_fit["size"] for layer in op["layers"]):
                issue("W", "SMALL_TYPE", f"字幕 {key} 字号低于同字体样片的候选比例")
            if (op["end"] - stable) / fps < Fraction(1, 5):
                issue("W", "SHORT_HOLD", f"字幕 {key} 完整态偏短，待复核")
        if native and complete and _observed(cues.get(key), op, samples.get(key), stable, fps):
            visible.append(key)
        else:
            issue("U", "CAPTION_UNVERIFIED", f"字幕 {key} 缺少可核对的稳定画面")
    return visible, comparable


def inspect_render(req, plan, state, video, review, issues):
    def issue(severity, code, detail):
        issues.append(dict(severity=severity, code=code, detail=detail))

    identity = state["artifacts"]["after"]
    source = video["source"]
    bound = (
        protocol.matches(req, plan)
        and video["schema_version"] == "1.0"
        and video["analysis"]["frame_count"] == req["spans"][-1][1]
        and state["status"] == "verified"
        and state["phase"] == "done"
        and state["plan"] == digest(plan) == review["version"]
        and state["baseline"] == plan["baseline"]
        and state["run"] == plan["run_id"]
        and Fraction(plan["fps"]) == Fraction(req["fps"])
        and identity == dict(size=source["file_size_bytes"], sha256=source["source_file_sha256"])
    )
    if not bound:
        issue("H", "VERSION_CONFLICT", "工程、计划或实帧证据不属于当前版本")
    native = bound and _native(req, plan, state)
    if not native:
        issue("H", "NATIVE_CONFLICT", "原生对象、渲染或工程回执异常")
    visible, calibrated = _captions(req, plan, state, video, native, issue)
    title = _title(req, plan, state, issue)
    portrait = _portrait(req, plan, state, issue)
    if calibrated and portrait["boxes"] and abs(portrait["face_width"] - req["face_width"]) > 0.02:
        issue("W", "FRAMING_DELTA", "样片与本片人脸宽度占比有差异，待复核")
    if review["verdict"] != "keep" or any(
        item["impact"] in ("technical", "core") for item in review["findings"]
    ):
        issue("U", "REVIEW_UNRESOLVED", "独立审片仍有技术问题或未作保留结论")
    for item in video["issues"]:
        kind = item["kind"]
        severity = "U" if kind in ("subtitle_truncation_candidate", "face_overlap") else "W"
        issue(severity, "VIDEO_CHECK", kind)
    return dict(
        native=native, visible=visible, title=title, portrait=portrait, calibrated=calibrated
    )


def text_objects(plan, state, video, checks):
    """Index the verified native layers separately from the independent OCR samples."""
    receipt = state["receipts"]["backup"]
    run = plan["run_id"][:8]
    samples = {s["cue_index"]: s for s in video["caption_samples"]}
    identities = receipt["objects"].split(",")
    captions = []
    for op in plan["operations"]:
        cue = op["cue"]
        captions.append(
            dict(
                id=op["id"],
                track=1,
                clip=identities[2 * op["segment"]],
                span_ids=op["span_ids"],
                interval=[op["start"], op["end"]],
                layers=[
                    dict(tool=f"Caption{run}C{cue}L{i}Text", parameters=digest(layer))
                    for i, layer in enumerate(op["layers"], 1)
                ],
                complete_frames=op["evidence_frames"],
                samples=samples.get(cue, {}).get("sampled_times", []),
                stable_confirmed=cue in checks["visible"],
            )
        )
    return dict(
        schema_version="1.0",
        run=state["run"],
        plan=state["plan"],
        project=receipt["project"],
        timeline=receipt["timeline"],
        native=checks["native"],
        requests={step: state["receipts"][step]["request"] for step in ("after", "backup")},
        captions=captions,
        title=[
            dict(
                id=h["id"],
                track=2,
                identity=receipt.get("theme"),
                interval=[h["start"], h["end"]],
                layers=[
                    dict(tool=f"Topic{run}Line{i}", parameters=digest(row))
                    for i, row in enumerate(h["lines"], 1)
                ],
                content=checks["title"]["content"],
            )
            for h in plan["headlines"]
        ],
    )
