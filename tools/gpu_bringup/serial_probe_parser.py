# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline parser for G1 GPU identification probe serial logs.

Strictly separates boot sessions (refusing to splice precondition PASS from one
boot with GPU_ID output from another boot), distinguishes synthetic test samples
from real board logs, and never prints device identifiers or raw log lines.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

# Expected G1 probe log prefix contract (matches gpu_probe_core.h)
# Example lines:
#   cat-gpu-probe: mode=off
#   cat-gpu-probe: mode=check_only status=precondition_failed gates=0x35 reads=0 writes=0
#   cat-gpu-probe: mode=sim_read_id status=simulated_id_ok id=0xa8670005 reads=1 writes=0
#   cat-gpu-probe: mode=hw_read_id status=hardware_id_ok id=0xa8670005 reads=1 writes=0
#   cat-gpu-probe: mode=hw_read_id status=before_mmio_read
_PROBE_RE = re.compile(r"cat-gpu-probe:\s*(?P<body>[^\r\n]+)")
_KV_RE = re.compile(r"([a-z_]+)=([A-Za-z0-9_.\-:]+)")

_BOOT_SPLIT_RE = re.compile(
    r"(?:U-Boot SPL \d{4}\.\d{2}|Darwin Kernel Version \d+\.\d+\.\d+|DDR V\d+\.\d+)"
)
_PANIC_RE = re.compile(
    r"(?:panic\(cpu\s+\d+|SError\s+Interrupt|Synchronous\s+Exception|ESR_EL\d|FAR_EL\d|ELR_EL\d)"
)
_MALI_LEGACY_RE = re.compile(r"\bmali:\s*(?:Mali-G610 bring-up|GPU_ID|power domain 12|M0 done)\b")
_EXPECTED_PRODUCT = 0xA867

KNOWN_OUTCOMES = (
    "not_compiled_in",
    "not_enabled",
    "precondition_failed",
    "simulated_id_ok",
    "hardware_id_ok",
    "bad_id",
    "no_return",
    "panic",
    "watchdog_reset",
    "ambiguous_cross_boot",
)


@dataclass
class BootSegment:
    index: int
    start_line: int
    end_line: int
    markers: list[dict[str, str]] = field(default_factory=list)
    legacy_mali_hits: int = 0
    saw_panic: bool = False
    saw_reset_after_probe: bool = False
    saw_boot_banner: bool = False
    truncated_tail: bool = False


def _split_boots(lines: list[str]) -> list[BootSegment]:
    """Split log into independent boot sessions so evidence is never spliced across reboots."""
    segments: list[BootSegment] = []
    cur = BootSegment(index=0, start_line=1, end_line=max(1, len(lines)))
    seen_xnu_in_cur = False
    seen_probe_in_cur = False

    for lineno, line in enumerate(lines, 1):
        is_spl = bool(re.search(r"U-Boot SPL \d{4}\.\d{2}|DDR V\d+\.\d+", line))
        is_darwin = bool(re.search(r"Darwin Kernel Version \d+\.\d+\.\d+", line))
        if (is_spl and (seen_xnu_in_cur or seen_probe_in_cur)) or (is_darwin and seen_xnu_in_cur):
            if seen_probe_in_cur and is_spl:
                cur.saw_reset_after_probe = True
            cur.end_line = lineno - 1
            segments.append(cur)
            cur = BootSegment(index=len(segments), start_line=lineno, end_line=lineno, saw_boot_banner=True)
            seen_xnu_in_cur = is_darwin
            seen_probe_in_cur = False
        else:
            if is_spl or is_darwin:
                cur.saw_boot_banner = True
            if is_darwin:
                seen_xnu_in_cur = True

        pm = _PROBE_RE.search(line)
        if pm:
            kv = dict(_KV_RE.findall(pm.group("body")))
            cur.markers.append(kv)
            seen_probe_in_cur = True
        if _MALI_LEGACY_RE.search(line):
            cur.legacy_mali_hits += 1
        if _PANIC_RE.search(line):
            cur.saw_panic = True
        cur.end_line = lineno

    if lines and not lines[-1].endswith(("\n", "\r")):
        # Check if last line looks abruptly cut inside a probe marker
        if "cat-gpu-probe:" in lines[-1] and "status=" not in lines[-1]:
            cur.truncated_tail = True
    segments.append(cur)
    return segments


def _parse_int(val: str | None) -> int | None:
    if val is None:
        return None
    try:
        return int(val, 0)
    except ValueError:
        return None


def _is_valid_g610_id(gpu_id: int | None) -> bool:
    if gpu_id is None or gpu_id in (0x00000000, 0xFFFFFFFF):
        return False
    return (gpu_id >> 16) == _EXPECTED_PRODUCT


