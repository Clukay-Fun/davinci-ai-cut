"""Register a static 1080x1920 talking-head reference to a V2 cut, without retiming.

A normalized cue-progress comparison and an independently source-matched comparison
answer different questions. Neither is a lip-sync or a DRP frame-integrity check.
Coordinates use the display orientation, with origin top left.
"""

import argparse
import json
import math
import subprocess
from fractions import Fraction
from itertools import product
from pathlib import Path
from statistics import median

from davinci_ai_cut.edit_orchestrator.baseline import digest, fingerprint, load, require
from davinci_ai_cut.edit_orchestrator.plan import segments
from davinci_ai_cut.edit_orchestrator.verify import video_selector
from davinci_ai_cut.fcpxml_builder import TimelineMap

W, H = 1080, 1920
SMALL = W // 4, H // 4
IDENTITY = 1.0, 0.0, 0.0


def decode(media, frames, *, small=False):
    path, index = media
    frames = sorted(set(frames))
    require(frames and frames[0] >= 0, "缺少有效采样帧")
    runs = []
    for i in frames:
        if runs and runs[-1][1] + 1 == i:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    require(len(runs) <= 95, "采样区间过多")
    filters = ["select='" + "+".join(f"between(n,{i},{j})" for i, j in runs) + "'"]
    if small:
        filters.append("scale=270:480:flags=area")
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-i",
        str(path),
        "-map",
        video_selector(index),
        "-vf",
        ",".join(filters),
        "-pix_fmt",
        "gray" if small else "rgb24",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-",
    ]
    size = math.prod(SMALL) if small else W * H * 3
    with subprocess.Popen(args, stdout=subprocess.PIPE) as process:
        try:
            for i in frames:
                frame = process.stdout.read(size)
                require(len(frame) == size, f"{path.name} 第 {i} 帧缺失")
                yield i, frame
            require(not process.stdout.read(1) and process.wait() == 0, "解码帧数不符")
        finally:
            if process.poll() is None:
                process.terminate()


