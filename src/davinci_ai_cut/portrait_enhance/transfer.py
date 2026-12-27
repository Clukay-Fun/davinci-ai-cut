"""Recompute a restricted, source-bound visual plan. Never consume registered controls."""

from itertools import groupby, pairwise
from statistics import median

from davinci_ai_cut.color_grade.grade import NEUTRAL, transform
from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.plan import segments
from davinci_ai_cut.smart_reframe.moves import curve, safe
from davinci_ai_cut.smart_reframe.track import frames, subject

from .plan import geometry, track

VERSION = "current.1"


def limit(x, lo, hi):
    return round(max(lo, min(hi, x)), 6)


def box(row):
    return subject([v[:5] for v in row["faces"]])


def reason(row):
    if len(row["faces"]) > 1:
        return "ambiguous_faces"
    face = box(row)
    if not face:
        return "lost"
    x, y, u, v = face
    if any(a < u and c > x and b < v + 0.55 * (v - y) and d > y for a, b, c, d in row["hands"]):
        return "hand_occlusion"
    yaw, roll, features = row["faces"][0][5:]
    if not features or abs(yaw) > 0.36 or abs(roll) > 0.29:
        return "pose_or_landmarks"
    skin = row.get("skin", {})
    if skin.get("valid", 0) < 0.62 or min(skin.get("zones", [0])) < 18:
        return "skin_uncertain"
    if not safe(face, 0) or skin.get("headroom") is None:
        return "head_uncertain"
    return ""


def intervals(rows, fps):
    """No interpolation through even a one-frame loss. Reacquire after a stable run."""
    statuses = [reason(r) for r in rows]
    for i, (a, b) in enumerate(pairwise(rows), 1):
        if not statuses[i] and not statuses[i - 1]:
            shift = max(abs(x - y) for x, y in zip(box(a), box(b), strict=True))
            if shift > 0.028:
                statuses[i] = "track_jump"
    guard = max(2, round(fps / 8))
    for i, r in enumerate(statuses.copy()):
        if r:
            for j in range(max(0, i - guard), min(len(rows), i + guard + 1)):
                statuses[j] = statuses[j] or "lock_margin"
    i = 0
    for status, group in groupby(statuses):
        n = len(list(group))
        yield rows[i : i + n], status or ("short_track" if n < max(8, round(0.42 * fps)) else "")
        i += n


def grade(rows, target):
    neutrals = [r["neutral"] for r in rows if r["neutral"]]
    upper = median(r["levels"][0][2] for r in rows)
    mid = median(r["levels"][0][1] for r in rows)
    if len(neutrals) < 0.6 * len(rows):
        return NEUTRAL, "neutral_unavailable"
    neutral = [median(s) for s in zip(*neutrals, strict=True)]
    reference = sum(neutral) / 3
    if target["temperature"] == "neutral":
        slopes = [limit(1 + 0.8 * (reference / v - 1), 0.96, 1.04) for v in neutral]
    else:
        slopes = NEUTRAL["slope"]
    # Keep headroom in bright regions; avoid matching a different subject's skin level.
    power = limit(1 - min(max(0, (232 - upper) / 240), max(0, (186 - mid) / 360)), 0.94, 1)
    if upper >= 245:
        slopes = [min(v, 1) for v in slopes]
    saturation = 0.96 if target["saturation"] == "low" else 1
    params = dict(slope=slopes, power=[power] * 3, offset=[0.0] * 3, saturation=saturation)
    return params, "neutral_and_exposure" if params != NEUTRAL else "already_neutral"


