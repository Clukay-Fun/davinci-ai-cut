from pathlib import Path

from davinci_ai_cut.edit_orchestrator.baseline import load, require
from davinci_ai_cut.edit_orchestrator.plan import _check, segments

SCHEMA = load(Path(__file__).with_name("motion.schema.json"))


def curve(first, last, low, high):
    frames = sorted({round(first + (last - first) * j / 4) for j in range(5)})
    points = []
    for f in frames:
        t = (f - first) / (last - first)
        points.append([f, round(low + (high - low) * t * t * (3 - 2 * t), 6)])
    return points


def build(plan, tm):
    request = plan["intent"]["motion"]
    _check(request, SCHEMA, "motion")
    spans = segments(tm)
    moves = []
    skipped = []
    seen = set()
    for j, r in enumerate(request):
        kind, i, n, amount = r["kind"], r["target"], r["frames"], r["strength"]
        require((kind, i) not in seen, "重复动效")
        seen.add((kind, i))
        pieces = []
        deps = []
        if kind == "dip":
            require(i + 1 < len(spans) and amount <= 0.42, "转场越界或过重")
            left, f, _ = spans[i]
            right = spans[i + 1][1]
            if min(f - left, right - f) < n + 2 or n > float(tm.fps) * 0.55:
                skipped.append(dict(index=j, reason="cut_handles"))
                continue
            pieces = [(i, f - n, f), (i + 1, f, f + n)]
        elif kind == "underline":
            cards = [c for c in plan.get("cards", []) if c["index"] == i]
            if not cards:
                skipped.append(dict(index=j, reason="no_visible_card"))
                continue
            c = cards[0]
            pieces = [(c["segment"], c["start"], c["end"])]
            deps = [c["id"]]
        else:
            last = plan["operations"][-1]
            require(i == last["cue"] and amount <= 0.55, "片尾位置或强度异常")
            if spans[-1][1] - last["end"] > float(tm.fps):
                skipped.append(dict(index=j, reason="unverified_ending"))
                continue
            pieces = [(last["segment"], last["start"], last["end"])]
            deps = [last["id"]]
        start, stop = pieces[0][1], pieces[-1][2]
        if (kind != "dip" and stop - start <= 2 * n + 1) or any(
            v["start"] < stop and v["end"] > start
            for v in moves + plan["moves"]
            if kind != "underline" or v in moves
        ):
            skipped.append(dict(index=j, reason="duration_or_conflict"))
            continue
        if kind == "dip" and any(
            c["start"] < stop and c["end"] > start for c in plan.get("cards", [])
        ):
            skipped.append(dict(index=j, reason="card_at_cut"))
            continue
        for part, (seg, a, b) in enumerate(pieces):
            if kind == "dip":
                values = curve(a, b - 1, amount if part else 0, 0 if part else amount)
            else:
                values = curve(a, a + n, 0, amount) + curve(b - 1 - n, b - 1, amount, 0)
            moves.append(
                dict(
                    id=f"motion-{j}-{part}",
                    action="fusion.motion",
                    kind=kind,
                    segment=seg,
                    start=a,
                    end=b,
                    color=r["color"],
                    keys=values,
                    width=curve(a, b - 1, 0.008, 0.72) if kind != "dip" else [],
                    reason=r["reason"],
                    depends_on=deps,
                    expected="decoded_motion",
                    on_failure="omit_pair",
                )
            )
    return moves, skipped
