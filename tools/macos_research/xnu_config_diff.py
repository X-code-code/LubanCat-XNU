"""Read-only XNU target macro, MASTER config diff, and macOS compatibility reporting."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

TARGET_SUBSYSTEMS = (
    "osfmk",
    "bsd",
    "iokit",
    "pexpert",
    "libkern",
    "security",
    "config",
    "makedefs",
    "EXTERNAL_HEADERS",
)
SOURCE_SUFFIXES = {".c", ".cpp", ".h", ".s", ".S", ".defs", ".master", ".exports", ".cfg", ".mk", ""}

_PATTERNS = {
    "XNU_TARGET_OS_OSX": re.compile(r"\bXNU_TARGET_OS_OSX\b"),
    "XNU_TARGET_OS_IOS": re.compile(r"\bXNU_TARGET_OS_IOS\b"),
    "CONFIG_EMBEDDED": re.compile(r"\b(?:XNU_TARGET_OS_EMBEDDED|CONFIG_EMBEDDED)\b"),
    "ptrauth_calls": re.compile(r"\bptrauth_calls\b"),
    "IOUserServer": re.compile(r"\bIOUserServer\b"),
}

_MASTER_GROUP_RE = re.compile(r"^\s*#\s*([A-Z][A-Z0-9_]*)\s*=\s*\[\s*([^\]]*?)\s*\]", re.MULTILINE)


def scan_xnu_target_macros(xnu_root: str | Path) -> dict[str, Any]:
    """Count target macro and DriverKit occurrences across XNU subsystems (read-only)."""
    root = Path(xnu_root)
    if not root.is_dir():
        raise FileNotFoundError(f"XNU source root not found: {root}")

    by_subsystem: dict[str, dict[str, int]] = {}
    totals = {f"{k}_files": 0 for k in _PATTERNS}
    totals.update({f"{k}_hits": 0 for k in _PATTERNS})

    for sub in TARGET_SUBSYSTEMS:
        subdir = root / sub
        if not subdir.is_dir():
            continue
        sub_stats: dict[str, int] = {}
        for k in _PATTERNS:
            sub_stats[f"{k}_files"] = 0
            sub_stats[f"{k}_hits"] = 0
        for p in sorted(subdir.rglob("*")):
            if not p.is_file() or p.suffix not in SOURCE_SUFFIXES:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for k, rx in _PATTERNS.items():
                n = len(rx.findall(text))
                if n:
                    sub_stats[f"{k}_files"] += 1
                    sub_stats[f"{k}_hits"] += n
        by_subsystem[sub] = sub_stats
        for k in _PATTERNS:
            totals[f"{k}_files"] += sub_stats[f"{k}_files"]
            totals[f"{k}_hits"] += sub_stats[f"{k}_hits"]

    return {
        "read_only": True,
        "xnu_root": str(root),
        "totals": totals,
        "by_subsystem": by_subsystem,
    }


def _parse_master_groups(text: str) -> dict[str, set[str]]:
    groups: dict[str, set[str]] = {}
    for match in _MASTER_GROUP_RE.finditer(text):
        name = match.group(1)
        tokens = [tok for tok in match.group(2).split() if tok]
        groups[name] = set(tokens)
    return groups


def diff_master_config_tokens(base_text: str, target_text: str) -> dict[str, Any]:
    """Compare token sets of MASTER.* configuration groups (e.g. iOS vs macOS)."""
    base_groups = _parse_master_groups(base_text)
    target_groups = _parse_master_groups(target_text)
    all_names = sorted(set(base_groups) | set(target_groups))
    group_diffs: dict[str, dict[str, list[str]]] = {}
    total_added = 0
    total_removed = 0
    for name in all_names:
        b = base_groups.get(name, set())
        t = target_groups.get(name, set())
        added = sorted(t - b)
        removed = sorted(b - t)
        if added or removed:
            group_diffs[name] = {"added": added, "removed": removed}
            total_added += len(added)
            total_removed += len(removed)
    return {
        "groups_compared": len(all_names),
        "groups_changed": len(group_diffs),
        "total_added": total_added,
        "total_removed": total_removed,
        "diffs": group_diffs,
    }


DEFAULT_MACOS_MATRIX: list[dict[str, Any]] = [
    {
        "macos_version": "11 Big Sur",
        "darwin": "20.x",
        "xnu_branch": "xnu-7195",
        "apple_silicon_system_arch": "arm64e",
        "third_party_plain_arm64_apps": True,
        "dyld_cache_location": "/System/Library/dyld/",
        "cryptex_required": False,
        "native_rk3588s_feasible": False,
        "reason": "系统内核/launchd/dyld_shared_cache 为 arm64e (PAC)，RK3588S 缺乏 FEAT_PAuth",
    },
    {
        "macos_version": "12 Monterey",
        "darwin": "21.x",
        "xnu_branch": "xnu-8019",
        "apple_silicon_system_arch": "arm64e",
        "third_party_plain_arm64_apps": True,
        "dyld_cache_location": "/System/Library/dyld/ (split subcaches)",
        "cryptex_required": False,
        "native_rk3588s_feasible": False,
        "reason": "系统二进制与共享缓存为 arm64e (PAC)，且分片子缓存仍要求硬件 PAC 签名",
    },
    {
        "macos_version": "13 Ventura",
        "darwin": "22.x",
        "xnu_branch": "xnu-8792/8796",
        "apple_silicon_system_arch": "arm64e",
        "third_party_plain_arm64_apps": True,
        "dyld_cache_location": "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/",
        "cryptex_required": True,
        "native_rk3588s_feasible": False,
        "reason": "系统二进制为 arm64e (PAC)，且引入 Cryptex/RSR 分卷机制",
    },
    {
        "macos_version": "14 Sonoma (14.6)",
        "darwin": "23.6.0",
        "xnu_branch": "xnu-10063.141.1/.2",
        "apple_silicon_system_arch": "arm64e",
        "third_party_plain_arm64_apps": True,
        "dyld_cache_location": "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/",
        "cryptex_required": True,
        "native_rk3588s_feasible": False,
        "reason": "与当前 iPadOS 17.7.11 同属 Darwin 23.6.0/xnu-10063，但系统用户态为 arm64e (PAC) 且需 XNU_TARGET_OS_OSX",
    },
    {
        "macos_version": "15 Sequoia",
        "darwin": "24.x",
        "xnu_branch": "xnu-11215",
        "apple_silicon_system_arch": "arm64e",
        "third_party_plain_arm64_apps": True,
        "dyld_cache_location": "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/",
        "cryptex_required": True,
        "native_rk3588s_feasible": False,
        "reason": "系统二进制为 arm64e (PAC)，内核版本高于当前 xnu-10063",
    },
    {
        "macos_version": "27.3 (UniXNU 26C5035r)",
        "darwin": "25.5.0 (xnu-12377.121.6 适配)",
        "xnu_branch": "xnu-12377.121.6",
        "apple_silicon_system_arch": "arm64e",
        "third_party_plain_arm64_apps": True,
        "dyld_cache_location": "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/",
        "cryptex_required": True,
        "native_rk3588s_feasible": False,
        "reason": "UniXNU 官方唯一内置 macOS profile，硬性要求 arm64e (FEAT_PAuth) 与 Mac Xcode 主机",
    },
]


def build_compatibility_report(
    board_name: str = "LubanCat-4 V1 (RK3588S)",
    board_has_pauth: bool = False,
    board_page_size: int = 4096,
    versions: list[dict[str, Any]] | None = None,
    macho_stats: dict[str, Any] | None = None,
    xnu_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a structured compatibility assessment without claiming unverified execution."""
    matrix = versions if versions is not None else DEFAULT_MACOS_MATRIX
    evaluated: list[dict[str, Any]] = []
    for row in matrix:
        sys_arch = row["apple_silicon_system_arch"]
        blocked_by_pac = (sys_arch == "arm64e") and (not board_has_pauth)
        evaluated.append(
            {
                **row,
                "blocked_by_pac": blocked_by_pac,
                "native_rk3588s_feasible": (not blocked_by_pac) and bool(row.get("native_rk3588s_feasible", False)),
            }
        )

    return {
        "schema": "catintosh-macos-compat-report/1",
        "read_only": True,
        "board": {
            "name": board_name,
            "feat_pauth": board_has_pauth,
            "page_size_bytes": board_page_size,
        },
        "current_baseline": {
            "os": "iPadOS 17.7.11 (21H461)",
            "darwin": "23.6.0",
            "xnu": "10063.141.1",
            "arch": "arm64 (non-PAC)",
        },
        "summary_verdict": (
            "blocked_on_feat_pauth_for_all_apple_silicon_macos_releases"
            if not board_has_pauth
            else "requires_osx_target_and_graphics_validation"
        ),
        "versions": evaluated,
        "macho_stats": macho_stats,
        "xnu_stats": xnu_stats,
    }


