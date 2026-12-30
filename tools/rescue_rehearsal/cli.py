"""CLI for the self-contained synthetic ext4 offline shrink rehearsal.

By design, this CLI accepts NO external image path and NO block device path.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .core import (
    DEFAULT_BLOCK_SIZE,
    DEFAULT_ORIG_MIB,
    DEFAULT_TARGET_MIB,
    RehearsalError,
    run_rehearsal,
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="rescue_rehearsal",
        description="仅使用新建临时合成 ext4 普通文件演练离线检查、估小、缩小、安全截断、复检与回退恢复（无 root、无挂载、无 loop、不接收外部镜像或设备）",
    )
    parser.add_argument(
        "--work-dir",
        required=True,
        help="新建或空的专用临时目录（拒绝非空目录、符号链接与路径逃逸）",
    )
    parser.add_argument(
        "--orig-mib",
        type=int,
        default=DEFAULT_ORIG_MIB,
        help="合成原始 ext4 文件大小（MiB，限定 128..512，默认 192）",
    )
    parser.add_argument(
        "--target-mib",
        type=int,
        default=DEFAULT_TARGET_MIB,
        help="目标缩小大小（MiB，必须小于 orig-mib，默认 128）",
    )
    parser.add_argument(
        "--block-size",
        type=int,
        default=DEFAULT_BLOCK_SIZE,
        choices=(1024, 2048, 4096),
        help="ext4 块大小（默认 4096）",
    )
    parser.add_argument(
        "--report-out",
        help="可选 JSON 报告输出路径（不得与合成镜像同名）",
    )

    args = parser.parse_args(argv)
    try:
        report = run_rehearsal(
            work_dir=args.work_dir,
            orig_mib=args.orig_mib,
            target_mib=args.target_mib,
            block_size=args.block_size,
        )
    except RehearsalError as exc:
        print(f"FAIL rescue_rehearsal: {exc}", file=sys.stderr)
        return 1

    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.report_out:
        out_path = Path(args.report_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
