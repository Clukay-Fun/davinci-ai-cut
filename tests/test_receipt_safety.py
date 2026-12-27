"""Replayed evidence cannot authorize changed content or an unrelated project."""

from fractions import Fraction
from pathlib import Path

import pytest

from davinci_ai_cut.edit_orchestrator import bridge, director, driver, handoff, store
from davinci_ai_cut.edit_orchestrator.baseline import fingerprint
from davinci_ai_cut.fcpxml_builder import build_timeline_map
from test_edit_orchestrator import bundle as bundle


@pytest.mark.parametrize("changed", ["script", "transcript", "alignment"])
def test_changed_director_input_never_sent(tmp_path, monkeypatch, changed):
    tm = build_timeline_map(
        Fraction(3),
        Fraction(30),
        [],
        source={"display_width": 1080, "display_height": 1920, "video_stream_index": 0},
    )
    docs = dict(
        script="原文",
        transcript='{"text":"原文"}',
        alignment='{"differences":[],"cues":[]}',
        video="media",
    )
    bundle = {k: str(tmp_path / k) for k in docs}
    for k, content in docs.items():
        Path(bundle[k]).write_text(content)
    hashes = {k: fingerprint(Path(p)) for k, p in bundle.items()}
    bundle["script_origin"] = "original"
    store.publish(tmp_path / "admitted.json", dict(bundle=bundle, hashes=hashes))

    def analyze(*args):
        Path(bundle[changed]).write_text(docs[changed] + " ")
        return [dict(segment=0, start=0, end=90, samples=[dict(source_frame=14)])]

    monkeypatch.setattr(director, "analyze", analyze)
    monkeypatch.setattr(director, "ask", lambda *_: pytest.fail("替换后仍调用模型"))
    with pytest.raises(ValueError, match="指纹"):
        director.direct(tmp_path, bundle, tm, dict(images={}, audio={}, preferences=""))


def test_conflicting_backup_never_becomes_reusable_on_retry(tmp_path, bundle, monkeypatch):
    folder = tmp_path / "cut"
    s = store.submit(bundle, folder, limit=1)
    bind = dict(project="uid", library="local", folder="")
    prior = dict(timeline="parent", objects="ids", origin=0, balance="neutral")
    store.save(folder, s, "test", phase="checkpoint", receipts=dict(bind=bind, prepare=prior))
    (folder / "checkpoint.drp").write_bytes(b"pre-existing")
    monkeypatch.setattr(driver, "verify_drp", lambda *_: pytest.fail("未发出请求的目标不能复用"))
    for status in ("retry", "stopped"):
        assert driver.advance(folder, lambda _: pytest.fail("unexpected write"))["status"] == status


def test_restore_conflict_does_not_allow_retry_as_import(tmp_path, bundle):
    folder = tmp_path / "cut"
    s = store.submit(bundle, folder)
    bind = dict(project="uid", library="local", folder="")
    prior = dict(timeline="parent", objects="ids", origin=0, balance="neutral")
    store.save(
        folder, s, "test", phase="restore", receipts=dict(bind=bind, prepare=prior, duplicate=prior)
    )

    def conflict(q):
        return {k: str(q[k]) for k in bridge.KEYS} | dict(status="error", error="restore_conflict")

    result = driver.advance(folder, conflict)
    assert result["status"] == "stopped" and "restore" not in result["receipts"]
    with pytest.raises(ValueError, match="停止"):
        driver.advance(folder, lambda _: pytest.fail("unexpected retry"))


def test_changed_execution_backups_block_publication(tmp_path, monkeypatch):
    index = dict(
        job="j", version="v", media=[], listen_at_ms=[], listening_map={}, backups={"backup": "new"}
    )
    store.publish(tmp_path / "execution.json", index | dict(backups={"backup": "old"}))
    monkeypatch.setattr(handoff, "execution_index", lambda *_: index)
    with pytest.raises(ValueError, match="执行证据"):
        handoff.audit(tmp_path, None, None)


def test_execution_replay_allows_only_later_waits(tmp_path, monkeypatch):
    index = dict(version="v", waits=[{"reason": "waiting"}])
    store.publish(tmp_path / "execution.json", index)
    new = index | dict(waits=[*index["waits"], dict(reason="worker_interrupted")])
    monkeypatch.setattr(handoff, "execution_index", lambda *_: new)
    assert handoff.audit(tmp_path, None, None).is_file()
    new["waits"][0]["reason"] = "changed"
    with pytest.raises(ValueError, match="执行证据"):
        handoff.audit(tmp_path, None, None)


@pytest.mark.parametrize("terminal", ["delivered", "stopped"])
def test_resume_observes_terminal_state_inside_lock(tmp_path, monkeypatch, terminal):
    from davinci_ai_cut.edit_orchestrator import worker

    states = iter([dict(state="review"), dict(state=terminal)])
    monkeypatch.setattr(worker, "status", lambda _: next(states))
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **kw: pytest.fail("重复接管"))
    assert worker.launch(tmp_path)["state"] == terminal


def test_console_keeps_code_after_indented_comment(tmp_path):
    import shutil
    import subprocess

    swift = shutil.which("swift")
    if not swift:
        pytest.skip("Resolve 入口需 macOS Swift 工具")
    text = bridge.SWIFT.read_text()
    flatten = text[
        text.index("  let body = program.split") : text.index('  let line = "do local q=')
    ]
    sample = 'let program = "if ok then\\n    -- guard\\nprint(1)\\nend"\n'
    path = tmp_path / "check.swift"
    path.write_text("import Foundation\n" + sample + flatten + "print(body)\n")
    actual = subprocess.check_output([swift, str(path)], text=True)
    assert actual.strip() == "if ok then print(1) end"