def render_compatibility_markdown(report: dict[str, Any]) -> str:
    """Render compatibility report dict into concise Chinese Markdown."""
    board = report["board"]
    base = report["current_baseline"]
    lines = [
        "# macOS ARM64 兼容性评估报告（离线生成）",
        "",
        f"- 目标板：`{board['name']}`（`FEAT_PAuth={board['feat_pauth']}`，页大小 `{board['page_size_bytes']}` B）",
        f"- 当前基线：`{base['os']}` / `Darwin {base['darwin']}` / `XNU {base['xnu']}` / `{base['arch']}`",
        f"- 总结判定：`{report['summary_verdict']}`",
        "",
        "| macOS 版本 | Darwin | XNU | 系统切片 | PAC 阻断 | 备注 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["versions"]:
        lines.append(
            f"| {row['macos_version']} | {row['darwin']} | {row['xnu_branch']} "
            f"| `{row['apple_silicon_system_arch']}` | {'是' if row['blocked_by_pac'] else '否'} | {row['reason']} |"
        )
    if report.get("xnu_stats"):
        t = report["xnu_stats"]["totals"]
        lines.extend(
            [
                "",
                "## XNU 目标宏统计",
                "",
                f"- `XNU_TARGET_OS_OSX`: `{t['XNU_TARGET_OS_OSX_files']}` 文件 / `{t['XNU_TARGET_OS_OSX_hits']}` 命中",
                f"- `XNU_TARGET_OS_IOS`: `{t['XNU_TARGET_OS_IOS_files']}` 文件 / `{t['XNU_TARGET_OS_IOS_hits']}` 命中",
                f"- `ptrauth_calls`: `{t['ptrauth_calls_files']}` 文件 / `{t['ptrauth_calls_hits']}` 命中",
                f"- `IOUserServer`: `{t['IOUserServer_files']}` 文件 / `{t['IOUserServer_hits']}` 命中",
            ]
        )
    if report.get("macho_stats"):
        ms = report["macho_stats"]
        lines.extend(
            [
                "",
                "## Mach-O 样本统计",
                "",
                f"- 扫描文件：`{ms['scanned_files']}`，Mach-O：`{ms['macho_files']}`（FAT：`{ms['fat_files']}`），已签名切片：`{ms['signed_slices']}`",
                f"- 架构分布：`{ms['architecture_counts']}`",
            ]
        )
    return "\n".join(lines) + "\n"
