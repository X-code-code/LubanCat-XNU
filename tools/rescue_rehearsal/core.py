"""Core logic for safe synthetic ext4 offline shrink, verify, truncate, and rollback rehearsal.

Python 3.10+ compatible, pure standard library. Zero root, zero mount, zero loop, zero /dev access.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import random
import re
import shutil
import stat
import subprocess
from typing import Any, Callable, Mapping, Sequence

DEFAULT_ORIG_MIB = 192
DEFAULT_TARGET_MIB = 128
DEFAULT_BLOCK_SIZE = 4096
MIN_ORIG_MIB = 128
MAX_ORIG_MIB = 512
VALID_BLOCK_SIZES = (1024, 2048, 4096)

# Reserve generous free-space headroom for original + working copy + restored copy + seed + metadata.
FREE_SPACE_MULTIPLIER = 3.5

E2FSCK_BIT_MEANINGS: tuple[tuple[int, str], ...] = (
    (1, "filesystem_errors_corrected"),
    (2, "reboot_required"),
    (4, "filesystem_errors_left_uncorrected"),
    (8, "operational_error"),
    (16, "usage_or_syntax_error"),
    (32, "canceled_by_user"),
    (128, "shared_library_error"),
)

_E2PROGS_SEARCH_PATH = "/usr/sbin:/sbin:/usr/bin:/bin"


class RehearsalError(RuntimeError):
    """Raised when a safety gate, precondition, tool execution, or integrity check fails."""


@dataclass(frozen=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


RunnerFn = Callable[[Sequence[str]], CommandResult]


@dataclass(frozen=True)
class TruncationPreconditions:
    fsck_pre_clean: bool
    resize_rc_zero: bool
    block_size_verified: bool
    post_blocks_verified: bool
    target_is_regular_non_symlink: bool
    truncate_source: str  # Must be "dumpe2fs_actual_block_count", never "resize2fs_estimate".
    expected_block_size: int
    actual_block_size: int
    orig_blocks: int
    target_blocks: int
    actual_blocks: int
    copy_file_bytes: int
    estimated_min_blocks: int | None = None

    def missing_reasons(self) -> list[str]:
        reasons: list[str] = []
        if not self.fsck_pre_clean:
            reasons.append("fsck_pre_clean is False")
        if not self.resize_rc_zero:
            reasons.append("resize_rc_zero is False")
        if self.actual_block_size not in VALID_BLOCK_SIZES or self.actual_block_size != self.expected_block_size:
            reasons.append(
                f"invalid or mismatched block size: actual={self.actual_block_size} expected={self.expected_block_size}"
            )
        if not self.block_size_verified:
            reasons.append("block_size_verified is False")
        if not self.post_blocks_verified:
            reasons.append("post_blocks_verified is False")
        if self.truncate_source != "dumpe2fs_actual_block_count":
            reasons.append(
                f"forbidden truncate_source={self.truncate_source!r} (estimate cannot be used directly for truncation)"
            )
        if not self.target_is_regular_non_symlink:
            reasons.append("target_is_regular_non_symlink is False")
        if not (0 < self.actual_blocks <= self.target_blocks and self.actual_blocks < self.orig_blocks):
            reasons.append(
                f"actual_blocks={self.actual_blocks} out of safe shrink range "
                f"(0 < actual <= {self.target_blocks} < {self.orig_blocks})"
            )
        needed_bytes = self.actual_blocks * self.actual_block_size
        if needed_bytes <= 0 or needed_bytes > self.copy_file_bytes:
            reasons.append(
                f"computed truncate bytes {needed_bytes} exceeds current file bytes {self.copy_file_bytes}"
            )
        return reasons


def decode_e2fsck_rc(rc: int) -> dict[str, Any]:
    """Decode e2fsck(8) exit code bitmask without conflating bit 1 with 0."""
    if rc < 0:
        return {"returncode": rc, "flags": [f"terminated_by_signal_{-rc}"], "clean": False, "safe_to_shrink": False}
    flags = [name for bit, name in E2FSCK_BIT_MEANINGS if (rc & bit)]
    unknown = rc & ~sum(bit for bit, _ in E2FSCK_BIT_MEANINGS)
    if unknown:
        flags.append(f"unknown_bits_0x{unknown:x}")
    return {
        "returncode": rc,
        "flags": flags if flags else ["no_errors"],
        "clean": rc == 0,
        "safe_to_shrink": rc == 0,
    }


def parse_dumpe2fs_header(text: str) -> dict[str, Any]:
    """Extract required ext4 geometry and state fields from `dumpe2fs -h` output."""
    fields: dict[str, Any] = {}
    patterns = {
        "block_count": (r"^Block count:\s+(\d+)\s*$", int),
        "free_blocks": (r"^Free blocks:\s+(\d+)\s*$", int),
        "block_size": (r"^Block size:\s+(\d+)\s*$", int),
        "inode_count": (r"^Inode count:\s+(\d+)\s*$", int),
        "filesystem_state": (r"^Filesystem state:\s+(.+?)\s*$", str),
        "filesystem_uuid": (r"^Filesystem UUID:\s+(.+?)\s*$", str),
    }
    for key, (pat, conv) in patterns.items():
        m = re.search(pat, text, flags=re.MULTILINE)
        if m:
            fields[key] = conv(m.group(1))
    for req in ("block_count", "block_size"):
        if req not in fields:
            raise RehearsalError(f"dumpe2fs header missing required field: {req}")
    if fields["block_size"] not in VALID_BLOCK_SIZES:
        raise RehearsalError(f"unsupported ext4 block size from dumpe2fs: {fields['block_size']}")
    return fields


def parse_resize2fs_min_blocks(text: str) -> int:
    """Parse estimated minimum block count from `resize2fs -P` output."""
    m = re.search(r"Estimated minimum size of the filesystem:\s*(\d+)", text)
    if not m:
        raise RehearsalError(f"could not parse resize2fs -P minimum block estimate from output: {text.strip()!r}")
    val = int(m.group(1))
    if val <= 0:
        raise RehearsalError(f"invalid resize2fs -P estimate: {val}")
    return val


def parse_debugfs_stat(text: str) -> dict[str, str]:
    """Parse entry type and optional fast-symlink target from `debugfs -R 'stat ...'`."""
    m_type = re.search(r"Type:\s*([A-Za-z]+)", text)
    if not m_type:
        raise RehearsalError(f"debugfs stat output missing Type: {text.strip()!r}")
    info = {"type": m_type.group(1).lower()}
    m_fast = re.search(r'Fast link dest:\s*"([^"]*)"', text)
    if m_fast:
        info["fast_link_dest"] = m_fast.group(1)
    return info


def validate_rehearsal_params(orig_mib: int, target_mib: int, block_size: int) -> tuple[int, int]:
    """Enforce strict synthetic rehearsal bounds (128..512 MiB orig, target < orig)."""
    if block_size not in VALID_BLOCK_SIZES:
        raise RehearsalError(f"invalid block_size={block_size}; allowed={VALID_BLOCK_SIZES}")
    if not (MIN_ORIG_MIB <= orig_mib <= MAX_ORIG_MIB):
        raise RehearsalError(f"orig_mib={orig_mib} outside allowed synthetic range {MIN_ORIG_MIB}..{MAX_ORIG_MIB}")
    if not (1 <= target_mib < orig_mib):
        raise RehearsalError(f"target_mib={target_mib} must be >= 1 and strictly < orig_mib={orig_mib}")
    orig_bytes = orig_mib * 1024 * 1024
    target_bytes = target_mib * 1024 * 1024
    if orig_bytes % block_size != 0 or target_bytes % block_size != 0:
        raise RehearsalError("orig_mib and target_mib must align to block_size")
    return orig_bytes // block_size, target_bytes // block_size


def safe_resolve_under(base_dir: Path, rel_path: str | Path) -> Path:
    """Resolve a relative path strictly inside base_dir, rejecting escapes and symlink components."""
    raw = str(rel_path)
    if not raw or "\x00" in raw:
        raise RehearsalError(f"invalid empty or NUL path: {rel_path!r}")
    rel = Path(raw)
    if rel.is_absolute() or raw.startswith(("/", "\\")):
        raise RehearsalError(f"absolute path not allowed inside work_dir: {raw!r}")
    if any(part == ".." for part in rel.parts):
        raise RehearsalError(f"path traversal rejected: {raw!r}")

    base_real = base_dir.resolve(strict=False)
    cur = base_real
    for part in rel.parts:
        if part in ("", "."):
            continue
        cur = cur / part
        if os.path.lexists(cur):
            st = os.lstat(cur)
            if stat.S_ISLNK(st.st_mode):
                raise RehearsalError(f"symlink replacement rejected: {cur}")
    resolved = cur.resolve(strict=False)
    try:
        resolved.relative_to(base_real)
    except ValueError as exc:
        raise RehearsalError(f"path escapes base_dir ({base_real}): {resolved}") from exc
    return resolved


def assert_regular_non_symlink(path: Path, base_dir: Path) -> os.stat_result:
    """Confirm path is strictly under base_dir, is not a symlink, and is a regular file."""
    checked = safe_resolve_under(base_dir, path.relative_to(base_dir.resolve(strict=False)))
    st = os.lstat(checked)
    if stat.S_ISLNK(st.st_mode):
        raise RehearsalError(f"refusing symlink target: {checked}")
    if not stat.S_ISREG(st.st_mode):
        raise RehearsalError(f"refusing non-regular file target (mode=0o{st.st_mode:o}): {checked}")
    return st


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def check_free_space(work_dir: Path, orig_mib: int, disk_usage_fn: Callable[[Path], Any] = shutil.disk_usage) -> dict[str, int]:
    required_bytes = int(orig_mib * 1024 * 1024 * FREE_SPACE_MULTIPLIER)
    usage = disk_usage_fn(work_dir)
    if usage.free < required_bytes:
        raise RehearsalError(
            f"insufficient free space in {work_dir}: free={usage.free} B < required={required_bytes} B"
        )
    return {"free_bytes": int(usage.free), "required_bytes": required_bytes}


def find_e2fsprogs() -> dict[str, str]:
    """Locate required e2fsprogs tools without installing anything or modifying PATH."""
    found: dict[str, str] = {}
    search_path = os.environ.get("PATH", "") + os.pathsep + _E2PROGS_SEARCH_PATH
    for tool in ("mke2fs", "e2fsck", "resize2fs", "dumpe2fs", "debugfs"):
        exe = shutil.which(tool, path=search_path)
        if exe:
            found[tool] = exe
    return found


def default_runner(args: Sequence[str]) -> CommandResult:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    proc = subprocess.run(list(args), capture_output=True, text=True, env=env, check=False)
    return CommandResult(
        args=tuple(args),
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
    )


def _write_no_follow_copy(src: Path, dst: Path, base_dir: Path) -> str:
    assert_regular_non_symlink(src, base_dir)
    safe_dst = safe_resolve_under(base_dir, dst.relative_to(base_dir.resolve(strict=False)))
    if os.path.lexists(safe_dst):
        st = os.lstat(safe_dst)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise RehearsalError(f"refusing to overwrite non-regular/symlink destination: {safe_dst}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    h = hashlib.sha256()
    with src.open("rb") as fsrc:
        fd = os.open(str(safe_dst), flags, 0o600)
        with os.fdopen(fd, "wb") as fdst:
            while True:
                buf = fsrc.read(1024 * 1024)
                if not buf:
                    break
                fdst.write(buf)
                h.update(buf)
            fdst.flush()
            os.fsync(fdst.fileno())
    return h.hexdigest()


def build_seed_tree(seed_root: Path, base_dir: Path, seed: int = 20261230) -> dict[str, Any]:
    """Create representative synthetic directories, files, and symlinks strictly under seed_root."""
    safe_seed = safe_resolve_under(base_dir, seed_root.relative_to(base_dir.resolve(strict=False)))
    dirs = [
        "etc",
        "etc/catintosh",
        "usr",
        "usr/local",
        "usr/local/bin",
        "var",
        "var/data",
        "var/data/nested",
    ]
    for d in dirs:
        target = safe_resolve_under(safe_seed, d)
        target.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    files_spec: list[tuple[str, bytes]] = [
        ("etc/catintosh/app.conf", "mode=rehearsal\nboard=synthetic\nnote=离线缩容演练\n".encode("utf-8")),
        ("etc/catintosh/empty.flag", b""),
        ("usr/local/bin/sample-tool.sh", b"#!/bin/sh\necho synthetic-ok\n"),
        ("var/data/nested/zeros.bin", b"\x00" * (128 * 1024)),
        ("var/data/nested/payload-256k.bin", rng.randbytes(256 * 1024)),
        ("var/data/nested/payload-1m.bin", rng.randbytes(1024 * 1024)),
    ]
    file_hashes: dict[str, dict[str, Any]] = {}
    for rel, content in files_spec:
        fpath = safe_resolve_under(safe_seed, rel)
        fpath.write_bytes(content)
        file_hashes[f"/{rel}"] = {
            "bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }

    # Include both a short fast symlink and a longer (>60 B) slow symlink target string.
    long_target = "nested/" + ("sub_" * 16) + "target.conf"
    symlinks_spec: list[tuple[str, str]] = [
        ("etc/current.conf", "catintosh/app.conf"),
        ("var/data/rel-link.conf", "../../etc/catintosh/app.conf"),
        ("var/data/long-link.conf", long_target),
    ]
    symlink_map: dict[str, str] = {}
    for rel, link_dest in symlinks_spec:
        lpath = safe_resolve_under(safe_seed, rel)
        os.symlink(link_dest, lpath)
        symlink_map[f"/{rel}"] = link_dest

    return {
        "directories": [f"/{d}" for d in dirs],
        "files": file_hashes,
        "symlinks": symlink_map,
    }


def verify_ext4_contents(
    image_path: Path,
    base_dir: Path,
    manifest: Mapping[str, Any],
    dump_tmp_dir: Path,
    debugfs_exe: str,
    runner: RunnerFn,
    command_log: list[dict[str, Any]],
) -> dict[str, Any]:
    """Read-only verification of dirs, file SHA-256s, and symlink targets inside an ext4 regular file."""
    assert_regular_non_symlink(image_path, base_dir)
    safe_tmp = safe_resolve_under(base_dir, dump_tmp_dir.relative_to(base_dir.resolve(strict=False)))
    safe_tmp.mkdir(parents=True, exist_ok=True)

    checked_dirs = 0
    for d in manifest["directories"]:
        res = runner([debugfs_exe, "-R", f"stat {d}", str(image_path)])
        command_log.append({"step": f"debugfs_stat_dir:{d}", "rc": res.returncode})
        if res.returncode != 0:
            raise RehearsalError(f"debugfs stat failed for dir {d}: rc={res.returncode} stderr={res.stderr.strip()}")
        st = parse_debugfs_stat(res.stdout)
        if st["type"] != "directory":
            raise RehearsalError(f"expected directory at {d}, got {st['type']}")
        checked_dirs += 1

    checked_files = 0
    for fpath, expected in manifest["files"].items():
        out_name = hashlib.sha256(fpath.encode("utf-8")).hexdigest()[:16] + ".bin"
        out_file = safe_resolve_under(safe_tmp, out_name)
        if out_file.exists():
            out_file.unlink()
        res = runner([debugfs_exe, "-R", f"dump {fpath} {out_file}", str(image_path)])
        command_log.append({"step": f"debugfs_dump_file:{fpath}", "rc": res.returncode})
        if res.returncode != 0:
            raise RehearsalError(f"debugfs dump failed for {fpath}: rc={res.returncode} stderr={res.stderr.strip()}")
        if not out_file.is_file():
            raise RehearsalError(f"debugfs did not extract {fpath} to {out_file}")
        actual_bytes = out_file.stat().st_size
        actual_sha = sha256_file(out_file)
        out_file.unlink()
        if actual_bytes != expected["bytes"] or actual_sha != expected["sha256"]:
            raise RehearsalError(
                f"content mismatch at {fpath}: "
                f"expected=({expected['bytes']}, {expected['sha256']}) "
                f"actual=({actual_bytes}, {actual_sha})"
            )
        checked_files += 1

    checked_symlinks = 0
    for lpath, expected_dest in manifest["symlinks"].items():
        res = runner([debugfs_exe, "-R", f"stat {lpath}", str(image_path)])
        command_log.append({"step": f"debugfs_stat_symlink:{lpath}", "rc": res.returncode})
        if res.returncode != 0:
            raise RehearsalError(f"debugfs stat failed for symlink {lpath}: rc={res.returncode}")
        st = parse_debugfs_stat(res.stdout)
        if st["type"] != "symlink":
            raise RehearsalError(f"expected symlink at {lpath}, got {st['type']}")
        if "fast_link_dest" in st:
            actual_dest = st["fast_link_dest"]
        else:
            cat_res = runner([debugfs_exe, "-R", f"cat {lpath}", str(image_path)])
            command_log.append({"step": f"debugfs_cat_symlink:{lpath}", "rc": cat_res.returncode})
            if cat_res.returncode != 0:
                raise RehearsalError(f"debugfs cat failed for slow symlink {lpath}: rc={cat_res.returncode}")
            actual_dest = cat_res.stdout.rstrip("\x00")
        if actual_dest != expected_dest:
            raise RehearsalError(
                f"symlink target mismatch at {lpath}: expected={expected_dest!r} actual={actual_dest!r}"
            )
        checked_symlinks += 1

    return {
        "directories_verified": checked_dirs,
        "files_verified": checked_files,
        "symlinks_verified": checked_symlinks,
        "all_match": True,
    }


def truncate_copy_safely(
    target_path: Path,
    base_dir: Path,
    preconditions: TruncationPreconditions,
    truncate_fn: Callable[[Path, int], None] | None = None,
) -> int:
    """Truncate ONLY after every safety precondition is strictly satisfied."""
    missing = preconditions.missing_reasons()
    if missing:
        raise RehearsalError("truncation refused; unmet preconditions: " + "; ".join(missing))
    assert_regular_non_symlink(target_path, base_dir)
    new_bytes = preconditions.actual_blocks * preconditions.actual_block_size
    if truncate_fn is not None:
        truncate_fn(target_path, new_bytes)
    else:
        flags = os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(target_path), flags)
        try:
            os.ftruncate(fd, new_bytes)
            os.fsync(fd)
        finally:
            os.close(fd)
    return new_bytes


def run_rehearsal(
    work_dir: str | Path,
    orig_mib: int = DEFAULT_ORIG_MIB,
    target_mib: int = DEFAULT_TARGET_MIB,
    block_size: int = DEFAULT_BLOCK_SIZE,
    tools: Mapping[str, str] | None = None,
    runner: RunnerFn | None = None,
    disk_usage_fn: Callable[[Path], Any] = shutil.disk_usage,
    seed: int = 20261230,
) -> dict[str, Any]:
    """Execute the complete synthetic ext4 shrink + verify + rollback rehearsal."""
    orig_blocks, target_blocks = validate_rehearsal_params(orig_mib, target_mib, block_size)

    work_path = Path(work_dir)
    if os.path.lexists(work_path) and os.path.islink(work_path):
        raise RehearsalError(f"work_dir cannot be a symlink: {work_path}")
    work_path.mkdir(parents=True, exist_ok=True)
    base_dir = work_path.resolve(strict=True)

    # Refuse running inside a non-empty directory that might hold external images.
    existing = list(base_dir.iterdir())
    if existing:
        raise RehearsalError(
            f"work_dir must be empty to guarantee no external image is touched: {[p.name for p in existing]}"
        )

    space = check_free_space(base_dir, orig_mib, disk_usage_fn=disk_usage_fn)

    resolved_tools = dict(tools) if tools is not None else find_e2fsprogs()
    required_tools = ("mke2fs", "e2fsck", "resize2fs", "dumpe2fs", "debugfs")
    missing_tools = [t for t in required_tools if t not in resolved_tools]
    if missing_tools:
        raise RehearsalError(f"missing e2fsprogs tools: {missing_tools}")

    exec_fn = runner if runner is not None else default_runner
    real_exec = runner is None
    command_log: list[dict[str, Any]] = []

    seed_root = safe_resolve_under(base_dir, "seed_root")
    dump_tmp = safe_resolve_under(base_dir, "dump_tmp")
    orig_img = safe_resolve_under(base_dir, "orig.ext4")
    copy_img = safe_resolve_under(base_dir, "work-copy.ext4")
    restored_img = safe_resolve_under(base_dir, "restored.ext4")

    manifest = build_seed_tree(seed_root, base_dir, seed=seed)

    # 1. Create synthetic ext4 regular file unprivileged via `mke2fs -d`.
    mk_cmd = [
        resolved_tools["mke2fs"],
        "-q",
        "-t",
        "ext4",
        "-b",
        str(block_size),
        "-d",
        str(seed_root),
        str(orig_img),
        str(orig_blocks),
    ]
    mk_res = exec_fn(mk_cmd)
    command_log.append({"step": "mke2fs", "args": list(mk_cmd), "rc": mk_res.returncode})
    if mk_res.returncode != 0:
        raise RehearsalError(f"mke2fs failed: rc={mk_res.returncode} stderr={mk_res.stderr.strip()}")
    assert_regular_non_symlink(orig_img, base_dir)
    os.chmod(orig_img, 0o444)
    orig_bytes = orig_img.stat().st_size
    orig_sha = sha256_file(orig_img)

    # 2. Copy original to working copy and verify byte identity.
    copy_sha_initial = _write_no_follow_copy(orig_img, copy_img, base_dir)
    if copy_sha_initial != orig_sha:
        raise RehearsalError(f"working copy SHA mismatch before shrink: {copy_sha_initial} != {orig_sha}")

    # 3. Pre-shrink read-only check on working copy.
    pre_fsck_res = exec_fn([resolved_tools["e2fsck"], "-f", "-n", str(copy_img)])
    pre_fsck_info = decode_e2fsck_rc(pre_fsck_res.returncode)
    command_log.append({"step": "e2fsck_pre", "rc": pre_fsck_res.returncode, "bitmask": pre_fsck_info})
    if not pre_fsck_info["safe_to_shrink"]:
        raise RehearsalError(f"pre-shrink e2fsck failed: {pre_fsck_info} stderr={pre_fsck_res.stderr.strip()}")

    # 4. Pre-shrink geometry + estimate minimum size (`resize2fs -P` is advisory ONLY!).
    pre_dump_res = exec_fn([resolved_tools["dumpe2fs"], "-h", str(copy_img)])
    command_log.append({"step": "dumpe2fs_pre", "rc": pre_dump_res.returncode})
    if pre_dump_res.returncode != 0:
        raise RehearsalError(f"dumpe2fs (pre) failed: rc={pre_dump_res.returncode}")
    pre_geom = parse_dumpe2fs_header(pre_dump_res.stdout)
    if pre_geom["block_size"] != block_size:
        raise RehearsalError(
            f"unexpected pre-resize block size: got={pre_geom['block_size']} expected={block_size}"
        )

    est_res = exec_fn([resolved_tools["resize2fs"], "-P", str(copy_img)])
    command_log.append({"step": "resize2fs_estimate", "rc": est_res.returncode})
    if est_res.returncode != 0:
        raise RehearsalError(f"resize2fs -P failed: rc={est_res.returncode} stderr={est_res.stderr.strip()}")
    est_min_blocks = parse_resize2fs_min_blocks(est_res.stdout + "\n" + est_res.stderr)
    if target_blocks <= est_min_blocks:
        raise RehearsalError(
            f"target_blocks={target_blocks} is not strictly above resize2fs -P estimate={est_min_blocks}"
        )

    # 5. Offline shrink on working copy only.
    resize_res = exec_fn([resolved_tools["resize2fs"], str(copy_img), str(target_blocks)])
    command_log.append({"step": "resize2fs_shrink", "rc": resize_res.returncode})
    if resize_res.returncode != 0:
        raise RehearsalError(f"resize2fs failed: rc={resize_res.returncode} stderr={resize_res.stderr.strip()}")

    # 6. Read back actual post-resize block count & block size before any truncation!
    post_dump_res = exec_fn([resolved_tools["dumpe2fs"], "-h", str(copy_img)])
    command_log.append({"step": "dumpe2fs_post", "rc": post_dump_res.returncode})
    if post_dump_res.returncode != 0:
        raise RehearsalError(f"dumpe2fs (post) failed: rc={post_dump_res.returncode}")
    post_geom = parse_dumpe2fs_header(post_dump_res.stdout)
    copy_st = assert_regular_non_symlink(copy_img, base_dir)

    precond = TruncationPreconditions(
        fsck_pre_clean=pre_fsck_info["safe_to_shrink"],
        resize_rc_zero=(resize_res.returncode == 0),
        block_size_verified=(post_geom["block_size"] == pre_geom["block_size"] == block_size),
        post_blocks_verified=(post_geom["block_count"] <= target_blocks),
        target_is_regular_non_symlink=stat.S_ISREG(copy_st.st_mode) and not stat.S_ISLNK(copy_st.st_mode),
        truncate_source="dumpe2fs_actual_block_count",
        expected_block_size=block_size,
        actual_block_size=post_geom["block_size"],
        orig_blocks=pre_geom["block_count"],
        target_blocks=target_blocks,
        actual_blocks=post_geom["block_count"],
        copy_file_bytes=copy_st.st_size,
        estimated_min_blocks=est_min_blocks,
    )
    truncated_bytes = truncate_copy_safely(copy_img, base_dir, precond)
    command_log.append({"step": "truncate_copy", "rc": 0, "new_bytes": truncated_bytes})

    # 7. Post-truncate read-only check.
    post_fsck_res = exec_fn([resolved_tools["e2fsck"], "-f", "-n", str(copy_img)])
    post_fsck_info = decode_e2fsck_rc(post_fsck_res.returncode)
    command_log.append({"step": "e2fsck_post", "rc": post_fsck_res.returncode, "bitmask": post_fsck_info})
    if not post_fsck_info["safe_to_shrink"]:
        raise RehearsalError(f"post-truncate e2fsck failed: {post_fsck_info} stderr={post_fsck_res.stderr.strip()}")

    # 8. Verify every synthetic file, dir, and symlink inside shrunk copy.
    shrunk_verify = verify_ext4_contents(
        copy_img, base_dir, manifest, dump_tmp, resolved_tools["debugfs"], exec_fn, command_log
    )
    shrunk_sha = sha256_file(copy_img)

    # 9. Confirm immutable original was untouched, then restore from original and verify.
    orig_sha_after = sha256_file(orig_img)
    if orig_sha_after != orig_sha:
        raise RehearsalError(f"original image unexpectedly mutated: {orig_sha_after} != {orig_sha}")

    restored_sha = _write_no_follow_copy(orig_img, restored_img, base_dir)
    if restored_sha != orig_sha:
        raise RehearsalError(f"restored copy SHA mismatch: {restored_sha} != {orig_sha}")

    restored_fsck_res = exec_fn([resolved_tools["e2fsck"], "-f", "-n", str(restored_img)])
    restored_fsck_info = decode_e2fsck_rc(restored_fsck_res.returncode)
    command_log.append({"step": "e2fsck_restored", "rc": restored_fsck_res.returncode, "bitmask": restored_fsck_info})
    if not restored_fsck_info["safe_to_shrink"]:
        raise RehearsalError(f"restored e2fsck failed: {restored_fsck_info}")

    restored_verify = verify_ext4_contents(
        restored_img, base_dir, manifest, dump_tmp, resolved_tools["debugfs"], exec_fn, command_log
    )

    return {
        "schema": "catintosh-rescue-rehearsal/1",
        "real_e2fsprogs_executed": real_exec,
        "synthetic_only": True,
        "mounted_or_loop_used": False,
        "root_used": False,
        "space_check": space,
        "params": {
            "orig_mib": orig_mib,
            "target_mib": target_mib,
            "block_size": block_size,
            "orig_blocks": orig_blocks,
            "target_blocks": target_blocks,
        },
        "geometry": {
            "pre_resize": pre_geom,
            "estimated_min_blocks_advisory_only": est_min_blocks,
            "post_resize": post_geom,
            "estimate_used_for_truncate": False,
            "orig_file_bytes": orig_bytes,
            "truncated_copy_bytes": truncated_bytes,
        },
        "checks": {
            "e2fsck_pre": pre_fsck_info,
            "e2fsck_post": post_fsck_info,
            "e2fsck_restored": restored_fsck_info,
            "shrunk_content_verify": shrunk_verify,
            "restored_content_verify": restored_verify,
            "original_unchanged": orig_sha_after == orig_sha,
            "restored_matches_original": restored_sha == orig_sha,
        },
        "digests": {
            "orig_sha256": orig_sha,
            "orig_sha256_after": orig_sha_after,
            "shrunk_copy_sha256": shrunk_sha,
            "restored_sha256": restored_sha,
        },
        "commands": command_log,
        "status": "PASS",
    }
