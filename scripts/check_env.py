#!/usr/bin/env python3
"""Check local tools required by davinci-ai-cut."""
from __future__ import annotations
import argparse, importlib.util, shutil, subprocess, sys

def command_version(name: str) -> str | None:
    path = shutil.which(name)
    if not path:
        return None
    try:
        result = subprocess.run([name, "-version"], capture_output=True, text=True, timeout=5)
        return (result.stdout or result.stderr).splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        return "present, version check failed"

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="optional Python transcription model module to check")
    args = parser.parse_args()
    failed = False
    for name in ("ffmpeg", "ffprobe"):
        version = command_version(name)
        if version:
            print(f"OK   {name}: {version}")
        else:
            print(f"FAIL {name}: not found")
            failed = True
    if args.model:
        loaded = importlib.util.find_spec(args.model) is not None
        print(f"{'OK  ' if loaded else 'FAIL'} model {args.model}: {'loadable' if loaded else 'not installed'}")
        failed = failed or not loaded
    else:
        print("SKIP transcription model: pass --model <module> to check one")
    return int(failed)

if __name__ == "__main__":
    sys.exit(main())
