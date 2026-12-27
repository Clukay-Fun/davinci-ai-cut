"""Independent, local release criteria. Never send these records to a model."""

from bisect import bisect_left
from fractions import Fraction
from pathlib import Path

from . import protocol
from .baseline import canonical, digest, load, require, verified_bytes
from .coverage import assess_content, build_content
from .plan import segments
from .quality_evidence import inspect_render, text_objects
from .store import publish

POLICY = "release.1"


def _speech_regions(transcript, tm):
    """Acoustic candidates are diagnostics, never word anchors or automatic exemptions."""
    windows = []
    offset = Fraction(transcript["time_mapping"]["video_offset"])
    for region in transcript["speech_regions"]:
        if not region["method"].startswith("rms_"):
            continue
        require(region["coordinate_base"] == "wav_relative", "声学区间时基未知")
        start = Fraction(region["start_time"]) + offset
        end = Fraction(region["end_time"]) + offset
        for part in tm.map_source_range(start, end):
            windows.append((part.timeline_start, part.timeline_end))
    merged = []
    for start, end in sorted(windows):
        if merged and merged[-1][1] >= start:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return [[str(a), str(b)] for a, b in merged]


def build_requirements(job, config, bundle, hashes, tm, profile, *, title=None):
    """Freeze before selection. Only legacy offline replay may pass title text directly."""
    local = config["direction_schema"] == "reference.2"
    require(local or config["direction_schema"] == "reference.1", "未受支持的导演协议")
    from .retained import SOURCE

    speech = "caption_source" in config
    require(not speech or (local and config["caption_source"] == SOURCE), "未知字幕来源")
    body = Path(bundle["script"])
    script = verified_bytes(body, hashes["script"]).decode("utf-8-sig")
    transcript = load(Path(bundle["transcript"]), identity=hashes["transcript"])
    alignment = load(Path(bundle["alignment"]), identity=hashes["alignment"])
    require(
        tm.source["source_file_sha256"] == hashes["video"]["sha256"]
        and tm.source["file_size_bytes"] == hashes["video"]["size"],
        "剪后映射与准入视频不符",
    )
    content = build_content(
        script,
        alignment,
        transcript,
        tm,
        srt=body.suffix.lower() == ".srt",
        local=local,
        speech=speech,
    )
    if "repair_protocol" in config:
        from .repair_plan import VERSION

        require(speech and config["repair_protocol"] == VERSION, "修订协议无效")
    params = profile["parameters"]
    expected = params["title"]
    extra = {}
    if local:
        from .intake import title_lock
        from .locked_title import conflicts

        require(title is None, "新协议只接受准入的标题文件")
        lock = title_lock(config)
        extra = dict(
            source={k: v for k, v in config["title_input"].items() if k != "path"}, conflicts=[]
        )
        if lock:
            require(config["snapshot"]["title"] == extra["source"]["identity"], "标题准入身份异常")
            title = lock["text"]
            # Exclude SRT headers and discarded takes. Do not form a claim across a cut.
            from itertools import groupby

            spoken = "\n".join(
                "".join(t["text"] for t in group)
                for _, group in groupby(content["tokens"], key=lambda t: t["segment"])
            )
            body_text = "\n".join(line["text"] for line in content["lines"])
            for origin, text in (("script", body_text), ("speech", spoken)):
                extra["conflicts"].extend(
                    dict(origin=origin, code=code) for code in conflicts(title, text)
                )
    elif title is not None:
        title = title.removesuffix("\n").removesuffix("\r")
        require(title.strip(), "独立标题证据为空")
    return dict(
        schema_version="1.0",
        policy=POLICY,
        job=job,
        config=digest(config),
        **({"repair_protocol": config["repair_protocol"]} if "repair_protocol" in config else {}),
        sources=hashes,
        origin=bundle["script_origin"],
        profile=config["style_profile"]["identity"],
        fps=str(tm.fps),
        spans=segments(tm),
        stream=tm.source["video_stream_index"],
        dimensions=[tm.source["display_width"], tm.source["display_height"]],
        content=content,
        speech_regions=_speech_regions(transcript, tm),
        title=dict(
            **extra,
            required=bool(config["require_title"] or title or expected["mode"] == "persistent"),
            rows=expected["rows"] if expected["mode"] == "persistent" else 0,
            expected=title,
            # Free-form preferences are not an independently authenticated title input.
            unstructured=bool(config["require_title"] and config["preferences"] and title is None),
        ),
        portrait=params["portrait"],
        face_width=params["framing"]["face_width"],
        typography=profile.get("typography", {}).get("subtitle"),
        registered="registered" in profile,
    )