def _classify_segment(seg: BootSegment, probe_symbol_present: bool | None) -> dict[str, Any]:
    """Classify a single boot segment without referencing any other boot."""
    outcome = "not_compiled_in"
    reasons: list[str] = []
    gpu_id: int | None = None
    reads = 0
    writes = 0
    mode = None
    simulated = False

    if seg.markers:
        last = seg.markers[-1]
        mode = last.get("mode")
        status = last.get("status")
        if mode == "sim_read_id" or status == "simulated_id_ok":
            simulated = True
        reads = _parse_int(last.get("reads")) or 0
        writes = _parse_int(last.get("writes")) or 0
        gpu_id = _parse_int(last.get("id"))

        if writes > 0:
            reasons.append(f"unexpected_register_writes:{writes}")
        if seg.truncated_tail:
            outcome = "no_return"
            reasons.append("truncated_probe_line")
        elif status == "before_mmio_read":
            if seg.saw_panic:
                outcome = "panic"
                reasons.append("panic_after_before_mmio_read")
            elif seg.saw_reset_after_probe:
                outcome = "watchdog_reset"
                reasons.append("reset_after_before_mmio_read")
            else:
                outcome = "no_return"
                reasons.append("no_completion_after_before_mmio_read")
        elif seg.saw_panic and status not in ("precondition_failed", "off"):
            outcome = "panic"
            reasons.append("panic_in_same_boot")
        elif status in ("off", "not_enabled") or mode == "off":
            outcome = "not_enabled"
            reasons.append("probe_disabled_by_default_or_bootarg")
        elif status == "precondition_failed":
            outcome = "precondition_failed"
            if "gates" in last:
                reasons.append(f"failed_gates={last['gates']}")
            if "reason" in last:
                reasons.append(f"reason={last['reason']}")
        elif status == "bad_id":
            outcome = "bad_id"
            reasons.append(f"reported_bad_id={last.get('id', 'unknown')}")
        elif status == "simulated_id_ok":
            if not _is_valid_g610_id(gpu_id):
                outcome = "bad_id"
                reasons.append("invalid_simulated_gpu_id")
            elif reads > 1:
                outcome = "bad_id"
                reasons.append(f"excess_reads:{reads}")
            else:
                outcome = "simulated_id_ok"
        elif status == "hardware_id_ok":
            if simulated:
                outcome = "simulated_id_ok"
                reasons.append("downgraded_simulated_mode")
            elif not _is_valid_g610_id(gpu_id):
                outcome = "bad_id"
                reasons.append("invalid_hardware_gpu_id")
            elif reads > 1 or writes > 0:
                outcome = "bad_id"
                reasons.append("violated_read_once_write_zero_contract")
            else:
                outcome = "hardware_id_ok"
        elif status == "timeout":
            outcome = "no_return"
            reasons.append("probe_timeout")
        elif seg.saw_reset_after_probe:
            outcome = "watchdog_reset"
            reasons.append("reset_after_probe_marker")
        else:
            outcome = "no_return"
            reasons.append(f"unrecognized_or_incomplete_status:{status}")
    else:
        if seg.legacy_mali_hits > 0:
            outcome = "not_enabled"
            reasons.append("legacy_mali_log_present_without_g1_probe_marker")
        elif probe_symbol_present is False:
            outcome = "not_compiled_in"
            reasons.append("kernel_probe_symbol_absent")
        elif probe_symbol_present is True:
            outcome = "not_enabled"
            reasons.append("kernel_probe_symbol_present_but_no_log_output")
        else:
            outcome = "not_compiled_in"
            reasons.append("no_g1_probe_or_legacy_mali_marker")

    if seg.saw_reset_after_probe and outcome not in ("watchdog_reset", "panic"):
        reasons.append("subsequent_boot_detected_in_log")

    return {
        "boot_index": seg.index,
        "line_range": [seg.start_line, seg.end_line],
        "outcome": outcome,
        "mode": mode,
        "simulated": simulated,
        "gpu_id": f"{gpu_id:#010x}" if gpu_id is not None else None,
        "reads": reads,
        "writes": writes,
        "saw_panic": seg.saw_panic,
        "saw_reset_after_probe": seg.saw_reset_after_probe,
        "legacy_mali_hits": seg.legacy_mali_hits,
        "marker_count": len(seg.markers),
        "reasons": reasons,
    }


def parse_gpu_serial_log(
    text: str,
    source_kind: str = "synthetic",
    probe_symbol_present: bool | None = None,
) -> dict[str, Any]:
    """Parse a GPU serial log without leaking raw text or device identifiers.

    source_kind must be 'synthetic' or 'real_board'.
    """
    if source_kind not in ("synthetic", "real_board"):
        raise ValueError(f"Unsupported source_kind: {source_kind!r}")

    # Keep line endings so truncated-tail detection works accurately.
    lines = text.splitlines(keepends=True)
    segments = _split_boots(lines)
    boot_reports = [_classify_segment(seg, probe_symbol_present) for seg in segments]

    # Detect cross-boot splicing attempts: e.g. boot 0 has precondition check, boot 1 has GPU_ID
    has_precond_only = any(b["outcome"] == "precondition_failed" for b in boot_reports)
    has_id_ok = any(b["outcome"] in ("simulated_id_ok", "hardware_id_ok") for b in boot_reports)
    cross_boot_splice_detected = len(boot_reports) > 1 and has_precond_only and has_id_ok

    # Pick the summary strictly from a single boot; never merge fields across boots.
    primary = boot_reports[-1]
    if any(b["outcome"] in ("hardware_id_ok", "simulated_id_ok", "bad_id", "panic", "watchdog_reset") for b in boot_reports):
        for b in reversed(boot_reports):
            if b["marker_count"] > 0:
                primary = b
                break

    # Real board hardware_id_ok must NEVER come from a synthetic sample or a cross-boot splice.
    gpu_init_proven = bool(
        source_kind == "real_board"
        and not cross_boot_splice_detected
        and primary["outcome"] == "hardware_id_ok"
        and not primary["simulated"]
        and primary["writes"] == 0
        and primary["reads"] == 1
    )

    return {
        "schema": "catintosh.gpu.g1-serial-parse.v1",
        "source_kind": source_kind,
        "boot_count": len(boot_reports),
        "cross_boot_splice_detected": cross_boot_splice_detected,
        "primary_outcome": primary["outcome"],
        "gpu_init_proven": gpu_init_proven,
        "boots": boot_reports,
        "redaction": "Structured summary only; raw log lines and device identifiers are omitted.",
    }
