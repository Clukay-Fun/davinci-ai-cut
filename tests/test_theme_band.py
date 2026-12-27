"""A full-width Theme backing cannot stand in for either line of title ink."""

import subprocess

import pytest

from davinci_ai_cut.subtitle_style.evidence import compare

HEIGHT = 768
BG = dict(width=1.0, height=0.138, center_y=0.852, opacity=0.64, color="#000000")
LINES = [dict(x=0.5, y=y, size=0.1, text="主题", ink="#FBDD00") for y in (0.873, 0.831)]
PLAN = dict(
    operations=[
        dict(
            cue=1,
            end=4,
            layers=[dict(text="字幕", size=0.1, x=0.5, y=0.36, start=1, zoom=1, reveal=[])],
        )
    ],
    headlines=[dict(lines=[LINES[0] | dict(backdrop=BG), LINES[1]])],
)


def _clip(path, overlays):
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-f",
        "lavfi",
        "-i",
        f"color=white:s=432x{HEIGHT}:r=30",
    ]
    if overlays:
        args += ["-vf", ",".join(overlays)]
    subprocess.run([*args, "-frames:v", "6", "-c:v", "mpeg4", str(path)], check=True)
    return path


@pytest.mark.parametrize("missing", [None, 1, 2])
def test_native_band_control_and_independent_ink(tmp_path, missing):
    baseline = _clip(tmp_path / "before.mp4", [])
    boxes = [
        "drawbox=x=0:y=60:w=432:h=106:c=black@0.64:t=fill",
        "drawbox=x=200:y=486:w=32:h=12:c=black:t=fill:enable='between(n,1,3)'",
    ]
    for n, y in enumerate((92, 124), 1):
        gate = ":enable='not(eq(n,2))'" if missing == n else ""
        boxes.append(f"drawbox=x=202:y={y}:w=28:h=10:c=yellow:t=fill{gate}")
    rendered = _clip(tmp_path / "after.mp4", boxes)
    if missing is not None:
        with pytest.raises(ValueError, match=f"第 {missing} 行缺少字色证据，帧 2"):
            compare(baseline, rendered, PLAN, 6)
    else:
        proof = compare(baseline, rendered, PLAN, 6)
        assert proof["title_region_frames"] == [6, 6] and proof["control_frames"] == 3
        assert min(proof["title_ink"]["min_pixels_per_line"]) > 100
        boxes.append("drawbox=x=0:y=28:w=432:h=15:c=black:t=fill")
        shifted = _clip(tmp_path / "shift.mp4", boxes)
        with pytest.raises(ValueError, match="区间外变化"):
            compare(baseline, shifted, PLAN, 6)
