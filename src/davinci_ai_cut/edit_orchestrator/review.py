"""Blind preview observation, separate director response and version selection."""

from .baseline import fingerprints, load, require
from .director import spread
from .driver import context
from .intake import cli
from .model import Sample, ask, fields, many, number, string
from .plan import segments
from .revision import compare, objects, propose
from .store import current, publish

REVIEW = fields(
    aesthetics=fields(
        finish=string(),
        template=string(),
        duplication=string(),
        hierarchy=string(),
        harmony=string(),
        consistency=string(),
        information=string(),
        rhythm=string(),
        mobile=string(),
        judgment=string("retain|improve|reject"),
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
            impact=string("core|technical|taste"),
            suggestion=string(),
        ),
        6,
    ),
)
BRIEF = """独立检查实际渲染结果。先看当前抽帧，未提供导演理由，不猜测。未提供声音，必须待复听。
每格对应 frames 数组中的一个剪后帧，左闭右开。objects 列出对象及可修订范围。
如有第二张图，为上版同帧，比较目标、前后邻帧和未改区。没有第二张图时不得 revert。
检查实际信息层次、竖屏可读性、人物与图层位置、动作及剪口。每条意见引用可见帧和该帧的
对象 id。仅一个具体可操作问题也可提出修订。无实质问题 keep，有局部问题 revise，
前版更好或修改无改善 revert，确认有核心问题 block。不要为测试而强求修订。
aesthetics 单独评价成片质感、模板痕迹、内容重复、层级、标题与字幕配合、颜色字体装饰一致、
图卡理解增量、动态自然度和手机读感，每项给短句与样本依据。
judgment 只评审美 retain、improve 或 reject。
主题只是编辑摘要，核对全文与条件，检查与转折或收尾句的近义复述。标题修改保留人工意见。
对同屏的主题和比较，分别核对数据角色、前后语境、字幕与人物净空及退场时机。缺少连续证据须说清。
观察与建议每项不超过 150 字。findings 最多三条，id 须原样引用，confidence 在 0 到 1 之间。"""


def sample(plan, tm, ranges):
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
    require(count >= len(pins) and count > 0, "不能充分抽查修订区")
    if plan.get("headlines") and plan.get("cards"):
        # Prioritize active comparisons, while retaining room for cuts and speech.
        comparisons = {
            (o["start"] + o["end"]) // 2 for o in plan["cards"] if o["kind"] == "compare"
        }
        pins.update(spread(comparisons, min(count - len(pins), 3)))
    frames = pins | set(spread(cuts | fx, min(count - len(pins), 6)))
    return sorted(frames | set(spread(set(mids) - frames, count - len(frames))))


def inspect(cut, tm, previous=None, ranges=(), *, evidence=None):
    # Independent rechecks keep the closed task and prior review records intact.
    evidence = evidence or cut
    state = current(cut)
    bundle, _, plan = context(cut, state)
    path = cut / "after.mp4"
    audit = cut / "video-review.json"
    if not audit.exists():
        cli("video-review", path, "--srt", bundle["srt"], "--output", audit)
    report = load(audit)
    require(
        report["source"]["source_file_sha256"] == state["artifacts"]["after"]["sha256"],
        "视频审查引用其他版本",
    )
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
            )
        if key.startswith(("push-", "motion-")):
            target["peak"] = max(k[1] for k in o["keys"])
        targets[key] = target
    data = dict(
        version=state["plan"], frames=frames, objects=targets, range=list(ranges), fps=str(tm.fps)
    )
    if plan.get("headlines"):
        data["full_copy"] = ["".join(v["text"] for v in c["layers"]) for c in plan["operations"]]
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
                BRIEF,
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


def finish(root, first, bundle, tm, selection, limit, execute, record):
    cut = first
    history = []
    record(root, "review", cut=cut.name)
    report = inspect(cut, tm)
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
            review = inspect(other, tm, cut, decision["ranges"])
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
