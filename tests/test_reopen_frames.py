"""An unchanged frame count or timestamp does not rule out wrong source pictures."""

import importlib.util
import subprocess
import zipfile
import zlib
from fractions import Fraction
from pathlib import Path
from struct import pack

import pytest

from davinci_ai_cut.edit_orchestrator import drp_timing as drp


def script(name):
    path = Path(__file__).resolve().parents[1] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def audit():
    return script("verify_reopen_frames")


def stripe(i):
    return bytes(170 if (j - 3 * i) % 64 < 12 else 50 for j in range(64))


def test_one_segment_shift_with_same_pts_and_recovery_at_next_cut(audit):
    # Camera PTS have a small positive drift against the nominal frame grid.
    reference = audit.Video(
        [stripe(i) for i in range(16)], [0] + [20 * i + 1 for i in range(1, 16)], Fraction(1, 600)
    )

    def preview(indices):
        return audit.Video([reference.frames[i] for i in indices], list(range(8)), Fraction(1, 30))

    before = preview([3, 4, 5, 6, 10, 11, 12, 13])
    copy = preview([2, 3, 4, 5, 10, 11, 12, 13])
    spans = [[0, 4, 3], [4, 8, 10]]
    videos = dict(source=reference, before=before, after=before, copy=copy)
    r = audit.evidence(spans, Fraction(30), videos, 2)
    assert not any(r["pts_errors"].values())
    assert r["status"] == "shift"
    first, second = r["segments"]
    assert first["copy"]["offsets"] == {"-1": 4}
    assert first["copy_vs_after"]["offsets"] == {"-1": 3}
    assert first["copy_vs_after"]["unknown"] == {"outside_span": 1}
    assert second["copy"]["offsets"] == {"0": 4}
    assert r["outside_span"] == [dict(render="copy", frame=0, index=2, expected=3)]
    row = r["rows"][0]
    assert (row["source_index"], row["nearest"], row["preceding"]) == (3, 3, 2)
    assert (row["copy"]["index"], row["copy"]["pts"]) == (2, 41)
    assert row["after"]["pts"] == 61
    aligned = audit.evidence(spans, Fraction(30), videos | dict(copy=before), 2)
    assert aligned["status"] == "sampled_aligned"
    assert not aligned["outside_span"]


def test_ambiguous_or_static_images_never_certify_alignment(audit):
    a, b = stripe(1), stripe(3)
    assert audit.measure(a, audit.match_window([a, a, a], 1, 1)) == dict(reason="low_motion")
    duplicate = audit.measure(a, audit.match_window([a, a, b], 1, 1))
    assert duplicate["reason"] == "ambiguous" and "offset" not in duplicate
    assert audit.summarize([duplicate] * 10)["status"] == "insufficient"
    assert audit.summarize([dict(offset=1)])["status"] == "suspect"
    assert audit.measure(a, audit.match_window([a, b], 0, 1, 0, 1)) == dict(reason="short")


def test_neutral_reference_control_preserves_10bit_highlights():
    from davinci_ai_cut.reference_style.calibration import NEUTRAL, balance_filter

    # Three planar RGB channels, four distinct samples each, all above 8-bit white.
    frame = pack("<4H", 320, 512, 768, 960) * 3
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-s",
        "2x2",
        "-pix_fmt",
        "gbrp10le",
        "-i",
        "pipe:0",
        "-vf",
        balance_filter(NEUTRAL) + "format=gbrp10le",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    assert subprocess.run(cmd, input=frame, capture_output=True, check=True).stdout == frame


def test_decode_uses_display_pts_and_selected_stream(tmp_path, audit):
    path = tmp_path / "motion.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-n",
            "-f",
            "lavfi",
            "-i",
            "color=gray:size=160x120:rate=10:duration=0.6",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x120:rate=10:duration=0.6",
            "-map",
            "0:v",
            "-map",
            "1:v",
            "-filter:v:1",
            "settb=1/1000,setpts=100*N+7*gte(N\\,3)",
            "-fps_mode",
            "passthrough",
            "-enc_time_base",
            "1:1000",
            "-c:v",
            "ffv1",
            str(path),
        ],
        check=True,
    )
    still = audit.decode(path, (0, 0, 1, 1), 0)
    animated = audit.decode(path, (0, 0, 1, 1), 1)
    detail = audit.decode(path, (0, 0, 1, 1), 1, detail=True)
    assert len(detail.frames[0]) == 4 * len(still.frames[0]) and detail.pts == animated.pts
    assert len(set(still.frames)) == 1 and len(set(animated.frames)) == 6
    assert animated.time_base == Fraction(1, 1000) and animated.pts == [0, 100, 200, 307, 407, 507]
    r = audit.evidence(
        [[0, 6, 0]],
        Fraction(10),
        dict(source=animated, before=still, after=still, copy=animated),
        1,
    )
    assert r["status"] == "pts_mismatch" and r["pts_errors"]["copy"] == [3, 4, 5]
    with pytest.raises(ValueError, match="归一化检查区域"):
        audit.decode(path, (0.6, 0.9, 0.8, 0.7))


# Source and composition times observed on the type03 / G exports. The two
# leading cuts have no Fusion nodes. Spans end exclusively, Fusion inclusively.
SPANS = [(0, 1, 0), (1, 13, 88), (13, 653, 284)]


