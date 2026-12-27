"""Verify the rendered overlay interval, then isolate a restored still replacement."""

from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.verify import decoded_audio
from davinci_ai_cut.subtitle_style.evidence import ABOVE, W, _bounds, _count, _diff, _read


def visible(a, b, frames, cards):
    # Compare the occupied region in both versions, including gaps between cues.
    results = {c["id"]: dict(first=None, last=None, stable=0) for c in cards}
    active = {f: c for c in cards for f in range(c["start"], c["end"])}
    with _diff(a, b) as pipe:
        for f in range(frames):
            frame = _read(pipe)
            if f not in active:
                continue
            item = active[f]
            row = results[item["id"]]
            if item.get("finish") == "type":
                present = all(
                    _count(frame, _bounds(line | dict(zoom=1))) >= 10 for line in item["lines"]
                )
            else:
                present = _count(frame, (10, 17, W - 10, 57)) > 750
            if present:
                if row["first"] is None:
                    row["first"] = f
                row["last"] = f
                row["stable"] += 1
        require(not pipe.read(1), "图卡画面多出帧")
    for item in cards:
        row = results[item["id"]]
        require(row["stable"] == item["end"] - item["start"], "图卡显示时间不足")
    return results


def compare_art(folder, bundle, tm, plan, proof):
    after, alternate = folder / "after.mp4", folder / "restored.mp4"
    require(decoded_audio(alternate, tm, proof["frames"]) == proof["audio"], "换图后口播变化")
    (image,) = [c for c in plan["cards"] if c["asset"]]
    visible_frames, unrelated = 0, 0
    with _diff(after, alternate) as pipe:
        for f in range(proof["frames"]):
            frame = _read(pipe)
            total = sum(frame.translate(ABOVE))
            if image["start"] <= f < image["end"]:
                icon = _count(frame, (14, 24, 42, 52))
                total -= icon
                visible_frames += icon >= 15
            unrelated = max(unrelated, total)
        require(not pipe.read(1), "换图后多出帧")
    require(
        visible_frames == image["end"] - image["start"] and unrelated < 120,
        f"换图位置或显示区间不符 {visible_frames}/{unrelated}",
    )
    return proof | dict(
        replacement=dict(changed_frames=visible_frames, outside_max=unrelated),
        reopen="replaced_and_rendered",
    )
