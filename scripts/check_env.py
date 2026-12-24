#!/usr/bin/env python3
"""
描述: 本地运行环境检查脚本。
主要功能:
    - 检查 Python 版本是否满足 3.12 约束。
    - 检查系统 PATH 中的 ffmpeg 和 ffprobe 是否可用。
    - 检查可选转写模块（后续 video_transcribe 阶段默认使用 mlx_whisper）。
"""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys

# region 环境检查函数


def command_version(name: str) -> str | None:
    """
    获取外部命令首行版本信息。

    参数:
        - name: 可执行文件名称。

    功能:
        - 查找 PATH 中命令路径并执行 `<name> -version` 提取首行输出。
    """
    path = shutil.which(name)
    if not path:
        return None
    try:
        result = subprocess.run([name, "-version"], capture_output=True, text=True, timeout=5)
        output = (result.stdout or result.stderr).splitlines()
        return output[0] if output else "present, empty version output"
    except (OSError, subprocess.SubprocessError):
        return "present, version check failed"


def main() -> int:
    """
    环境检查主入口。

    功能:
        - 校验 Python 3.12、ffmpeg/ffprobe 及可选 --model 模块，失败时返回非零退出码。
    """
    parser = argparse.ArgumentParser(description="检查 davinci-ai-cut 本地依赖环境。")
    parser.add_argument(
        "--model",
        help="可选：检查指定 Python 转写模块是否已安装（如 mlx_whisper）",
    )
    args = parser.parse_args()

    failed = False
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info[:2] == (3, 12):
        print(f"OK   python: {py_ver}")
    else:
        print(f"FAIL python: {py_ver} (要求 Python 3.12)")
        failed = True

    for name in ("ffmpeg", "ffprobe"):
        version = command_version(name)
        if version:
            print(f"OK   {name}: {version}")
        else:
            print(f"FAIL {name}: not found")
            failed = True

    if args.model:
        loaded = importlib.util.find_spec(args.model) is not None
        status = "OK  " if loaded else "FAIL"
        detail = "loadable" if loaded else "not installed"
        print(f"{status} model {args.model}: {detail}")
        failed = failed or not loaded
    else:
        print(
            "SKIP transcription model: video_transcribe 阶段将使用 mlx_whisper，"
            "可传 --model mlx_whisper 检查"
        )

    return int(failed)


# endregion

if __name__ == "__main__":
    sys.exit(main())
