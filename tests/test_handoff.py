from fractions import Fraction

import pytest

from davinci_ai_cut.edit_orchestrator import handoff
from davinci_ai_cut.edit_orchestrator.store import publish
from davinci_ai_cut.fcpxml_builder import build_timeline_map


def test_review_joins_preserve_both_sources_and_exact_remainder():
    fps = Fraction(30000, 1001)
    tm = build_timeline_map(
        121 / fps + Fraction(1, 100), fps, [(1 / fps, 10 / fps), (50 / fps, 60 / fps)]
    )
    cues = [dict(start_ms=62, script="50元"), dict(start_ms=2200, script="结束")]
    result = handoff.listening_points(tm, 102, cues)
    assert result["listen_at_ms"] == [0, 33, 62, 1368, 2200, 3370]
    edges = result["listening_map"]
    assert edges["status"] == "pending" and edges["partial_tail"] == "1/100"
    assert edges["joins"] == [
        dict(
            frame=1,
            timeline="1001/30000",
            source_before_end="1001/30000",
            source_after_start="1001/3000",
        ),
        dict(
            frame=41,
            timeline="41041/30000",
            source_before_end="1001/600",
            source_after_start="1001/500",
        ),
    ]
    for n in (101, 103):
        with pytest.raises(ValueError, match="尾端"):
            handoff.listening_points(tm, n, cues)


def test_no_cut_or_partial_frame_does_not_imply_audio_approval():
    tm = build_timeline_map(Fraction(2), Fraction(30), [])
    result = handoff.listening_points(tm, 60, [])
    assert result["listen_at_ms"] == [0, 1967]
    assert result["listening_map"]["joins"] == []
    assert result["listening_map"]["partial_tail"] == "0/1"
    assert result["listening_map"]["status"] == "pending"


def test_conflicting_listen_guide_is_not_reused_or_overwritten(tmp_path, monkeypatch):
    index = dict(
        job="job",
        version="version",
        media=[],
        listen_at_ms=[0, 210],
        listening_map=dict(status="pending"),
    )
    monkeypatch.setattr(handoff, "execution_index", lambda *a: index)
    path = tmp_path / "execution.json"
    publish(path, index)
    saved = path.read_bytes()
    assert handoff.audit(tmp_path, None, None) == path
    index["listening_map"]["status"] = "passed"
    with pytest.raises(ValueError, match="执行证据"):
        handoff.audit(tmp_path, None, None)
    assert path.read_bytes() == saved


def test_brief_lists_only_verified_delivery_assets_and_preserves_prior_text(tmp_path):
    publish(
        tmp_path / "execution.json",
        dict(
            version="version",
            issues=[],
            media=[dict(relative="media/中文 #1.mov"), dict(relative="theme-alpha.mov")],
        ),
    )
    result = dict(
        plan="version",
        cut="cut-1-0",
        mixed=None,
        proof=dict(frames=123),
        degraded=[dict(reason="no_authorized_music")],
        review=dict(verdict="keep"),
        pending=["剪口和同步"],
    )
    report = handoff.write_brief(tmp_path, result)
    text = report.read_text()
    assert "cut-1-0/after.mp4" in text and "cut-1-0/backup.drp" in text
    assert "theme-alpha.mov" in text and "中文 #1.mov" in text
    assert "未生成" in text and "mixed.mp4" not in text
    assert "待人工复核" in text and "剪口和同步" in text
    assert handoff.write_brief(tmp_path, result) == report
    with pytest.raises(ValueError, match="交付摘要冲突"):
        handoff.write_brief(tmp_path, result | dict(mixed="cut-1-0/mixed.mp4"))
    assert report.read_text() == text


def test_delivery_preserves_local_reference_profile(tmp_path):
    source = tmp_path / "核对 #1.json"
    source.write_bytes(b'{ "schema_version": 1 }\r\n')
    identity = handoff.fingerprint(source)
    publish(tmp_path / "job.json", dict(style_profile=dict(path=str(source), identity=identity)))
    copy = tmp_path / handoff.deliver_profile(tmp_path, identity)
    assert copy.read_bytes() == source.read_bytes()
    copy.write_bytes(b"existing")
    with pytest.raises(ValueError, match="指纹"):
        handoff.deliver_profile(tmp_path, identity)
    assert copy.read_bytes() == b"existing"
