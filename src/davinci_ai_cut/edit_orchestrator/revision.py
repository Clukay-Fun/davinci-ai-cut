"""One evidence-bound object per pass. Retain the original version for rollback."""

from copy import deepcopy

from davinci_ai_cut.subtitle_style.evidence import ABOVE, _diff, _read
from davinci_ai_cut.visual_insert.cards import luminance

from .baseline import require
from .model import ask, fields, number, string
from .plan import _check

PATCH = fields(
    target=string(r"[a-z0-9-]{1,64}"),
    action=string("keep|static|plain|size|accent|ink|scale|mix|strength|saturation"),
    value=number(0, 2),
    color=string("#[A-Fa-f0-9]{6}"),
    reason=string(),
)
GUIDE = """你是修订导演。先对照首版意图和独立审片意见。只处理有明确画面证据的一个对象。
target 必须是 findings 中的 id。按时段不改原文、剪口、口播或其他图层。技术与审美均可。
cue 支持字号 size（0.086 至 0.127）、去逐字 static、去强调 plain、改已有强调色 accent。
card 可调文字色 ink，需高反差。push 调 scale，portrait 调 mix，motion 调 strength，
grade 调 saturation。value 填新数值，色值填 color。无充分理由或不能安全修订时 action 与
target 均为 keep，不用的 value 填 0，color 填 #FFFFFF。用 #RRGGBB 给色值，说明原因和预期。"""


def objects(plan):
    return {
        v["id"]: v
        for group in ("operations", "moves", "portrait", "cards", "motion", "colors")
        for v in plan.get(group, [])
    }


def apply(plan, patch, findings):
    _check(patch, PATCH)
    action, key = patch["action"], patch["target"]
    if action == "keep":
        return None
    require(key in {x["id"] for x in findings if x["confidence"] >= 0.65}, "缺少独立证据")
    target = objects(plan)[key]
    intent = deepcopy(plan["intent"])
    style = intent["style"]
    value = patch["value"]
    ranges = [[target["start"], target["end"]]]
    if key.startswith("cue-"):
        cue = target["cue"]
        require(not target["review"], "禁止改变待复核句")
        if action == "size":
            require(0.086 <= value <= 0.127, "字号超出可读预算")
            intent.setdefault("sizes", {})[str(cue)] = value
        elif action == "static":
            require(any(v["reveal"] for v in target["layers"]), "无逐字动画")
            style["animated"].remove(cue)
        elif action == "plain":
            require(any(v["highlight"] for v in target["layers"]), "无强调词")
            style["focus"] = [f for f in style["focus"] if f["cue"] != cue]
            if "accents" in intent:
                intent["accents"].pop(str(cue), None)
                if not intent["accents"]:
                    del intent["accents"]
        else:
            require(
                action == "accent"
                and any(v["highlight"] for v in target["layers"])
                and luminance(patch["color"]) > 0.4,
                "无可调强调或颜色过暗",
            )
            intent.setdefault("accents", {})[str(cue)] = patch["color"]
    elif key.startswith("card-"):
        require(action == "ink", "图卡仅能调字色")
        item = intent["cards"][target["index"]]
        item["ink"] = patch["color"]
        a, b = sorted((luminance(item["ink"]), luminance(item["paper"])))
        require((b + 0.05) / (a + 0.05) >= 4.5, "图卡文字对比度不足")
    elif key.startswith("motion-"):
        require(action == "strength", "动效仅允许调强度")
        prefix = key.rsplit("-", 1)[0] + "-"
        intent["motion"][int(key.split("-")[1])]["strength"] = value
        ranges = [[v["start"], v["end"]] for v in plan["motion"] if v["id"].startswith(prefix)]
    else:
        group, field, tag = {
            "push": ("moves", "scale", "first"),
            "grade": ("grades", "saturation", "segment"),
            "portrait": ("portrait", "mix", "first"),
        }[key.split("-")[0]]
        require(action == field, "参数与审片对象不符")
        matches = [
            row
            for row in intent[group]
            if row[tag] == int(key.split("-")[1])
            and (group != "portrait" or row["effect"] == target["kind"])
        ]
        require(len(matches) == 1, "无法锁定修改对象")
        matches[0][field] = value
    require(intent != plan["intent"], "修订无变化")
    return dict(intent=intent, ranges=ranges, patch=patch)


def propose(path, plan, report, bundle, tm):
    from .sequence import compose

    data = dict(
        version=report["version"],
        findings=report["findings"],
        purpose=plan["style"]["reason"],
        options=report["objects"],
        coverage={k: v.get("checked_cues") for k, v in report.get("coverage", {}).items()},
    )
    patch = ask(
        path / "revision.json",
        "ai-director",
        GUIDE,
        data,
        PATCH,
        [(path / "after.mp4", report["frames"])],
    )
    decision = apply(plan, patch, report["findings"])
    if decision:
        check = compose(
            bundle, tm, plan["run_id"], plan["baseline"], decision["intent"], plan["tracks"]
        )
        require(
            objects(check).keys() == objects(plan).keys() and check["skipped"] == plan["skipped"],
            "局部修订引发其他图层丢失",
        )
    return decision


def compare(a, b, ranges, n):
    outside = inside = changed = neighbor = 0
    with _diff(a / "after.mp4", b / "after.mp4") as pipe:
        for f in range(n):
            delta = sum(_read(pipe).translate(ABOVE))
            if any(x <= f < y for x, y in ranges):
                inside += 1
                changed += int(delta >= 4)
            else:
                outside = max(outside, delta)
                if any(f in (x - 1, y) for x, y in ranges):
                    neighbor = max(neighbor, delta)
        require(not pipe.read(1), "比较帧数异常")
    return dict(
        frames=n,
        region=inside,
        changed=changed,
        adjacent_max=neighbor,
        outside_max=outside,
        localized=bool(changed and outside < 120 and inside < n),
    )
