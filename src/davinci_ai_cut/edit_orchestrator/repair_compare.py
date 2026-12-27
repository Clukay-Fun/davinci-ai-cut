"""Fail closed on any decoded off-scope change, including compression spill."""

from .baseline import digest, require
from .store import current
from .verify import tool


def hashes(path, n, *, exclude_title=False):
    filters = []
    if exclude_title:
        # The locked layout is restricted to the top band. Never waive a full film.
        filters = ["-vf", "crop=iw:ih-trunc(ih*0.3/2)*2:0:trunc(ih*0.3/2)*2"]
    raw = tool(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-xerror",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            *filters,
            "-fps_mode",
            "passthrough",
            "-f",
            "framehash",
            "-hash",
            "sha256",
            "-",
        ]
    )
    lines = raw.decode("ascii").splitlines()
    rows = [r for r in lines if not r.startswith("#")]
    require(len(rows) == n and all(r.startswith("0,") for r in rows), "视频逐帧取证不完整")
    return rows


def stats(before, after, scopes):
    changed = [0] * len(scopes)
    outside = []
    n = len(before)
    for i, (a, b) in enumerate(zip(before, after, strict=True)):
        # PTS, duration and raw buffer size have to match even within the edit.
        require(a.rpartition(",")[0] == b.rpartition(",")[0], "修订改变画面时间或尺寸")
        if a == b:
            continue
        for j, s in enumerate(scopes):
            if s["start"] <= i < s["end"]:
                changed[j] += 1
                break
        else:
            outside.append(i)
    return dict(
        frames=n,
        inside_changed=changed,
        outside_changed=outside,
        outside=n - sum(s["end"] - s["start"] for s in scopes),
        parent=digest(before),
        candidate=digest(after),
    )


def compare(parent, child, scopes):
    a, b = current(parent), current(child)
    n = a["proof"]["frames"]
    require(n == b["proof"]["frames"], "修订改变时间线长度")
    pcm = a["proof"]["audio"]
    identical = pcm == b["proof"]["audio"]
    title = any(s["id"] == "headline" for s in scopes)
    require(title or sum(s["end"] - s["start"] for s in scopes) < n, "不能豁免全片")
    streams = {}
    for name in ("after", "mixed"):
        require((name in a["artifacts"]) == (name in b["artifacts"]), "修订改变交付轨道")
        if name not in a["artifacts"]:
            continue
        left, right = (cut / (name + ".mp4") for cut in (parent, child))
        row = stats(hashes(left, n), hashes(right, n), scopes)
        if title:
            row["outside_band_equal"] = hashes(left, n, exclude_title=True) == hashes(
                right, n, exclude_title=True
            )
        if name == "mixed":

            def audio(path):
                return tool(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-xerror",
                        "-i",
                        str(path),
                        "-map",
                        "0:a:0",
                        "-f",
                        "s16le",
                        "-",
                    ]
                )

            identical &= audio(left) == audio(right)
        streams[name] = row
    return dict(
        pcm=pcm,
        candidate_pcm=b["proof"]["audio"],
        audio_equal=identical,
        streams=streams,
        localized=identical
        and bool(streams)
        and all(
            all(row["inside_changed"])
            and not row["outside_changed"]
            and row.get("outside_band_equal", True)
            for row in streams.values()
        ),
    )