def project(tmp_path, *, global_out=1301, global_in=-284, render_end=639, extra=b""):
    archive = tmp_path / "项目.drp"
    uid = "00000000-0000-0000-0000-000000000001"

    def packed(data, order):
        return len(data).to_bytes(4, order) + zlib.compress(data)

    tools = (
        "MediaIn1 = MediaIn { CustomData = { MEDIA_START_FRAME = -284, MEDIA_NUM_FRAMES = 1586, "
        "MEDIA_MARK_IN = 0, MEDIA_MARK_OUT = 639, }, "
        f"Inputs = {{ GlobalIn = Input {{ Value = {global_in}, }}, "
        f"GlobalOut = Input {{ Value = {global_out}, }}, "
        "ClipTimeStart = Input { Value = -284, }, ClipTimeEnd = Input { Value = 1301, }, }, "
        "ViewInfo = {} }, Other = { GlobalOut = Input { Value = 99, } }"
    ).encode()
    envelope = (
        drp.SINGLE_COMP
        + f"Composition {{ RenderRange = {{ 0, {render_end} }}, ".encode()
        + b"GlobalRange = { -284, 1301 }, Compressed = true, }\0"
        + packed(tools + extra, "little")
    )
    block = packed(envelope, "big").hex()
    comp = (
        "<CompositionTable><Sm2TiCompositionTable><ActiveCompositionIdx>0</ActiveCompositionIdx>"
        f"<CompositionBA>{block}</CompositionBA></Sm2TiCompositionTable></CompositionTable>"
    )
    clips = "".join(
        f'<Element><Sm2TiVideoClip DbId="{uid}"><Start>{start}</Start>'
        f"<Duration>{stop - start}</Duration><In>{src}</In>{comp if i == 2 else ''}"
        "</Sm2TiVideoClip></Element>"
        for i, (start, stop, src) in enumerate(SPANS)
    )
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            drp.POOL,
            f'<Sm2MpFolder><Sm2Timeline DbId="{uid}"><Name>Preview</Name><Sequence>'
            f'<Sm2Sequence DbId="{uid}"/></Sequence></Sm2Timeline></Sm2MpFolder>',
        )
        z.writestr(
            f"SeqContainer/{uid}.xml",
            f'<Sm2SequenceContainer DbId="{uid}"><VideoTrackVec><Element>'
            f'<Sm2TiTrack DbId="{uid}"><Type>0</Type><Sequence>{uid}</Sequence>'
            f"<Items>{clips}</Items></Sm2TiTrack></Element>"
            "<Element><Sm2TiTrack>unrelated overlay</Sm2TiTrack></Element>"
            "</VideoTrackVec></Sm2SequenceContainer>",
        )
        z.writestr("untrusted.py", "raise RuntimeError('external archive code')")
    return archive


def test_drp_matches_type03_including_short_uncomposited_cuts(tmp_path):
    archive = project(tmp_path)
    original = archive.read_bytes()
    report = drp.inspect_project(archive)
    assert report["timelines"]["Preview"][2]["MediaIn1"]["out_minus_clip_end"] == 0
    assert drp.verify_timing(archive, SPANS) == dict(
        clips=3, compositions=1, sha256=report["sha256"]
    )
    with pytest.raises(ValueError, match="剪口或入点"):
        drp.verify_timing(archive, [(0, 1, 1), *SPANS[1:]])
    assert archive.read_bytes() == original and list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize(
    "change", [dict(global_out=1302), dict(global_in=-283), dict(render_end=640)]
)
def test_drp_blocks_g_and_other_inconsistent_media_in_times(tmp_path, change):
    with pytest.raises(ValueError, match="第 3 段 MediaIn1"):
        drp.verify_timing(project(tmp_path, **change), SPANS)


def test_drp_rejects_ambiguous_and_unbounded_blocks(tmp_path):
    with pytest.raises(ValueError, match="不唯一"):
        drp.verify_timing(project(tmp_path, extra=b"MediaIn1 = MediaIn { }"), SPANS)
    with pytest.raises(ValueError, match="长度越界"):
        drp._inflate((drp.LIMIT + 1).to_bytes(4, "little"), "little")
    with pytest.raises(ValueError, match="损坏"):
        drp._inflate((1).to_bytes(4, "big") + zlib.compress(b"x" * 10000), "big")
    broken = tmp_path / "unsupported.drp"
    broken.write_bytes(b"not an archive")
    with pytest.raises(ValueError, match="损坏"):
        drp.verify_timing(broken, SPANS)


def test_paired_implicit_zero_only_for_verified_origin():
    """The first frame now has a framing comp too. Only both zero starts are elided."""

    def packed(data, order):
        return len(data).to_bytes(4, order) + zlib.compress(data)

    def encoded(extra=b"", media=0, origin=0):
        tools = (
            b"MediaIn1 = MediaIn { CustomData = { "
            + f"MEDIA_START_FRAME = {media}, MEDIA_NUM_FRAMES = 6, ".encode()
            + b"MEDIA_MARK_IN = 0, MEDIA_MARK_OUT = 0, }, Inputs = { "
            + extra
            + b"GlobalOut = Input { Value = 5, }, ClipTimeEnd = Input { Value = 5, }, "
            + b"}, ViewInfo = {} }"
        )
        data = (
            drp.SINGLE_COMP
            + b"Composition { RenderRange = { 0, 0 }, "
            + f"GlobalRange = {{ {origin}, 5 }}, Compressed = true, }}".encode()
            + b"\0"
            + packed(tools, "little")
        )
        return packed(data, "big").hex().encode()

    timing = drp._media_in(encoded(), source_in=0)
    assert timing["implicit_zero"] and timing["GlobalIn"] == timing["ClipTimeStart"] == 0
    for raw, src in (
        (encoded(), 1),
        (encoded(media=-1), 0),
        (encoded(origin=-1), 0),
        (encoded(b"GlobalIn = Input { Value = 0, }, "), 0),
        (encoded(b"ClipTimeStart = Input { SourceOp = 'Spline', }, "), 0),
    ):
        with pytest.raises(ValueError):
            drp._media_in(raw, source_in=src)
