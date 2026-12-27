"""Reproducible local review index. Keep file paths and all media on this machine."""

from pathlib import Path

from davinci_ai_cut.common.time_math import format_fraction

from .baseline import canonical, fingerprint, load, require
from .store import current, publish


def listening_points(tm, frames, cues):
    """Pair every join with both source positions. PCM length cannot certify the last word."""
    require(type(frames) is int and frames > 0, "缺少已解码帧数")
    end = frames / tm.fps
    remainder = tm.edited_duration - end
    require(0 <= remainder < 1 / tm.fps, "成片画面与映射尾端相差至少一帧或超出映射")
    positions = {0, round(1000 * (frames - 1) / tm.fps)}
    positions.update(c["start_ms"] for c in cues if any(ch.isdigit() for ch in c["script"]))
    if cues:
        positions.add(cues[-1]["start_ms"])
    joins = []
    for left, right in zip(tm.kept_segments[:-1], tm.kept_segments[1:], strict=True):
        point = right.timeline_start
        require(left.timeline_end == point and point < end, "剪口与成片不一致")
        positions.add(round(1000 * point))
        joins.append(
            dict(
                frame=int(point * tm.fps),
                timeline=format_fraction(point),
                source_before_end=format_fraction(left.source_end),
                source_after_start=format_fraction(right.source_start),
            )
        )
    return dict(
        listen_at_ms=sorted(positions),
        listening_map=dict(
            joins=joins,
            fps=format_fraction(tm.fps),
            picture_end=format_fraction(end),
            mapped_end=format_fraction(tm.edited_duration),
            partial_tail=format_fraction(remainder),
            source_end=format_fraction(tm.kept_segments[-1].source_end),
            status="pending",
        ),
    )


def execution_index(root, result, tm):
    folder = root / result["cut"]
    state = current(folder)
    plan = load(folder / "edit-plan.json")
    if plan.get("headlines"):
        from .headline import verify_carrier

        verify_carrier(folder, plan)
    assets = [
        *sorted((folder / "media").iterdir()),
        *sorted(folder.glob("art-*.png")),
        *sorted(folder.glob("theme-alpha.mov")),
        *sorted(folder.glob("sound*-local.wav")),
    ]
    if plan.get("sound"):
        from davinci_ai_cut.audio_mix.stage import verify_assets

        audio = verify_assets(folder, state)
        require(
            set(audio["files"]) == {p.name for p in folder.glob("sound*-local.wav")},
            "交付分轨文件不完整",
        )
    records = sorted(root.glob("event-??????.json"))
    events = [load(p) for p in records]
    admitted = load(root / "admitted.json")
    alignment = admitted["bundle"]["alignment"]
    if "caption_source" in plan.get("intent", {}).get("protocol", {}):
        from .protocol import expected_cues

        cues = expected_cues(load(root / "requirements.json"), plan)
    else:
        cues = load(Path(alignment))["cues"]
    video = load(folder / "video-review.json")
    require(
        video["source"]["source_file_sha256"] == state["artifacts"]["after"]["sha256"],
        "检查版本与最终画面不符",
    )
    return dict(
        job=events[0]["job"],
        **({"style_profile": result["style_profile"]} if "style_profile" in result else {}),
        started=events[0]["started"],
        project=state["project"],
        version=state["plan"],
        timeline=state["receipts"]["backup"]["timeline"],
        editor_timeline="Preview",
        font=plan["style"]["font"],
        face=plan["style"]["face"],
        media=[dict(relative=str(p.relative_to(folder)), **fingerprint(p)) for p in assets],
        source=admitted["hashes"],
        identity=state["receipts"]["bind"]["project"],
        backups=state["artifacts"],
        verification=state["proof"],
        model_calls=[
            dict(evidence=str(p.relative_to(root)), sha256=fingerprint(p)["sha256"])
            for pattern in ("director-*.json", "cut-*/critic-*.json", "cut-*/revision.json")
            for p in sorted(root.glob(pattern))
        ],
        iterations=result["revision_history"],
        operations={
            p.name: dict(
                project=s["project"],
                phase=s["phase"],
                status=s["status"],
                interventions=s["interventions"],
                attempt=s["attempt"],
                receipts={
                    k: {
                        field: r[field]
                        for field in ("request", "timeline", "job", "render")
                        if field in r
                    }
                    for k, r in s["receipts"].items()
                },
            )
            for p in sorted(root.glob("cut-*-*"))
            if (s := current(p))
        },
        waits=[
            dict(at=e["at"], reason=e.get("reason", e["state"]))
            for e in events
            if e["state"] in ("waiting", "worker_interrupted", "isolated", "degraded")
        ],
        missing_audio_review=True,
        **listening_points(tm, state["proof"]["frames"], cues),
        coverage=video["checks"],
        issues=video["issues"],
        review_samples=result["review"]["frames"],
        missing_acceptance=["用户听审", "关闭发起聊天的独立验收", "成片可用性"],
    )


