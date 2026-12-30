"""Unit tests and fault-injection tests for tools.rescue_rehearsal.

Covers every required failure mode without touching real disks, D: backups, or mounts.
Also executes a real unprivileged e2fsprogs end-to-end rehearsal when running inside Linux/WSL
with mke2fs/e2fsck/resize2fs/dumpe2fs/debugfs available.
"""

from __future__ import annotations

from collections import namedtuple
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

from tools.rescue_rehearsal.cli import main as cli_main
from tools.rescue_rehearsal.core import (
    CommandResult,
    RehearsalError,
    TruncationPreconditions,
    build_seed_tree,
    decode_e2fsck_rc,
    find_e2fsprogs,
    parse_debugfs_stat,
    parse_dumpe2fs_header,
    parse_resize2fs_min_blocks,
    run_rehearsal,
    safe_resolve_under,
    truncate_copy_safely,
    validate_rehearsal_params,
)

@contextmanager
def _fake_symlink_support_if_needed():
    """On non-elevated Windows, emulate symlink entries strictly inside fake-runner tests."""
    if os.name != "nt":
        yield {}
        return
    links: dict[str, str] = {}
    real_symlink = os.symlink
    real_islink = os.path.islink
    real_readlink = os.readlink

    def fake_symlink(src, dst, *args, **kwargs):
        try:
            return real_symlink(src, dst, *args, **kwargs)
        except OSError:
            links[str(Path(dst))] = str(src)
            return None

    def fake_islink(path):
        return str(Path(path)) in links or real_islink(path)

    def fake_readlink(path):
        key = str(Path(path))
        if key in links:
            return links[key]
        return real_readlink(path)

    with mock.patch("os.symlink", side_effect=fake_symlink), mock.patch(
        "os.path.islink", side_effect=fake_islink
    ), mock.patch("os.readlink", side_effect=fake_readlink):
        yield links

_DiskUsage = namedtuple("DiskUsage", ["total", "used", "free"])

_FAKE_TOOLS = {
    "mke2fs": "fake-mke2fs",
    "e2fsck": "fake-e2fsck",
    "resize2fs": "fake-resize2fs",
    "dumpe2fs": "fake-dumpe2fs",
    "debugfs": "fake-debugfs",
}