def fit_crop(rows, target, subtitle_top):
    valid = [r for r in rows if not reason(r)]
    plain = dict(scale=1.0, x=0.0, y=0.0)
    if not valid or any(not r["faces"] or not r["hands"] for r in rows):
        return plain, "missing_subject_or_gesture"
    widths = [geometry(box(r))[2] for r in valid]
    desired = target["face_width"] / median(widths)
    # A static shot uses one transformation. Constrain the full observed hand
    # envelope, including near-edge gestures, instead of only the median face.
    hands = [p for r in rows for p in r["hands"]]
    left, bottom, right, top = [
        fn(v) for fn, v in zip((min, min, max, max), zip(*hands, strict=True), strict=True)
    ]
    head = median(r["skin"]["headroom"] for r in valid)
    center = median(geometry(box(r))[0] for r in valid)
    chin = min(box(r)[1] for r in valid)
    for i in range(min(90, int((desired - 1) * 1000)), 0, -1):
        k = 1 + i / 1000
        pad = i / 2000
        low = max(0.005 + pad - left * k, -pad + 0.0001, -0.025)
        high = min(0.995 + pad - right * k, pad - 0.0001, 0.025)
        lo = max(0.01 + pad - bottom * k, -pad + 0.0001, subtitle_top + 0.026 + pad - chin * k)
        hi = min(0.99 + pad - top * k, pad - 0.0001)
        if low > high or lo > hi:
            continue
        dx = limit((0.5 - center) * k, low, high)
        dy = limit(head * k - pad - target["headroom"], lo, hi)
        # Ambiguous frames cannot drive the crop. Still protect every detected
        # face from a fixed transform, including candidates too small to track.
        if not all(safe(project(f[:4], k, dx, dy), 0) for row in rows for f in row["faces"]):
            continue
        if all(
            safe(project(box(r), k, dx, dy), subtitle_top)
            and r["skin"]["headroom"] * k - pad - dy > 0.23
            for r in valid
        ):
            return dict(scale=k, x=dx, y=dy), "constrained" if desired - k > 0.002 else "target"
    return plain, "preserve_edges"


def project(bounds, k, dx=0, dy=0):
    return [round((v - 0.5) * k + 0.5 + d, 6) for v, d in zip(bounds, [dx, dy] * 2, strict=True)]


def follows(keys, points):
    """Reject motion that the sampled, linear mask track would miss."""
    for a, b in pairwise(keys):
        for f in range(a[0] + 1, b[0]):
            t = (f - a[0]) / (b[0] - a[0])
            for i, coordinate in enumerate(geometry(points[str(f)]), 1):
                if abs(coordinate - (a[i] + t * (b[i] - a[i]))) > 0.012:
                    return False
    return bool(keys)


def strengths(rows, params, portrait):
    skin = [r["skin"] for r in rows]
    y = median(r["distribution"][0][1] for r in skin)
    peak = median(r["distribution"][0][2] for r in skin)
    background = median(r["background"][0][1] for r in rows)
    texture = median(r["gradient"] for r in skin)
    chroma = median(sum(q[2] - q[0] for q in r["distribution"][1:]) for r in skin)
    corrected = transform([y] * 3, params)[1]
    headroom = 245 - transform([peak] * 3, params)[1]
    desired = min((background - corrected) * 0.20, headroom * 0.35)
    soft = portrait["lighting"] == "soft"
    return {
        "light": (limit(desired / 28, 0.10, 0.52), limit(1 + desired / 48, 1.04, 1.28))
        if desired > 1
        else None,
        "tone": (limit(chroma / 85, 0.12, 0.53), limit(chroma / 5, 5, 10)) if chroma > 5 else None,
        "soften": (
            limit(texture / (14 if soft else 18), 0.08, 0.27),
            limit(0.70 * texture, 1.4, 3.4),
        )
        if texture > 1
        else None,
    }


