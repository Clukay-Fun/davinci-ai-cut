"""Read-only projection of verified delivery records. No paths from model text."""

import re
from fractions import Fraction
from pathlib import Path

from davinci_ai_cut.edit_orchestrator.baseline import digest, fingerprint, load, require
from davinci_ai_cut.edit_orchestrator.handoff import listening_points
from davinci_ai_cut.edit_orchestrator.store import current
from davinci_ai_cut.fcpxml_builder import TimelineMap


def checked(path, identity=None):
    require(path.resolve() == path and path.is_file(), f"不可用的本地证据 {path.name}")
    if identity is not None:
        require(fingerprint(path) == identity, f"证据指纹不符 {path.name}")
    return path


def read(file):
    return load(checked(file))


def movie(path, identity, label, kind, **details):
    return dict(
        url=checked(path, identity).as_uri(),
        sha=identity["sha256"],
        label=label,
        kind=kind,
        **details,
    )


def trace(root, index, relative):
    path = root / relative
    matches = [row["sha256"] for row in index["model_calls"] if row["evidence"] == relative]
    require(len(matches) == 1, "缺少唯一模型证据")
    expected = matches[0]
    return load(checked(path), identity=dict(sha256=expected, size=path.stat().st_size))[
        "response"
    ]["result"]


def rendition(root, name, index):
    require(re.fullmatch(r"cut-(safe|\d+)-\d+", name), "版本名称无效")
    folder = root / name
    checked(folder / "edit-plan.json")
    state = current(folder)
    plan = read(folder / "edit-plan.json")
    op = index["operations"][name]
    require(
        state["phase"] == op["phase"] == "done"
        and state["status"] == op["status"] == "verified"
        and op["project"] == state["project"]
        and op["receipts"]["after"]["render"] == "Complete"
        and state["plan"] == digest(plan)
        and state["proof"]["frames"] == index["verification"]["frames"]
        and state["proof"]["audio"] == index["verification"]["audio"],
        "版本无有效渲染证据",
    )
    report = read(folder / "review.json")
    scan = read(folder / "video-review.json")
    require(
        scan["source"]["source_file_sha256"] == state["artifacts"]["after"]["sha256"],
        "成片检查对象不符",
    )
    return folder, state, plan, report


def record_list(plan):
    rows = []
    groups = {
        "operations": "字幕",
        "moves": "构图",
        "colors": "调色",
        "portrait": "人像",
        "cards": "图卡",
        "motion": "动效",
        "sound": "混音",
        "headlines": "主题",
    }
    for key, label in groups.items():
        items = plan.get(key, [])
        if key == "sound":
            items = (items or {}).get("layers", [])
        for item in items:
            lines = item.get("layers", item.get("lines", []))
            text = ("" if key == "operations" else " / ").join(v["text"] for v in lines)
            title = text or item.get("text") or item.get("kind") or item.get("id", label)
            detail = {
                k: item[k]
                for k in (
                    "track",
                    "gain_db",
                    "duck_db",
                    "fade_frames",
                    "keys",
                    "slope",
                    "offset",
                    "power",
                    "strength",
                    "ink",
                    "font",
                    "face",
                )
                if k in item
            }
            if key == "operations":
                detail.update(font=plan["style"]["font"], face=plan["style"]["face"])
            rows.append(
                dict(
                    group=label,
                    title=title,
                    start=item.get("start", 0),
                    end=item.get("end"),
                    reason=item.get("reason", ""),
                    detail=detail,
                )
            )
    return rows


def layout(folder, cut, index):
    binding = read(folder / "import-intent.json")
    proof = read(folder / "verified.json")
    intent = read(folder / "visual-intent.json")
    operator = read(folder / "operator.json")
    require(
        binding["source"] == str(cut)
        and binding["mode"] == "visual"
        and binding["plan"] == index["version"]
        and binding["archive"] == index["backups"]["backup"]
        and binding["old"] == index["identity"] == proof["original"] != proof["project"]
        and intent["project"] == proof["project"]
        and intent["version"] == proof["version"]
        and all(proof[k] == index["verification"][k] for k in ("frames", "audio"))
        and operator["preview_hashes"]
        == dict(original=index["backups"]["after"], copy=proof["render"]),
        "修改副本与交付物不匹配",
    )
    changes = []
    for key, label in (("title", "图卡"), ("push", "构图")):
        start, end = proof[key + "_range"]
        changes.append(
            dict(
                group=label,
                start=start,
                end=end,
                title="修改副本 · " + label,
                detail=operator["plan"],
                reason="另名工程保存、重开及重渲染对照",
            )
        )
    return movie(
        folder / "layout-check.mp4",
        proof["render"],
        "修改副本",
        "copy",
        version=proof["version"],
        events=changes,
        proof=(folder / "verified.json").as_uri(),
    )


