"""Offline blind comparison consumes verified production records only."""

import importlib.util
from pathlib import Path

import pytest

from davinci_ai_cut.edit_orchestrator import worker
from davinci_ai_cut.edit_orchestrator.baseline import admit, digest, fingerprint, stage
from davinci_ai_cut.edit_orchestrator.store import publish
from test_edit_orchestrator import bundle as bundle


@pytest.fixture
def helper():
    path = Path(__file__).resolve().parents[1] / "scripts" / "compare_visual_design.py"
    spec = importlib.util.spec_from_file_location("compare_visual_design", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_read_only_delivery_identity_and_replaced_render(tmp_path, bundle, helper):
    hashes, tm = admit(bundle)
    root = tmp_path / "delivered"
    worker.initialize(root, {})
    cut = root / "cut-0-0"
    cut.mkdir(mode=0o700)
    staged = stage(cut, bundle, hashes)
    publish(root / "admitted.json", dict(bundle=bundle, hashes=hashes))
    plan = dict(operations=[dict(start=1, end=6, layers=[dict(text="甲")])])
    publish(cut / "edit-plan.json", plan)
    assets = {}
    for key, extension in (("after", "mp4"), ("before", "mp4"), ("backup", "drp")):
        file = cut / f"{key}.{extension}"
        file.write_bytes(key.encode())
        assets[key] = fingerprint(file)
    publish(cut / "review.json", {})
    publish(
        cut / "video-review.json", dict(source=dict(source_file_sha256=assets["after"]["sha256"]))
    )
    proof = dict(frames=int(tm.edited_duration * tm.fps), audio={"sha256": "pcm"})
    op = dict(
        project="project",
        phase="done",
        status="verified",
        receipts=dict(after=dict(render="Complete")),
    )
    state = op | dict(
        root=str(cut),
        sequence=1,
        plan=digest(plan),
        run="run",
        limit=2,
        baseline=digest([bundle, hashes]),
        artifacts=assets,
        proof=proof,
    )
    publish(cut / "000001.json", state)
    publish(
        root / "execution.json",
        dict(
            job=worker.status(root)["job"],
            operations={cut.name: op},
            source=hashes,
            verification=proof,
            iterations=[],
            version=state["plan"],
            project=state["project"],
            media=[dict(relative=str(Path(staged["video"]).relative_to(cut)), **hashes["video"])],
            backups=assets,
        ),
    )
    publish(
        root / "delivery.json",
        dict(
            cut=cut.name,
            project=state["project"],
            plan=state["plan"],
            review={},
            proof=proof,
            revision_history=[],
            artifacts=assets,
            drp=str(cut / "backup.drp"),
            original=str(cut / "after.mp4"),
            media=str(cut / "media"),
        ),
    )
    worker.record(root, "delivered", cut=cut.name)
    snapshot = {f: fingerprint(f) for f in root.rglob("*") if f.is_file()}
    assert helper.verified_delivery(root)["cues"] == [[1, 6, "甲"]]
    assert snapshot == {f: fingerprint(f) for f in root.rglob("*") if f.is_file()}
    (cut / "after.mp4").write_bytes(b"changed")
    with pytest.raises(ValueError, match="交付文件变化"):
        helper.verified_delivery(root)


def test_matching_blind_frames_reject_change_before_model(helper, monkeypatch, tmp_path):
    jobs = {
        key: dict(
            job=key,
            source=dict(sha256=key),
            path=tmp_path / key,
            timing=("source", "map", "audio"),
            frames=240,
            positions=set(range(0, 240, 10)),
            cues=[[10, 40, "甲"]],
        )
        for key in "abc"
    }
    monkeypatch.setattr(helper, "verified_delivery", jobs.__getitem__)
    calls = []

    def observe(path, role, brief, data, contract, samples):
        assert role == "review" and set(data) == {"frames", "cues"}
        assert len(samples) == 3 and all(s.frames == data["frames"] for s in samples)
        assert len(data["frames"]) == 15 and {0, 11, 103, 239} <= set(data["frames"])
        calls.append(data)

    monkeypatch.setattr(helper, "ask", observe)
    output = tmp_path / "new.json"
    helper.compare("abc", output, pin_frames=[11, 103])
    for pins in ([-1], [240], range(16)):
        with pytest.raises(ValueError, match="定点帧"):
            helper.compare("abc", output, pin_frames=pins)
    with pytest.raises(ValueError, match="独立任务"):
        helper.compare("abb", output)
    jobs["b"]["cues"] = [[10, 41, "甲"]]
    with pytest.raises(ValueError, match="字幕"):
        helper.compare("abc", output)
    jobs["a"]["timing"] = ("source", "map", "changed")
    with pytest.raises(ValueError, match="原声"):
        helper.compare("abc", output)
    assert len(calls) == 1
