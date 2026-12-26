"""Reopen a dialogue-only delivery and test a quoted Text+ title and a native push."""

import argparse
from copy import deepcopy
from pathlib import Path

from verify_mix_reopen import (
    bind,
    bound,
    checked,
    completed,
    confirm_return,
    import_copy,
    open_manager,
    recovered,
    render_copy,
)

from davinci_ai_cut.edit_orchestrator import bridge, driver, sequence
from davinci_ai_cut.edit_orchestrator.baseline import digest, fingerprint, load, require
from davinci_ai_cut.edit_orchestrator.store import publish, writer
from davinci_ai_cut.edit_orchestrator.verify import decoded_audio
from davinci_ai_cut.smart_reframe.check import edges_and_returns, inspect
from davinci_ai_cut.subtitle_style.evidence import ABOVE, H, W, _count, _diff, _read


def alternative(ctx, *, card, line, move, extend, scale):
    bundle, tm, plan = ctx
    require(
        all(type(x) is int and x > 0 for x in (card, line, move, extend)), "选择序号或扩展长度错误"
    )
    require(type(scale) in (int, float) and 1.035 <= scale <= 1.35, "推近量越界")
    original = plan["cards"][card - 1]
    push = plan["moves"][move - 1]
    require(
        original["segment"] == push["segment"] and original["end"] < push["start"],
        "需同段内前后分开的图卡和推近",
    )
    intent = deepcopy(plan["intent"])
    row = intent["cards"][original["index"]]["lines"][line - 1]
    (cue,) = [c for c in plan["operations"] if c["cue"] == row["cue"] and not c["review"]]
    body = "".join(v["text"] for v in cue["layers"])
    i = body.index(row["text"])
    require(body.count(row["text"]) == 1 and extend <= i, "引文边界不可靠")
    row["text"] = body[i - extend : i] + row["text"]
    (change,) = [m for m in intent["moves"] if push["id"] == f"push-{m['first']}"]
    require(abs(change["scale"] - scale) >= 0.03, "推近量变化不足")
    change["scale"] = scale
    alt = sequence.compose(bundle, tm, plan["run_id"], plan["baseline"], intent, plan["tracks"])
    require(
        {k for k in alt if alt[k] != plan[k]} == {"moves", "cards", "intent", "screen"},
        "其他对象改变或效果被省略",
    )
    keyframes = alt["moves"][move - 1]["keys"]
    require([k[0] for k in push["keys"]] == [k[0] for k in keyframes], "推近时间变化")
    allowed = deepcopy(plan)
    allowed["cards"][card - 1]["lines"][line - 1]["text"] = row["text"]
    allowed["moves"][move - 1]["keys"] = keyframes
    require(alt == allowed | dict(intent=intent, screen=alt["screen"]), "目标之外的变化")
    return alt, dict(card=card, line=line, move=move, text=row["text"], keys=keyframes)


def edited(source, dest):
    s, ctx, q = bound(source, dest)
    record = load(dest / "visual-intent.json")
    receipt = load(dest / "edited.json")
    driver.check_receipt(q | dict(step="layoutTrial", request=record["request"]), receipt)
    alt, trial = alternative(ctx, **record["options"])
    title = alt["cards"][trial["card"] - 1]
    push = alt["moves"][trial["move"] - 1]
    prefix = q["run"][:8]
    expected = f"Card{prefix}N{title['index']}Line{trial['line']}Fill,Push{prefix}F{push['start']}"
    require(
        record["project"] == q["uid"]
        and record["version"] == digest(alt)
        and receipt.get("trial") == expected,
        "变更凭据错误",
    )
    q["cards"][trial["card"] - 1]["lines"][trial["line"] - 1]["text"] = trial["text"]
    q["moves"][trial["move"] - 1]["keys"] = trial["keys"]
    return s, ctx[1], alt, q, trial


