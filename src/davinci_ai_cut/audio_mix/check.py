"""Check the rendered sum against dry dialogue and the exact planned layers."""

import math
from array import array

from davinci_ai_cut.edit_orchestrator.baseline import load, require
from davinci_ai_cut.edit_orchestrator.verify import decoded_audio
from davinci_ai_cut.subtitle_style.evidence import ABOVE, _diff, _read

from .plan import RATE, level, pcm


def fit(reference, signal):
    energy = sum(x * x for x in reference)
    return sum(x * y for x, y in zip(reference, signal, strict=True)) / max(1, energy)


def validate(dry, wet, layers):
    require(len(wet) == len(dry), "双预览音频长度不一致")
    peak = max(map(abs, wet))
    require(peak < 32767, "混音疑似削波")
    residual = array("i", (y - x for y, x in zip(wet, dry, strict=True)))
    delta = residual[:]
    for a, component in layers:
        for i, value in enumerate(component, a):
            delta[i] -= value
    beds = []
    for a, component in layers:
        if level(component) < -75:
            beds.append(None)
            continue
        end = a + len(component)
        part = array("i", (x + y for x, y in zip(component, delta[a:end], strict=True)))
        measured = fit(component, part)
        require(0.65 < measured < 1.35, f"分轨未生效或增益偏差 {measured:.3f}")
        beds.append(round(20 * math.log10(measured), 2))
    require(any(x is not None for x in beds), "附加轨无可核验声音")
    windows = []
    for a in range(0, len(dry), RATE):
        chunk = dry[a : a + RATE]
        if level(chunk) > -45:
            err = delta[a : a + RATE]
            gain = 1 + fit(chunk, err)
            require(0.9 < gain < 1.1 and level(err) < level(chunk) - 9, f"对白电平或同步异常 {a}")
            windows.append(gain)
    require(windows, "混音无可核验对白")
    return dict(
        peak_db=20 * math.log10(peak / 32768),
        dry_db=level(dry),
        wet_db=level(wet),
        residual_db=level(residual),
        error_db=level(delta),
        checked_windows=len(windows),
        voice_range=[min(windows), max(windows)],
        gain_errors_db=beds,
    )


def compare(folder, tm, plan, frames, *, restored=None):
    original = folder / "after.mp4"
    mixed = restored if restored is not None else folder / "mixed.mp4"
    report = load(folder / "audio-plan.json")
    audio = decoded_audio(mixed, tm, frames)
    dry, wet = pcm(original), pcm(mixed)
    data = {name: pcm(folder / name) for name in report["files"]}
    layers = []

    def at(i):
        return round(i * RATE / tm.fps) * 2

    for row in report["clips"]:
        start = at(row["start"])
        n = at(row["stop"]) - start
        offset = at(row["offset"])
        delta = -6 if restored is not None and row["track"] == 2 else 0
        gain = 10 ** ((row["gain"] + delta) / 20)
        values = data[row["name"]][offset : offset + n]
        require(start + len(values) <= len(dry) and abs(len(values) - n) <= 2, "音轨样本区间错误")
        layers.append((start, array("i", (round(x * gain) for x in values))))
    result = validate(dry, wet, layers)
    with _diff(original, mixed) as pipe:
        maximum = max(sum(_read(pipe).translate(ABOVE)) for _ in range(frames))
        require(not pipe.read(1) and maximum < 120, "双预览画面不符")
    return dict(
        **result, audio=audio, picture_max=maximum, mode=plan["sound"]["mode"], listen="pending"
    )