def edges(image, step):
    """Background landmarks on either side of the presenter, excluding text bands."""
    points = []
    for y in range(790, 1590, step):
        if 1070 <= y <= 1260:
            continue
        for x in range(80, 1000, step):
            if 310 <= x <= 900:
                continue
            i = W * y + x
            if (
                max(abs(image[i] - image[i + step // 2]), abs(image[i] - image[i + W * step // 2]))
                > 20
            ):
                points.append((x - W // 2, y - H // 2, image[i]))
    require(len(points) >= 80, "两侧固定背景特征不足")
    return points[:: max(1, len(points) // 400)]


def fit(template, target):
    """Fit scale about centre and output-space translation: target to template."""
    z, dx, dy = IDENTITY
    for ds, step, n, radius in [
        (0.02, 8, 9, 6),
        (0.005, 2, 4, 4),
        (0.002, 1, 3, 3),
        (0.0005, 0.25, 3, 3),
    ]:
        points = edges(template, 16 if step >= 2 else 4)

        def score(t, pts=points):
            k, x, y = t
            u = 1 / k
            v = H / 2 - y * u
            w = W / 2 - x * u
            # Limit influence of non-matching overlays and moving objects.
            return sum(
                min(50, abs(a - target[round(i * u + v) * W + round(j * u + w)])) for j, i, a in pts
            ) / len(pts)

        shifts = range(-radius, radius + 1)
        options = (
            (z + ds * i, dx + step * j, dy + step * k)
            for i, j, k in product(range(-n, n + 1), shifts, shifts)
            if z + ds * i >= 0.95 and abs(dx + step * j) <= 48 and abs(dy + step * k) <= 48
        )
        z, dx, dy = min(options, key=score)
    return dict(scale=round(z, 5), dx=dx, dy=dy, edge_error=round(score((z, dx, dy)), 3))


def transform(anchors):
    good = [a for a in anchors if a["edge_error"] < 31]
    require(len(good) >= 2, "固定背景不能可靠配准")
    t = tuple(median(a[key] for a in good) for key in ("scale", "dx", "dy"))
    require(
        sum(
            abs(a["scale"] - t[0]) < 0.005 and abs(a["dx"] - t[1]) < 2 and abs(a["dy"] - t[2]) < 2
            for a in good
        )
        >= 2,
        "画面构图不稳定",
    )
    return t


def points(box, t):
    """Bilinear samples at common pixel centres inside the detected face."""
    w, h = SMALL
    z, dx, dy = t
    x0, y0, x1, y1 = box
    require(0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1, "无效面框")
    for y in range(round(y0 * h), round(y1 * h), 2):
        for x in range(round(x0 * w), round(x1 * w), 2):
            a = (x + 0.5 - w / 2 - dx / 4) / z + w / 2 - 0.5
            b = (y + 0.5 - h / 2 - dy / 4) / z + h / 2 - 0.5
            require(0 <= a < w - 1 and 0 <= b < h - 1, "面框越界")
            i = int(b) * w + int(a)
            u, v = a - int(a), b - int(b)
            yield y * w + x, i, (1 - u) * (1 - v), u * (1 - v), (1 - u) * v, u * v


def normalize(values):
    if not values:
        return None
    mean = sum(values) / len(values)
    length = math.sqrt(max(0, math.sumprod(values, values) - mean * mean * len(values)))
    if length < 5 * math.sqrt(len(values)):
        return None
    return [(v - mean) / length for v in values]


def rank(template, frames):
    """Accept only distinct winners. Low texture, ties and weak peaks abstain."""
    scores = sorted((1 - math.sumprod(template, v), i) for i, v in frames.items() if v)
    if len(scores) < 2:
        return None
    (best, frame), (second, _) = scores[:2]
    if best > 0.02 or second - best < max(0.004, best * 0.4):
        return None
    return dict(frame=frame, error=round(best, 6), runner=round(second, 6))


def search(sample, ref, frames, transform):
    p = list(points(sample["box"], transform))
    w = SMALL[0]
    candidates = {}
    for i in sample["search"]:
        a = frames[i]
        candidates[i] = normalize(
            [a[j] * u + a[j + 1] * v + a[j + w] * r + a[j + w + 1] * s for _, j, u, v, r, s in p]
        )
    hits = {}
    for i in sample["reference"]:
        tpl = normalize([ref[i][j] for j, *_ in p])
        if tpl and (hit := rank(tpl, candidates)):
            hits[i] = hit
    return hits


def prepare(ref, plan, spans, rate):
    grid = [src + i - a for a, b, src in spans for i in range(a, b)]
    result = []
    for sample, op in zip(ref["caption_samples"], plan["operations"], strict=True):
        text = "".join(layer["text"] for layer in op["layers"])
        require(
            sample["cue_index"] == op["cue"]
            and "".join(sample["expected"].split()) == "".join(text.split()),
            "字幕顺序或正文不符",
        )
        a, b = [Fraction(sample[key]) * rate for key in ("start", "end")]
        start, end = op["start"], op["end"]
        require(0 <= start < end <= len(grid) and 0 <= a < b, "字幕区间异常")
        if len(sample["face_boxes"]) != 1:
            continue
        face = round(Fraction(sample["face_detection_time"]) * rate)
        # Look back up to 2/3 s within the same cue. A static tail may be
        # ambiguous even though an earlier word has a clear moving pose.
        reference = range(
            max(math.ceil(a), face - round(rate * Fraction(2, 3))),
            min(math.ceil(b), face + 4),
        )
        if not reference:
            continue
        progress = [
            min(math.ceil(b) - 1, round(a + (b - a) * Fraction(9, 10))),
            min(end - 1, round(start + (end - start) * Fraction(9, 10))),
        ]
        result.append(
            dict(
                cue=op["cue"],
                face_frame=face,
                box=sample["face_boxes"][0],
                reference=reference,
                progress=progress,
                start=start,
                end=end,
                complete=max(
                    layer["reveal"][-1][0] if layer["reveal"] else layer["start"]
                    for layer in op["layers"]
                ),
                search=range(max(0, start - 12), min(end + 12, len(grid))),
            )
        )
    return result, grid


def compare(media, samples, grid):
    picks = [samples[i] for i in (0, len(samples) // 2, -1)]
    indices = [s["progress"] for s in picks]
    anchors = [img[1::3] for _, img in decode(media["reference"], [i for i, _ in indices])]
    ref = dict(decode(media["reference"], [i for s in samples for i in s["reference"]], small=True))
    records = {}
    for role in ("source", "output"):

        def index(i, name=role):
            return grid[i] if name == "source" else i

        fits = [
            fit(a, b[1::3])
            for a, (_, b) in zip(
                anchors, decode(media[role], [index(i) for _, i in indices]), strict=True
            )
        ]
        t = transform(fits)
        ids = sorted({j for s in samples for j in s["search"]})
        frames = {
            i: f
            for i, (_, f) in zip(
                ids, decode(media[role], [index(j) for j in ids], small=True), strict=True
            )
        }
        for s in samples:
            s[role] = search(s, ref, frames, t)
        del frames
        records[role] = dict(anchors=fits, transform=t)
    return records


def matched(s):
    options = []
    for i, a in s["source"].items():
        b = s["output"].get(i)
        if b and a["frame"] == b["frame"] and s["start"] <= b["frame"] < s["end"]:
            priority = (
                b["frame"] >= s["complete"],
                -abs(i - s["progress"][0]),
                min(val["runner"] - val["error"] for val in (a, b)),
            )
            options.append((priority, i))
    return max(options)[1] if options else None


def zones(box, wall, suit):
    """Face-box-relative skin probes, not semantic masks. Inspect for occlusions."""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) * W / 2, (y0 + y1) * H / 2
    size = (x1 - x0) * W
    return {
        "wall": wall,
        "suit": suit,
        "forehead": (cx, cy - 0.58 * size),
        "left_cheek": (cx - 0.275 * size, cy + 0.045 * size),
        "right_cheek": (cx + 0.265 * size, cy + 0.06 * size),
    }


def measure(frame, rects, t):
    z, dx, dy = t
    result = {}
    for name, (x, y) in rects.items():
        a = round((x - W / 2 - dx) / z + W / 2)
        b = round((y - H / 2 - dy) / z + H / 2)
        d = round((9 if name.endswith("cheek") else 15) / z)
        require(d <= a <= W - d and d <= b <= H - d, "取样区域越界")
        rows = [frame[(i * W + a - d) * 3 : (i * W + a + d) * 3] for i in range(b - d, b + d)]
        data = b"".join(rows)
        # Local texture proxy only. Different crops/codecs can change it too.
        residual = [
            abs(r[i] - 2 * r[i + 3] + r[i + 6]) for r in rows for i in range(1, len(r) - 6, 3)
        ]
        result[name] = dict(
            x=a,
            y=b,
            side=d * 2,
            rgb=[median(data[i::3]) for i in range(3)],
            detail_g=round(sum(residual) / len(residual), 3),
        )
    return result


def picture(path, pair, filters):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-n",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "1080x1920",
            "-i",
            "-",
            "-vf",
            filters + ",tile=2x1:padding=4:color=gray",
            "-frames:v",
            "1",
            str(path),
        ],
        input=b"".join(pair),
        check=True,
    )


def results(media, samples, grid, fits, args):
    bycue = {}
    for s in samples:
        i = matched(s)
        if i is None:
            continue
        j = s["output"][i]["frame"]
        bycue[s["cue"]] = dict(
            reference=i,
            output=j,
            source=grid[j],
            face_frame=s["face_frame"],
            output_plan_complete=j >= s["complete"],
            matches=dict(source=s["source"][i] | dict(frame=grid[j]), output=s["output"][i]),
            probes=zones(s["box"], args.wall, args.suit),
            regions={},
        )
    require(bycue, "没有同句且可区分的同源画面，无法统计")
    images = {}
    for role in media:
        ids = {r[role]: n for n, r in bycue.items()}
        t = IDENTITY if role == "reference" else fits[role]["transform"]
        progress = {
            s["progress"][int(role == "output")]: s["cue"]
            for s in samples
            if s["cue"] in args.cues and role != "source"
        }
        for i, f in decode(media[role], ids.keys() | progress.keys()):
            if i in ids:
                row = bycue[ids[i]]
                row["regions"][role] = measure(f, row["probes"], t)
            if i in progress or ids.get(i) in args.cues and role != "source":
                images[role, i] = f
    stats = {}
    for name in next(iter(bycue.values()))["probes"]:
        stats[name] = {}
        for k in media:
            values = [r["regions"][k][name] for r in bycue.values()]
            errors = [
                abs(g - h)
                for r in bycue.values()
                for g, h in zip(
                    r["regions"]["reference"][name]["rgb"],
                    r["regions"][k][name]["rgb"],
                    strict=True,
                )
            ]
            stats[name][k] = dict(
                rgb=[median(v["rgb"][i] for v in values) for i in range(3)],
                detail_g=median(v["detail_g"] for v in values),
                paired_rgb_mae=round(sum(errors) / len(errors), 2),
            )
    for s in samples:
        n = s["cue"]
        if n not in args.cues:
            continue
        a, b = s["progress"]
        pair = images["reference", a], images["output", b]
        picture(args.output / f"progress-{n:02d}.png", pair, "scale=540:960:flags=area")
        if n in bycue:
            r = bycue[n]
            pair = images["reference", r["reference"]], images["output", r["output"]]
            picture(args.output / f"matched-{n:02d}.png", pair, "null")
            picture(
                args.output / f"face-{n:02d}.png",
                pair,
                "crop=540:600:270:450,scale=810:900:flags=lanczos",
            )
    return bycue, stats


def rate(media):
    path, index = media
    streams = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)]
        )
    )["streams"]
    (video,) = [
        s for s in streams if s["codec_type"] == "video" and (index is None or s["index"] == index)
    ]
    require(
        (video["width"], video["height"]) == (W, H)
        and video["avg_frame_rate"] == video["r_frame_rate"],
        "仅支持竖版 1080×1920 CFR 成片",
    )
    return Fraction(video["avg_frame_rate"]), int(video["nb_frames"])


def run(args):
    cut = args.cut
    ref = load(args.reference_review)
    src = ref["source"]
    plan_id = fingerprint(cut / "edit-plan.json")
    plan = load(cut / "edit-plan.json")
    bundle = load(cut / "inputs.json")
    hashes = load(cut / "fingerprints.json")
    require(plan["baseline"] == digest([bundle, hashes]), "任务身份不一致")
    tm = TimelineMap.from_dict(load(Path(bundle["timeline"]), identity=hashes["timeline"]))
    media = {
        "reference": (Path(src["video_path"]), src["video_stream_index"]),
        "output": (cut / "after.mp4", None),
        "source": (Path(bundle["video"]), tm.source["video_stream_index"]),
    }
    before = {k: fingerprint(p) for k, (p, _) in media.items()}
    require(
        before["reference"]["sha256"] == src["source_file_sha256"]
        and before["source"] == hashes["video"],
        "原片或参考样片身份变化",
    )
    review = cut / "video-review.json"
    if review.exists():
        require(
            before["output"]["sha256"] == load(review)["source"]["source_file_sha256"],
            "实际成片和审片记录不符",
        )
    fps, count = rate(media["reference"])
    spans = segments(tm)
    require(
        count == ref["analysis"]["frame_count"]
        and rate(media["output"]) == (tm.fps, spans[-1][1])
        and tm.fps == Fraction(plan["fps"]),
        "帧率或总帧数不符",
    )
    require(3 <= len(plan["operations"]) <= 48 and spans[-1][1] <= 3000, "仅用于短片抽样")
    samples, grid = prepare(ref, plan, spans, fps)
    require(len(samples) >= 3, "同句单人面框证据不足")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    fits = compare(media, samples, grid)
    bycue, stats = results(media, samples, grid, fits, args)
    require(
        before == {k: fingerprint(p) for k, (p, _) in media.items()}
        and plan_id == fingerprint(cut / "edit-plan.json"),
        "比较期间视频或计划发生变化",
    )
    report = dict(
        schema_version="1.0",
        media=before,
        plan=plan_id,
        fit_to_reference=fits,
        progress_90={s["cue"]: s["progress"] for s in samples},
        same_source=bycue,
        not_matched=[s["cue"] for s in plan["operations"] if s["cue"] not in bycue],
        region_medians=stats,
        limits="静态镜头。按同句 90% 与同源配准分别抽帧，未验证逐字进度、动态跟踪或音画同步。"
        "区域为手选坐标或面框估算。绿色二阶差分受编码、缩放与纹理影响。",
    )
    (args.output / "registration.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    print(f"同源同句 {len(bycue)}/{len(plan['operations'])}，未确认 {report['not_matched']}")
    print(json.dumps(dict(fits=fits, regions=stats), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-review", required=True, type=Path)
    parser.add_argument("--cut", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--wall", type=int, nargs=2, required=True, help="参考片墙面像素中心 x y")
    parser.add_argument("--suit", type=int, nargs=2, required=True, help="参考片西装像素中心 x y")
    parser.add_argument("--cues", type=int, nargs="*", default=[], help="另存对照 PNG 的字幕编号")
    run(parser.parse_args())
