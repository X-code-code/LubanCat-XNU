# SPDX-License-Identifier: BSD-2-Clause-Patent
"""CLI entrypoint for Catintosh GPU G0/G1 offline audit tools."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .dt_audit import audit_dts_file, format_chinese_summary
from .serial_probe_parser import parse_gpu_serial_log


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LubanCat-4 V1 GPU G0/G1 offline tools")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_dt = sub.add_parser("audit-dts", help="Audit GPU nodes and phandle references in a DTS file")
    p_dt.add_argument("--dts", required=True, type=Path)
    p_dt.add_argument("--json-out", type=Path)
    p_dt.add_argument("--md-out", type=Path)

    p_ser = sub.add_parser("parse-serial", help="Parse G1 GPU probe markers in a serial log")
    p_ser.add_argument("--log", required=True, type=Path)
    p_ser.add_argument("--source-kind", choices=("synthetic", "real_board"), required=True)
    p_ser.add_argument("--probe-symbol-present", choices=("true", "false", "unknown"), default="unknown")
    p_ser.add_argument("--json-out", type=Path)

    args = parser.parse_args(argv)

    if args.cmd == "audit-dts":
        report = audit_dts_file(args.dts)
        js = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        md = format_chinese_summary(report)
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(js, encoding="utf-8")
        if args.md_out:
            args.md_out.parent.mkdir(parents=True, exist_ok=True)
            args.md_out.write_text(md, encoding="utf-8")
        if not args.json_out and not args.md_out:
            sys.stdout.write(js)
        return 0

    if args.cmd == "parse-serial":
        text = args.log.read_text(encoding="utf-8", errors="replace")
        sym_map = {"true": True, "false": False, "unknown": None}
        report = parse_gpu_serial_log(
            text,
            source_kind=args.source_kind,
            probe_symbol_present=sym_map[args.probe_symbol_present],
        )
        js = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(js, encoding="utf-8")
        else:
            sys.stdout.write(js)
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
