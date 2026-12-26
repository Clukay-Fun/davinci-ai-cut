"""Reproducible local review index. Keep file paths and all media on this machine."""

from pathlib import Path

from .baseline import fingerprint, load, require
from .store import current, publish


def audit(root, result):
    folder = root / result["cut"]
    state = current(folder)
    plan = load(folder / "edit-plan.json")
    assets = [
        *sorted((folder / "media").iterdir()),
        *sorted(folder.glob("art-*.png")),
        *sorted(folder.glob("sound*-local.wav")),
    ]
    records = sorted(root.glob("event-??????.json"))
    events = [load(p) for p in records]
    admitted = load(root / "admitted.json")
    alignment = admitted["bundle"]["alignment"]
    cues = load(Path(alignment))["cues"]
    video = load(folder / "video-review.json")
    require(
        video["source"]["source_file_sha256"] == state["artifacts"]["after"]["sha256"],
        "检查版本与最终画面不符",
    )
    index = dict(
        job=events[0]["job"],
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
        listen_at_ms=sorted(
            {
                0,
                *[c["start_ms"] for c in cues if any(ch.isdigit() for ch in c["script"])],
                cues[-1]["start_ms"],
            }
        ),
        coverage=video["checks"],
        issues=video["issues"],
        review_samples=result["review"]["frames"],
        missing_acceptance=["用户听审", "关闭发起聊天的独立验收", "成片可用性"],
    )
    dest = root / "execution.json"
    if not dest.exists():
        publish(dest, index)
    saved = load(dest)
    require(
        saved["version"] == index["version"]
        and saved["media"] == index["media"]
        and saved["job"] == index["job"],
        "执行证据不符",
    )
    return dest
