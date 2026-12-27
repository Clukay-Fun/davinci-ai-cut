"""Copy-on-write repair journal. A reservation is spent even if its child fails."""

from functools import partial

from . import driver, quality, repair, repair_compare
from .baseline import digest, load, require
from .repair_plan import VERSION
from .store import current, publish

LIMIT = 2


def freeze(cut, req):
    state = current(cut)
    _, _, plan = driver.context(cut, state)
    require(
        state["status"] == "verified"
        and state["phase"] == "done"
        and not state.get("partial")
        and state["plan"] == digest(plan)
        and plan["intent"]["protocol"]["requirements"] == digest(req),
        "不完整或不匹配的修订父版本",
    )
    review = load(cut / "review.json")
    video = load(cut / "video-review.json")
    report = quality.evaluate(req, plan, state, video, review)
    require(report["checks"]["native"], "原生回执或版本冲突")
    quality.checkpoint(cut / "assessment.json", report)
    binding = dict(
        cut=cut.name,
        state=digest(state),
        run=state["run"],
        plan=state["plan"],
        project=state["receipts"]["after"]["project"],
        review=digest(review),
        assessment=digest(report),
        sources=state["baseline"],
        artifacts=state["artifacts"],
    )
    return binding, plan, report


def reserve(root, number, req, parent, decision, *, fallback=False):
    require(type(number) is int and 1 <= number <= LIMIT, "修订预算已耗尽")
    repair.check_scopes(decision["scopes"])
    prior = None
    if number == 2:
        prior = load(root / "round-1-result.json")
        require(
            prior["action"] == "accepted"
            and prior["selected"] == parent
            and prior["reservation"] == digest(load(root / "round-1.json")),
            "修订前序版本冲突",
        )
    entry = dict(
        protocol=VERSION,
        job=req["job"],
        requirements=digest(req),
        parent=parent,
        previous=digest(prior),
        number=number,
        remaining=LIMIT - number,
        child=f"cut-{'safe' if fallback else number}-0",
        intent=digest(decision["intent"]),
        scopes=decision["scopes"],
        changes=decision["changes"],
        patch=digest(decision),
    )
    for kind in (str(number), "safe") if number == 1 else (str(number),):
        for cut in root.glob(f"cut-{kind}-*"):
            require(
                cut.name == entry["child"] and (root / f"round-{number}.json").is_file(),
                "存在未知修订工程",
            )
    path = root / f"round-{number}.json"
    if not path.exists():
        require(
            not (root / "repair-selection.json").exists()
            and not (root / f"round-{number}-started.json").exists()
            and not (root / f"round-{number}-result.json").exists()
            and not (root / "round-2.json").exists(),
            "修订预算记录缺失",
        )
    quality.checkpoint(path, entry)
    return entry


def execute_once(root, entry, operation):
    n = entry["number"]
    marker = root / f"round-{n}-started.json"
    child = root / entry["child"]
    key = dict(reservation=digest(entry))
    require(load(root / f"round-{n}.json") == entry, "修订授权已改变")
    if marker.exists():
        quality.checkpoint(marker, key)
        require((root / f"round-{n}-result.json").is_file(), "修订中断，无法确定写入状态，停止")
        return child
    require(
        not child.exists()
        and not (root / f"round-{n}-result.json").exists()
        and not (root / "repair-selection.json").exists(),
        "无受信写入记录",
    )
    # Atomic no-replace publication. An equal existing marker is NOT a new lease.
    publish(marker, key)
    require(operation() == child, "修订返回未知工程")
    return child


def acceptable(previous, assessment, review, diff, scopes):
    if not diff["localized"] or review["verdict"] in ("block", "revert"):
        return False
    if any(f["impact"] == "core" for f in review["findings"]):
        return False

    def hard(report):
        return {(i["code"], i["detail"]) for i in report["issues"] if i["severity"] == "H"}

    if hard(assessment) - hard(previous):
        return False
    checks = assessment.get("checks", {})
    if set(previous.get("checks", {}).get("visible", [])) - set(checks.get("visible", [])):
        return False
    for s in scopes:
        if s["id"].startswith("portrait-") and not any(
            s["id"] in data["measured"] for data in checks["portrait"]["effects"].values()
        ):
            return False
        if s["id"] in review["audit"]["absent"]:
            return False
        if s["id"].startswith("push-") and any(
            i["code"] == "FIT_FRAMING" for i in assessment["issues"]
        ):
            return False
        if s["action"] in ("restore_caption", "reflow") and s["id"] in review["audit"]["unknown"]:
            return False
    return True


