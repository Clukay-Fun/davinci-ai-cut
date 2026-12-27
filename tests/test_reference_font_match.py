"""Exercise the macOS font diagnostic using freshly rasterized, known text."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "match_reference_fonts.swift"


@pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("swiftc"),
    reason="CoreText requires a macOS Swift toolchain",
)
def test_font_coverage_roles_and_fresh_export(tmp_path):
    # Independent local fixture using CoreGraphics text via AppKit. Numerals
    # avoid testing for optional CJK font packs on a particular machine.
    fixture = r"""
import AppKit
let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 250, pixelsHigh: 200,
  bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
  colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
NSColor.black.setFill()
NSRect(x: 0, y: 0, width: 250, height: 200).fill()
for (n,name) in ["Helvetica-Bold","Helvetica"].enumerated() {
    ("38602" as NSString).draw(at: NSPoint(x: 10,y: 100*n + 4), withAttributes: [
      .font: NSFont(name: name,size: 72)!,
      .foregroundColor: n == 1 ? NSColor.yellow : NSColor.white])
}
try bitmap.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath:"frame.png"))
"""
    subprocess.run(["swift", "-e", fixture], cwd=tmp_path, check=True)
    binary = tmp_path / "match"
    subprocess.run(["swiftc", "-O", SCRIPT, "-o", binary], check=True)
    spec = {
        "title": [dict(text="38602", rect=[8, 0, 204, 98], ink="#FFFF00")],
        "subtitle": [dict(text="38602", rect=[8, 100, 204, 98], ink="#FFFFFF")],
    }
    (tmp_path / "runs.json").write_text(json.dumps(spec))
    (tmp_path / "fonts.json").write_text('{"fonts":"Helvetica:Regular,Bold"}')
    # Include a black frame first. Seeking by the wrong index would return no glyphs.
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            "frame.png",
            "-vf",
            "tpad=start=1",
            "-c:v",
            "png",
            "source.mov",
        ],
        cwd=tmp_path,
        check=True,
    )
    cmd = [
        binary,
        "--frame",
        "1",
        "--stream",
        "0",
        "source.mov",
        "runs.json",
        "result",
        "fonts.json",
    ]
    cmd.extend(["--compare", "1", "0", "source.mov", "runs.json"])
    subprocess.run(cmd, cwd=tmp_path, check=True)
    for role, face in [("title", "Helvetica"), ("subtitle", "Helvetica-Bold")]:
        folder = tmp_path / "result"
        report = json.loads((folder / f"{role}.json").read_text())
        assert report["position"] == {"frame": 1, "stream": 0}
        assert report["sheetOrder"][0] == face
        assert len(report["pixelWidths"]) == 5
        comparison = json.loads((folder / f"{role}-comparison.json").read_text())
        assert comparison["meanDice"] == pytest.approx(1)
        assert comparison["meanAbsWidthError"] == 0
        assert (folder / f"{role}.png").read_bytes().startswith(b"\x89PNG")
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    (tmp_path / "fonts.json").write_text('{"fonts":"not installed:Regular"}')
    cmd = [binary, "frame.png", "runs.json", "no-fonts", "fonts.json"]
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
