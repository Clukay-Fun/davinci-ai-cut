"""Local sound manifest and deterministic envelope from rendered speech activity."""

import math
import re
from array import array
from pathlib import Path

from davinci_ai_cut.edit_orchestrator.baseline import fingerprint, require
from davinci_ai_cut.edit_orchestrator.plan import segments
from davinci_ai_cut.edit_orchestrator.verify import tool

RATE = 48000


def spec(request, cues, tm):
    require(
        type(request) is dict and set(request) == {"mode", "library", "music", "effects"},
        "声音清单字段不符",
    )
    test = request["mode"] == "calibration"
    library = request["library"]
    require(
        type(library) is dict and request["mode"] in ("calibration", "licensed"), "音源模式不合法"
    )
    if test:
        require(not library, "校准音禁止混入实物素材")
    for key, entry in library.items():
        require(
            re.fullmatch(r"[A-Za-z0-9_-]{1,50}", key)
            and set(entry) == {"approved", "source", "rights", "path", "sha256", "role"}
            and entry["approved"] is True
            and entry["source"].strip()
            and entry["rights"].strip()
            and entry["role"] in ("music", "effect"),
            "需要音源使用范围与授权",
        )
        p = Path(entry["path"])
        require(
            p.resolve() == p
            and p.suffix.lower() in {".wav", ".mp3", ".m4a", ".aiff", ".flac"}
            and fingerprint(p)["sha256"] == entry["sha256"],
            "音源身份异常",
        )
    frames = segments(tm)[-1][1]
    ids = {c["cue"]: c["start"] for c in cues}
    effects = request["effects"]
    require(type(effects) is list and len(effects) <= 32, "音效请求过多")
    rows = []
    for i, v in enumerate([request["music"], *effects]):
        role = "effect" if i else "music"
        keys = {"cue", "frames"} if i else {"duck_db", "fade_frames"}
        require(
            type(v) is dict
            and set(v) == {"id", "gain_db", "reason"} | keys
            and type(v["reason"]) is str
            and 0 < len(v["reason"].strip()) <= 300,
            "声音操作字段异常",
        )
        key = v["id"]
        require(
            key == role if test else key in library and library[key]["role"] == role,
            "缺少对应授权音源",
        )
        require(type(v["gain_db"]) in (int, float) and -38 <= v["gain_db"] <= -6, "增益越界")
        if i:
            require(
                type(v["cue"]) is int
                and v["cue"] in ids
                and type(v["frames"]) is int
                and 3 <= v["frames"] <= round(tm.fps * 3),
                "音效位置异常",
            )
            a = ids[v["cue"]]
            b = a + v["frames"]
            require(b <= frames and (i == 1 or a >= rows[-1]["end"]), "音效越界或重叠")
        else:
            a, b = 0, frames
            require(
                type(v["duck_db"]) in (float, int)
                and 3 <= v["duck_db"] <= 15
                and type(v["fade_frames"]) is int
                and 2 <= v["fade_frames"] < frames / 2,
                "闪避或淡变异常",
            )
        rows.append(
            dict(
                **v,
                action="audio.layer",
                track=3 if i else 2,
                start=a,
                end=b,
                key=f"sound{i}",
                on_failure="preserve_speech",
            )
        )
    return dict(mode=request["mode"], layers=rows, listen="pending", music_verified=False)


def pcm(path):
    return array(
        "h",
        tool(
            [
                "ffmpeg",
                "-v",
                "error",
                "-xerror",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-ac",
                "2",
                "-ar",
                str(RATE),
                "-f",
                "s16le",
                "-",
            ]
        ),
    )


def level(samples):
    return 10 * math.log10(max(1, sum(x * x for x in samples) / max(1, len(samples))) / 32768**2)


def envelope(voice, tm, plan):
    n = segments(tm)[-1][1]

    def at(i):
        return round(i * RATE / tm.fps) * 2

    require(len(voice) >= at(n - 1), "原声音频不足")
    # Measure actual A1, including speech not recognized by ASR.
    activity = [level(voice[at(i) : at(i + 1)]) for i in range(n)]
    reference = sorted(activity)[int(n * 0.85)]
    threshold = max(-52, min(-36, reference - 18))
    hold = max(1, round(tm.fps * 0.08))
    speech = set()
    for i, v in enumerate(activity):
        if v > threshold:
            speech.update(range(max(0, i - hold), min(n, i + hold + 1)))
    for c in plan["operations"]:
        speech.update(range(c["start"], c["end"]))
    flags = [i in speech for i in range(n)]
    # Bridge short pauses so gain doesn't pump within a sentence.
    previous = None
    for i, flag in enumerate(flags):
        if flag:
            if previous is not None and i - previous < tm.fps * 0.25:
                flags[previous:i] = [True] * (i - previous)
            previous = i
    spans = []
    for i, flag in enumerate(flags):
        if not spans or spans[-1]["speech"] != flag:
            spans.append(dict(start=i, end=i + 1, speech=flag))
        else:
            spans[-1]["end"] = i + 1
    return dict(reference_db=reference, threshold_db=threshold, spans=spans)