def authorize(root, version, previous, child):
    """Check the actual child plan before any project creation or Resolve write."""
    dry = version == "safe"
    number = 1 if dry else version
    require(number in (1, 2) and previous.parent == root, "修订版本或父任务错误")
    slot = root / f"round-{number}"
    entry = load(slot.with_suffix(".json"))
    parent = entry["parent"]
    state = current(previous)
    plan = load(previous / "edit-plan.json")
    requested = load(child / "edit-plan.json")
    req = load(root / "requirements.json")
    require(
        entry["number"] == number
        and entry["child"] == child.name
        and parent["cut"] == previous.name
        and parent["state"] == digest(state)
        and parent["plan"] == digest(plan) == state["plan"]
        and entry["intent"] == digest(requested["intent"])
        and entry["job"] == req["job"]
        and entry["requirements"] == digest(req)
        and load(root / f"round-{number}-started.json") == dict(reservation=digest(entry))
        and not (root / f"round-{number}-result.json").exists(),
        "修订预算、父版本或实际计划已改变",
    )
    if dry:
        require(
            driver.dry_only(state)
            and requested["intent"] == {k: v for k, v in plan["intent"].items() if k != "sound"},
            "配乐预检降级范围冲突",
        )
        return
    require(
        parent["review"] == digest(load(previous / "review.json"))
        and entry["patch"] == digest(load(previous / "repair-proposal.json")),
        "修订依据已改变",
    )
    # Resolve CDL labels include the run id. Normalize just that generated name.
    colors = [
        g | dict(label=f"Balance_{state['run'][:8]}_{g['segment']}") for g in requested["colors"]
    ]
    changes = repair.difference(plan, requested | dict(colors=colors), entry["scopes"])
    require(changes == entry["changes"], "实际作用域与授权差异不符")


def run(root, first, bundle, tm, limit, execute, record, style_profile):
    from .review import inspect

    req = load(root / "requirements.json")
    require(bundle == load(root / "admitted.json")["bundle"], "修订必须使用原始准入清单")
    cut = first
    report = inspect(cut, tm, style_profile=style_profile)
    binding, plan, gate = freeze(cut, req)
    history = []
    if first.name == "cut-safe-0":
        entry = load(root / "round-1.json")
        require(
            entry["child"] == first.name and entry["intent"] == digest(plan["intent"]),
            "降级版本与预算不符",
        )
        previous = dict(
            reservation=digest(entry), selected=binding, action="accepted", mode="dry_only"
        )
        quality.checkpoint(root / "round-1-result.json", previous)
        history.append(previous)
    for n in range(len(history) + 1, LIMIT + 1):
        require(digest(report) == binding["review"], "修订前审片已改变")
        proposal = repair.propose(plan, report, bundle, tm)
        quality.checkpoint(cut / "repair-proposal.json", proposal)
        if not proposal["scopes"]:
            break
        entry = reserve(root, n, req, binding, proposal)
        result_path = root / f"round-{n}-result.json"
        record(root, "revision", cut=cut.name, version=n, repair=digest(entry))
        child = root / entry["child"]
        if result_path.exists() and "error" in (failed := load(result_path)):
            require(
                failed["reservation"] == digest(entry)
                and failed["action"] == "rollback"
                and failed["selected"] == binding,
                "失败修订版本异常",
            )
            require(
                load(root / f"round-{n}-started.json") == dict(reservation=digest(entry)),
                "修订执行凭据缺失或不符",
            )
            history.append(failed)
            break
        try:
            other = execute_once(
                root, entry, partial(execute, root, n, cut, bundle, proposal["intent"], limit)
            )
            other_state = current(other)
            require(
                not other_state.get("partial")
                and other_state["status"] == "verified"
                and other_state["receipts"]["after"]["project"] != binding["project"]
                and other_state["run"] != binding["run"]
                and other_state["baseline"] == binding["sources"]
                and digest(load(other / "edit-plan.json")["intent"]) == entry["intent"],
                "子版本身份或执行状态不明",
            )
            diff = repair_compare.compare(cut, other, entry["scopes"])
            quality.checkpoint(other / "repair-comparison.json", diff)
            record(root, "review", cut=other.name)
            critic = inspect(other, tm, cut, proposal["ranges"], style_profile)
            candidate, other_plan, other_gate = freeze(other, req)
            require(candidate["review"] == digest(critic), "复审版本不一致")
            accepted = acceptable(gate, other_gate, critic, diff, entry["scopes"])
            if any(
                o.get("reflow_of") and o["id"] in critic["audit"]["unknown"]
                for o in other_plan.get("operations", ())
            ):
                accepted = False
            outcome = dict(
                reservation=digest(entry),
                action="accepted" if accepted else "rollback",
                candidate=candidate,
                comparison=digest(diff),
                selected=candidate if accepted else binding,
            )
        except Exception as exc:
            # Never replay unacknowledged native work. Keep the failed branch for analysis.
            if result_path.exists():
                raise
            require(freeze(cut, req)[0] == binding, "无法安全回退到父版")
            outcome = dict(
                reservation=digest(entry),
                action="rollback",
                selected=binding,
                error=type(exc).__name__,
                detail=str(exc)[:400],
            )
            if child.is_dir():
                outcome["failed_child"] = child.name
            quality.checkpoint(result_path, outcome)
            history.append(outcome)
            break
        require(freeze(cut, req)[0] == binding, "父版本在修订期间已改变")
        quality.checkpoint(root / f"round-{n}.json", entry)
        quality.checkpoint(result_path, outcome)
        history.append(outcome)
        if not accepted:
            break
        cut, report, binding, plan, gate = other, critic, candidate, other_plan, other_gate
    require(freeze(cut, req)[0] == binding, "最终修订版本不一致")
    quality.checkpoint(
        root / "repair-selection.json", dict(selected=binding, history=digest(history))
    )
    return cut, report, history


