"""A critic can point to an observation, never supply a command or replacement text."""

from copy import deepcopy

from .baseline import digest, require
from .locked_title import display_text
from .repair_audit import short_hold
from .revision import objects
from .sequence import compose

MAX_SCOPES = 4


def candidates(plan, report):
    require(report["version"] == digest(plan), "审片版本不符")
    audit = report["audit"]
    expected = audit["expected"]
    actual = objects(plan)
    require(
        audit["native"] and set(audit["absent"]) == expected.keys() - actual.keys(),
        "缺项或回执不符",
    )
    # No inferred ASR corrections. An absent row needs its own reliable occurrence.
    for name in audit["absent"]:
        row = expected[name]
        if row.get("safe"):
            if name.startswith("cue-"):
                yield name, "restore_caption", row
            elif name.startswith("portrait-"):
                yield name, "restore_portrait", row
    # Do not compensate for a core concern with a cosmetic edit.
    if report["verdict"] == "block" or any(f["impact"] == "core" for f in report["findings"]):
        return
    identified = {
        f["id"]
        for f in report["findings"]
        if report["verdict"] == "revise"
        and f["confidence"] >= 0.8
        and f["impact"] == "technical"
        and f["frame"] in report["frames"]
        and f["id"] in actual
        and actual[f["id"]]["start"] <= f["frame"] < actual[f["id"]]["end"]
    }
    for key, op in sorted(actual.items(), key=lambda item: item[0] not in identified):
        if key.startswith("cue-"):
            if (
                expected[key]["safe"]
                and "reflow_of" not in op
                and (key in identified or short_hold(op, plan["fps"]))
            ):
                yield key, "reflow", op
        elif key in identified:
            if key == "headline" and "locked_title" in plan["intent"]["art"]:
                yield key, "layout_title", op
            if (
                key.startswith(("portrait-", "push-"))
                and "transfer" in plan["intent"]
                and key not in plan["intent"]["assembly"]["attenuate"]
            ):
                yield key, "attenuate", op


def change(intent, key, action):
    a = intent["assembly"]
    if action == "restore_caption":
        a["captions"].append(int(key.removeprefix("cue-")))
        a["captions"].sort()
    elif action == "restore_portrait":
        a["portrait"].append(key)
    elif action == "reflow":
        a["reflow"].append(int(key.removeprefix("cue-")))
    elif action == "layout_title":
        for line in intent["art"]["title"]:
            line["size"] = max(0.075, round(line["size"] * 0.95, 6))
    elif action == "attenuate":
        a["attenuate"].append(key)
    else:
        raise ValueError("不允许的修订动作")


def check_scopes(scopes):
    require(1 <= len(scopes) <= MAX_SCOPES, "修订范围数量异常")
    for i, a in enumerate(scopes):
        require(0 <= a["start"] < a["end"], "修订时间异常")
        for b in scopes[:i]:
            require(
                a["id"] != b["id"] and (a["end"] <= b["start"] or b["end"] <= a["start"]),
                "修订作用域冲突",
            )


def difference(plan, other, scopes):
    """Both plans compiled under the same run id, including generated CDL labels."""
    check_scopes(scopes)
    before, after = objects(plan), objects(other)
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    require(before.keys() <= after.keys(), "修订移除其他对象")
    require(
        all(
            plan.get(k) == other.get(k)
            for k in (
                "baseline",
                "tracks",
                "sound",
                "crop",
                "fps",
                "style",
                "schema_version",
                "skipped",
            )
        ),
        "修订改变工程保护项",
    )
    changes = {}
    for scope in scopes:
        k = scope["id"]
        require(k in changed, "修订未改变目标")
        if scope["action"] == "reflow":
            require(before[k]["layers"] != after[k]["layers"], "只有元数据改变，不能提交修订")
        affected = [k]
        if scope["action"] == "reflow":
            old = before[k]
            parts = [op for op in other["operations"] if op.get("reflow_of") == old["cue"]]
            require(
                [t for op in parts for t in op["token_ids"]] == old["token_ids"]
                and parts[0]["start"] == old["start"]
                and parts[-1]["end"] == old["end"]
                and all(a["end"] == b["start"] for a, b in zip(parts, parts[1:], strict=False))
                and "".join(layer["text"] for p in parts for layer in p["layers"])
                == "".join(layer["text"] for layer in old["layers"]),
                "重排改变口播或映射",
            )
            affected = [o["id"] for o in parts]
        if k == "headline":
            lock = plan["intent"]["art"]["locked_title"]
            require(
                lock == other["intent"]["art"]["locked_title"]
                and "".join(row["text"] for row in after[k]["lines"]) == display_text(lock["text"]),
                "禁止改写指定标题",
            )
        for key in affected:
            op = after[key]
            require(
                scope["start"] <= op["start"] < op["end"] <= scope["end"]
                and op.get("segment") == scope["segment"],
                "修改越过冻结范围",
            )
            changes[key] = dict(before=digest(before.get(key)), after=digest(op))
    require(changed == changes.keys(), "检测到目标之外的对象变化")
    return changes


def propose(plan, report, bundle, tm):
    intent = deepcopy(plan["intent"])
    scopes = []
    declined = []
    for key, action, op in candidates(plan, report):
        scope = dict(
            id=key, action=action, start=op["start"], end=op["end"], segment=op.get("segment")
        )
        trial = deepcopy(intent)
        try:
            check_scopes(scopes + [scope])
            change(trial, key, action)
            alt = compose(bundle, tm, plan["run_id"], plan["baseline"], trial, plan["tracks"])
            edits = difference(plan, alt, scopes + [scope])
        except ValueError as exc:
            declined.append(dict(target=key, reason=str(exc)))
            continue
        intent = trial
        scopes.append(scope)
        if len(scopes) == MAX_SCOPES:
            break
    return dict(
        intent=intent,
        scopes=scopes,
        declined=declined,
        changes=edits if scopes else {},
        ranges=[[s["start"], s["end"]] for s in scopes],
    )
