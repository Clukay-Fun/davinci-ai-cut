"""Read-only verification against the local OCR grid. No rendered pixels enter a plan."""

import argparse
import subprocess
from fractions import Fraction
from pathlib import Path

from davinci_ai_cut.common.srt import Cue, parse_srt
from davinci_ai_cut.edit_orchestrator.baseline import fingerprint, load, require
from davinci_ai_cut.edit_orchestrator.store import publish
from davinci_ai_cut.edit_orchestrator.verify import video_selector
from davinci_ai_cut.reference_style import load_profile
from davinci_ai_cut.reference_style.cue_fit import measure, project


def crop(path, stream, moments):
    filt = "select='" + "+".join("eq(n," + str(i) + ")" for i in moments) + "',crop=1080:200:0:1068"
    data = subprocess.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(path),
            "-map",
            video_selector(stream),
            "-vf",
            filt,
            "-pix_fmt",
            "rgb24",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    step = 1080 * 200 * 3
    require(len(data) == len(moments) * step, "对照抽帧不足")
    return [data[i : i + step] for i in range(0, len(data), step)]


def sheet(images, out, zoom=1):
    vf = (
        "scale=iw*2:ih*2:flags=lanczos," if zoom == 2 else ""
    ) + f"tile=2x{len(images)}:padding=4:color=gray"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-n",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "1080x200",
            "-i",
            "-",
            "-vf",
            vf,
            "-frames:v",
            "1",
            str(out),
        ],
        input=b"".join(im for pair in images for im in pair),
        check=True,
    )


