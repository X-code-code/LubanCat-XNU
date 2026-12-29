"""Read-only Mach-O, Universal/FAT, LC_BUILD_VERSION, and dylib dependency analyzer."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import struct
import uuid
from typing import Any

# Mach-O magic constants
MH_MAGIC = 0xFEEDFACE
MH_CIGAM = 0xCEFAEDFE
MH_MAGIC_64 = 0xFEEDFACF
MH_CIGAM_64 = 0xCFFAEDFE

# FAT / Universal Binary magic constants (big-endian on disk)
FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF

# CPU types
CPU_ARCH_ABI64 = 0x01000000
CPU_TYPE_X86 = 7
CPU_TYPE_X86_64 = CPU_TYPE_X86 | CPU_ARCH_ABI64
CPU_TYPE_ARM = 12
CPU_TYPE_ARM64 = CPU_TYPE_ARM | CPU_ARCH_ABI64

# CPU subtypes (masked with 0x00ffffff)
CPU_SUBTYPE_MASK = 0xFF000000
CPU_SUBTYPE_LIB64 = 0x80000000
CPU_SUBTYPE_ARM64_ALL = 0
CPU_SUBTYPE_ARM64_V8 = 1
CPU_SUBTYPE_ARM64E = 2
CPU_SUBTYPE_X86_64_ALL = 3
CPU_SUBTYPE_X86_64_H = 8

# Mach-O filetypes
FILETYPES: dict[int, str] = {
    0x1: "MH_OBJECT",
    0x2: "MH_EXECUTE",
    0x3: "MH_FVMLIB",
    0x4: "MH_CORE",
    0x5: "MH_PRELOAD",
    0x6: "MH_DYLIB",
    0x7: "MH_DYLINKER",
    0x8: "MH_BUNDLE",
    0x9: "MH_DYLIB_STUB",
    0xA: "MH_DSYM",
    0xB: "MH_KEXT_BUNDLE",
    0xC: "MH_FILESET",
    0xD: "MH_GPU_EXECUTE",
    0xE: "MH_GPU_DYLIB",
}

# Load commands
LC_REQ_DYLD = 0x80000000
LC_LOAD_DYLIB = 0x0C
LC_LOAD_WEAK_DYLIB = 0x18 | LC_REQ_DYLD
LC_SEGMENT_64 = 0x19
LC_UUID = 0x1B
LC_RPATH = 0x1C | LC_REQ_DYLD
LC_CODE_SIGNATURE = 0x1D
LC_REEXPORT_DYLIB = 0x1F | LC_REQ_DYLD
LC_LAZY_LOAD_DYLIB = 0x20
LC_LOAD_UPWARD_DYLIB = 0x23 | LC_REQ_DYLD
LC_VERSION_MIN_MACOSX = 0x24
LC_VERSION_MIN_IPHONEOS = 0x25
LC_VERSION_MIN_TVOS = 0x2F
LC_VERSION_MIN_WATCHOS = 0x30
LC_SOURCE_VERSION = 0x2A
LC_BUILD_VERSION = 0x32
LC_FILESET_ENTRY = 0x35 | LC_REQ_DYLD

DYLIB_COMMANDS: dict[int, str] = {
    LC_LOAD_DYLIB: "load",
    LC_LOAD_WEAK_DYLIB: "weak",
    LC_REEXPORT_DYLIB: "reexport",
    LC_LAZY_LOAD_DYLIB: "lazy",
    LC_LOAD_UPWARD_DYLIB: "upward",
}

PLATFORMS: dict[int, str] = {
    1: "macOS",
    2: "iOS",
    3: "tvOS",
    4: "watchOS",
    5: "bridgeOS",
    6: "macCatalyst",
    7: "iOSSimulator",
    8: "tvOSSimulator",
    9: "watchOSSimulator",
    10: "driverKit",
    11: "visionOS",
    12: "visionOSSimulator",
}

MAX_FAT_ARCHES = 64


class MachOParseError(ValueError):
    """Raised when input bytes do not form a valid, bounded Mach-O or FAT image."""


def _format_packed_version(raw: int) -> str:
    major = (raw >> 16) & 0xFFFF
    minor = (raw >> 8) & 0xFF
    patch = raw & 0xFF
    return f"{major}.{minor}.{patch}"


def _format_source_version(raw: int) -> str:
    a = (raw >> 40) & 0xFFFFFF
    b = (raw >> 30) & 0x3FF
    c = (raw >> 20) & 0x3FF
    d = (raw >> 10) & 0x3FF
    e = raw & 0x3FF
    return f"{a}.{b}.{c}.{d}.{e}"


def _decode_arch(cputype: int, cpusubtype: int) -> tuple[str, bool, int]:
    sub = cpusubtype & 0x00FFFFFF
    caps = (cpusubtype & CPU_SUBTYPE_MASK) >> 24
    if cputype == CPU_TYPE_ARM64:
        if sub == CPU_SUBTYPE_ARM64E:
            return "arm64e", True, caps
        if sub in (CPU_SUBTYPE_ARM64_ALL, CPU_SUBTYPE_ARM64_V8):
            return "arm64", False, caps
        return f"arm64(sub={sub})", False, caps
    if cputype == CPU_TYPE_X86_64:
        if sub == CPU_SUBTYPE_X86_64_H:
            return "x86_64h", False, caps
        return "x86_64", False, caps
    if cputype == CPU_TYPE_X86:
        return "i386", False, caps
    if cputype == CPU_TYPE_ARM:
        return f"arm(sub={sub})", False, caps
    return f"cpu(0x{cputype:x},0x{sub:x})", False, caps


def _read_cstring(buf: bytes, start: int, end: int) -> str:
    if start < 0 or start >= end or end > len(buf):
        raise MachOParseError("string offset out of bounds")
    slice_bytes = buf[start:end]
    nul = slice_bytes.find(b"\x00")
    if nul >= 0:
        slice_bytes = slice_bytes[:nul]
    return slice_bytes.decode("utf-8", errors="replace")


def _parse_single_macho(data: bytes, offset: int = 0, size: int | None = None) -> dict[str, Any]:
    end_limit = len(data) if size is None else offset + size
    if offset < 0 or end_limit > len(data) or end_limit - offset < 28:
        raise MachOParseError("truncated Mach-O header")

    magic_be = struct.unpack_from(">I", data, offset)[0]
    magic_le = struct.unpack_from("<I", data, offset)[0]
    if magic_le in (MH_MAGIC_64, MH_MAGIC):
        endian = "<"
        is_64 = magic_le == MH_MAGIC_64
        magic = magic_le
    elif magic_be in (MH_MAGIC_64, MH_MAGIC):
        endian = ">"
        is_64 = magic_be == MH_MAGIC_64
        magic = magic_be
    else:
        raise MachOParseError(f"unsupported Mach-O magic: 0x{magic_be:08x}")

    hdr_size = 32 if is_64 else 28
    if end_limit - offset < hdr_size:
        raise MachOParseError("truncated Mach-O header")

    if is_64:
        _, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, _reserved = struct.unpack_from(
            f"{endian}IIIIIIII", data, offset
        )
    else:
        _, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags = struct.unpack_from(
            f"{endian}IIIIIII", data, offset
        )

    cmds_start = offset + hdr_size
    cmds_end = cmds_start + sizeofcmds
    if cmds_end > end_limit:
        raise MachOParseError("sizeofcmds exceeds Mach-O bounds")

    arch, requires_pac, caps = _decode_arch(cputype, cpusubtype)
    build_versions: list[dict[str, Any]] = []
    min_versions: list[dict[str, Any]] = []
    dylibs: list[dict[str, str]] = []
    rpaths: list[str] = []
    segments: list[dict[str, Any]] = []
    fileset_entries: list[str] = []
    img_uuid: str | None = None
    source_version: str | None = None
    has_code_signature = False

    cur = cmds_start
    for idx in range(ncmds):
        if cur + 8 > cmds_end:
            raise MachOParseError(f"load command {idx} header truncated")
        cmd, cmdsize = struct.unpack_from(f"{endian}II", data, cur)
        if cmdsize < 8 or cur + cmdsize > cmds_end:
            raise MachOParseError(f"load command {idx} (0x{cmd:x}) invalid cmdsize {cmdsize}")
        cmd_end = cur + cmdsize

        if cmd == LC_SEGMENT_64 and cmdsize >= 72:
            segname = data[cur + 8 : cur + 24].split(b"\x00", 1)[0].decode("ascii", errors="replace")
            vmaddr, vmsize, fileoff, filesize = struct.unpack_from(f"{endian}QQQQ", data, cur + 24)
            segments.append(
                {
                    "name": segname,
                    "vmaddr": f"0x{vmaddr:x}",
                    "vmsize": vmsize,
                    "fileoff": fileoff,
                    "filesize": filesize,
                }
            )
        elif cmd == LC_UUID and cmdsize >= 24:
            img_uuid = str(uuid.UUID(bytes=data[cur + 8 : cur + 24])).upper()
        elif cmd == LC_SOURCE_VERSION and cmdsize >= 16:
            raw_sv = struct.unpack_from(f"{endian}Q", data, cur + 8)[0]
            source_version = _format_source_version(raw_sv)
        elif cmd == LC_CODE_SIGNATURE and cmdsize >= 16:
            has_code_signature = True
        elif cmd == LC_BUILD_VERSION and cmdsize >= 24:
            platform, minos, sdk, ntools = struct.unpack_from(f"{endian}IIII", data, cur + 8)
            build_versions.append(
                {
                    "platform_id": platform,
                    "platform": PLATFORMS.get(platform, f"unknown({platform})"),
                    "minos": _format_packed_version(minos),
                    "sdk": _format_packed_version(sdk),
                    "ntools": ntools,
                }
            )
        elif cmd in (
            LC_VERSION_MIN_MACOSX,
            LC_VERSION_MIN_IPHONEOS,
            LC_VERSION_MIN_TVOS,
            LC_VERSION_MIN_WATCHOS,
        ) and cmdsize >= 16:
            version, sdk = struct.unpack_from(f"{endian}II", data, cur + 8)
            plat_map = {
                LC_VERSION_MIN_MACOSX: "macOS",
                LC_VERSION_MIN_IPHONEOS: "iOS",
                LC_VERSION_MIN_TVOS: "tvOS",
                LC_VERSION_MIN_WATCHOS: "watchOS",
            }
            min_versions.append(
                {
                    "platform": plat_map[cmd],
                    "version": _format_packed_version(version),
                    "sdk": _format_packed_version(sdk),
                }
            )
        elif cmd in DYLIB_COMMANDS and cmdsize >= 24:
            str_off = struct.unpack_from(f"{endian}I", data, cur + 8)[0]
            if str_off < 24 or cur + str_off >= cmd_end:
                raise MachOParseError(f"dylib name offset {str_off} out of bounds")
            path = _read_cstring(data, cur + str_off, cmd_end)
            dylibs.append({"kind": DYLIB_COMMANDS[cmd], "path": path})
        elif cmd == LC_RPATH and cmdsize >= 12:
            str_off = struct.unpack_from(f"{endian}I", data, cur + 8)[0]
            if str_off < 12 or cur + str_off >= cmd_end:
                raise MachOParseError(f"rpath offset {str_off} out of bounds")
            rpaths.append(_read_cstring(data, cur + str_off, cmd_end))
        elif cmd == LC_FILESET_ENTRY and cmdsize >= 32:
            str_off = struct.unpack_from(f"{endian}I", data, cur + 24)[0]
            if str_off < 32 or cur + str_off >= cmd_end:
                raise MachOParseError(f"fileset entry name offset {str_off} out of bounds")
            fileset_entries.append(_read_cstring(data, cur + str_off, cmd_end))

        cur = cmd_end

    if cur != cmds_end:
        raise MachOParseError("load commands did not consume sizeofcmds")

    return {
        "format": "macho64" if is_64 else "macho32",
        "magic": f"0x{magic:08x}",
        "endian": "little" if endian == "<" else "big",
        "cputype": f"0x{cputype:x}",
        "cpusubtype": f"0x{cpusubtype:x}",
        "arch": arch,
        "requires_pac_arm64e": requires_pac,
        "subtype_caps": f"0x{caps:02x}",
        "filetype": FILETYPES.get(filetype, f"0x{filetype:x}"),
        "flags": f"0x{flags:x}",
        "ncmds": ncmds,
        "uuid": img_uuid,
        "source_version": source_version,
        "has_code_signature": has_code_signature,
        "build_versions": build_versions,
        "min_versions": min_versions,
        "dylibs": dylibs,
        "rpaths": rpaths,
        "segments": segments,
        "fileset_entries": fileset_entries,
        "slice_offset": offset,
        "slice_size": end_limit - offset,
    }


def inspect_macho_bytes(data: bytes) -> dict[str, Any]:
    """Parse a thin Mach-O or FAT/Universal Binary purely in memory."""
    if len(data) < 8:
        raise MachOParseError("file shorter than 8 bytes")

    magic_be = struct.unpack_from(">I", data, 0)[0]
    if magic_be in (FAT_MAGIC, FAT_MAGIC_64):
        is_fat64 = magic_be == FAT_MAGIC_64
        nfat_arch = struct.unpack_from(">I", data, 4)[0]
        if nfat_arch == 0 or nfat_arch > MAX_FAT_ARCHES:
            # Distinguishes FAT Mach-O from Java .class files (0xcafebabe + version).
            raise MachOParseError(f"invalid FAT nfat_arch={nfat_arch} (possibly Java class file)")
        entry_size = 32 if is_fat64 else 20
        table_end = 8 + nfat_arch * entry_size
        if table_end > len(data):
            raise MachOParseError("FAT arch table truncated")

        slices: list[dict[str, Any]] = []
        seen_ranges: list[tuple[int, int]] = []
        for i in range(nfat_arch):
            ent_off = 8 + i * entry_size
            if is_fat64:
                cputype, cpusubtype, s_off, s_size, _align, _res = struct.unpack_from(
                    ">IIQQII", data, ent_off
                )
            else:
                cputype, cpusubtype, s_off, s_size, _align = struct.unpack_from(
                    ">IIIII", data, ent_off
                )
            if s_off < table_end or s_size == 0 or s_off + s_size > len(data):
                raise MachOParseError(
                    f"FAT slice {i} out of bounds (offset={s_off}, size={s_size})"
                )
            for prev_start, prev_end in seen_ranges:
                if max(prev_start, s_off) < min(prev_end, s_off + s_size):
                    raise MachOParseError(f"FAT slice {i} overlaps previous slice")
            seen_ranges.append((s_off, s_off + s_size))
            parsed = _parse_single_macho(data, offset=s_off, size=s_size)
            declared_arch, _pac, _caps = _decode_arch(cputype, cpusubtype)
            parsed["fat_declared_arch"] = declared_arch
            slices.append(parsed)

        return {
            "is_fat": True,
            "format": "fat64" if is_fat64 else "fat32",
            "slice_count": len(slices),
            "architectures": [s["arch"] for s in slices],
            "has_plain_arm64": any(s["arch"] == "arm64" for s in slices),
            "has_arm64e_pac": any(s["requires_pac_arm64e"] for s in slices),
            "slices": slices,
        }

    single = _parse_single_macho(data, offset=0, size=len(data))
    return {
        "is_fat": False,
        "format": single["format"],
        "slice_count": 1,
        "architectures": [single["arch"]],
        "has_plain_arm64": single["arch"] == "arm64",
        "has_arm64e_pac": single["requires_pac_arm64e"],
        "slices": [single],
    }


def inspect_macho_file(path: str | Path) -> dict[str, Any]:
    """Read-only inspection of a single local Mach-O or FAT file."""
    p = Path(path)
    with p.open("rb") as fh:
        data = fh.read()
    info = inspect_macho_bytes(data)
    info["path"] = str(p)
    info["file_bytes"] = len(data)
    return info


def scan_directory(root: str | Path) -> dict[str, Any]:
    """Read-only recursive scan collecting architecture, platform, and dylib statistics."""
    root_path = Path(root)
    if not root_path.is_dir():
        raise FileNotFoundError(f"directory not found: {root_path}")

    arch_counter: Counter[str] = Counter()
    filetype_counter: Counter[str] = Counter()
    platform_counter: Counter[str] = Counter()
    dylib_counter: Counter[str] = Counter()
    scanned_files = 0
    macho_files = 0
    fat_files = 0
    signed_slices = 0
    non_macho_skipped = 0
    errors: list[dict[str, str]] = []
    entries: list[dict[str, Any]] = []

    for p in sorted(root_path.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        scanned_files += 1
        try:
            with p.open("rb") as fh:
                head = fh.read(8)
                if len(head) < 8:
                    non_macho_skipped += 1
                    continue
                m_be = struct.unpack_from(">I", head, 0)[0]
                m_le = struct.unpack_from("<I", head, 0)[0]
                if m_le not in (MH_MAGIC, MH_MAGIC_64) and m_be not in (
                    MH_MAGIC,
                    MH_MAGIC_64,
                    FAT_MAGIC,
                    FAT_MAGIC_64,
                ):
                    non_macho_skipped += 1
                    continue
                rest = fh.read()
            info = inspect_macho_bytes(head + rest)
        except MachOParseError as exc:
            errors.append({"path": str(p.relative_to(root_path)), "error": str(exc)})
            continue

        macho_files += 1
        if info["is_fat"]:
            fat_files += 1
        for sl in info["slices"]:
            arch_counter[sl["arch"]] += 1
            filetype_counter[sl["filetype"]] += 1
            if sl["has_code_signature"]:
                signed_slices += 1
            for bv in sl["build_versions"]:
                platform_counter[f"{bv['platform']} {bv['minos']}"] += 1
            for mv in sl["min_versions"]:
                platform_counter[f"{mv['platform']} {mv['version']}"] += 1
            for dl in sl["dylibs"]:
                dylib_counter[dl["path"]] += 1

        entries.append(
            {
                "relpath": str(p.relative_to(root_path)),
                "format": info["format"],
                "architectures": info["architectures"],
                "has_plain_arm64": info["has_plain_arm64"],
                "has_arm64e_pac": info["has_arm64e_pac"],
            }
        )

    return {
        "read_only": True,
        "root": str(root_path),
        "scanned_files": scanned_files,
        "macho_files": macho_files,
        "fat_files": fat_files,
        "signed_slices": signed_slices,
        "non_macho_skipped": non_macho_skipped,
        "parse_errors": errors,
        "architecture_counts": dict(arch_counter.most_common()),
        "filetype_counts": dict(filetype_counter.most_common()),
        "platform_counts": dict(platform_counter.most_common()),
        "top_dylibs": dict(dylib_counter.most_common(30)),
        "files": entries,
    }
