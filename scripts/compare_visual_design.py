"""Compare two independent delivered renders against a baseline, on identical frames."""

import argparse
from pathlib import Path

from davinci_ai_cut.edit_orchestrator.baseline import load, require
from davinci_ai_cut.edit_orchestrator.director import spread
from davinci_ai_cut.edit_orchestrator.model import Sample, ask, fields, string
from davinci_ai_cut.review_center.evidence import collect

BRIEF = """盲评三张同时间轴的逐帧样本表，按顺序为历史基线、候选 A、候选 B。
不假设新版本必然更好。依据文案和实际画面判断主题准确性、内容重复、手机字阶与留白、
字体和色彩、图卡带来的理解增量、模板感及镜头连续感。明确指出各版优缺点及帧号。
从 A 和 B 选择实际更适合本期观众的版本。若两者均有误导或严重缺陷可选 neither。
给出选择依据和未覆盖项。未提供声音或连续视频，不替用户验收。"""
CONTRACT = fields(
    baseline=string(),
    candidate_a=string(),
    candidate_b=string(),
    choice=string("A|B|neither"),
    reason=string(),
    limitations=string(),
)


def compare(roots, output):
    jobs = [load(root / "delivery.json") for root in roots]
    verified = [collect(root, job) for root, job in zip(roots, jobs, strict=True)]
    first = verified[0]
    require(
        len(set(d["job"] for d in verified)) == 3
        and len({d["movies"][0]["sha"] for d in verified}) == 3,
        "需要独立任务与不同成片",
    )
    for d, job in zip(verified[1:], jobs[1:], strict=True):
        require(
            all(d[k] == first[k] for k in ("source", "timeline", "frames", "fps", "ranges"))
            and jobs[0]["proof"]["audio"] == job["proof"]["audio"],
            "原片、剪口或原声不同，不作同点对照",
        )

    def copy(d):
        return [
            (row["start"], row["end"], row["title"])
            for row in d["events"]
            if row["group"] == "字幕"
        ]

    cues = copy(first)
    require(cues and all(copy(d) == cues for d in verified[1:]), "字幕内容或时间改变")
    stop = first["frames"]
    positions = {0, stop - 1}
    for d in verified:
        positions.update(
            (row["start"] + row["end"]) // 2
            for row in d["events"]
            if row["group"] in ("图卡", "字幕", "构图", "主题")
        )
    frames = spread(positions, min(15, stop // 12))
    require(len(frames) > 2, "画面过短")
    samples = [
        Sample(root / job["cut"] / "after.mp4", frames, job["artifacts"]["after"])
        for root, job in zip(roots, jobs, strict=True)
    ]
    return ask(
        output,
        "review",
        BRIEF,
        dict(frames=frames, cues=[list(v) for v in cues]),
        CONTRACT,
        samples,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jobs", nargs=3, type=Path, metavar="JOB")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-model", action="store_true", required=True)
    options = parser.parse_args()
    require(options.output.suffix == ".json" and not options.output.exists(), "需要独立的新 JSON")
    print(compare([p.absolute() for p in options.jobs], options.output.absolute()))