def _gaps(req, operations):
    """Subtract the union of planned intervals. This is an upper bound on overlap."""
    fps = Fraction(req["fps"])
    gaps = []
    windows = req["speech_regions"]
    total = Fraction(0)
    intervals = sorted((o["start"] / fps, o["end"] / fps) for o in operations)
    i = 0
    for a, b in windows:
        cursor, stop = Fraction(a), Fraction(b)
        total += stop - cursor
        while i < len(intervals) and intervals[i][0] < stop:
            left, right = intervals[i]
            if left > cursor:
                gaps.append((cursor, left))
            cursor = max(cursor, right)
            if right > stop:
                break
            i += 1
        if cursor < stop:
            gaps.append((cursor, stop))
    starts = sorted(t["frame"] for t in req["content"]["tokens"] if t["reliable"])
    unanchored = [
        [a, b]
        for a, b in windows
        if bisect_left(starts, Fraction(a) * fps) == bisect_left(starts, Fraction(b) * fps)
    ]
    return dict(
        unanchored=unanchored,
        windows=len(windows),
        candidate_seconds=str(total),
        overlap_seconds=str(total - sum(b - a for a, b in gaps)),
        gaps=[[str(a), str(b)] for a, b in gaps],
    )


def evaluate(req, plan, state, video, review):
    """Compare one selected cut against its original scope, never against model intent alone."""
    require(req["policy"] == POLICY and req["schema_version"] == "1.0", "应有清单版本不符")
    issues = []
    metrics = assess_content(req["content"], plan, issues)
    acoustic = _gaps(req, plan["operations"])
    evidence = inspect_render(req, plan, state, video, review, issues)
    # Sample the original cues or independently derived pages. No credit even
    # when a different caption happens to cover the same stretch of the timeline.
    observed = [o for o in plan["operations"] if o["cue"] in evidence["visible"]]
    subset = assess_content(req["content"], plan | {"operations": observed}, [])
    # Unobserved pixels must stay unknown. A missing OCR match cannot establish
    # that text known to exist in the plan was absent from the actual render.
    confirmed = {}
    for key in ("T", "A", "F"):
        planned = metrics[key]
        verified = min(planned["matched"], subset[key]["matched"])
        confirmed[key] = dict(
            total=planned["total"],
            matched=verified,
            unmatched=planned["unmatched"],
            unverified=planned["unverified"] + planned["matched"] - verified,
            exempt=planned["exempt"],
        )
    if "speech" in req["content"]:
        confirmed["A"]["associated"] = subset["A"]["associated"]
        confirmed["A"]["unverified_on_screen"] = (
            metrics["A"]["associated"] - subset["A"]["associated"]
        )
    if any(
        confirmed[key]["matched"] != metrics[key]["matched"]
        for key in (("A", "F") if "speech" in req["content"] else ("T", "A", "F"))
    ) or confirmed["A"].get("unverified_on_screen"):
        issues.append(dict(severity="U", code="FRAME_COVERAGE", detail="实帧未证实全部计划关联"))
    if evidence["calibrated"]:
        acoustic["priority_gaps"] = [
            [a, b] for a, b in acoustic["gaps"] if Fraction(b) - Fraction(a) >= Fraction(4, 5)
        ]
    if not acoustic["windows"]:
        issues.append(dict(severity="U", code="NO_RMS", detail="缺少可映射的有声区证据"))
    if acoustic["unanchored"]:
        issues.append(
            dict(severity="U", code="RMS_NO_ANCHOR", detail="有声区无有效口播锚点，需复核")
        )
    if acoustic["gaps"]:
        issues.append(dict(severity="W", code="RMS_GAPS", detail="声学候选缺口须与口播分开核实"))
    levels = {i["severity"] for i in issues}
    require(levels <= {"H", "U", "W"}, "门禁分级无效")
    blocked = bool(levels & {"H", "U"})
    return dict(
        schema_version="1.0",
        policy=POLICY,
        job=req["job"],
        requirements=digest(req),
        plan=digest(plan),
        run=state["run"],
        artifacts=state["artifacts"],
        evidence=digest([state, video, review]),
        metrics=metrics,
        observed=confirmed,
        acoustic=acoustic,
        checks=evidence,
        issues=issues,
        decision="blocked" if blocked else "manual_review_required",
        reason_code="quality_defect"
        if "H" in levels
        else "insufficient_evidence"
        if blocked
        else None,
    )


