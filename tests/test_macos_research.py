"""Unit tests for the read-only tools.macos_research offline toolkit."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from tools.macos_research import (
    MachOParseError,
    audit_osx_master_tokens,
    build_compatibility_report,
    check_darwin_cli_contract,
    diff_master_config_tokens,
    inspect_macho_bytes,
    inspect_macho_file,
    render_compatibility_markdown,
    scan_directory,
    scan_osx_conditional_risks,
    scan_xnu_target_macros,
)
from tools.macos_research.cli import main as cli_main


def _pack_version(major: int, minor: int, patch: int = 0) -> int:
    return ((major & 0xFFFF) << 16) | ((minor & 0xFF) << 8) | (patch & 0xFF)


def _pad8(data: bytes) -> bytes:
    rem = len(data) % 8
    return data if rem == 0 else data + b"\x00" * (8 - rem)


def _lc_dylib(cmd: int, path: str) -> bytes:
    raw = path.encode("utf-8") + b"\x00"
    payload = _pad8(struct.pack("<IIII", 24, 0, 0x10000, 0x10000) + raw)
    return struct.pack("<II", cmd, 8 + len(payload)) + payload


def _lc_build_version(platform: int, minos: tuple[int, int, int], sdk: tuple[int, int, int]) -> bytes:
    return struct.pack(
        "<IIIIII",
        0x32,
        24,
        platform,
        _pack_version(*minos),
        _pack_version(*sdk),
        0,
    )


def _lc_uuid(raw_bytes: bytes) -> bytes:
    return struct.pack("<II", 0x1B, 24) + raw_bytes


def _lc_source_version(a: int, b: int, c: int, d: int, e: int) -> bytes:
    val = (a << 40) | (b << 30) | (c << 20) | (d << 10) | e
    return struct.pack("<IIQ", 0x2A, 16, val)


def _lc_code_signature() -> bytes:
    return struct.pack("<IIII", 0x1D, 16, 0, 0)


def _lc_segment_64(name: str, vmaddr: int, vmsize: int, fileoff: int, filesize: int) -> bytes:
    name_b = name.encode("ascii").ljust(16, b"\x00")
    return struct.pack(
        "<II16sQQQQIIII",
        0x19,
        72,
        name_b,
        vmaddr,
        vmsize,
        fileoff,
        filesize,
        5,
        5,
        0,
        0,
    )


def _make_macho64(
    cputype: int,
    cpusubtype: int,
    filetype: int,
    commands: list[bytes],
    flags: int = 0x200001,
) -> bytes:
    cmds_blob = b"".join(commands)
    hdr = struct.pack(
        "<IIIIIIII",
        0xFEEDFACF,
        cputype,
        cpusubtype,
        filetype,
        len(commands),
        len(cmds_blob),
        flags,
        0,
    )
    return hdr + cmds_blob


def _make_fat32(slices: list[tuple[int, int, bytes]]) -> bytes:
    table_end = 8 + 20 * len(slices)
    cur = (table_end + 15) & ~15
    arch_entries = []
    blobs = bytearray(b"\x00" * (cur - table_end))
    for cputype, cpusubtype, blob in slices:
        arch_entries.append(struct.pack(">IIIII", cputype, cpusubtype, cur, len(blob), 4))
        blobs.extend(blob)
        cur += len(blob)
    return struct.pack(">II", 0xCAFEBABE, len(slices)) + b"".join(arch_entries) + bytes(blobs)


def _make_fat64(slices: list[tuple[int, int, bytes]]) -> bytes:
    table_end = 8 + 32 * len(slices)
    cur = (table_end + 15) & ~15
    arch_entries = []
    blobs = bytearray(b"\x00" * (cur - table_end))
    for cputype, cpusubtype, blob in slices:
        arch_entries.append(struct.pack(">IIQQII", cputype, cpusubtype, cur, len(blob), 4, 0))
        blobs.extend(blob)
        cur += len(blob)
    return struct.pack(">II", 0xCAFEBABF, len(slices)) + b"".join(arch_entries) + bytes(blobs)


class MachOAuditTests(unittest.TestCase):
    def test_plain_arm64_execute_with_build_version_and_dylibs(self) -> None:
        raw_uuid = bytes(range(16))
        img = _make_macho64(
            0x0100000C,
            0,
            0x2,
            [
                _lc_segment_64("__TEXT", 0xFFFFFFF007004000, 0x4000, 0, 0x4000),
                _lc_uuid(raw_uuid),
                _lc_source_version(10063, 141, 1, 0, 0),
                _lc_build_version(2, (17, 7, 11), (17, 5, 0)),
                _lc_dylib(0x0C, "/usr/lib/libSystem.B.dylib"),
                _lc_dylib(0x80000018, "/System/Library/Frameworks/Metal.framework/Metal"),
                _lc_dylib(0x8000001F, "/usr/lib/libobjc.A.dylib"),
                _lc_code_signature(),
            ],
        )
        res = inspect_macho_bytes(img)
        self.assertFalse(res["is_fat"])
        self.assertEqual(res["architectures"], ["arm64"])
        self.assertTrue(res["has_plain_arm64"])
        self.assertFalse(res["has_arm64e_pac"])
        sl = res["slices"][0]
        self.assertEqual(sl["filetype"], "MH_EXECUTE")
        self.assertEqual(sl["source_version"], "10063.141.1.0.0")
        self.assertTrue(sl["has_code_signature"])
        self.assertEqual(sl["build_versions"][0]["platform"], "iOS")
        self.assertEqual(sl["build_versions"][0]["minos"], "17.7.11")
        self.assertEqual([d["kind"] for d in sl["dylibs"]], ["load", "weak", "reexport"])

    def test_arm64e_pac_detection(self) -> None:
        img = _make_macho64(
            0x0100000C,
            0x80000002,
            0x2,
            [_lc_build_version(1, (14, 6, 0), (14, 5, 0)), _lc_code_signature()],
        )
        res = inspect_macho_bytes(img)
        self.assertEqual(res["architectures"], ["arm64e"])
        self.assertFalse(res["has_plain_arm64"])
        self.assertTrue(res["has_arm64e_pac"])
        self.assertEqual(res["slices"][0]["subtype_caps"], "0x80")
        self.assertEqual(res["slices"][0]["build_versions"][0]["platform"], "macOS")
        self.assertEqual(res["slices"][0]["build_versions"][0]["minos"], "14.6.0")

    def test_universal_fat32_and_fat64_slices(self) -> None:
        x86 = _make_macho64(0x01000007, 3, 0x6, [_lc_build_version(1, (14, 0, 0), (14, 0, 0))])
        arm64e = _make_macho64(0x0100000C, 0x80000002, 0x6, [_lc_build_version(1, (14, 0, 0), (14, 0, 0))])
        arm64 = _make_macho64(0x0100000C, 0, 0x6, [_lc_build_version(1, (14, 0, 0), (14, 0, 0))])

        fat32 = _make_fat32([(0x01000007, 3, x86), (0x0100000C, 0x80000002, arm64e)])
        r32 = inspect_macho_bytes(fat32)
        self.assertTrue(r32["is_fat"])
        self.assertEqual(r32["format"], "fat32")
        self.assertEqual(r32["architectures"], ["x86_64", "arm64e"])
        self.assertFalse(r32["has_plain_arm64"])
        self.assertTrue(r32["has_arm64e_pac"])

        fat64 = _make_fat64([(0x0100000C, 0, arm64), (0x0100000C, 0x80000002, arm64e)])
        r64 = inspect_macho_bytes(fat64)
        self.assertEqual(r64["format"], "fat64")
        self.assertEqual(r64["architectures"], ["arm64", "arm64e"])
        self.assertTrue(r64["has_plain_arm64"])
        self.assertTrue(r64["has_arm64e_pac"])

    def test_legacy_min_version_commands(self) -> None:
        lc_min_mac = struct.pack("<IIII", 0x24, 16, _pack_version(10, 15, 7), _pack_version(11, 0, 0))
        img = _make_macho64(0x01000007, 3, 0x2, [lc_min_mac])
        sl = inspect_macho_bytes(img)["slices"][0]
        self.assertEqual(sl["min_versions"][0], {"platform": "macOS", "version": "10.15.7", "sdk": "11.0.0"})

    def test_rejects_malformed_inputs_and_java_class(self) -> None:
        with self.assertRaises(MachOParseError):
            inspect_macho_bytes(b"\xfe\xed\xfa")
        with self.assertRaises(MachOParseError):
            inspect_macho_bytes(b"\x00" * 16)
        # Java class file magic (0xcafebabe, minor=0, major=65 > 64)
        java_cls = struct.pack(">IIH", 0xCAFEBABE, 65, 0) + b"\x00" * 16
        with self.assertRaises(MachOParseError):
            inspect_macho_bytes(java_cls)
        # Truncated sizeofcmds
        bad_hdr = struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, 999, 0, 0)
        with self.assertRaises(MachOParseError):
            inspect_macho_bytes(bad_hdr)
        # Overlapping FAT slices
        slice_a = _make_macho64(0x0100000C, 0, 2, [])
        overlap_fat = struct.pack(">II", 0xCAFEBABE, 2)
        overlap_fat += struct.pack(">IIIII", 0x0100000C, 0, 48, len(slice_a), 4)
        overlap_fat += struct.pack(">IIIII", 0x0100000C, 0x80000002, 48, len(slice_a), 4)
        overlap_fat += slice_a
        with self.assertRaises(MachOParseError):
            inspect_macho_bytes(overlap_fat)

    def test_scan_directory_is_read_only_and_aggregates_stats(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f1 = root / "launchd"
            f2 = root / "app"
            txt = root / "README.txt"
            f1_bytes = _make_macho64(
                0x0100000C,
                0x80000002,
                0x2,
                [_lc_build_version(1, (14, 6, 0), (14, 5, 0)), _lc_dylib(0x0C, "/usr/lib/libSystem.B.dylib"), _lc_code_signature()],
            )
            f2_bytes = _make_fat32(
                [
                    (0x0100000C, 0, _make_macho64(0x0100000C, 0, 0x2, [_lc_dylib(0x0C, "/usr/lib/libSystem.B.dylib")])),
                    (0x01000007, 3, _make_macho64(0x01000007, 3, 0x2, [])),
                ]
            )
            f1.write_bytes(f1_bytes)
            f2.write_bytes(f2_bytes)
            txt.write_text("not a macho", encoding="utf-8")
            sha_before = hashlib.sha256(f1.read_bytes()).hexdigest()

            stats = scan_directory(root)
            self.assertTrue(stats["read_only"])
            self.assertEqual(stats["scanned_files"], 3)
            self.assertEqual(stats["macho_files"], 2)
            self.assertEqual(stats["fat_files"], 1)
            self.assertEqual(stats["non_macho_skipped"], 1)
            self.assertEqual(stats["signed_slices"], 1)
            self.assertEqual(stats["architecture_counts"], {"arm64e": 1, "arm64": 1, "x86_64": 1})
            self.assertEqual(stats["top_dylibs"]["/usr/lib/libSystem.B.dylib"], 2)
            self.assertEqual(hashlib.sha256(f1.read_bytes()).hexdigest(), sha_before)


class XnuConfigAndReportTests(unittest.TestCase):
    def test_scan_xnu_target_macros_and_diff_master(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bsd").mkdir()
            (root / "iokit").mkdir()
            (root / "bsd" / "a.c").write_text(
                "#if XNU_TARGET_OS_OSX\n#if XNU_TARGET_OS_OSX\n#endif\n#endif\n",
                encoding="utf-8",
            )
            (root / "iokit" / "b.cpp").write_text(
                "#if XNU_TARGET_OS_IOS\n#endif\nclass IOUserServer {};\n",
                encoding="utf-8",
            )
            res = scan_xnu_target_macros(root)
            self.assertEqual(res["totals"]["XNU_TARGET_OS_OSX_files"], 1)
            self.assertEqual(res["totals"]["XNU_TARGET_OS_OSX_hits"], 2)
            self.assertEqual(res["totals"]["XNU_TARGET_OS_IOS_files"], 1)
            self.assertEqual(res["totals"]["IOUserServer_hits"], 1)

        base = "#  BSD_BASE = [ mach_bsd psynch ]\n#  FILESYS_BASE = [ devfs fifo ]\n"
        target = "#  BSD_BASE = [ mach_bsd psynch sysv_sem sysv_shm ]\n#  FILESYS_BASE = [ devfs fifo config_firmlinks ]\n"
        diff = diff_master_config_tokens(base, target)
        self.assertEqual(diff["groups_changed"], 2)
        self.assertEqual(diff["diffs"]["BSD_BASE"]["added"], ["sysv_sem", "sysv_shm"])
        self.assertEqual(diff["diffs"]["FILESYS_BASE"]["added"], ["config_firmlinks"])

    def test_compat_report_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sample = root / "kernel.macho"
            sample.write_bytes(_make_macho64(0x0100000C, 0, 0x2, [_lc_build_version(2, (17, 7, 11), (17, 5, 0))]))
            json_out = root / "report.json"
            md_out = root / "report.md"

            rc = cli_main(
                [
                    "compat-report",
                    "--macho-dir",
                    str(root),
                    "--json-out",
                    str(json_out),
                    "--md-out",
                    str(md_out),
                ]
            )
            self.assertEqual(rc, 0)
            rep = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(rep["summary_verdict"], "blocked_on_feat_pauth_for_all_apple_silicon_macos_releases")
            self.assertTrue(all(v["blocked_by_pac"] for v in rep["versions"]))
            md = md_out.read_text(encoding="utf-8")
            self.assertIn("macOS ARM64 兼容性评估报告", md)
            self.assertIn("14 Sonoma", md)

            # Also verify inspect-macho CLI works read-only
            insp_out = root / "insp.json"
            self.assertEqual(cli_main(["inspect-macho", str(sample), "--json-out", str(insp_out)]), 0)
            self.assertEqual(json.loads(insp_out.read_text(encoding="utf-8"))["architectures"], ["arm64"])


class OsxContractTests(unittest.TestCase):
    def test_darwin_cli_contract_pass_and_failures(self) -> None:
        good = inspect_macho_bytes(
            _make_macho64(
                0x0100000C,
                0,
                0x2,
                [
                    _lc_segment_64("__TEXT", 0x100000000, 0x4000, 0, 0x4000),
                    _lc_build_version(1, (14, 0, 0), (14, 0, 0)),
                    _lc_dylib(0x0C, "/usr/lib/libSystem.B.dylib"),
                    _lc_dylib(0x18 | 0x80000000, "/usr/lib/libobjc.A.dylib"),
                ],
            )
        )
        res = check_darwin_cli_contract(good)
        self.assertTrue(res["pass"])
        self.assertEqual(res["errors"], [])

        # arm64e / PAC only must fail
        pac_only = inspect_macho_bytes(
            _make_macho64(0x0100000C, 0x80000002, 0x2, [_lc_build_version(1, (14, 0, 0), (14, 0, 0))])
        )
        res_pac = check_darwin_cli_contract(pac_only)
        self.assertFalse(res_pac["pass"])
        self.assertIn("FEAT_PAuth", res_pac["errors"][0])

        # Unaligned segment + unlisted required dylib + unlisted weak dylib warning
        bad = inspect_macho_bytes(
            _make_macho64(
                0x0100000C,
                0,
                0x2,
                [
                    _lc_segment_64("__DATA", 0x100000100, 0x1000, 0x200, 0x1000),
                    _lc_build_version(1, (14, 0, 0), (14, 0, 0)),
                    _lc_dylib(0x0C, "/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight"),
                    _lc_dylib(0x18 | 0x80000000, "/usr/lib/libopt.dylib"),
                ],
            )
        )
        res_bad = check_darwin_cli_contract(bad)
        self.assertFalse(res_bad["pass"])
        self.assertEqual(len(res_bad["errors"]), 3)
        self.assertEqual(len(res_bad["warnings"]), 1)

        # Universal FAT with both arm64 and arm64e selects plain arm64 with warning
        fat = inspect_macho_bytes(
            _make_fat32(
                [
                    (0x0100000C, 0x80000002, _make_macho64(0x0100000C, 0x80000002, 0x2, [])),
                    (0x0100000C, 0, _make_macho64(0x0100000C, 0, 0x2, [_lc_build_version(1, (14, 0, 0), (14, 0, 0))])),
                ]
            )
        )
        res_fat = check_darwin_cli_contract(fat)
        self.assertTrue(res_fat["pass"])
        self.assertTrue(any("arm64e/PAC" in w for w in res_fat["warnings"]))

    def test_audit_osx_tokens_and_risk_scan_cli(self) -> None:
        master = "options SYSV_SEM\noptions SYSV_SHM\noptions CONFIG_FIRMLINKS\n"
        base_t = "#  BSD_BASE = [ mach_bsd ]\n"
        tgt = "#  BSD_BASE = [ mach_bsd sysv_sem sysv_shm ]\n"
        tok = audit_osx_master_tokens(master, tgt, base_target_text=base_t)
        self.assertEqual(tok["present_in_MASTER"], 3)
        self.assertEqual(tok["present_in_target"], 2)
        self.assertIn("config_firmlinks", tok["missing_in_target"])
        self.assertEqual(tok["group_diff"]["diffs"]["BSD_BASE"]["added"], ["sysv_sem", "sysv_shm"])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "iokit" / "Kernel").mkdir(parents=True)
            (root / "bsd" / "kern").mkdir(parents=True)
            (root / "iokit" / "Kernel" / "IOUserClient.cpp").write_text(
                "#if defined(XNU_TARGET_OS_OSX)\n#define PORT_HASH_SIZE 4096\n#endif\n",
                encoding="utf-8",
            )
            (root / "bsd" / "kern" / "bsd_init.c").write_text(
                "#if XNU_TARGET_OS_OSX\nrootauth_check();\n#endif\n",
                encoding="utf-8",
            )
            risks = scan_osx_conditional_risks(root)
            self.assertEqual(risks["total_osx_hits_in_abi_files"], 2)
            self.assertIn("PORT_HASH_SIZE", risks["files"]["iokit/Kernel/IOUserClient.cpp"]["keyword_hits"])
            self.assertIn("rootauth", risks["files"]["bsd/kern/bsd_init.c"]["keyword_hits"])

            good_bin = root / "cli_arm64"
            good_bin.write_bytes(
                _make_macho64(0x0100000C, 0, 0x2, [_lc_build_version(1, (14, 0, 0), (14, 0, 0))])
            )
            out_j = root / "cli.json"
            self.assertEqual(cli_main(["check-cli", str(good_bin), "--json-out", str(out_j)]), 0)
            self.assertTrue(json.loads(out_j.read_text(encoding="utf-8"))["pass"])


if __name__ == "__main__":
    unittest.main()
