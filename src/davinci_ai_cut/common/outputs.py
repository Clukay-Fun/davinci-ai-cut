"""严格 JSON 和多文件输出。每个文件原子发布，写入异常时恢复原文件。"""

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .errors import InputMediaError, OutputConflictError


def json_text(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("JSON 含重复键")
    return result


def _invalid(value: str) -> None:
    raise ValueError(f"非有限 JSON 数值 {value}")


def read_json(path: Path) -> dict:
    try:
        data = json.loads(
            path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique, parse_constant=_invalid
        )
        if not isinstance(data, dict):
            raise ValueError("顶层必须为对象")
        return data
    except (OSError, ValueError, RecursionError) as exc:
        raise InputMediaError(f"无法读取 JSON {path}（{exc}）") from exc


def check_paths(paths: list[Path], *, inputs: list[Path], overwrite: bool = False) -> None:
    """在构造输出字典前校验，以免同名键掩盖冲突。"""
    # 冻结模块会展开带引号的 ~/ 输入，比较时同时保护原始写法和展开后的路径。
    reserved = [candidate.resolve() for p in inputs for candidate in (p, p.expanduser())]
    for path in paths:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise OutputConflictError(f"输出不能是符号链接、目录或特殊文件：{path}")
        target = path.resolve()
        if any(
            target == other or (target.exists() and other.exists() and target.samefile(other))
            for other in reserved
        ):
            raise OutputConflictError(f"输出与输入或其他输出冲突：{path}")
        if target.exists() and not overwrite:
            raise OutputConflictError(f"文件已存在：{path}，如需覆盖请指定 --overwrite。")
        reserved.append(target)


def write_outputs(
    files: dict[Path, str | bytes], *, inputs: list[Path], overwrite: bool = False
) -> None:
    """先完成全部暂存。默认用排他硬链接发布，避免检查后覆盖新出现的文件。"""
    paths = list(files)
    staged: dict[Path, Path] = {}
    backups: dict[Path, Path] = {}
    published: list[Path] = []
    preserve_backups = False
    try:
        check_paths(paths, inputs=inputs, overwrite=overwrite)
        for path, data in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
                staged[path] = Path(temp.name)
                temp.write(data.encode("utf-8") if isinstance(data, str) else data)
        check_paths(paths, inputs=inputs, overwrite=overwrite)
        for path, temp_path in staged.items():
            if path.exists() and any(path.samefile(other) for other in published):
                raise OutputConflictError(f"多个输出指向同一文件：{path}")
            if overwrite and path.exists():
                backup = temp_path.with_suffix(".bak")
                os.link(path, backup)
                backups[path] = backup
                os.replace(temp_path, path)
            else:
                os.link(temp_path, path)
            published.append(path)
    except BaseException:
        preserve_backups = True
        for path in reversed(published):
            if path in backups:
                # 恢复失败时保留备份，便于人工恢复。
                os.replace(backups[path], path)
            else:
                path.unlink(missing_ok=True)
        preserve_backups = False
        raise
    finally:
        if not preserve_backups:
            for backup in backups.values():
                backup.unlink(missing_ok=True)
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)
