"""Reference calibration needs both geometric and temporal evidence."""

import importlib.util
from fractions import Fraction
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def registration():
    path = Path(__file__).resolve().parents[1] / "scripts/register_reference.py"
    spec = importlib.util.spec_from_file_location("register_reference", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_static_wall_or_incompatible_background_refuses_fit(registration):
    with pytest.raises(ValueError, match="固定背景特征不足"):
        registration.edges(bytes(registration.W * registration.H), 16)
    with pytest.raises(ValueError, match="构图不稳定"):
        registration.transform([dict(scale=1, dx=x, dy=1, edge_error=8) for x in (-12, 0, 12)])


def test_known_zoom_translation_and_rgb_probe_use_inverse_mapping(registration):
    w, h = registration.W, registration.H
    # An irregular, repeatable background, enlarged 8%, moved right 22 px and up 4 px.
    rows = [
        bytes(30 + 150 * ((x // (17 + y // 200) + y // (20 + x // 160)) % 2) for x in range(w))
        for y in range(h)
    ]
    target = b"".join(rows)
    cols = [round((x - w / 2 - 22) / 1.08 + w / 2) for x in range(w)]
    selected = [rows[round((y - h / 2 + 4) / 1.08 + h / 2)] for y in range(h)]
    moved = b"".join(bytes(row[i] for i in cols) for row in selected)
    fit = registration.fit(moved, target)
    assert fit["scale"] == pytest.approx(1.08, abs=0.002)
    assert fit["dx"] == pytest.approx(22, abs=0.5) and fit["dy"] == pytest.approx(-4, abs=0.5)
    frame = bytes((50, 80, 130)) * (w * h)
    probe = registration.measure(frame, {"wall": (130, 200)}, (1.08, 22, -4))["wall"]
    assert (probe["x"], probe["y"]) == (140, 260)
    assert probe["rgb"] == [50, 80, 130] and probe["detail_g"] == 0
    with pytest.raises(ValueError, match="越界"):
        registration.measure(frame, {"wall": (5, 9)}, (1, 16, -8))


def test_distinct_poses_required_even_if_nominal_times_match(registration):
    a = registration.normalize([25, 100, 0, 245, 220])
    b = registration.normalize([90, 100, 250, 255, 205])
    assert registration.normalize([80, 80, 80]) is None
    assert registration.rank(a, {3: a, 4: a, 5: b}) is None
    assert registration.rank(a, {3: b, 4: a})["frame"] == 4
    row = dict(start=3, end=5, complete=4, progress=[2, 4], source={2: dict(frame=4)})
    assert registration.matched(row | dict(output={2: dict(frame=3)})) is None


def test_same_text_and_preserved_cut_grid_are_required(registration):
    cue = dict(
        cue_index=1,
        expected="生活费",
        start="0",
        end="1",
        face_detection_time="4/5",
        face_boxes=[[0.2, 0.2, 0.5, 0.5]],
    )
    op = dict(cue=1, start=3, end=29, layers=[dict(text="生活费", start=3, reveal=[[8, 1]])])

    def prepare():
        return registration.prepare(
            dict(caption_samples=[cue]),
            dict(operations=[op]),
            [(0, 3, 0), (3, 30, 42)],
            Fraction(30),
        )

    samples, grid = prepare()
    assert grid[3] == 42
    assert samples[0]["progress"] == [27, 26]
    cue["expected"] = "生活"
    with pytest.raises(ValueError, match="正文不符"):
        prepare()
