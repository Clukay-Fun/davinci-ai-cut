"""Create immutable offline review pages without invoking Resolve or a model."""

import base64
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from davinci_ai_cut.edit_orchestrator.baseline import canonical, fingerprint, require
from davinci_ai_cut.edit_orchestrator.store import sync_directory

from .evidence import candidate, collect, read


def render(data):
    base = Path(__file__).parent
    script = (base / "app.js").read_text()
    checksum = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    payload = canonical(data).translate({ord(c): f"\\u{ord(c):04x}" for c in "<>&\u2028\u2029"})
    return (
        (base / "page.html")
        .read_text()
        .replace("@HASH@", checksum)
        .replace("@CSS@", (base / "style.css").read_text())
        .replace("@JS@", script)
        .replace("@DATA@", payload)
    ).encode()


def generate(root, output=None, *, result=None, comparison=None, candidates=()):
    root = root.absolute()
    automatic = result is not None
    data = collect(
        root,
        result if automatic else read(root / "delivery.json"),
        comparison.absolute() if comparison else None,
    )
    for path in candidates:
        entry = candidate(path.absolute(), data)
        require(all(i.get("job") != entry["job"] for i in data["movies"]), "重复候选")
        data["movies"].append(entry)
    raw = render(data)
    sha = hashlib.sha256(raw).hexdigest()
    version = data["version"][:16]
    target = (output or root / f"review-{version}-{sha[:16]}.html").absolute()
    require(target.suffix.lower() == ".html" and target.resolve() == target, "需要独立的 HTML 路径")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=target.parent) as tmp:
        tmp.write(raw)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, target)
        except FileExistsError:
            require(
                automatic and fingerprint(target) == dict(size=len(raw), sha256=sha),
                "页面已存在，禁止覆盖",
            )
    sync_directory(target.parent)
    return dict(status="ready", file=str(target), sha256=sha, version=data["version"])


def receipt(root, result):
    # Delivery has already passed the mandatory audit. A presentation error cannot
    # invalidate the render, or cause another Resolve/model invocation.
    try:
        return generate(root, result=result)
    except Exception as exc:
        return dict(
            status="failed",
            error=type(exc).__name__,
            reason="审阅页未生成，保留交付物，可用 v2 review 补建",
        )
