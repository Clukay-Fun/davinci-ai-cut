"""Compare measured fades with neutral endpoints, independent of caption pixels."""

from statistics import fmean

from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.subtitle_style.evidence import H, W, _diff, _read


def measure(folder, ops, frames):
    targets = {f: op for op in ops for f in range(op["start"], op["end"])}
    values = {op["id"]: [] for op in ops}
    with _diff(folder / "before.mp4", folder / "after.mp4") as p:
        for f in range(frames):
            diff = _read(p)
            if not (op := targets.get(f)):
                continue
            if op["kind"] == "underline":
                # Match the actual wipe against its own unstroked portion in a card.
                strip = [diff[y * W + W // 3 : y * W + 2 * W // 3] for y in (52, 53, 54)]
                point = fmean(b"".join(strip))
            else:
                point = fmean(diff[W * (H // 4) : W * (H // 2)])
            values[op["id"]].append(point)
        require(not p.read(1), "动效预览多出帧")
    out = []
    for op in ops:
        data = values[op["id"]]
        left, right = data[0], data[-1]
        if op["kind"] == "dip":
            rising = op["keys"][0][1] == 0
            require((right - left if rising else left - right) > 4, "转场方向或实际强度错误")
        elif op["kind"] == "outro":
            require(max(data) > max(left, right) + 4, "未检测到片尾明暗变化")
        else:
            require(max(data) - min(data) > 3, "未检测到标题遮罩变化")
        out.append(
            dict(
                id=op["id"],
                frames=len(data),
                start=left,
                end=right,
                minimum=min(data),
                maximum=max(data),
            )
        )
    return out