def check(cut, out, source_report, measured, srt, focus):
    dest = cut / "after.mp4"
    edit = cut / "edit-plan.json"
    plan = load(edit)
    baseline = load(source_report)
    source = Path(baseline["source"]["video_path"])
    refs = parse_srt(srt.read_text(encoding="utf-8-sig"))
    moments = baseline["caption_samples"]
    stream = baseline["source"]["video_stream_index"]
    before = [fingerprint(p) for p in (source, srt, dest, edit, measured)]
    decoded = cut / "video-review.json"
    samples = {}
    review_id = None
    if decoded.exists():
        review_id = fingerprint(decoded)
        review = load(decoded, identity=review_id)
        require(
            review["source"]["source_file_sha256"] == before[2]["sha256"]
            and review["source"]["video_stream_index"] == 0,
            "成片 OCR 与实际渲染不符",
        )
        samples = {r["cue_index"]: r for r in review["caption_samples"]}
        require(len(samples) == len(review["caption_samples"]), "成片 OCR 编号重复")
    require(before[0]["sha256"] == baseline["source"]["source_file_sha256"], "参考视频身份错误")
    load_profile(measured, identity=before[-1])
    profile = load(measured, identity=before[-1])
    require(
        profile["annotations"]["srt"] == before[1]
        and profile["annotations"]["video"] == before[0]
        and profile["evidence"]["review"] == fingerprint(source_report),
        "风格规范、参考片或报告不符",
    )
    require(
        0 < len(refs) <= 100
        and profile["measurements"]["width"] == 1080
        and profile["measurements"]["height"] == 1920,
        "限 1080×1920 短片",
    )
    require(not set(focus) - {ref.index for ref in refs}, "放大目标不存在")
    refacts = profile["measurements"]["cue_fit"]
    spec = project(refacts)
    target = []
    fps = Fraction(plan["fps"])
    for ref, op, s in zip(refs, plan["operations"], moments, strict=True):
        text = "".join(layer["text"] for layer in op["layers"])
        require(
            text == ref.text == s["expected"] and ref.index == op["cue"] == s["cue_index"],
            "错配的句子",
        )
        require(Fraction(s["start"]) == ref.start and Fraction(s["end"]) == ref.end, "样片时间错配")
        target.append(Cue(op["cue"], op["start"] / fps, op["end"] / fps, text))
    obs = measure(dest, 0, fps, moments, target)
    rows = []
    for fact, ref, expect, op, scan in zip(
        refacts["samples"], refs, spec["samples"], plan["operations"], obs["samples"], strict=True
    ):
        refgroups = expect["groups"]
        truth = [g["end"] for g in refgroups]
        rendered = scan["phrases"]
        by_end = {g["end"]: g for g in rendered}
        total = op["end"] - op["start"]
        renderedspan = None
        if rendered and rendered[-1]["end"] == len(ref.text):
            renderedspan = rendered[-1]["stop"] - rendered[-1]["first"]
        want = (
            [ref.text[: expect["line_break"]], ref.text[expect["line_break"] :]]
            if expect["line_break"]
            else [ref.text]
        )
        got = [layer["text"] for layer in op["layers"]]
        seen = samples.get(ref.index)
        observed = None
        if seen and seen["caption"] and op["start"] <= Fraction(seen["time"]) * fps < op["end"]:
            observed = seen["caption"]["text"].splitlines()
        estimated = [(total * g["progress"] + 5000) // 10000 for g in refgroups]
        errors = []
        raw_errors = []
        for j, n in enumerate(truth):
            start = truth[j - 1] if j else 0
            if (
                n in by_end
                and max((p["end"] for p in rendered if p["end"] < n), default=0) == start
            ):
                errors.append(by_end[n]["first"] - estimated[j])
                raw_start = Fraction(fact["phrases"][j]["first"], fact["stop"] - fact["first"])
                raw_errors.append(by_end[n]["first"] - round(total * raw_start))
        role = "exact" if truth and truth == list(by_end) else "unresolved"
        target_hold = op["end"] - max(
            layer["reveal"][-1][0] if layer["reveal"] else layer["start"] for layer in op["layers"]
        )
        moments75 = [
            a + round(0.75 * (b - a))
            for a, b in [(fact["first"], fact["stop"]), (op["start"], op["end"])]
        ]
        reference_hold = (
            fact["phrases"][-1]["stop"] - fact["phrases"][-1]["first"] if fact["phrases"] else None
        )
        rows.append(
            dict(
                cue=ref.index,
                ref_lines=want,
                native_lines=got,
                layout=want == got,
                decoded_lines=observed,
                decoded_exact=observed == want,
                groups_expected=truth,
                observed_peaks=rendered,
                grouping=role,
                offsets=errors,
                offsets_vs_raw=raw_errors,
                reference_yellow_run=reference_hold,
                planned_full=target_hold,
                decoded_yellow_run=renderedspan,
                frames75=moments75,
            )
        )
        print(
            ref.index,
            role,
            errors,
            "hold",
            reference_hold,
            target_hold,
            renderedspan,
            "pair",
            moments75,
        )
    summary = {
        "exact_plan_rows": sum(r["layout"] for r in rows),
        "decoded_ocr_samples": sum(r["decoded_lines"] is not None for r in rows),
        "decoded_exact_rows": sum(r["decoded_exact"] for r in rows),
        "observed_group_sequences": sum(r["grouping"] == "exact" for r in rows),
        "expected_groups": sum(len(r["groups_expected"]) for r in rows),
        "observed_groups": sum(len(r["offsets"]) for r in rows),
        "max_abs_offset_frames": max(
            (abs(delta) for r in rows for delta in r["offsets"]), default=None
        ),
        "matches_cue_fit": plan["style"].get("cue_fit") == spec,
        "matches_profile_identity": plan["intent"]["art"].get("profile_sha256")
        == before[-1]["sha256"],
        "max_abs_raw_offset_frames": max(
            (abs(delta) for r in rows for delta in r["offsets_vs_raw"]), default=None
        ),
    }
    print(summary)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    left = crop(source, stream, [r["frames75"][0] for r in rows])
    right = crop(dest, 0, [r["frames75"][1] for r in rows])
    pairs = list(zip(left, right, strict=True))
    sheet(pairs, out / "字幕同进度75.png")
    if focus:
        sheet(
            [pair for pair, r in zip(pairs, rows, strict=True) if r["cue"] in focus],
            out / "字幕放大75.png",
            zoom=2,
        )
    require(
        before == [fingerprint(p) for p in (source, srt, dest, edit, measured)], "读取期间视频变化"
    )
    require(not review_id or fingerprint(decoded) == review_id, "读取期间成片报告变化")
    publish(
        out / "decoded-phrases.json",
        dict(
            identities=dict(
                zip(
                    ["reference", "script", "render", "plan", "style_profile"],
                    before,
                    strict=True,
                )
            ),
            summary=summary,
            output_review=review_id,
            comparisons=rows,
            enlarged=sorted(set(focus)),
            method="参考 OCR 字格投影至新片，同阈值逐帧测黄字同时显现区间，"
            "按原句字符序号匹配组边界。"
            "offsets 对照计划值（首组从句首起），offsets_vs_raw 对照原始黄核按当期句长的换算。"
            "两版 yellow_run 各为句末组可检出的最长连续黄核时长，白闪或渐变会缩短该数。"
            "字格不是独立识字，字幕完整、断行和阴影等仍需看同句实帧或独立 OCR。"
            "75% 按两份句框分别计，左参考右新版，按句号升序。",
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cut", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--reference-report",
        type=Path,
        required=True,
    )
    parser.add_argument("--style-profile", type=Path, required=True)
    parser.add_argument("--srt", type=Path, required=True)
    parser.add_argument("--cues", type=int, nargs="*", default=[])
    args = parser.parse_args()
    check(args.cut, args.output, args.reference_report, args.style_profile, args.srt, args.cues)
