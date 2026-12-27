"""Check the delivery boundary separately from real local browser acceptance."""

import json
import re
from pathlib import Path

import pytest

from davinci_ai_cut import review_center as center
from davinci_ai_cut.edit_orchestrator import worker
from davinci_ai_cut.edit_orchestrator.baseline import digest, fingerprint, load
from davinci_ai_cut.edit_orchestrator.store import publish
from davinci_ai_cut.review_center.evidence import movie, rendition


def test_offline_receipt_and_replay(tmp_path, monkeypatch):
    root = tmp_path / "中文 & #1"
    worker.initialize(root, {})
    path = root / "例子 #1.mov"
    path.write_bytes(b"test")
    unsafe = "</script><script>throw 1</script>\u2028&"
    data = dict(
        job="abc",
        version="d" * 64,
        director=unsafe,
        movies=[movie(path, fingerprint(path), "单片", "final")],
    )
    monkeypatch.setattr(center, "collect", lambda *_: data)
    result = dict(cut="cut-0-0", project="isolated")
    worker.finalize(root, result)
    event = worker.status(root)
    entry = load(root / "delivery.json")["review_center"]
    assert event["state"] == "delivered" and event["review_center"] == entry
    page = Path(entry["file"])
    assert fingerprint(page)["sha256"] == entry["sha256"]
    html = page.read_text()
    assert unsafe not in html and "innerHTML" not in html and "sha256-" in html
    payload = json.loads(re.search(r'type="application/json">(.*?)</script>', html)[1])
    assert payload == data and "%23" in payload["movies"][0]["url"]
    assert center.generate(root, result=result) == entry
    with pytest.raises(ValueError, match="禁止覆盖"):
        center.generate(root, page)
    with pytest.raises(ValueError, match="冲突"):
        worker.finalize(root, result | {"project": "wrong"})


def test_page_failure_preserves_evidence_and_real_status(tmp_path, monkeypatch):
    root = tmp_path / "job"
    worker.initialize(root, {})
    publish(root / "execution.json", {"frames": 73})
    original = fingerprint(root / "execution.json")

    def fail(*a, **kw):
        raise OSError("local path not for display")

    monkeypatch.setattr(center, "generate", fail)
    worker.finalize(root, dict(cut="cut-0-0", project="real", pending=["听审"]))
    report = load(root / "delivery.json")
    assert report["pending"] == ["听审"] and report["review_center"]["status"] == "failed"
    assert worker.status(root)["state"] == "delivered"
    assert fingerprint(root / "execution.json") == original
    assert not list(root.glob("*.html"))


def test_reject_swaps_and_foreign_history(tmp_path):
    asset = tmp_path / "test.mp4"
    asset.write_bytes(b"before")
    original = fingerprint(asset)
    alias = tmp_path / "alias.mp4"
    alias.symlink_to(asset)
    with pytest.raises(ValueError):
        movie(alias, original, "混音", "mix")
    asset.write_bytes(b"change")
    with pytest.raises(ValueError, match="指纹"):
        movie(asset, original, "历史", "history")
    with pytest.raises(ValueError, match="版本名称"):
        rendition(tmp_path, "../cut-0-1", {})


def test_history_bound_to_verified_render(tmp_path):
    folder = tmp_path / "cut-1-0"
    folder.mkdir(mode=0o700)
    plan = {"baseline": "base"}
    publish(folder / "edit-plan.json", plan)
    op = dict(
        project="version",
        phase="done",
        status="verified",
        receipts={"after": {"render": "Complete"}},
    )
    proof = {"frames": 100, "audio": {"sha256": "sample"}}
    index = dict(operations={folder.name: op}, verification=proof)
    publish(
        folder / "000001.json",
        dict(
            **op,
            root=str(folder),
            sequence=1,
            limit=1,
            baseline="base",
            run="run",
            plan=digest(plan),
            proof=proof,
            artifacts={"after": {"sha256": "first"}},
        ),
    )
    publish(folder / "review.json", {"observation": "已回退"})
    publish(folder / "video-review.json", {"source": {"source_file_sha256": "first"}})
    assert rendition(tmp_path, folder.name, index)[3]["observation"] == "已回退"
    op["receipts"]["after"]["render"] = "Failed"
    with pytest.raises(ValueError, match="渲染"):
        rendition(tmp_path, folder.name, index)
