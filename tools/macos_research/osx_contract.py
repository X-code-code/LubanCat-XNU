"""Read-only OSX config token precheck and pure arm64 Darwin CLI contract verifier."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Iterable

from .xnu_config_diff import diff_master_config_tokens

KEY_MACOS_TOKENS: tuple[str, ...] = (
    "sysv_sem",
    "sysv_msg",
    "sysv_shm",
    "config_firmlinks",
    "config_arm_pfz",
    "config_audit",
    "config_csr",
    "config_csr_from_dt",
    "config_rosv_startup",
    "config_mount_vm",
    "config_basesystemroot",
    "config_union_mounts",
    "config_coredump",
    "config_hypervisor_public",
    "config_macf_lazy_vnode_labels",
    "config_uexc",
    "config_reslide_shared_cache",
    "second_static_trust_cache",
    "config_supplemental_signatures",
    "config_arcade",
    "config_file_leases",
    "fdesc",
    "nullfs",
    "quota",
    "config_searchfs",
    "config_volfs",
    "config_appledouble",
    "encrypted_swap",
)

DEFAULT_ALLOWED_CLI_DYLIBS: frozenset[str] = frozenset(
    {
        "/usr/lib/libSystem.B.dylib",
        "/usr/lib/libc++.1.dylib",
        "/usr/lib/libobjc.A.dylib",
        "/usr/lib/libz.1.dylib",
    }
)

ABI_SENSITIVE_FILES: dict[str, tuple[str, ...]] = {
    "iokit/Kernel/IOUserClient.cpp": ("PORT_HASH_SIZE", "IOUserClient"),
    "bsd/kern/kern_exec.c": ("ptrauth_calls", "shared_region", "cs_flags"),
    "osfmk/vm/vm_shared_region.c": ("shared_region", "RESLIDE"),
    "bsd/kern/bsd_init.c": ("rootauth", "apfs", "csr"),
}

_OSX_COND_RE = re.compile(r"\bXNU_TARGET_OS_OSX\b")


def check_darwin_cli_contract(
    macho_info: dict[str, Any],
    *,
    allowed_dylibs: Iterable[str] | None = None,
    allowed_platforms: Iterable[str] = ("macOS", "iOS"),
    page_size: int = 4096,
    require_executable: bool = True,
) -> dict[str, Any]:
    """Validate whether a parsed Mach-O/FAT image satisfies a pure arm64 4 KiB Darwin CLI contract."""
    if page_size <= 0 or (page_size & (page_size - 1)) != 0:
        raise ValueError(f"page_size must be a positive power of two, got {page_size}")

    allow_libs = frozenset(allowed_dylibs) if allowed_dylibs is not None else DEFAULT_ALLOWED_CLI_DYLIBS
    allow_plats = frozenset(allowed_platforms)
    slices: list[dict[str, Any]] = macho_info.get("slices", [])
    errors: list[str] = []
    warnings: list[str] = []

    arm64_plain = [s for s in slices if s.get("arch") == "arm64" and not s.get("requires_pac_arm64e")]
    arm64e_pac = [s for s in slices if s.get("requires_pac_arm64e")]

    if not arm64_plain:
        if arm64e_pac:
            errors.append("no plain arm64 slice; only arm64e/PAC slices present (blocked on RK3588S lacking FEAT_PAuth)")
        else:
            errors.append("no plain arm64 slice present")
        return {
            "contract": "pure-arm64-4k-darwin-cli/1",
            "pass": False,
            "errors": errors,
            "warnings": warnings,
            "selected_slice": None,
        }

    sl = arm64_plain[0]
    if arm64e_pac:
        warnings.append(f"FAT binary also contains {len(arm64e_pac)} arm64e/PAC slice(s); plain arm64 slice selected")

    if sl.get("subtype_caps", "0x00") not in ("0x00", "0x0"):
        errors.append(f"plain arm64 slice carries non-zero subtype caps {sl.get('subtype_caps')}")

    if require_executable and sl.get("filetype") != "MH_EXECUTE":
        errors.append(f"expected MH_EXECUTE, got {sl.get('filetype')}")

    plats = [bv.get("platform") for bv in sl.get("build_versions", [])] + [
        mv.get("platform") for mv in sl.get("min_versions", [])
    ]
    if not plats:
        warnings.append("no LC_BUILD_VERSION or LC_VERSION_MIN_* command present")
    else:
        bad_plats = [p for p in plats if p not in allow_plats]
        if bad_plats:
            errors.append(f"disallowed platform(s): {', '.join(sorted(set(bad_plats)))}")

    for seg in sl.get("segments", []):
        name = seg.get("name", "")
        if name == "__PAGEZERO":
            continue
        vmaddr = int(str(seg.get("vmaddr", "0")), 0)
        fileoff = int(seg.get("fileoff", 0))
        if vmaddr % page_size != 0:
            errors.append(f"segment {name} vmaddr {seg.get('vmaddr')} not aligned to {page_size} B")
        if fileoff % page_size != 0:
            errors.append(f"segment {name} fileoff {fileoff} not aligned to {page_size} B")

    disallowed_dylibs: list[str] = []
    weak_unlisted: list[str] = []
    for d in sl.get("dylibs", []):
        dpath = d.get("path", "")
        kind = d.get("kind", "load")
        if dpath not in allow_libs:
            if kind == "weak":
                weak_unlisted.append(dpath)
            else:
                disallowed_dylibs.append(f"{kind}:{dpath}")

    if disallowed_dylibs:
        errors.append(f"unlisted required dylib(s): {', '.join(disallowed_dylibs)}")
    if weak_unlisted:
        warnings.append(f"unlisted weak dylib(s): {', '.join(weak_unlisted)}")

    return {
        "contract": "pure-arm64-4k-darwin-cli/1",
        "pass": not errors,
        "errors": errors,
        "warnings": warnings,
        "selected_slice": {
            "arch": sl.get("arch"),
            "filetype": sl.get("filetype"),
            "platforms": plats,
            "minos": [bv.get("minos") for bv in sl.get("build_versions", [])],
            "dylib_count": len(sl.get("dylibs", [])),
            "segment_count": len(sl.get("segments", [])),
            "has_code_signature": bool(sl.get("has_code_signature")),
        },
        "page_size": page_size,
    }


def audit_osx_master_tokens(
    master_text: str,
    target_text: str,
    *,
    base_target_text: str | None = None,
    tokens: Iterable[str] = KEY_MACOS_TOKENS,
) -> dict[str, Any]:
    """Check key macOS configuration tokens against XNU config/MASTER and target MASTER.arm64.*."""
    tok_list = list(tokens)
    status: dict[str, dict[str, bool]] = {}
    missing_in_master: list[str] = []
    missing_in_target: list[str] = []

    for tok in tok_list:
        rx = re.compile(r"\b" + re.escape(tok) + r"\b", re.IGNORECASE)
        in_m = bool(rx.search(master_text))
        in_t = bool(rx.search(target_text))
        status[tok] = {"in_MASTER": in_m, "in_target": in_t}
        if not in_m:
            missing_in_master.append(tok)
        if not in_t:
            missing_in_target.append(tok)

    out: dict[str, Any] = {
        "read_only": True,
        "tokens_checked": len(tok_list),
        "present_in_MASTER": len(tok_list) - len(missing_in_master),
        "present_in_target": len(tok_list) - len(missing_in_target),
        "missing_in_MASTER": missing_in_master,
        "missing_in_target": missing_in_target,
        "token_status": status,
    }
    if base_target_text is not None:
        out["group_diff"] = diff_master_config_tokens(base_target_text, target_text)
    return out


def scan_osx_conditional_risks(xnu_root: str | Path) -> dict[str, Any]:
    """Scan ABI-sensitive XNU source files for XNU_TARGET_OS_OSX conditionals and keywords (read-only)."""
    root = Path(xnu_root)
    if not root.is_dir():
        raise FileNotFoundError(f"XNU source root not found: {root}")

    findings: dict[str, Any] = {}
    total_hits = 0
    for rel, keywords in ABI_SENSITIVE_FILES.items():
        path = root / rel
        if not path.is_file():
            findings[rel] = {"present": False, "osx_hits": 0, "lines": [], "keyword_hits": {}}
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        osx_lines = [{"line": idx, "text": line.strip()} for idx, line in enumerate(lines, 1) if _OSX_COND_RE.search(line)]
        kw_hits: dict[str, list[int]] = {}
        for kw in keywords:
            rx = re.compile(re.escape(kw), re.IGNORECASE)
            matched = [idx for idx, line in enumerate(lines, 1) if rx.search(line)]
            if matched:
                kw_hits[kw] = matched[:16]
        total_hits += len(osx_lines)
        findings[rel] = {
            "present": True,
            "osx_hits": len(osx_lines),
            "lines": osx_lines[:24],
            "keyword_hits": kw_hits,
        }

    return {
        "read_only": True,
        "xnu_root": str(root),
        "total_osx_hits_in_abi_files": total_hits,
        "files": findings,
    }
