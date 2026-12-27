"""Restored-mix checks use the same receipt validation as native tasks."""

import importlib.util
from array import array
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from davinci_ai_cut.audio_mix import check
from davinci_ai_cut.edit_orchestrator.store import publish


@pytest.fixture
def helper():
    path = Path(__file__).resolve().parents[1] / "scripts" / "verify_mix_reopen.py"
    spec = importlib.util.spec_from_file_location("verify_mix_reopen", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_copy_gains_require_bound_receipts(tmp_path, monkeypatch, helper):
    def recovered(*args):
        return (
            {},
            (),
            dict(
                run="run",
                operation="sequence",
                revision=1,
                plan="plan",
                step="rebind",
                old="source",
                restore="DAC_run_restore",
                project="DAC_run_restore",
                folder="folder",
                library="lib",
                spans=[(0, 20)],
                index=1,
                enabled=True,
                graded=False,
                moves=[],
                sound=[dict(track=2, gain=-13), dict(track=3, gain=-15)],
            ),
        )

    monkeypatch.setattr(helper, "recovered", recovered)
    copy = dict(
        run="run",
        operation="sequence",
        revision="1",
        plan="plan",
        step="rebind",
        status="ok",
        request="bind",
        folder="folder",
        library="lib",
        project="copy",
        timeline="timeline",
        origin="0",
        target="video",
        frames="20",
        balance="1",
        objects="video,media,voice,media",
        audio="bed,m1,effect,m2",
        saturation="1",
        enabled="true",
        moves="0",
    )
    publish(tmp_path / "rebind.json", copy)
    publish(tmp_path / "gain-intent.json", dict(project="copy", request="edit", delta=-6))
    edit = copy | dict(step="attenuate", request="edit", attenuated="1")
    publish(tmp_path / "attenuated.json", edit)
    _, _, q = helper.bound(None, tmp_path, quieter=True)
    assert (q["original"], q["uid"], q["audioIdentity"]) == ("source", "copy", copy["audio"])
    assert [r["gain"] for r in q["sound"]] == [-19, -15]
    monkeypatch.setattr(helper.bridge, "invoke", lambda *args: pytest.fail("unexpected GUI"))
    with pytest.raises(ValueError, match="重复"):
        helper.attenuate(None, tmp_path)
    for change in (
        dict(project="source"),
        dict(audio="foreign,m1,effect,m2"),
        dict(request="other"),
        dict(attenuated="0"),
        dict(timeline="wrong"),
    ):
        (tmp_path / "attenuated.json").unlink()
        publish(tmp_path / "attenuated.json", edit | change)
        with pytest.raises(ValueError):
            helper.bound(None, tmp_path, quieter=True)
    publish(tmp_path / "after-save.json", copy | dict(step="inspect", project="source"))
    (tmp_path / "attenuated.json").unlink()
    publish(tmp_path / "attenuated.json", edit)
    with pytest.raises(ValueError, match="工程已切换"):
        helper.render(None, tmp_path)


def test_minus_six_control_rejects_original_mix_and_a3_change(tmp_path, monkeypatch):
    mono = [1000, -1000, 1000, -1000]
    bed = [1000, 1000, -1000, -1000]
    fx = [1000, -1000, -1000, 1000]
    clips = [
        dict(start=0, stop=1, offset=0, track=i, gain=0, name=name)
        for i, name in [(2, "bed"), (3, "fx")]
    ]
    publish(tmp_path / "audio-plan.json", dict(files=["bed", "fx"], clips=clips))
    sounds = {"after.mp4": mono, "bed": bed, "fx": fx}
    monkeypatch.setattr(check, "decoded_audio", lambda *a: {})
    monkeypatch.setattr(check, "pcm", lambda p: array("h", sounds[p.name]))
    monkeypatch.setattr(check, "_diff", lambda *a: nullcontext(BytesIO()))
    monkeypatch.setattr(check, "_read", lambda p: bytes(1))
    tm = SimpleNamespace(fps=check.RATE // 2)
    plan = dict(sound=dict(mode="calibration"))

    def mix(a, b):
        return [x + round(a * y) + round(b * z) for x, y, z in zip(mono, bed, fx, strict=True)]

    sounds["mixed.mp4"] = mix(1, 1)
    assert check.compare(tmp_path, tm, plan, 1)["gain_errors_db"] == [0, 0]
    for a, b in ((1, 1), (0.501, 0.501)):
        sounds["copy.mp4"] = mix(a, b)
        with pytest.raises(ValueError, match="增益偏差"):
            check.compare(tmp_path, tm, plan, 1, restored=tmp_path / "copy.mp4")
    sounds["copy.mp4"] = mix(0.501, 1)
    result = check.compare(tmp_path, tm, plan, 1, restored=tmp_path / "copy.mp4")
    assert result["gain_errors_db"] == [0, 0] and result["listen"] == "pending"