def _make_fake_runner(
    orig_blocks: int = 49152,
    target_blocks: int = 32768,
    est_blocks: int = 4000,
    pre_fsck_rc: int = 0,
    post_fsck_rc: int = 0,
    restored_fsck_rc: int = 0,
    resize_rc: int = 0,
    post_block_size: int = 4096,
    post_block_count: int | None = None,
    corrupt_file: str | None = None,
    corrupt_symlink: str | None = None,
    mutate_orig_on_resize: bool = False,
):
    state = {"resized": False, "fsck_calls": 0}
    seed_root_holder: dict[str, Path] = {}

    def runner(args):
        exe = args[0]
        cmd_str = " ".join(args)

        if exe == "fake-mke2fs":
            # Populate a synthetic image file and remember seed_root for debugfs emulation.
            d_idx = list(args).index("-d") + 1
            seed_root_holder["path"] = Path(args[d_idx])
            img = Path(args[-2])
            img.write_bytes(b"SYNTH-EXT4-MODEL" * 64)
            # Expand sparse length cleanly for truncation bounds check.
            with img.open("r+b") as fh:
                fh.truncate(orig_blocks * 4096)
            return CommandResult(tuple(args), 0, "", "")

        if exe == "fake-e2fsck":
            state["fsck_calls"] += 1
            if state["fsck_calls"] == 1:
                return CommandResult(tuple(args), pre_fsck_rc, "", "fake pre-fsck")
            if state["fsck_calls"] == 2:
                return CommandResult(tuple(args), post_fsck_rc, "", "fake post-fsck")
            return CommandResult(tuple(args), restored_fsck_rc, "", "fake restored-fsck")

        if exe == "fake-dumpe2fs":
            bc = (
                (post_block_count if post_block_count is not None else target_blocks)
                if state["resized"]
                else orig_blocks
            )
            bs = post_block_size if state["resized"] else 4096
            out = (
                f"Filesystem UUID:          00000000-0000-4000-8000-000000000001\n"
                f"Filesystem state:         clean\n"
                f"Block count:              {bc}\n"
                f"Free blocks:              {max(0, bc - est_blocks)}\n"
                f"Block size:               {bs}\n"
                f"Inode count:              8192\n"
            )
            return CommandResult(tuple(args), 0, out, "")

        if exe == "fake-resize2fs":
            if "-P" in args:
                return CommandResult(
                    tuple(args), 0, f"Estimated minimum size of the filesystem: {est_blocks}\n", ""
                )
            if mutate_orig_on_resize:
                orig_img = Path(args[1]).with_name("orig.ext4")
                os.chmod(orig_img, 0o644)
                with orig_img.open("r+b") as fh:
                    fh.seek(0)
                    fh.write(b"MUTATED")
            if resize_rc == 0:
                state["resized"] = True
            return CommandResult(tuple(args), resize_rc, "", "fake resize" if resize_rc else "")

        if exe == "fake-debugfs":
            req = args[2]
            seed_root = seed_root_holder["path"]
            if req.startswith("stat "):
                rel = req[len("stat ") :].lstrip("/")
                target = seed_root / rel
                if os.path.islink(target):
                    dest = os.readlink(target)
                    if corrupt_symlink == f"/{rel}":
                        dest = "BROKEN-TARGET"
                    if len(dest) < 60:
                        return CommandResult(
                            tuple(args), 0, f'Type: symlink\nFast link dest: "{dest}"\n', ""
                        )
                    return CommandResult(tuple(args), 0, "Type: symlink\n", "")
                if target.is_dir():
                    return CommandResult(tuple(args), 0, "Type: directory\n", "")
                return CommandResult(tuple(args), 0, "Type: regular\n", "")
            if req.startswith("cat "):
                rel = req[len("cat ") :].lstrip("/")
                target = seed_root / rel
                dest = os.readlink(target)
                if corrupt_symlink == f"/{rel}":
                    dest = "BROKEN-TARGET"
                return CommandResult(tuple(args), 0, dest, "")
            if req.startswith("dump "):
                m = re.match(r"^dump\s+(\S+)\s+(\S+)$", req)
                assert m is not None, cmd_str
                rel = m.group(1).lstrip("/")
                out_file = Path(m.group(2))
                data = (seed_root / rel).read_bytes()
                if corrupt_file == f"/{rel}":
                    data = b"CORRUPTED" + data
                out_file.write_bytes(data)
                return CommandResult(tuple(args), 0, "", "")

        raise AssertionError(f"unexpected command: {args}")

    return runner


