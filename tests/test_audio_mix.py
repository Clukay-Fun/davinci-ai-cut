from array import array
from fractions import Fraction

import pytest

from davinci_ai_cut.audio_mix.check import validate
from davinci_ai_cut.audio_mix.plan import RATE, envelope, spec
from davinci_ai_cut.audio_mix.stage import generate, source
from davinci_ai_cut.edit_orchestrator.baseline import fingerprint
from davinci_ai_cut.fcpxml_builder import build_timeline_map

TM = build_timeline_map(Fraction(3), Fraction(30), [])
ROWS = [dict(cue=1, start=30, end=58)]
SOUND = dict(
    mode="calibration",
    library={},
    music=dict(id="music", gain_db=-13, duck_db=9, fade_frames=6, reason="校准"),
    effects=[dict(id="effect", cue=1, frames=9, gain_db=-15, reason="校准")],
)
VOICE = array("h", [0] * 2 * RATE + [1700, -1700] * RATE + [0] * 2 * RATE)


def test_speech_includes_missed_words_and_holds_quiet_cues(tmp_path, monkeypatch):
    plan = dict(operations=ROWS, intent=dict(sound=SOUND), sound=spec(SOUND, ROWS, TM))
    activity = envelope(VOICE, TM, plan)["spans"]
    assert [(i["start"], i["end"], i["speech"]) for i in activity] == [
        (0, 28, False),
        (28, 62, True),
        (62, 90, False),
    ]
    assert envelope(array("h", [0] * 6 * RATE), TM, plan)["spans"][1]["start"] == 30
    monkeypatch.setattr("davinci_ai_cut.audio_mix.stage.pcm", lambda _: VOICE)
    report = generate(tmp_path, TM, plan)
    assert [(c["track"], c["gain"]) for c in report["clips"]] == [
        (2, -13),
        (2, -22),
        (2, -13),
        (3, -15),
    ]
    assert report == generate(tmp_path, TM, plan)
    bed = tmp_path / report["clips"][0]["name"]
    from davinci_ai_cut.audio_mix.plan import pcm

    samples = pcm(bed)
    assert max(map(abs, samples[:50])) < 10 and max(map(abs, samples[-50:])) < 10
    assert max(map(abs, samples[40000:50000])) > 800
    bed.write_bytes(b"occupied")
    with pytest.raises(ValueError, match="冲突"):
        generate(tmp_path, TM, plan)
    assert bed.read_bytes() == b"occupied"


def test_license_scope_and_identity_guard(tmp_path):
    asset = tmp_path / "music.wav"
    asset.write_bytes(b"tiny")
    entry = dict(
        path=str(asset),
        role="music",
        source="fixture",
        rights="test",
        approved=True,
        sha256=fingerprint(asset)["sha256"],
    )
    cfg = SOUND | dict(mode="licensed", effects=[], library={"music": entry})
    assert spec(cfg, ROWS, TM)["mode"] == "licensed"
    for key, value in [
        ("role", "effect"),
        ("approved", False),
        ("sha256", "wrong"),
        ("rights", ""),
    ]:
        with pytest.raises(ValueError):
            spec(cfg | dict(library={"music": entry | {key: value}}), ROWS, TM)
    with pytest.raises(ValueError):
        spec(cfg | dict(mode="calibration"), ROWS, TM)


def test_no_looping_short_track(tmp_path, monkeypatch):
    asset = tmp_path / "music.wav"
    asset.write_bytes(b"tiny")
    monkeypatch.setattr("davinci_ai_cut.audio_mix.stage.pcm", lambda p: array("h", [8, 8]))
    with pytest.raises(ValueError, match="过短"):
        source(
            {"id": "x"},
            {"mode": "licensed", "library": {"x": dict(path=str(asset), **fingerprint(asset))}},
            12,
        )


def test_invalid_or_overlapping_cues():
    for adjustment in (dict(frames=70), dict(cue=2), dict(gain_db=True), dict(action="execute")):
        with pytest.raises(ValueError):
            spec(SOUND | dict(effects=[SOUND["effects"][0] | adjustment]), ROWS, TM)
    with pytest.raises(ValueError, match="重叠"):
        spec(SOUND | dict(effects=SOUND["effects"] * 2), ROWS, TM)


def test_mixed_reference_rejects_mute_slip_and_clipping():
    dry = array("h", [1000, -1000, 1500, -1500] * 100)
    layer = array("h", [150, 150, -150, -150] * 100)
    wet = array("h", (x + y for x, y in zip(dry, layer, strict=True)))
    assert validate(dry, wet, [(0, layer)])["gain_errors_db"] == [0]
    for broken in [dry, wet[1:], wet[1:] + wet[:1], array("h", [32767]) + wet[1:]]:
        with pytest.raises(ValueError):
            validate(dry, broken, [(0, layer)])