def edit(source, dest, options):
    require(not (dest / "visual-intent.json").exists(), "已请求修改，禁止重复写入")
    _, ctx, q = bound(source, dest)
    alt, trial = alternative(ctx, **options)
    require(bridge.invoke("assess", q["project"]) == "target", "请先打开恢复副本")
    checked(q)
    _, _, q = bound(source, dest)
    q.update(step="layoutTrial", trial=trial)
    publish(
        dest / "visual-intent.json",
        dict(request=q["request"], project=q["uid"], options=options, version=digest(alt)),
    )
    receipt = checked(q)
    publish(dest / "edited.json", receipt)
    _, _, _, q, _ = edited(source, dest)
    publish(dest / "after-save.json", checked(q))
    print("已保存并回读", receipt["trial"])


def differences(a, b, frames, card, push):
    title = outside = adjacent = other = movement = 0
    start, end = card["start"], card["end"]
    first, last = push["start"], push["end"]
    with _diff(a, b) as stream:
        for i in range(frames):
            frame = _read(stream)
            delta = sum(frame.translate(ABOVE))
            if start <= i < end:
                top = _count(frame, (0, 0, W, H // 4))
                title += int(top >= 4)
                other = max(other, delta - top)
            elif first <= i < last:
                movement += int(delta >= 4)
            else:
                outside = max(outside, delta)
                if i in (start - 1, end, first - 1, last):
                    adjacent = max(adjacent, delta)
        require(not stream.read(1), "对照帧数异常")
    require(title == end - start and movement >= (last - first) / 2, "文字或构图成像证据不足")
    require(max(outside, other) < 120, "未改区间或图卡外围变化")
    return dict(
        title_changed=title,
        move_changed=movement,
        adjacent_max=adjacent,
        outside_max=outside,
        below_card_max=other,
        control_frames=frames - (end - start) - (last - first),
    )


def render(source, dest):
    s, tm, alt, q, trial = edited(source, dest)
    path, h = render_copy(q, dest, "layout-check")
    n = s["proof"]["frames"]
    audio = decoded_audio(path, tm, n)
    require(audio == s["proof"]["audio"], "对白变化")
    a = source / "after.mp4"
    card, push = alt["cards"][trial["card"] - 1], alt["moves"][trial["move"] - 1]
    result = dict(
        project=q["uid"],
        original=q["original"],
        render=h,
        job=q["job"],
        frames=n,
        audio=audio,
        version=digest(alt),
        title_range=[card["start"], card["end"]],
        push_range=[push["start"], push["end"]],
        **differences(a, path, n, card, push),
        **edges_and_returns(a, path, n, alt["moves"], alt["cards"]),
        framing=inspect(path, tm, alt),
    )
    require(fingerprint(path) == h and edited(source, dest)[2] == alt, "验证期间版本变化")
    publish(dest / "verified.json", result)
    print("重渲染复验", result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "step",
        choices=["preflight", "import", "manager", "bind", "edit", "render", "return", "confirm"],
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path)
    for name in ("card", "line", "move", "extend", "scale"):
        parser.add_argument("--" + name, type=float if name == "scale" else int)
    args = parser.parse_args()
    source, dest = args.source.absolute(), args.dest.absolute()
    options = {k: getattr(args, k) for k in ("card", "line", "move", "extend", "scale")}
    with writer():
        _, ctx, q = completed(source)
        if args.step in ("preflight", "edit"):
            require(all(v is not None for v in options.values()), "缺少变更参数")
        if args.step == "preflight":
            alt, trial = alternative(ctx, **options)
            print("只校验计划，未调用 Resolve", digest(alt), trial)
            return
        if args.step == "import":
            import_copy(source, source, dest, visual=True)
            return
        _, _, copy = recovered(source, dest)
        require(
            "sound" not in copy and load(dest / "import-intent.json").get("mode") == "visual",
            "非视觉复验副本",
        )
        if args.step == "manager":
            open_manager(q, copy["project"])
        elif args.step == "bind":
            bind(source, dest)
        elif args.step == "edit":
            edit(source, dest, options)
        elif args.step == "render":
            render(source, dest)
        elif args.step == "return":
            _, _, _, copy, _ = edited(source, dest)
            require(load(dest / "verified.json")["project"] == copy["uid"], "未确认重渲染")
            open_manager(copy, q["project"])
        else:
            confirm_return(q, dest)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, IndexError, bridge.Waiting) as exc:
        raise SystemExit(f"复验已停止，保留现场。{exc}") from exc
