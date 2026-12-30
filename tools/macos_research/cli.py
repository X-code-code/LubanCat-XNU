"""Command-line interface for read-only macOS/XNU compatibility research tools."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .macho_audit import inspect_macho_file, scan_directory
from .osx_contract import (
    audit_osx_master_tokens,
    check_darwin_cli_contract,
    scan_osx_conditional_risks,
)
from .xnu_config_diff import (
    build_compatibility_report,
    diff_master_config_tokens,
    render_compatibility_markdown,
    scan_xnu_target_macros,
)


def _write_json(path: str | None, data: dict) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if path:
        Path(path).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="macos_research",
        description="只读离线 Mach-O / FAT / XNU 目标宏与 macOS 兼容性分析工具",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_insp = sub.add_parser("inspect-macho", help="检查单个 Mach-O 或 Universal/FAT 文件（只读）")
    p_insp.add_argument("path")
    p_insp.add_argument("--json-out")

    p_scan = sub.add_parser("scan-dir", help="递归统计目录内 Mach-O 架构、平台与 dylib 依赖（只读）")
    p_scan.add_argument("directory")
    p_scan.add_argument("--json-out")

    p_xnu = sub.add_parser("diff-xnu", help="统计 XNU 源码树中 OSX/IOS/PAC/DriverKit 宏分布（只读）")
    p_xnu.add_argument("xnu_root")
    p_xnu.add_argument("--json-out")

    p_master = sub.add_parser("diff-master", help="对比两份 XNU config/MASTER.* 配置项差异")
    p_master.add_argument("base")
    p_master.add_argument("target")
    p_master.add_argument("--json-out")

    p_rep = sub.add_parser("compat-report", help="生成 macOS ARM64 兼容性 JSON/Markdown 报告")
    p_rep.add_argument("--board-name", default="LubanCat-4 V1 (RK3588S)")
    p_rep.add_argument("--has-pauth", action="store_true")
    p_rep.add_argument("--page-size", type=int, default=4096)
    p_rep.add_argument("--macho-dir")
    p_rep.add_argument("--xnu-root")
    p_rep.add_argument("--json-out")
    p_rep.add_argument("--md-out")

    p_cli = sub.add_parser("check-cli", help="校验纯 arm64 4 KiB Darwin CLI 契约（只读）")
    p_cli.add_argument("path")
    p_cli.add_argument("--page-size", type=int, default=4096)
    p_cli.add_argument("--allow-dylib", action="append", dest="allow_dylibs")
    p_cli.add_argument("--json-out")

    p_tok = sub.add_parser("audit-osx-tokens", help="核对 XNU config/MASTER 与目标配置中的 macOS 关键 token")
    p_tok.add_argument("master")
    p_tok.add_argument("target")
    p_tok.add_argument("--base-target")
    p_tok.add_argument("--json-out")

    p_risk = sub.add_parser("scan-osx-risks", help="扫描 ABI 敏感文件中的 XNU_TARGET_OS_OSX 条件块（只读）")
    p_risk.add_argument("xnu_root")
    p_risk.add_argument("--json-out")

    args = parser.parse_args(argv)

    if args.cmd == "inspect-macho":
        _write_json(args.json_out, inspect_macho_file(args.path))
        return 0
    if args.cmd == "scan-dir":
        _write_json(args.json_out, scan_directory(args.directory))
        return 0
    if args.cmd == "diff-xnu":
        _write_json(args.json_out, scan_xnu_target_macros(args.xnu_root))
        return 0
    if args.cmd == "diff-master":
        base_text = Path(args.base).read_text(encoding="utf-8")
        target_text = Path(args.target).read_text(encoding="utf-8")
        _write_json(args.json_out, diff_master_config_tokens(base_text, target_text))
        return 0
    if args.cmd == "compat-report":
        ms = scan_directory(args.macho_dir) if args.macho_dir else None
        xs = scan_xnu_target_macros(args.xnu_root) if args.xnu_root else None
        report = build_compatibility_report(
            board_name=args.board_name,
            board_has_pauth=args.has_pauth,
            board_page_size=args.page_size,
            macho_stats=ms,
            xnu_stats=xs,
        )
        if args.md_out:
            Path(args.md_out).write_text(render_compatibility_markdown(report), encoding="utf-8")
        if args.json_out or not args.md_out:
            _write_json(args.json_out, report)
        return 0
    if args.cmd == "check-cli":
        info = inspect_macho_file(args.path)
        res = check_darwin_cli_contract(
            info,
            allowed_dylibs=args.allow_dylibs if args.allow_dylibs else None,
            page_size=args.page_size,
        )
        _write_json(args.json_out, res)
        return 0 if res["pass"] else 1
    if args.cmd == "audit-osx-tokens":
        m_text = Path(args.master).read_text(encoding="utf-8")
        t_text = Path(args.target).read_text(encoding="utf-8")
        b_text = Path(args.base_target).read_text(encoding="utf-8") if args.base_target else None
        _write_json(args.json_out, audit_osx_master_tokens(m_text, t_text, base_target_text=b_text))
        return 0
    if args.cmd == "scan-osx-risks":
        _write_json(args.json_out, scan_osx_conditional_risks(args.xnu_root))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
