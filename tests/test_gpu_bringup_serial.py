# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Automated tests for the G1 GPU probe offline serial log parser."""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from tools.gpu_bringup.serial_probe_parser import parse_gpu_serial_log

REPO_ROOT = Path(__file__).resolve().parent.parent
RUN13_LOG = REPO_ROOT / "logs" / "uart-r15p-ro-20261230-100432-835.log"


class G1SerialParserTests(unittest.TestCase):
    def test_not_compiled_in_without_symbol(self) -> None:
        log = "Darwin Kernel Version 23.6.0: test\nboot ok\n"
        r = parse_gpu_serial_log(log, source_kind="synthetic", probe_symbol_present=False)
        self.assertEqual(r["primary_outcome"], "not_compiled_in")
        self.assertFalse(r["gpu_init_proven"])

    def test_not_enabled_off_marker_and_legacy_mali_hint(self) -> None:
        log1 = (
            "Darwin Kernel Version 23.6.0\n"
            "cat-gpu-probe: mode=off status=off sim=0 gates=0x0 id=0x00000000 reads=0 writes=0 reason=default_off\n"
        )
        r1 = parse_gpu_serial_log(log1, source_kind="synthetic", probe_symbol_present=True)
        self.assertEqual(r1["primary_outcome"], "not_enabled")
        self.assertFalse(r1["gpu_init_proven"])

        log2 = "Darwin Kernel Version 23.6.0\nmali: Mali-G610 bring-up, level 1\n"
        r2 = parse_gpu_serial_log(log2, source_kind="real_board")
        self.assertEqual(r2["primary_outcome"], "not_enabled")
        self.assertFalse(r2["gpu_init_proven"])

    def test_precondition_failed_summary(self) -> None:
        log = (
            "Darwin Kernel Version 23.6.0\n"
            "cat-gpu-probe: mode=check_only status=precondition_failed sim=0 gates=0x4fff "
            "id=0x00000000 reads=0 writes=0 reason=mmio_range_mismatch\n"
        )
        r = parse_gpu_serial_log(log, source_kind="synthetic")
        self.assertEqual(r["primary_outcome"], "precondition_failed")
        self.assertFalse(r["gpu_init_proven"])
        self.assertIn("failed_gates=0x4fff", r["boots"][0]["reasons"])

    def test_simulated_id_ok_never_sets_gpu_init_proven(self) -> None:
        log = (
            "Darwin Kernel Version 23.6.0\n"
            "cat-gpu-probe: mode=sim_read_id status=simulated_id_ok sim=1 gates=0x0 "
            "id=0xa8670005 reads=1 writes=0 reason=simulated_id_match_g610\n"
        )
        r = parse_gpu_serial_log(log, source_kind="real_board")
        self.assertEqual(r["primary_outcome"], "simulated_id_ok")
        self.assertTrue(r["boots"][0]["simulated"])
        self.assertFalse(r["gpu_init_proven"])

    def test_hardware_id_ok_sets_gpu_init_proven_only_for_real_board(self) -> None:
        log = (
            "Darwin Kernel Version 23.6.0\n"
            "cat-gpu-probe: mode=hw_read_id status=hardware_id_ok sim=0 gates=0x0 "
            "id=0xa8670005 reads=1 writes=0 reason=ok\n"
        )
        syn = parse_gpu_serial_log(log, source_kind="synthetic")
        self.assertEqual(syn["primary_outcome"], "hardware_id_ok")
        self.assertFalse(syn["gpu_init_proven"])

        real = parse_gpu_serial_log(log, source_kind="real_board")
        self.assertEqual(real["primary_outcome"], "hardware_id_ok")
        self.assertTrue(real["gpu_init_proven"])

    def test_bad_id_zero_all_f_and_wrong_product(self) -> None:
        for bad_id in ("0x00000000", "0xffffffff", "0x12340005"):
            log = (
                "Darwin Kernel Version 23.6.0\n"
                f"cat-gpu-probe: mode=hw_read_id status=hardware_id_ok sim=0 gates=0x0 id={bad_id} reads=1 writes=0\n"
            )
            r = parse_gpu_serial_log(log, source_kind="real_board")
            self.assertEqual(r["primary_outcome"], "bad_id", bad_id)
            self.assertFalse(r["gpu_init_proven"], bad_id)

    def test_no_return_after_before_mmio_read_and_truncated_tail(self) -> None:
        log1 = "Darwin Kernel Version 23.6.0\ncat-gpu-probe: mode=hw_read_id status=before_mmio_read\n"
        r1 = parse_gpu_serial_log(log1, source_kind="real_board")
        self.assertEqual(r1["primary_outcome"], "no_return")
        self.assertFalse(r1["gpu_init_proven"])

        # Missing newline and cut mid-line before status=
        log2 = "Darwin Kernel Version 23.6.0\ncat-gpu-probe: mode=hw_read_id"
        r2 = parse_gpu_serial_log(log2, source_kind="real_board")
        self.assertEqual(r2["primary_outcome"], "no_return")
        self.assertIn("truncated_probe_line", r2["boots"][0]["reasons"])

    def test_panic_and_watchdog_reset_classification(self) -> None:
        panic_log = (
            "Darwin Kernel Version 23.6.0\n"
            "cat-gpu-probe: mode=hw_read_id status=before_mmio_read\n"
            "panic(cpu 0 caller 0xfffffff007000000): SError Interrupt\n"
        )
        rp = parse_gpu_serial_log(panic_log, source_kind="real_board")
        self.assertEqual(rp["primary_outcome"], "panic")
        self.assertFalse(rp["gpu_init_proven"])

        wdt_log = (
            "Darwin Kernel Version 23.6.0\n"
            "cat-gpu-probe: mode=hw_read_id status=before_mmio_read\n"
            "U-Boot SPL 2017.09-armbian\n"
        )
        rw = parse_gpu_serial_log(wdt_log, source_kind="real_board")
        self.assertEqual(rw["primary_outcome"], "watchdog_reset")
        self.assertFalse(rw["gpu_init_proven"])
        self.assertEqual(rw["boot_count"], 2)

    def test_cross_boot_splice_rejected(self) -> None:
        spliced = (
            "Darwin Kernel Version 23.6.0\n"
            "cat-gpu-probe: mode=check_only status=precondition_failed sim=0 gates=0x4 reads=0 writes=0\n"
            "U-Boot SPL 2017.09-test\n"
            "Darwin Kernel Version 23.6.0\n"
            "cat-gpu-probe: mode=hw_read_id status=hardware_id_ok sim=0 gates=0x0 id=0xa8670005 reads=1 writes=0\n"
        )
        r = parse_gpu_serial_log(spliced, source_kind="real_board")
        self.assertTrue(r["cross_boot_splice_detected"])
        self.assertFalse(r["gpu_init_proven"])

    def test_run13_real_log_control_no_gpu_init_and_redacted(self) -> None:
        if not RUN13_LOG.exists():
            self.skipTest("Run #13 log not present locally")
        text = RUN13_LOG.read_text(encoding="utf-8", errors="replace")
        r = parse_gpu_serial_log(text, source_kind="real_board", probe_symbol_present=False)
        self.assertEqual(r["primary_outcome"], "not_compiled_in")
        self.assertFalse(r["gpu_init_proven"])
        self.assertFalse(r["cross_boot_splice_detected"])
        dumped = json.dumps(r)
        # Verify no raw Run #13 serial lines or identifiers leak into summary JSON.
        self.assertNotIn("restored_external", dumped)
        self.assertNotIn("0xfe2e0000", dumped)
        self.assertNotIn("Serial mode specified", dumped)


if __name__ == "__main__":
    unittest.main()