def audit(root, result, tm):
    index = execution_index(root, result, tm)
    dest = root / "execution.json"
    if not dest.exists():
        publish(dest, index)
    require(not dest.is_symlink(), "执行证据不能是链接")
    saved = load(dest)
    if "waits" in index:
        # A supervisor restart may append wait events after the immutable snapshot.
        index = index | dict(waits=index["waits"][: len(saved["waits"])])
    require(canonical(saved) == canonical(index), "执行证据不符")
    return dest


def deliver_profile(root, identity):
    """Keep the exact local specification with the cut. Never replace an existing report."""
    from .baseline import verified_bytes
    from .store import publish_text

    profile = root / "style-profile.json"
    if not profile.exists() and not profile.is_symlink():
        binding = load(root / "job.json")["style_profile"]
        require(binding["identity"] == identity, "样片规范与任务不符")
        data = verified_bytes(Path(binding["path"]), identity)
        publish_text(profile, data.decode("utf-8"))
    verified_bytes(profile, identity)
    return profile.name


def brief_text(root, result):
    """Prepare the summary without publishing a delivery entry before the last check."""

    folder = result["cut"]
    index = load(root / "execution.json")
    require(index["version"] == result["plan"], "交付摘要与执行版本不符")
    lines = [
        f"精剪交付 · {result['plan'][:12]}",
        f"纯口播　{folder}/after.mp4",
        f"混音版　{folder}/mixed.mp4" if result["mixed"] else "混音版　未生成",
        f"原生工程　{folder}/backup.drp　打开 Preview 时间线",
        f"请保留 {folder} 目录及以下关联文件",
        *[f"  {m['relative']}" for m in index["media"]],
        "",
        f"画面 {result['proof']['frames']} 帧，自动检查提示 {len(index['issues'])} 项，"
        f"降级或省略 {len(result['degraded'])} 项。",
        f"独立审片建议 {result['review']['verdict']}，详见 {folder}/review.json。",
        "待人工复核　" + "、".join(result["pending"]),
    ]
    if "quality" in result:
        lines.append(f"交付门禁已核对，{result['quality']['warnings']} 项提醒见 quality.json。")
    if "style_profile" in result:
        require(index["style_profile"] == result["style_profile"], "样片规范摘要冲突")
        profile = deliver_profile(root, result["style_profile"])
        lines.insert(1, f"样片规范　{profile}　SHA-256 {index['style_profile']['sha256']}")
        lines.append(
            "AI 对成片抽帧与参考参数的意见（仅供复核）　"
            + result["review"]["verification"]["fidelity"]
        )
        lines.append("抽帧差异　" + result["review"]["verification"]["differences"])
        lines.append("未验范围　" + result["review"]["unseen"])
    return "\n".join(lines) + "\n"


def write_brief(root, result, *, prepared=None):
    from .store import publish_text

    text = brief_text(root, result) if prepared is None else prepared
    dest = root / "delivery.txt"
    if not dest.exists() and not dest.is_symlink():
        publish_text(dest, text)
    require(not dest.is_symlink() and dest.read_bytes() == text.encode(), "交付摘要冲突")
    return dest