def checkpoint(path, value):
    """Recovery only accepts an exact deterministic replay, including the policy version."""
    require(not path.is_symlink(), f"{path.name} 不能为链接")
    if not path.exists():
        publish(path, value)
    require(canonical(load(path)) == canonical(value), f"{path.name} 与本次核验不符")


class Blocked(ValueError):
    def __init__(self, report):
        self.report = report
        super().__init__("质量门禁阻断交付，详见 quality.json")


def ensure_title(root, req):
    conflicts = req["title"].get("conflicts", [])
    if not conflicts:
        return
    report = dict(
        schema_version="1.0",
        policy=POLICY,
        job=req["job"],
        requirements=digest(req),
        decision="blocked",
        reason_code="quality_defect",
        stage="title_intake",
        issues=[dict(severity="H", code=c["code"], detail=c["origin"]) for c in conflicts],
    )
    checkpoint(root / "quality.json", report)
    raise Blocked(report)


def release(root, result, requirements):
    """Gate the actual winner (including fallback, keep and rollback), not the last attempt."""
    from .baseline import fingerprint, fingerprints
    from .driver import BACKUPS, RENDERS, output
    from .store import current

    folder = root / result["cut"]
    state = current(folder)
    plan = load(folder / "edit-plan.json")
    review = load(folder / "review.json")
    video = load(folder / "video-review.json")
    admitted = load(root / "admitted.json")
    if "visual" in requirements:
        path = root / "adaptation.json"
        require(
            not path.is_symlink() and digest(load(path)) == requirements["visual"]["evidence"],
            "交付时当期测量已改变",
        )
    if "source" in requirements["title"]:
        from .intake import title_lock

        lock = title_lock(load(root / "job.json"))
        require((lock and lock["text"]) == requirements["title"]["expected"], "标题来源已改变")
        require(protocol.matches(requirements, plan), "计划与任务协议不符")

    require(
        requirements["sources"] == admitted["hashes"] == fingerprints(admitted["bundle"])
        and state["baseline"] == digest([admitted["bundle"], admitted["hashes"]])
        and requirements["config"] == digest(load(root / "job.json"))
        and requirements["profile"] == result["style_profile"]
        and result["release"] == "manual_review_required"
        and all(result[k] == state[k] for k in ("plan", "proof", "artifacts", "project"))
        and review == result["review"]
        and result["original"] == video["source"]["video_path"] == str(folder / "after.mp4")
        and result["drp"] == str(folder / "backup.drp")
        and video["source"]["srt_path"]
        == protocol.sample_script(folder, plan, admitted["bundle"]["srt"])
        and {"after", "backup"} <= state["artifacts"].keys() <= {*BACKUPS, *RENDERS}
        and all(
            fingerprint(output(folder, name)) == identity
            for name, identity in state["artifacts"].items()
        ),
        "交付版本或准入证据已改变",
    )
    checkpoint(root / "requirements.json", requirements)
    report = evaluate(requirements, plan, state, video, review) | dict(cut=folder.name)
    if "repair_protocol" in requirements:
        from . import transaction

        transaction.gate(root, result, report)
    if plan["schema_version"] == "2.9":
        objects = text_objects(plan, state, video, report["checks"])
        checkpoint(folder / "object-evidence.json", objects)
        report["text_objects"] = digest(objects)
    checkpoint(root / "quality.json", report)
    if report["decision"] != "manual_review_required":
        raise Blocked(report)
    return report


def failure(root, job, exc):
    """Do not replace conflicting evidence or a completed assessment on a late exception."""
    if isinstance(exc, Blocked):
        return dict(reason_code=exc.report["reason_code"], quality="quality.json")
    reason = "execution_error"
    path = root / "quality.json"
    if path.exists() or path.is_symlink():
        path = root / "quality-failure.json"
    report = dict(
        schema_version="1.0",
        policy=POLICY,
        job=job,
        decision="blocked",
        reason_code=reason,
        exception=type(exc).__name__,
        issues=[dict(severity="U", code="INCOMPLETE", detail="本次执行未能完成交付核验")],
    )
    checkpoint(path, report)
    return dict(reason_code=reason, quality=path.name)
