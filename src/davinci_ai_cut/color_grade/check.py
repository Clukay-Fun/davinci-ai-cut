"""Check control, affected and bypassed frames and the actual decoded speech track."""

from contextlib import ExitStack
from pathlib import Path
from statistics import fmean

from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.plan import segments
from davinci_ai_cut.edit_orchestrator.verify import decode, decoded_audio, distance, luma, picture

from .grade import correlation, transform


def _delta(a, b):
    return [fmean(b[i::3]) - fmean(a[i::3]) for i in range(3)]


def verify_grades(folder, bundle, tm, plan):
    ops = {o["segment"]: o for o in plan["operations"]}
    spans = segments(tm)
    frames = spans[-1][1]
    paths = [folder / (name + ".mp4") for name in ("before", "after", "restored")]
    audio = [decoded_audio(path, tm, frames) for path in paths]
    require(audio[0] == audio[1] == audio[2], "调色改变了原声音轨")
    unchanged, restored, original = [], [], []
    summary = []
    with ExitStack() as stack:
        outputs = [stack.enter_context(decode(p)) for p in paths]
        ref = stack.enter_context(decode(Path(bundle["video"]), tm.source["video_stream_index"]))
        cursor = 0
        for i, (start, end, src) in enumerate(spans):
            for _ in range(src - cursor):
                picture(ref)
            changes = []
            samples = []
            for n in range(start, end):
                before, after, off = (picture(s) for s in outputs)
                restored.append(distance(before, off))
                original.append(distance(picture(ref), before))
                if i not in ops:
                    unchanged.append(distance(before, after))
                    continue
                changes.append(distance(before, after))
                if n in (start, (start + end) // 2, end - 1):
                    expected = bytes(
                        x
                        for rgb in zip(before[::3], before[1::3], before[2::3], strict=True)
                        for x in transform(rgb, ops[i]["params"])
                    )
                    delta = _delta(before, after)
                    predicted = _delta(before, expected)
                    samples.append(
                        dict(
                            frame=n,
                            delta=delta,
                            estimate=predicted,
                            correlation=correlation(delta, predicted),
                            clipping_change=sum(
                                (y <= 2 or y >= 253) - (x <= 2 or x >= 253)
                                for x, y in zip(luma(before), luma(after), strict=True)
                            ),
                        )
                    )
            if changes:
                row = dict(
                    segment=i,
                    frames=end - start,
                    mae=fmean(changes),
                    maximum=max(changes),
                    samples=samples,
                )
                require(
                    row["mae"] > 0.55
                    and row["maximum"] < 45
                    and all(s["clipping_change"] < 40 for s in samples),
                    "调色信号不足或剪切风险",
                )
                # Saturation-only plans may have an almost zero average RGB vector.
                require(
                    all(
                        max(map(abs, s["estimate"])) < 1.5 or s["correlation"] > 0.45
                        for s in samples
                    ),
                    "实际色彩变化方向不符",
                )
                summary.append(row)
            cursor = src + end - start
        for stream in outputs:
            require(not stream.read(1), "渲染多出帧")
        while ref.read(65536):
            pass
    require(
        max(unchanged, default=0) < 3
        and max(restored) < 3
        and max(original) < 25
        and fmean(original) < 10,
        "基线、未改段或旁路恢复异常",
    )
    return dict(
        frames=frames,
        audio=audio[0],
        segments=summary,
        source_max=max(original),
        control_max=max(unchanged, default=None),
        control_count=len(unchanged),
        bypass_max=max(restored),
    )
