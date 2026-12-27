"""Prepare immutable local WAVs. Resolve keeps the clips and their gains editable."""

import hashlib
import io
import math
import os
import tempfile
import wave
from array import array
from pathlib import Path

from davinci_ai_cut.edit_orchestrator.baseline import digest, fingerprint, load, require
from davinci_ai_cut.edit_orchestrator.store import publish

from .plan import RATE, envelope, level, pcm


def source(row, spec, length):
    if spec["mode"] == "calibration":
        hz = 435 if row["track"] == 2 else 1180
        period = array("h")
        for i in range(RATE):
            period.extend([round(4000 * math.sin(2 * math.pi * hz * i / RATE))] * 2)
        return (period * (length // len(period) + 1))[:length]
    entry = spec["library"][row["id"]]
    path = Path(entry["path"])
    audio = pcm(path)
    require(fingerprint(path)["sha256"] == entry["sha256"], "音源读取期间变化")
    require(len(audio) >= length, "授权音源过短，禁止擅自循环补齐")
    return audio[:length]


def store_wave(path, data):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as f:
        f.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        f.writeframes(data.tobytes())
    expected = hashlib.sha256(buffer.getbuffer()).hexdigest()
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=path.parent) as f:
            f.write(buffer.getbuffer())
            f.flush()
            os.fsync(f.fileno())
            os.link(f.name, path)
    require(not path.is_symlink() and fingerprint(path)["sha256"] == expected, "音频衍生文件冲突")
    return expected


class InsufficientHeadroom(ValueError):
    """Known preflight refusal before producing clips or contacting Resolve."""


def generate(folder, tm, plan):
    def at(i):
        return round(i * RATE / tm.fps)

    voice = pcm(folder / "after.mp4")
    report = envelope(voice, tm, plan)
    require(report["reference_db"] > -60, "无可靠对白参考")
    peak = max(map(abs, voice))
    room = (31000 - peak) / 2
    if room <= 10:
        raise InsufficientHeadroom("原声峰值余量不足，保留纯口播")
    files = {}
    clips = []
    for row in plan["sound"]["layers"]:
        bed = row["track"] == 2
        n = at(row["end"] - row["start"])
        data = source(row, plan["intent"]["sound"], n * 2)
        rms = level(data)
        require(rms > -70, "音源无可用信号")
        gain = round(row["gain_db"], 1)
        duck = round(row.get("duck_db", 0), 1)
        scale = min(
            1,
            room / max(map(abs, data)) / 10 ** (gain / 20),
            10 ** ((report["reference_db"] - (12 if bed else 10) - rms - gain) / 20),
        )
        data = array("h", (round(x * scale) for x in data))
        fade = at(row["fade_frames"]) if bed else min(n // 3, round(0.02 * RATE))
        for i in range(fade):
            for j in (i * 2, i * 2 + 1):
                data[j] = round(data[j] * i / fade)
                data[-1 - j] = round(data[-1 - j] * i / fade)
        name = row["key"] + "-local.wav"
        spans = report["spans"] if bed else [row | dict(speech=False)]
        for s in spans:
            a, b = s["start"], s["end"]
            if bed and not s["speech"]:
                # Fade only the louder side to the adjacent native speech level.
                width = min((at(b) - at(a)) // 2, round(0.08 * RATE))
                low = 10 ** (-duck / 20)
                for i in range(width):
                    factor = low + (1 - low) * i / width
                    for j in (2 * i, 2 * i + 1):
                        if a > 0:
                            k = 2 * at(a) + j
                            data[k] = round(data[k] * factor)
                        if b < row["end"]:
                            k = 2 * at(b) - 1 - j
                            data[k] = round(data[k] * factor)
            clips.append(
                dict(
                    name=name,
                    track=row["track"],
                    start=a,
                    stop=b,
                    offset=a if bed else 0,
                    gain=round(gain - duck, 1) if s["speech"] else gain,
                )
            )
        files[name] = dict(
            sha256=store_wave(folder / name, data), scale=scale, input_db=rms, fade_samples=fade
        )
    return dict(**report, files=files, clips=clips, mode=plan["sound"]["mode"])


def verify_assets(folder, state):
    manifest = folder / "audio-plan.json"
    require(not manifest.is_symlink(), "声音计划不能是链接")
    evidence = load(manifest)
    require(digest(evidence) == state["sound_plan"], "声音计划被替换")
    for name, item in evidence["files"].items():
        require(Path(name).name == name and name.endswith("-local.wav"), "混音文件名错误")
        require(fingerprint(folder / name)["sha256"] == item["sha256"], "混音文件改变")
    return evidence


def attach(q, folder, state, tm, plan):
    manifest = folder / "audio-plan.json"
    if "sound_plan" not in state:
        require(q["step"] == "mix", "声音记录缺失")
        value = generate(folder, tm, plan)
        if not manifest.exists():
            publish(manifest, value)
        state["sound_plan"] = digest(value)
    evidence = verify_assets(folder, state)
    q["sound"] = [dict(**v, path=str(folder / v["name"])) for v in evidence["clips"]]
    if q["step"] != "mix":
        q["audioIdentity"] = state["receipts"]["mix"]["audio"]