def collect(root, result, comparison=None):
    index = read(root / "execution.json")
    admitted = read(root / "admitted.json")
    hashes = index["source"]
    cut, state, plan, review = rendition(root, result["cut"], index)
    require(
        hashes == admitted["hashes"]
        and state["project"] == index["project"] == result["project"]
        and state["plan"] == result["plan"] == index["version"]
        and state["artifacts"] == result["artifacts"] == index["backups"]
        and state["proof"] == index["verification"] == result["proof"]
        and result["review"] == review
        and result["revision_history"] == index["iterations"],
        "交付、工程与执行记录冲突",
    )
    bundle = admitted["bundle"]
    require(state["baseline"] == digest([bundle, hashes]), "剪辑基准与输入清单冲突")
    tm = TimelineMap.from_dict(load(Path(bundle["timeline"]), identity=hashes["timeline"]))
    frames = result["proof"]["frames"]
    mapping = listening_points(tm, frames, [])["listening_map"]
    require(mapping == index.get("listening_map", mapping), "剪口索引冲突")
    ranges = [
        [float(s.timeline_start), float(s.timeline_end), float(s.source_start), float(s.source_end)]
        for s in tm.kept_segments
    ]
    media = cut / "media" / Path(bundle["video"]).name
    assets = result["artifacts"]
    require(
        dict(relative=str(media.relative_to(cut)), **hashes["video"]) in index["media"]
        and media.suffix.lower() in {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm"},
        "原片身份不符",
    )
    require(
        result["original"] == str(cut / "after.mp4")
        and result["drp"] == str(cut / "backup.drp")
        and result["media"] == str(cut / "media"),
        "交付路径冲突",
    )
    movies = [
        movie(cut / "after.mp4", assets["after"], "精剪 · 纯口播", "final"),
        movie(cut / "before.mp4", assets["before"], "基础粗剪", "rough"),
        movie(media, hashes["video"], "原片回查", "source"),
    ]
    if result["mixed"]:
        require(
            result["mixed"] == str(cut / "mixed.mp4") and plan["sound"]["mode"] == "licensed",
            "混音预览未经核实",
        )
        movies.insert(1, movie(cut / "mixed.mp4", assets["mixed"], "精剪 · 混音", "mix"))
    if comparison:
        movies.append(layout(comparison, cut, index))
    seen = {cut.name}
    history = []
    for row in index["iterations"]:
        change = dict(row)
        for name in (row.get("previous"), row.get("cut")):
            if not name or name in seen:
                continue
            other, old, prior, opinion = rendition(root, name, index)
            require(old["baseline"] == state["baseline"], "历史版剪辑基准冲突")
            movies.append(
                movie(
                    other / "after.mp4",
                    old["artifacts"]["after"],
                    "历史 · " + name + ("（已回退）" if name == row.get("cut") else ""),
                    "history",
                    version=old["plan"],
                    events=record_list(prior),
                    review=opinion["observation"],
                )
            )
            seen.add(name)
        if row["action"] == "keep" and not row.get("reason"):
            change["reason"] = trace(root, index, cut.name + "/revision.json")["reason"]
        history.append(change)
    attempt = read(root / "selection.json")["attempt"]
    require(type(attempt) is int and 0 <= attempt < 3, "导演记录无效")
    director = trace(root, index, f"director-{attempt}.json")
    art = plan.get("intent", {}).get("art")
    if art:
        choice = read(root / "selection.json")["design_attempt"]
        require(type(choice) is int and 0 <= choice < 3, "全片设计记录无效")
        require(trace(root, index, f"director-design-{choice}.json") == art, "全片设计不符")
    if plan.get("headlines"):
        path = cut / "theme-alpha.mov"
        require(dict(relative=path.name, **fingerprint(path)) in index["media"], "透明载体缺失")
    links = {
        "原生工程 · DRP": checked(cut / "backup.drp", assets["backup"]).as_uri(),
        "素材目录": media.parent.as_uri() + "/",
        "交付清单": (root / "delivery.json").as_uri(),
        "执行证据": (root / "execution.json").as_uri(),
        "剪辑计划": (cut / "edit-plan.json").as_uri(),
        "独立审片": (cut / "review.json").as_uri(),
        "自动检查": (cut / "video-review.json").as_uri(),
    }
    if plan.get("headlines"):
        links["标题透明载体"] = (cut / "theme-alpha.mov").as_uri()
    issues = [
        dict(start=float(Fraction(i["start"])), title=i["kind"], reason=i.get("limitation", ""))
        for i in index["issues"]
    ]
    return dict(
        job=index["job"],
        project=result["project"],
        cut=cut.name,
        version=index["version"],
        source=hashes["video"]["sha256"],
        timeline=hashes["timeline"]["sha256"],
        fps=float(tm.fps),
        frames=frames,
        ranges=ranges,
        movies=movies,
        links=links,
        events=record_list(plan),
        history=history,
        degraded=result["degraded"],
        warnings=result["warnings"],
        review={
            k: review[k]
            for k in ("observation", "unseen", "findings", "coverage", "verdict", "frames")
        },
        director={k: director[k] for k in ("purpose", "omissions")},
        design=art,
        aesthetics=review.get("aesthetics"),
        issues=issues,
        pending=result["pending"],
        script=result["script_origin"],
        interventions=index["operations"][cut.name]["interventions"],
    )


def candidate(other, data):
    candidate = collect(other, read(other / "delivery.json"))
    require(
        all(candidate[k] == data[k] for k in ("source", "timeline", "frames", "fps", "ranges"))
        and candidate["job"] != data["job"],
        "独立候选须使用同一原片及时间映射",
    )
    return dict(
        candidate["movies"][0],
        kind="candidate",
        label="候选 · " + other.name,
        version=candidate["version"],
        events=candidate["events"],
        proof=candidate["links"]["交付清单"],
        review=candidate["review"]["observation"],
        director=candidate["director"],
        design=candidate["design"],
        aesthetics=candidate["aesthetics"],
        links=candidate["links"],
        job=candidate["job"],
    )