class RescueRehearsalUnitTests(unittest.TestCase):
    def test_e2fsck_bitmask_decoding(self) -> None:
        self.assertTrue(decode_e2fsck_rc(0)["safe_to_shrink"])
        self.assertEqual(decode_e2fsck_rc(1)["flags"], ["filesystem_errors_corrected"])
        self.assertFalse(decode_e2fsck_rc(1)["safe_to_shrink"])
        combined = decode_e2fsck_rc(1 | 4)
        self.assertEqual(
            combined["flags"],
            ["filesystem_errors_corrected", "filesystem_errors_left_uncorrected"],
        )
        self.assertFalse(combined["safe_to_shrink"])
        for bit in (2, 4, 8, 16, 32, 128):
            self.assertFalse(decode_e2fsck_rc(bit)["safe_to_shrink"])

    def _run_model(self, work_dir: Path, **runner_kwargs):
        disk_usage_fn = runner_kwargs.pop(
            "disk_usage_fn", lambda _p: _DiskUsage(10**11, 0, 10**11)
        )
        orig_mib = runner_kwargs.pop("orig_mib", 192)
        target_mib = runner_kwargs.pop("target_mib", 128)
        block_size = runner_kwargs.pop("block_size", 4096)
        with _fake_symlink_support_if_needed():
            return run_rehearsal(
                work_dir=work_dir,
                orig_mib=orig_mib,
                target_mib=target_mib,
                block_size=block_size,
                tools=_FAKE_TOOLS,
                runner=_make_fake_runner(**runner_kwargs),
                disk_usage_fn=disk_usage_fn,
            )

    def test_model_full_pass_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "rehearsal"
            report = self._run_model(work)
            self.assertEqual(report["status"], "PASS")
            self.assertFalse(report["real_e2fsprogs_executed"])
            self.assertFalse(report["geometry"]["estimate_used_for_truncate"])
            self.assertEqual(report["geometry"]["truncated_copy_bytes"], 128 * 1024 * 1024)
            self.assertTrue(report["checks"]["original_unchanged"])
            self.assertTrue(report["checks"]["restored_matches_original"])
            self.assertTrue(report["checks"]["shrunk_content_verify"]["all_match"])
            self.assertTrue(report["checks"]["restored_content_verify"]["all_match"])

    def test_fault_insufficient_free_space(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RehearsalError, "insufficient free space"):
                self._run_model(
                    Path(td) / "low",
                    disk_usage_fn=lambda _p: _DiskUsage(1024, 0, 1024),
                )

    def test_fault_target_too_small_below_estimate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RehearsalError, "not strictly above resize2fs -P estimate"):
                self._run_model(Path(td) / "small", est_blocks=32768)

    def test_fault_invalid_params(self) -> None:
        with self.assertRaises(RehearsalError):
            validate_rehearsal_params(64, 32, 4096)  # below 128 MiB
        with self.assertRaises(RehearsalError):
            validate_rehearsal_params(1024, 512, 4096)  # above 512 MiB
        with self.assertRaises(RehearsalError):
            validate_rehearsal_params(192, 192, 4096)  # target >= orig
        with self.assertRaises(RehearsalError):
            validate_rehearsal_params(192, 128, 8192)  # invalid block size

    def test_fault_pre_fsck_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RehearsalError, "pre-shrink e2fsck failed"):
                self._run_model(Path(td) / "badfsck", pre_fsck_rc=5)

    def test_fault_resize_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RehearsalError, "resize2fs failed"):
                self._run_model(Path(td) / "badresize", resize_rc=1)

    def test_fault_wrong_block_size_after_resize(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RehearsalError, "mismatched block size"):
                self._run_model(Path(td) / "badbs", post_block_size=1024)

    def test_fault_truncation_precondition_and_estimate_forbidden(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            img = base / "copy.ext4"
            img.write_bytes(b"\x00" * (192 * 1024 * 1024 // 1024))  # small placeholder
            bad_est = TruncationPreconditions(
                fsck_pre_clean=True,
                resize_rc_zero=True,
                block_size_verified=True,
                post_blocks_verified=True,
                target_is_regular_non_symlink=True,
                truncate_source="resize2fs_estimate",
                expected_block_size=4096,
                actual_block_size=4096,
                orig_blocks=49152,
                target_blocks=32768,
                actual_blocks=4000,
                copy_file_bytes=49152 * 4096,
            )
            called = []
            with self.assertRaisesRegex(RehearsalError, "forbidden truncate_source"):
                truncate_copy_safely(img, base, bad_est, truncate_fn=lambda p, n: called.append((p, n)))
            self.assertEqual(called, [])

            missing_fsck = TruncationPreconditions(
                fsck_pre_clean=False,
                resize_rc_zero=True,
                block_size_verified=True,
                post_blocks_verified=True,
                target_is_regular_non_symlink=True,
                truncate_source="dumpe2fs_actual_block_count",
                expected_block_size=4096,
                actual_block_size=4096,
                orig_blocks=49152,
                target_blocks=32768,
                actual_blocks=32768,
                copy_file_bytes=49152 * 4096,
            )
            with self.assertRaisesRegex(RehearsalError, "fsck_pre_clean is False"):
                truncate_copy_safely(img, base, missing_fsck, truncate_fn=lambda p, n: called.append((p, n)))
            self.assertEqual(called, [])

    def test_fault_path_escape_and_symlink_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            with self.assertRaisesRegex(RehearsalError, "path traversal"):
                safe_resolve_under(base, "../escape.ext4")
            with self.assertRaisesRegex(RehearsalError, "absolute path"):
                safe_resolve_under(base, "/dev/mmcblk0")
            outside = base.parent / f"{base.name}-outside"
            outside.write_text("x", encoding="utf-8")
            link = base / "fake.ext4"
            try:
                os.symlink(outside, link)
            except OSError:
                self.skipTest("OS does not permit unprivileged symlink creation in temp dir")
            try:
                with self.assertRaisesRegex(RehearsalError, "symlink replacement"):
                    safe_resolve_under(base, "fake.ext4")
            finally:
                outside.unlink(missing_ok=True)

    def test_fault_content_mismatch_and_symlink_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RehearsalError, "content mismatch"):
                self._run_model(Path(td) / "badfile", corrupt_file="/etc/catintosh/app.conf")
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RehearsalError, "symlink target mismatch"):
                self._run_model(Path(td) / "badlink", corrupt_symlink="/etc/current.conf")

    def test_fault_original_mutated_detected_before_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RehearsalError, "original image unexpectedly mutated"):
                self._run_model(Path(td) / "mutorig", mutate_orig_on_resize=True)

    def test_cli_rejects_external_image_or_device_args_and_non_empty_dir(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            cli_main(["--work-dir", "tmp", "--image", "/dev/mmcblk0"])
        self.assertEqual(ctx.exception.code, 2)
        with self.assertRaises(SystemExit) as ctx2:
            cli_main(["--work-dir", "tmp", "--device", "/dev/sda"])
        self.assertEqual(ctx2.exception.code, 2)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "existing.img").write_bytes(b"keep")
            self.assertEqual(cli_main(["--work-dir", str(p)]), 1)

    def test_parsers_cover_expected_e2fsprogs_outputs(self) -> None:
        geom = parse_dumpe2fs_header(
            "Filesystem UUID:          d973df13-4a75-4fbe-abb6-2f2fe187eb6a\n"
            "Filesystem state:         clean\n"
            "Block count:              8192\n"
            "Free blocks:              6641\n"
            "Block size:               4096\n"
        )
        self.assertEqual(geom["block_count"], 8192)
        self.assertEqual(geom["block_size"], 4096)
        self.assertEqual(parse_resize2fs_min_blocks("Estimated minimum size of the filesystem: 1564\n"), 1564)
        self.assertEqual(
            parse_debugfs_stat('Type: symlink\nFast link dest: "a.conf"\n'),
            {"type": "symlink", "fast_link_dest": "a.conf"},
        )

    @unittest.skipUnless(
        all(k in find_e2fsprogs() for k in ("mke2fs", "e2fsck", "resize2fs", "dumpe2fs", "debugfs")),
        "e2fsprogs not available in this host environment (expected on pure Windows; run inside WSL)",
    )
    def test_real_e2fsprogs_end_to_end_rehearsal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "real-ext4"
            report = run_rehearsal(work_dir=work, orig_mib=192, target_mib=128, block_size=4096)
            self.assertEqual(report["status"], "PASS")
            self.assertTrue(report["real_e2fsprogs_executed"])
            self.assertEqual(report["geometry"]["truncated_copy_bytes"], 128 * 1024 * 1024)
            self.assertTrue(report["checks"]["e2fsck_pre"]["clean"])
            self.assertTrue(report["checks"]["e2fsck_post"]["clean"])
            self.assertTrue(report["checks"]["e2fsck_restored"]["clean"])
            self.assertTrue(report["checks"]["shrunk_content_verify"]["all_match"])
            self.assertTrue(report["checks"]["restored_content_verify"]["all_match"])
            self.assertTrue(report["checks"]["original_unchanged"])
            self.assertEqual(report["digests"]["orig_sha256"], report["digests"]["restored_sha256"])


if __name__ == "__main__":
    unittest.main()
