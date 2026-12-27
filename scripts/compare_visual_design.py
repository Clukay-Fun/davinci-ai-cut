"""Compare three verified deliveries using only their captions and matching sampled frames."""

import argparse
import re
from pathlib import Path

from davinci_ai_cut.edit_orchestrator.baseline import digest, fingerprint, load, require
from davinci_ai_cut.edit_orchestrator.director import spread
from davinci_ai_cut.edit_orchestrator.handoff import listening_points
from davinci_ai_cut.edit_orchestrator.model import Sample, ask, fields, string
from davinci_ai_cut.edit_orchestrator.store import current
from davinci_ai_cut.edit_orchestrator.worker import status
from davinci_ai_cut.fcpxml_builder import TimelineMap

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


def read(path):
    require(path.resolve() == path and path.is_file(), f"缺少可信证据 {path.name}")
    return load(path)


def verified_delivery(root):
    """Read a completed task without restaging media or replaying historical decisions."""
    event = status(root)
    result = read(root / "delivery.json")
    index = read(root / "execution.json")
    name = result["cut"]
    require(
        event["state"] == "delivered"
        and event["job"] == index["job"]
        and event["cut"] == name
        and re.fullmatch(r"cut-(safe|\d+)-\d+", name),
        "需提供已交付的独立任务",
    )
    cut = root / name
    state = current(cut)
    plan = read(cut / "edit-plan.json")
    op = index["operations"][name]
    assets = state["artifacts"]
    proof = state["proof"]
    require(
        state["phase"] == op["phase"] == "done"
        and state["status"] == op["status"] == "verified"
        and op["project"] == state["project"] == index["project"] == result["project"]
        and op["receipts"]["after"]["render"] == "Complete"
        and state["plan"] == digest(plan) == result["plan"] == index["version"]
        and assets == result["artifacts"] == index["backups"]
        and proof == index["verification"] == result["proof"]
        and result["review"] == read(cut / "review.json")
        and result["revision_history"] == index["iterations"]
        and read(cut / "video-review.json")["source"]["source_file_sha256"]
        == assets["after"]["sha256"],
        "成片与执行证据冲突",
    )
    admitted = read(root / "admitted.json")
    bundle, hashes = admitted["bundle"], admitted["hashes"]
    require(
        hashes == index["source"] and state["baseline"] == digest([bundle, hashes]),
        "剪辑基准与准入记录冲突",
    )
    tm = TimelineMap.from_dict(load(Path(bundle["timeline"]), identity=hashes["timeline"]))
    stop = proof["frames"]
    mapping = listening_points(tm, stop, [])["listening_map"]
    require(mapping == index.get("listening_map", mapping), "剪口索引冲突")
    media = cut / "media" / Path(bundle["video"]).name
    require(
        media.resolve() == media
        and dict(relative=str(media.relative_to(cut)), **hashes["video"]) in index["media"]
        and fingerprint(media) == hashes["video"],
        "原片身份不符",
    )
    for key, filename in (("original", "after.mp4"), ("drp", "backup.drp"), ("media", "media")):
        require(result[key] == str(cut / filename), "交付路径冲突")
    for key, filename in (
        ("after", "after.mp4"),
        ("before", "before.mp4"),
        ("backup", "backup.drp"),
    ):
        require(fingerprint(cut / filename) == assets[key], f"交付文件变化 {filename}")
    if plan.get("headlines"):
        carrier = fingerprint(cut / "theme-alpha.mov")
        require(dict(relative="theme-alpha.mov", **carrier) in index["media"], "透明载体变化")
    cues = [
        [row["start"], row["end"], "".join(layer["text"] for layer in row["layers"])]
        for row in plan["operations"]
    ]
    positions = {
        (row["start"] + row["end"]) // 2
        for group in ("operations", "cards", "moves", "headlines")
        for row in plan.get(group, [])
    }
    return dict(
        job=index["job"],
        path=cut / "after.mp4",
        source=assets["after"],
        timing=(hashes["video"], hashes["timeline"], stop, mapping, proof["audio"]),
        frames=stop,
        cues=cues,
        positions=positions,
    )


def compare(roots, output, *, pin_frames=()):
    versions = [verified_delivery(root) for root in roots]
    first = versions[0]
    require(
        len(versions) == len({d["job"] for d in versions}) == 3
        and len({d["source"]["sha256"] for d in versions}) == 3,
        "需要独立任务与不同成片",
    )
    require(
        all(d["timing"] == first["timing"] for d in versions[1:]),
        "原片、剪口或原声不同，不作同点对照",
    )
    cues = first["cues"]
    require(cues and all(d["cues"] == cues for d in versions[1:]), "字幕内容或时间改变")
    stop = first["frames"]
    limit = min(15, stop // 12)
    positions = {0, stop - 1}.union(*(d["positions"] for d in versions))
    pins = set(pin_frames)
    if pins:
        pins.update((0, stop - 1))
    require(
        len(pins) <= limit and all(type(f) is int and 0 <= f < stop for f in pins),
        "定点帧超出范围或抽样上限",
    )
    frames = sorted(pins.union(spread(positions - pins, limit - len(pins))))
    require(len(frames) > 2, "画面过短")
    samples = [Sample(d["path"], frames, d["source"]) for d in versions]
    return ask(output, "review", BRIEF, dict(frames=frames, cues=cues), CONTRACT, samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jobs", nargs=3, type=Path, metavar="JOB")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-model", action="store_true", required=True)
    parser.add_argument(
        "--pin-frame", type=int, action="append", default=[], help="必查剪后帧，可重复"
    )
    options = parser.parse_args()
    require(options.output.suffix == ".json" and not options.output.exists(), "需要独立的新 JSON")
    roots = [p.absolute() for p in options.jobs]
    print(compare(roots, options.output.absolute(), pin_frames=options.pin_frame))