def fit(rows, tm, targets):
    from davinci_ai_cut.smart_reframe.moves import project as moved

    spans = segments(tm)
    require(len(rows) == spans[-1][1] and len(spans) <= 256, "视觉时间线超限")
    controls = dict(grades=[], portrait=[], moves=[], skipped=[], segments=[])
    skipped = controls["skipped"]
    dynamic = targets["framing"]["movement"] == "dynamic"
    subtitle_top = targets["subtitles"]["center_y"] + 0.078
    crop, why = (
        fit_crop(rows, targets["framing"], subtitle_top)
        if not dynamic
        else (dict(scale=1.0, x=0.0, y=0.0), "dynamic")
    )
    controls.update(crop=crop, framing=why)
    for i, (a, b, src) in enumerate(spans):
        shot = rows[a:b]
        require(
            shot
            and all(r["frame"] == a + j and r["source"] == src + j for j, r in enumerate(shot)),
            "视觉锚点与当期剪口不符",
        )
        params, basis = grade(shot, targets["color"])
        if params != NEUTRAL:
            controls["grades"].append(dict(segment=i, **params, reason=basis))
        else:
            skipped.append(dict(segment=i, start=a, end=b, effect="grade", reason=basis))
        widths = [box(r)[2] - box(r)[0] for r in shot if box(r)]
        centers = [geometry(box(r))[0] for r in shot if box(r)]
        controls["segments"].append(
            dict(
                segment=i,
                start=a,
                end=b,
                grade=basis,
                face_width=median(widths) if widths else None,
                travel=round(max(centers) - min(centers), 5) if centers else None,
            )
        )
        for group, status in intervals(shot, tm.fps):
            start, stop = group[0]["frame"], group[-1]["frame"] + 1
            bounds = dict(segment=i, start=start, end=stop)
            if status:
                skipped.append(dict(**bounds, effect="portrait", reason=status))
                continue
            move = None
            if dynamic:
                k = limit(
                    targets["framing"]["face_width"] / median(geometry(box(r))[2] for r in group),
                    1,
                    1.08,
                )
                ramp = max(6, round(tm.fps * 0.45))
                if (
                    k >= 1.035
                    and stop - start > 2 * ramp + 1
                    and all(
                        safe(project(box(r), k), subtitle_top)
                        and r["skin"]["headroom"] * k - (k - 1) / 2 > 0.23
                        and r["hands"]
                        and all(
                            min(project(hand, k)) > 0.01 and max(project(hand, k)) < 0.99
                            for hand in r["hands"]
                        )
                        for r in group
                    )
                ):
                    move = dict(
                        **bounds,
                        id=f"push-{start}",
                        action="fusion.reframe",
                        pivot=[0.5, 0.5],
                        keys=curve(start, stop, ramp, k),
                        reason="tracked_envelope",
                        depends_on=[],
                        expected="visible_push_return",
                        on_failure="preserve_framing",
                    )
                    controls["moves"].append(move)
                else:
                    skipped.append(
                        dict(**bounds, effect="move", reason="unsafe_or_no_scale_needed")
                    )
            points = {}
            for row in group:
                f = row["frame"]
                rect = project(box(row), crop["scale"], crop["x"], crop["y"])
                points[str(f)] = moved(rect, move, f)
            # Keep key density bounded; every intervening observation must agree.
            sample = {
                str(t): points[str(t)]
                for t in sorted({*range(start, stop, max(1, int(tm.fps / 8))), stop - 1})
            }
            keys = track(sample, start, stop)
            if not follows(keys, points) or len(controls["portrait"]) > 45:
                skipped.append(dict(**bounds, effect="portrait", reason="unstable_or_over_budget"))
                continue
            for kind, setting in strengths(group, params, targets["portrait"]).items():
                if not setting:
                    skipped.append(
                        dict(**bounds, effect=kind, reason="insufficient_headroom_or_texture")
                    )
                    continue
                mix, value = setting
                controls["portrait"].append(
                    dict(
                        **bounds,
                        id=f"portrait-{start}-{kind}",
                        kind=kind,
                        action="fusion.portrait",
                        keys=keys,
                        width=round(median(q[3] for q in keys), 5),
                        height=round(median(q[4] for q in keys), 5),
                        mix=mix,
                        value=value,
                        reason="current_source",
                        depends_on=[move["id"]] if move else [],
                        expected="localized_edit",
                        on_failure="remove_portrait",
                    )
                )
    controls["track"] = {str(f): [v[:5] for v in rows[f]["faces"]] for f in frames(tm)}
    return controls
