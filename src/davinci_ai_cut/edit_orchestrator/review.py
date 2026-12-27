"""Independent reference conformity and technical checks on verified actual renders."""

from pathlib import Path

from .baseline import fingerprints, load, require, verified_bytes
from .director import spread
from .driver import context
from .intake import cli
from .model import Sample, ask, fields, many, number, string
from .plan import segments
from .revision import compare, objects, propose
from .store import current, publish

REVIEW = fields(
    verification=fields(
        fidelity=string(),
        content=string(),
        stability=string(),
        readability=string(),
        differences=string(),
    ),
    observation=string(),
    unseen=string(),
    verdict=string("keep|revise|block|revert"),
    findings=many(
        fields(
            id=string("[a-z0-9-]{1,64}"),
            frame=number(0, 10000000, "integer"),
            observation=string(),
            confidence=number(0, 1),
            impact=string("core|technical|reference"),
            suggestion=string(),
        ),
        6,
    ),
)
BRIEF = """独立检查实际渲染与已核对的 style_profile，不读导演理由，不按个人偏好选美。
第一张图为本期成片，每格对应 frames 的剪后帧。若有第二张，为上一修订版同帧，只核修订效果。
未提供连续视频、声音和样片原片，不能认证全段运动、听感、口型、逐帧一致或替用户验收。
verification 分项填写。fidelity 比较参考参数与实见的标题位置、字阶、色彩、底板和字幕；
content 对照本期全文与可见文字，核实金额、否定、条件、来源和是否照搬无关信息；
stability 检查首尾、剪口、同一主体与图层稳定性；readability 检查字符完整、净空与手机读感；
differences 说明可见偏差、不可验证和不能适配项。无档案只做技术核对并把还原度标为未知。
字幕闪现、图卡替换等须区分单帧和连续证据。不能仅因渲染成功认定还原通过。
有用的本期图卡须与主题、人物、字幕无干扰。无授权素材时不为追求还原而补入样片画面。
findings 每项引用实际所见的帧号和该时间范围内的 objects.id，区间左闭右开。
出现改写、误导、原声或剪口风险用 core 并 block，技术问题用 technical，参考偏差用 reference。
仅在可由已支持动作定点修正且有可见证据时 revise；仅比较修订时可 revert；其余 keep。
无关审美意图不触发修改。全片标题不能自动重写，单独列待核。短句记录所见与依据。"""


