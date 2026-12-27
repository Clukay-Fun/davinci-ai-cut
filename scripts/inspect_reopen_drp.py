"""Read only V1 MediaIn timing from local Resolve DRPs alongside verify_reopen_frames.

This diagnostic recognizes the observed Resolve export layout, not a public format.
A field difference is a clue, never proof of which frame was rendered. No project
data is executed, extracted to disk or written back into the archive.
"""

import argparse
from pathlib import Path

from davinci_ai_cut.edit_orchestrator.baseline import require
from davinci_ai_cut.edit_orchestrator.drp_timing import inspect_project
from davinci_ai_cut.edit_orchestrator.store import publish


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("projects", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    path = args.output.absolute()
    require(
        path.resolve() == path and path.suffix == ".json" and not path.exists(),
        "需要未占用的 JSON 路径",
    )
    rows = []
    for project in args.projects:
        try:
            result = inspect_project(project.absolute())
        except (ValueError, OSError):
            result = dict(status="unreadable_or_unsupported")
        label = project.name if project.is_absolute() else str(project)
        rows.append(dict(project=label, **result))
    publish(path, dict(projects=rows))
    unknown = sum("status" in row for row in rows)
    print(f"读取 {len(rows) - unknown}，未判 {unknown}。仅供与实渲帧交叉核对。")
    return int(bool(unknown))


if __name__ == "__main__":
    raise SystemExit(main())
