"""16-B admission, isolated model turns, bounded worker and revision semantics."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from davinci_ai_cut.edit_orchestrator import (
    bridge,
    intake,
    model,
    review,
    revision,
    worker,
)
from davinci_ai_cut.edit_orchestrator.baseline import load
from test_edit_orchestrator import bundle as bundle


def test_uncached_cli_reuses_local_transcription_and_rechecks_text(tmp_path, bundle):
    config = dict(inputs=None, video=bundle["video"], script=bundle["script"], model_dir=None)
    config["snapshot"] = intake.snapshot(config)
    root = tmp_path / "job"
    root.mkdir(mode=0o700)
    (root / "v1").mkdir(mode=0o700)
    shutil.copyfile(bundle["transcript"], root / "v1" / "transcript.json")
    b, tm = intake.prepare(root, config)
    assert load(Path(b["alignment"]))["cues"]
    assert intake.prepare(root, config)[0] == b
    assert tm.kept_segments
    Path(bundle["script"]).write_text("changed")
    with pytest.raises(ValueError, match="输入"):
        intake.prepare(root, config)


def test_isolated_turn_rejects_tools_extra_results_and_wrong_ticket(tmp_path, monkeypatch):
    monkeypatch.setattr(model.shutil, "which", lambda _: "/bin/codex")
    args = model.command(tmp_path, [])
    for flag in ("apps", "plugins", "shell_tool", "computer_use", "unified_exec", "view_image"):
        assert args[args.index(flag) - 1] == "--disable"
    assert "read-only" in args and "--ephemeral" in args and "--ignore-user-config" in args
    result = dict(type="item.completed", item=dict(type="agent_message", text='{"x":5}'))
    done = dict(type="turn.completed")

    def turn(*items):
        return model.decode_turn("\n".join(map(json.dumps, items)))

    assert turn(result, done) == {"x": 5}
    for invalid in (
        [result, result, done],
        [dict(type="item.started"), result, done],
        [dict(type="item.completed", item=dict(type="tool_call")), done],
        [result],
    ):
        with pytest.raises(ValueError):
            turn(*invalid)
    monkeypatch.setattr(model, "invoke", lambda *a: (dict(ticket="fake", result={}), []))
    with pytest.raises(ValueError, match="ticket"):
        model.ask(tmp_path / "critic.json", "review", "test", {}, model.fields())
    assert not (tmp_path / "critic.json").exists()


def test_config_and_supervisor_lock(tmp_path):
    root = tmp_path / "job"
    worker.initialize(root, dict(retries=1))
    with pytest.raises(ValueError):
        worker.initialize(root, {})
    import fcntl

    with (root / "supervisor.lock").open("wb") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        assert worker.launch(root)["state"] == "queued"
    worker.record(root, "waiting", reason="locked")
    worker.record(root, "waiting", reason="locked")
    assert len(worker.events(root)) == 2
    (root / "job.json").write_text("{}")
    with pytest.raises(ValueError, match="授权"):
        worker.status(root)


def test_supervisor_budget_survives_restart(tmp_path, monkeypatch):
    root = tmp_path / "job"
    worker.initialize(root, dict(retries=1))
    calls = []

    def crashed(*args, **kwargs):
        calls.append(1)
        return SimpleNamespace(returncode=86)

    monkeypatch.setattr(worker.subprocess, "run", crashed)
    monkeypatch.setattr(worker.time, "sleep", lambda _: None)
    worker.watch(root, 4)
    assert len(calls) == 2 and worker.status(root)["state"] == "stopped"
    assert worker.launch(root)["state"] == "stopped"


@pytest.mark.parametrize("view", ["other", "locked", "report", "unknown"])
def test_no_action_on_unrelated_or_uncertain_state(tmp_path, monkeypatch, view):
    monkeypatch.setenv("HOME", str(tmp_path))
    calls = []

    def check(action, project):
        calls.append(action)
        if view == "locked":
            raise bridge.Waiting("locked")
        return view

    monkeypatch.setattr(bridge, "invoke", check)
    with pytest.raises(bridge.Waiting):
        worker.environment(tmp_path, tmp_path, None, dict(phase="bind", project="DAC_" + "0" * 32))
    assert calls == ["assess"]


def test_patch_is_local_and_evidence_bound():
    cue = dict(
        id="cue-3",
        cue=3,
        start=6,
        end=18,
        review=0,
        layers=[dict(highlight=1, reveal=[[6, 0.5], [9, 1]])],
    )
    plan = dict(intent=dict(style=dict(animated=[3, 4], focus=[])), operations=[cue])
    patch = dict(action="static", target="cue-3", value=0, color="#FFFFFF", reason="短句")
    evidence = [dict(id="cue-3", confidence=0.84)]
    decision = revision.apply(plan, patch, evidence)
    assert decision["intent"]["style"]["animated"] == [4] and decision["ranges"] == [[6, 18]]
    assert plan["intent"]["style"]["animated"] == [3, 4]
    for change in (dict(action="eval"), dict(target="cue-4"), dict(path="/"), dict(action="scale")):
        with pytest.raises(ValueError):
            revision.apply(plan, patch | change, evidence)
    with pytest.raises(ValueError, match="证据"):
        revision.apply(plan, patch, [])
    cue["review"] = 1
    with pytest.raises(ValueError, match="待复核"):
        revision.apply(plan, patch, evidence)


@pytest.mark.parametrize(
    ("verdict", "expected", "attempts"),
    [("keep", 0, 0), ("revise", 2, 2), ("revert", 0, 1), ("leak", 0, 1)],
)
def test_zero_change_rollback_and_two_round_limit(
    tmp_path, monkeypatch, verdict, expected, attempts
):
    calls = []
    cuts = [tmp_path / str(i) for i in range(3)]
    for p in cuts:
        p.mkdir()
        (p / "edit-plan.json").write_text("{}")
    (tmp_path / "admitted.json").write_text('{"hashes":{}}')
    plan = dict(style=dict(font="f", face="b"), review=[], skipped=[])
    state = dict(project="p", plan="id", proof=dict(audio="original", frames=20), artifacts={})
    monkeypatch.setattr(review, "current", lambda p: state)
    monkeypatch.setattr(review, "context", lambda *_: (None, None, plan))
    monkeypatch.setattr(review, "fingerprints", lambda _: {})

    def inspect(path, *a):
        chosen = verdict if path != cuts[0] or verdict == "keep" else "revise"
        return dict(verdict=chosen if chosen != "leak" else "keep", findings=[])

    monkeypatch.setattr(review, "inspect", inspect)
    monkeypatch.setattr(review, "propose", lambda *_: dict(intent={}, ranges=[[1, 4]], patch={}))
    monkeypatch.setattr(review, "compare", lambda *_: dict(localized=verdict != "leak"))

    def execute(root, i, cut, *args):
        calls.append(i)
        return cuts[i]

    report = review.finish(
        tmp_path,
        cuts[0],
        dict(script_origin="reference"),
        None,
        dict(degraded=[]),
        2,
        execute,
        lambda *a, **k: None,
    )
    assert report["cut"] == str(expected) and len(calls) == attempts
    assert report["listen"] == "pending" and report["mixed"] is None
    if attempts == 1:
        assert report["revision_history"][0]["action"] == "rollback"


def test_safety_rechecks_before_reducing_effects():
    intent = dict(
        moves=["move"], style={"font": "example"}, portrait=["light"], sound={"id": "licensed"}
    )
    failed = dict(
        phase="backup",
        status="stopped",
        receipts={"after": {"render": "Complete"}},
        error="构图出现新暗边",
    )
    assert worker.reduce_effects(failed, intent) == intent | dict(moves=[], portrait=[])
    assert worker.reduce_effects(failed | dict(error="混音疑似削波"), intent) == {
        k: v for k, v in intent.items() if k != "sound"
    }
    for change in (
        dict(error="剪口错误"),
        dict(status="inflight"),
        dict(partial={"write": 1}),
        dict(job="busy"),
        dict(receipts={}),
    ):
        assert worker.reduce_effects(failed | change, intent) is None


def test_previous_job_must_release_the_editor(tmp_path):
    job = tmp_path / "prior"
    worker.initialize(job, dict(retries=1))
    next_job = tmp_path / "next"
    worker.record(job, "execute", cut="cut-0-0")
    with pytest.raises(bridge.Waiting):
        worker.predecessor(next_job, job)
    worker.record(job, "execute", cut="cut-1-0")
    worker.record(job, "delivered", cut="cut-0-0")
    assert worker.predecessor(next_job, job) == job / "cut-1-0"


def test_review_is_tied_to_the_exact_render_and_allowed_frames(tmp_path, monkeypatch):
    cut = tmp_path / "cut"
    cut.mkdir()
    state = dict(plan="v1", artifacts={"after": {"sha256": "hash"}})
    item = dict(
        id="cue-3", start=4, end=19, layers=[dict(text="甲", highlight=False, size=0.11, reveal=[])]
    )
    monkeypatch.setattr(review, "current", lambda _: state)
    monkeypatch.setattr(review, "context", lambda *_: (None, None, dict(operations=[item])))
    monkeypatch.setattr(review, "sample", lambda *a: [10])
    video = cut / "video-review.json"
    video.write_text(json.dumps({"source": {"source_file_sha256": "wrong"}}))
    with pytest.raises(ValueError, match="其他版本"):
        review.inspect(cut, SimpleNamespace(fps=30))
    video.write_text(json.dumps({"source": {"source_file_sha256": "hash"}}))
    monkeypatch.setattr(
        review, "ask", lambda *a: dict(verdict="revise", findings=[dict(id="cue-3", frame=7)])
    )
    with pytest.raises(ValueError, match="证据帧"):
        review.inspect(cut, SimpleNamespace(fps=30))


def test_automatic_script_rejects_unreadable_scale_and_model_paths():
    from davinci_ai_cut.edit_orchestrator.director import STYLE_REQUEST
    from davinci_ai_cut.edit_orchestrator.plan import _check

    _check(0.105, STYLE_REQUEST["properties"]["size"])
    with pytest.raises(ValueError):
        _check(0.048, STYLE_REQUEST["properties"]["size"])
    with pytest.raises(ValueError):
        _check({"path": "/Users/private", "action": "shell"}, revision.PATCH)


def test_there_is_no_calibration_channel_for_background_tasks():
    from davinci_ai_cut.edit_orchestrator.director import DIRECT
    from davinci_ai_cut.edit_orchestrator.plan import _check

    assert not {"path", "mode", "library", "script", "commands"} & set(DIRECT["properties"])
    with pytest.raises(ValueError):
        _check(dict(mode="calibration"), DIRECT)


def test_simplified_wire_contract_still_validates_ranges_and_avoids_repeat_calls(
    tmp_path, monkeypatch
):
    calls = []

    def answer(prompt, schema, samples):
        import re

        ticket = re.search(r"ticket 原样返回 ([0-9a-f]{20})", prompt)[1]
        calls.append(schema)
        return dict(ticket=ticket, result=dict(score=2)), []

    monkeypatch.setattr(model, "invoke", answer)
    path = tmp_path / "review.json"
    for _ in range(2):
        with pytest.raises(ValueError, match="越界"):
            model.ask(path, "review", "检查", {}, model.fields(score=model.number(0, 1)))
    assert len(calls) == 1 and not path.exists()
    assert load(tmp_path / "review.failed.json")["role"] == "review"
