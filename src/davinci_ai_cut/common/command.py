"""模块独立入口与统一 CLI 共用的参数错误及运行错误处理。"""

import argparse
import sys
from collections.abc import Callable, Sequence
from typing import NoReturn

from .errors import DavinciAiCutError


class CommandParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"错误：参数无效：{message}", file=sys.stderr)
        raise SystemExit(1)


def dispatch(handler: Callable[[argparse.Namespace], int], args: argparse.Namespace) -> int:
    try:
        return int(handler(args))
    except (DavinciAiCutError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


def module_main(
    configure_parser: Callable[[argparse.ArgumentParser], object],
    run_command: Callable[[argparse.Namespace], int],
    argv: Sequence[str] | None = None,
) -> int:
    parser = CommandParser()
    configure_parser(parser)
    return dispatch(run_command, parser.parse_args(argv))