def sample(plan, tm, ranges, *, repair=False):
    stop = segments(tm)[-1][1]
    pins = {i for a, b in ranges for i in (a - 1, a, (a + b) // 2, b - 1, b) if 0 <= i < stop}
    mids = [
        max(c["start"], c["end"] - max(2, (c["end"] - c["start"]) // 4)) for c in plan["operations"]
    ]
    cuts = {j for _, b, _ in segments(tm)[:-1] for j in (b - 1, b) if 0 <= j < stop}
    fx = {
        f
        for group in ("motion", "cards", "moves", "portrait", "headlines")
        for o in plan.get(group, [])
        for f in (o["start"], (o["start"] + o["end"]) // 2, o["end"] - 1)
    }
    count = min(15, stop // 10)
    if repair and len(pins) > count:
        essential = {f for a, b in ranges for f in (a, (a + b) // 2, b - 1)}
        pins = essential | set(spread(pins - essential, max(0, count - len(essential))))
    require(count >= len(pins) and count > 0, "不能充分抽查修订区")
    if plan.get("headlines") and plan.get("cards"):
        # Prioritize active comparisons, while retaining room for cuts and speech.
        comparisons = {
            (o["start"] + o["end"]) // 2 for o in plan["cards"] if o["kind"] == "compare"
        }
        pins.update(spread(comparisons, min(count - len(pins), 3)))
    frames = pins | set(spread(cuts | fx, min(count - len(pins), 6)))
    return sorted(frames | set(spread(set(mids) - frames, count - len(frames))))


def inspect(cut, tm, previous=None, ranges=(), style_profile=None, *, evidence=None):
    # Independent rechecks keep the closed task and prior review records intact.
    evidence = evidence or cut
    state = current(cut)
    bundle, _, plan = context(cut, state)
    path = cut / "after.mp4"
    audit = cut / "video-review.json"
    from .protocol import expected_cues, sample_script

    if not audit.exists():
        srt = sample_script(cut, plan, bundle["srt"], create=True)
        cli("video-review", path, "--srt", srt, "--output", audit)
    report = load(audit)
    require(
        report["source"]["source_file_sha256"] == state["artifacts"]["after"]["sha256"],
        "视频审查引用其他版本",
    )
    audit_data = None
    brief = BRIEF
    if "assembly" in plan.get("intent", {}):
        from . import repair_audit

        require(style_profile is not None, "受限修订必须提供参考规范")
        audit_data = repair_audit.prepare(cut, evidence, plan, state, report)
        frames = sample(plan, tm, repair_audit.intervals(plan, audit_data, ranges), repair=True)
        brief += repair_audit.INSTRUCTIONS
    else:
        frames = sample(plan, tm, ranges)
    targets = {}
    for key, o in objects(plan).items():
        if not any(o["start"] <= f < o["end"] for f in frames):
            continue
        target = {
            k: o[k] for k in ("start", "end", "kind", "ink", "paper", "mix", "params") if k in o
        }
        if key == "headline":
            target.update(copy=[line["text"] for line in o["lines"]])
        if key.startswith("card-") and plan.get("headlines"):
            target.update(quotes=[dict(cue=v["cue"], text=v["text"]) for v in o["lines"]])
        if key.startswith("cue-"):
            target.update(
                copy="".join(v["text"] for v in o["layers"]),
                emphasis=[v["text"] for v in o["layers"] if v["highlight"]],
                size=o["layers"][0]["size"],
                animated=any(v["reveal"] for v in o["layers"]),
                active_word=any("active_end" in v for v in o["layers"]),
            )
        if key.startswith(("push-", "motion-")):
            target["peak"] = max(k[1] for k in o["keys"])
        targets[key] = target
    data = dict(
        version=state["plan"], frames=frames, objects=targets, range=list(ranges), fps=str(tm.fps)
    )
    if style_profile is not None:
        identity = load(cut / "fingerprints.json")["script"]
        data["full_copy"] = verified_bytes(Path(bundle["script"]), identity).decode("utf-8-sig")
        data["style_profile"] = style_profile
        if "caption_source" in plan.get("intent", {}).get("protocol", {}):
            req = load(cut.parent / "requirements.json")
            data["copy_role"] = "原稿仅供校对。字幕以保留口播为准，ASR 候选未经听审。"
            data["retained_asr"] = [
                dict(
                    segment=r["segment_index"],
                    text=r["heard"],
                    start_ms=r["start_ms"],
                    end_ms=r["end_ms"],
                )
                for r in expected_cues(req, plan)
            ]
            data["retained_tokens"] = "".join(t["text"] for t in req["content"]["tokens"])
            data["unknown_ranges"] = req["content"]["speech"]["unknown"]
    else:
        data["rendered_copy"] = [
            "".join(v["text"] for v in c["layers"]) for c in plan["operations"]
        ]
    if audit_data is not None:
        data["audit"] = audit_data
        for key in audit_data["absent"]:
            entry = audit_data["expected"][key]
            if any(entry["start"] <= f < entry["end"] for f in frames):
                targets[key] = entry | dict(absent=True)
    samples = [Sample(path, frames, state["artifacts"]["after"])]
    if previous:
        samples.append(
            Sample(previous / "after.mp4", frames, current(previous)["artifacts"]["after"])
        )
    for attempt in range(3):
        try:
            result = ask(
                evidence / f"critic-{attempt}.json",
                "review",
                brief,
                data | dict(attempt=attempt),
                REVIEW,
                samples,
            )
            require(previous or result["verdict"] != "revert", "首版无历史可回退")
            for f in result["findings"]:
                target = targets[f["id"]]
                require(
                    f["frame"] in frames and target["start"] <= f["frame"] < target["end"],
                    "证据帧未覆盖目标",
                )
                f.update(start=target["start"], end=target["end"])
            require(result["verdict"] != "revise" or result["findings"], "修订缺依据")
            break
        except (KeyError, ValueError) as e:
            if attempt == 2:
                raise ValueError("独立审片证据无效 " + str(e)) from e
    decision = dict(
        **data,
        **result,
        call=attempt,
        listen="pending",
        coverage={
            key: report["checks"][key]
            for key in (
                "face_detection",
                "face_overlap",
                "subtitle_safe_area",
                "subtitle_truncation",
            )
        },
        issues=report["issues"],
    )
    receipt = evidence / "review.json"
    if not receipt.exists():
        publish(receipt, decision)
    require(load(receipt) == decision, "审片证据冲突")
    return decision


def blocked(report):
    return report["verdict"] == "block" or any(x["impact"] == "core" for x in report["findings"])


def finish(root, first, bundle, tm, selection, limit, execute, record, *, style_profile=None):
    cut = first
    record(root, "review", cut=cut.name)
    if "assembly" in selection.get("intent", {}):
        from . import transaction

        cut, report, history = transaction.run(
            root, first, bundle, tm, limit, execute, record, style_profile
        )
    else:
        cut, report, history = _legacy(root, cut, bundle, tm, limit, execute, record, style_profile)
    state = current(cut)
    _, _, plan = context(cut, state)
    require(fingerprints(bundle) == load(root / "admitted.json")["hashes"], "交付前原始文件变化")
    require(not plan.get("sound") or plan["sound"]["mode"] == "licensed", "不得交付校准音")
    return dict(
        cut=cut.name,
        project=state["project"],
        plan=state["plan"],
        font=plan["style"]["font"],
        face=plan["style"]["face"],
        media=str(cut / "media"),
        drp=str(cut / "backup.drp"),
        original=str(cut / "after.mp4"),
        mixed=str(cut / "mixed.mp4") if plan.get("sound") else None,
        listen="pending",
        review=report,
        revision_history=history,
        artifacts=state["artifacts"],
        script_origin=bundle["script_origin"],
        warnings=plan["review"],
        proof=state["proof"],
        degraded=selection["degraded"] + plan["skipped"],
        pending=["原声完整性、剪口、音画与字幕同步", "实际听感", "自然度与整体可用性"],
        release="manual_review_required",
    )


def _legacy(root, cut, bundle, tm, limit, execute, record, style_profile):
    history = []
    report = inspect(cut, tm, None, (), style_profile)
    for version in (1, 2):
        if report["verdict"] != "revise" or blocked(report):
            break
        plan = load(cut / "edit-plan.json")
        record(root, "revision", cut=cut.name, version=version)
        try:
            decision = propose(cut, plan, report, bundle, tm)
        except (ValueError, KeyError, TypeError) as e:
            history.append(dict(version=version, action="retain", reason=str(e)))
            break
        if not decision:
            reason = load(cut / "revision.json")["response"]["result"]["reason"]
            history.append(dict(version=version, action="keep", cut=cut.name, reason=reason))
            break
        record(root, "render_revision", version=version)
        try:
            other = execute(root, version, cut, bundle, decision["intent"], limit)
            require(
                current(cut)["proof"]["audio"] == current(other)["proof"]["audio"], "修订改变原声"
            )
            diff = compare(cut, other, decision["ranges"], current(cut)["proof"]["frames"])
            record(root, "review", cut=other.name)
            review = inspect(other, tm, cut, decision["ranges"], style_profile)
        except (ValueError, OSError) as e:
            history.append(dict(version=version, action="rollback", reason=str(e)))
            break
        rollback = blocked(review) or review["verdict"] == "revert" or not diff["localized"]
        history.append(
            dict(
                version=version,
                cut=other.name,
                previous=cut.name,
                patch=decision["patch"],
                ranges=decision["ranges"],
                comparison=diff,
                action="rollback" if rollback else "accepted",
            )
        )
        if rollback:
            break
        cut, report = other, review
    require(not blocked(report), "独立审片报告核心风险，停止交付")
    return cut, report, history