def check_result(root, entry, item):
    """A failed comparison can only select the physical parent, never the child."""
    n = entry["number"]
    rollback = item["action"] == "rollback"
    dry = item.get("mode") == "dry_only"
    require(
        item["action"] in ("accepted", "rollback")
        and entry["child"] == (f"cut-{n}-0" if not dry else "cut-safe-0")
        and (
            item["selected"] == entry["parent"]
            if rollback
            else item["selected"]["cut"] == entry["child"]
        ),
        "修订结果与所选工程不符",
    )
    if dry:
        require(
            n == 1 and not rollback and entry["scopes"][0]["action"] == "dry_only",
            "配乐降级记录不符",
        )
        return
    if "error" in item:
        require(rollback and "comparison" not in item, "失败事务不能选用候选版")
        return
    path = root / entry["child"] / "repair-comparison.json"
    require(path.resolve() == path.absolute() and path.is_file(), "修订取证路径异常")
    diff = load(path)
    require(
        digest(diff) == item["comparison"]
        and item["candidate"]["cut"] == entry["child"]
        and (diff.get("scopes") == digest(entry["scopes"]) or ("scopes" not in diff and rollback)),
        "修订取证与作用域或选择结果不符",
    )
    # Legacy comparisons without the scope digest may only document a rollback.
    if not rollback:
        require(
            item["selected"] == item["candidate"]
            and diff["localized"] is True
            and diff["audio_equal"] is True,
            "修订像素或原声未通过，不能选用候选版",
        )


def gate(root, result, report):
    """Reconcile every spent slot and the selected physical version at release."""
    history = result["revision_history"]
    require(
        len(history) <= LIMIT and len(list(root.glob("round-*.json"))) == 3 * len(history),
        "修订预算或事务记录异常",
    )
    req = load(root / "requirements.json")
    binding, _, _ = freeze(root / result["cut"], req)
    selection = load(root / "repair-selection.json")
    require(selection == dict(selected=binding, history=digest(history)), "最终版本与事务不符")
    previous = None
    for n, item in enumerate(history, 1):
        entry = load(root / f"round-{n}.json")
        require(
            entry["job"] == req["job"]
            and entry["requirements"] == digest(req)
            and entry["remaining"] == LIMIT - n
            and entry["protocol"] == VERSION
            and item == load(root / f"round-{n}-result.json")
            and entry["number"] == n
            and entry["previous"] == digest(previous)
            and item["reservation"] == digest(entry)
            and load(root / f"round-{n}-started.json") == dict(reservation=digest(entry))
            and (not previous or previous["selected"] == entry["parent"])
            and (item["action"] == "accepted" or n == len(history)),
            "修订预算或结果冲突",
        )
        check_result(root, entry, item)
        previous = item
    require(not previous or previous["selected"] == binding, "不能发布非选中版本")
    if history and history[-1]["action"] == "rollback":
        report["issues"].append(
            dict(severity="U", code="REPAIR_ROLLBACK", detail="修订未通过，已选回父版，待复核")
        )
        report.update(
            decision="blocked", reason_code=report["reason_code"] or "insufficient_evidence"
        )


def fallback(root, failed, req, original, reduced, bundle, limit, execute):
    """D never removes groups of effects as one implicit retry. Only a refused
    audio preflight (before any mix write) has a fully known rollback boundary."""
    state = current(failed)
    require(
        driver.dry_only(state)
        and "sound" in original
        and reduced == {k: v for k, v in original.items() if k != "sound"},
        "不能将整组效果移除当作局部修订",
    )
    _, _, plan = driver.context(failed, state)
    require(plan["intent"] == original, "预检降级身份不符")
    parent = dict(state=digest(state), cut=failed.name, plan=state["plan"], run=state["run"])
    patch = dict(
        intent=reduced,
        scopes=[dict(id="mix", action="dry_only", start=0, end=req["spans"][-1][1], segment=None)],
        changes=dict(mix=dict(before=digest(plan["sound"]), after=digest(None))),
    )
    entry = reserve(root, 1, req, parent, patch, fallback=True)
    child = execute_once(
        root, entry, partial(execute, root, "safe", failed, bundle, reduced, limit)
    )
    # Check exact dry stream preservation, including every frame of the parent.
    from .verify import decoded_audio

    _, tm, _ = driver.context(child, current(child))
    n = req["spans"][-1][1]
    src = failed / "after.mp4"
    require(
        current(failed) == state
        and decoded_audio(src, tm, n) == current(child)["proof"]["audio"]
        and repair_compare.hashes(src, n) == repair_compare.hashes(child / "after.mp4", n),
        "配乐预检降级改变口播或画面",
    )
    return child
