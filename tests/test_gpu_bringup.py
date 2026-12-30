# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Automated tests for GPU G0 DT audit, G1 C/C++ offline probe, and draft patch."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tools.gpu_bringup.dt_audit import audit_dts_file, audit_dts_text, format_chinese_summary

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVE_DTS = REPO_ROOT / "output" / "board-20261229-091337" / "live-redacted.dts"
MALI_CPP = REPO_ROOT / "output" / "r16-gpu-handoff" / "inputs" / "Mali" / "Mali.cpp"
DRAFT_PATCH = REPO_ROOT / "output" / "r16-gpu-work" / "mali-cpp-g1-probe.patch"
PROBE_C = REPO_ROOT / "tools" / "gpu_bringup" / "gpu_probe_core.c"
PROBE_CPP = REPO_ROOT / "tools" / "gpu_bringup" / "gpu_probe_fake_main.cpp"
EXPECTED_MALI_SHA = "5452464de47188c9210bb09e2e6c8de69d4c644ee7d377aabf7dbfb4d7c6b955"

SYNTH_BASE_DTS = """
/dts-v1/;
/ {
    model = "Synthetic Test Board";
    #address-cells = <0x02>;
    #size-cells = <0x02>;

    clock-controller@fd7c0000 {
        #clock-cells = <0x01>;
        #reset-cells = <0x01>;
        compatible = "rockchip,rk3588-cru";
        reg = <0x00 0xfd7c0000 0x00 0x5c000>;
        assigned-clocks = <0x02 0x114>;
        assigned-clock-rates = <0xbebc200>;
        phandle = <0x02>;
    };

    firmware {
        scmi {
            protocol@14 {
                #clock-cells = <0x01>;
                reg = <0x14>;
                phandle = <0x0f>;
            };
        };
    };

    power-management@fd8d8000 {
        reg = <0x00 0xfd8d8000 0x00 0x400>;
        power-controller {
            #address-cells = <0x01>;
            #size-cells = <0x00>;
            #power-domain-cells = <0x01>;
            compatible = "rockchip,rk3588-power-controller";
            status = "okay";
            phandle = <0x06>;

            power-domain@12 {
                clocks = <0x02 0x114 0x02 0x115 0x02 0x116>;
                reg = <0x0c>;
                pm_qos = <0xa9>;
            };
        };
    };

    qos@fdf35000 {
        compatible = "syscon";
        reg = <0x00 0xfdf35000 0x00 0x20>;
        phandle = <0xa9>;
    };

    tsadc@fec00000 {
        compatible = "rockchip,rk3588-tsadc";
        #thermal-sensor-cells = <0x01>;
        reg = <0x00 0xfec00000 0x00 0x400>;
        status = "okay";
        rockchip,hw-tshut-temp = <0x1d4c0>;
        phandle = <0x7f>;
    };

    thermal-zones {
        gpu-thermal {
            thermal-sensors = <0x7f 0x05>;
            trips {
                gpu-crit {
                    temperature = <0x1c138>;
                    hysteresis = <0x7d0>;
                    type = "critical";
                };
            };
        };
    };

    spi@feb20000 {
        rk806single@0 {
            compatible = "rockchip,rk806";
            regulators {
                DCDC_REG1 {
                    regulator-name = "vdd_gpu_s0";
                    regulator-min-microvolt = <0x86470>;
                    regulator-max-microvolt = <0xe7ef0>;
                    regulator-boot-on;
                    regulator-always-on;
                    phandle = <0x84>;
                };
                DCDC_REG2 {
                    regulator-name = "vdd_other_s0";
                    regulator-min-microvolt = <0x86470>;
                    regulator-max-microvolt = <0xe7ef0>;
                    phandle = <0x85>;
                };
            };
        };
    };

    gpu@fb000000 {
        compatible = "arm,mali-valhall";
        status = "disabled";
        reg = <0x00 0xfb000000 0x00 0x200000>;
        interrupts = <0x00 0x5e 0x04 0x00 0x5d 0x04 0x00 0x5c 0x04>;
        interrupt-names = "GPU\\0MMU\\0JOB";
        power-domains = <0x06 0x0c>;
        clocks = <0x0f 0x05 0x02 0x115 0x02 0x116 0x02 0x114>;
        clock-names = "clk_mali\\0clk_gpu_coregroup\\0clk_gpu_stacks\\0clk_gpu";
    };

    gpu-panthor@fb000000 {
        compatible = "rockchip,rk3588-mali\\0arm,mali-valhall-csf";
        status = "okay";
        reg = <0x00 0xfb000000 0x00 0x200000>;
        interrupts = <0x00 0x5c 0x04 0x00 0x5d 0x04 0x00 0x5e 0x04>;
        interrupt-names = "job\\0mmu\\0gpu";
        power-domains = <0x06 0x0c>;
        clocks = <0x0f 0x05 0x02 0x115 0x02 0x116 0x02 0x114>;
        clock-names = "core\\0coregroup\\0stacks\\0bus";
        assigned-clocks = <0x02 0x114 0x0f 0x05>;
        assigned-clock-rates = <0xbcd3d80 0xbebc200>;
        mali-supply = <0x84>;
        mem-supply = <0x84>;
        operating-points-v2 = <0x83>;
        opp-table {
            compatible = "operating-points-v2";
            phandle = <0x83>;
            opp-200000000 {
                opp-hz = <0x00 0xbebc200>;
                opp-microvolt = <0xa4cb8 0xa4cb8 0xcf850>;
            };
        };
    };
};
"""


class G0DeviceTreeAuditTests(unittest.TestCase):
    def test_live_dts_nodes_status_and_mmio(self) -> None:
        if not LIVE_DTS.exists():
            self.skipTest("live-redacted.dts not present locally")
        rep = audit_dts_file(LIVE_DTS)
        self.assertEqual(rep["overall_errors"], [])
        self.assertEqual(rep["ambiguous_phandles"], {})
        cc = rep["cross_checks"]
        self.assertTrue(cc["legacy_disabled_and_panthor_okay"])
        self.assertTrue(cc["mmio_base_0xfb000000_size_0x200000"])
        self.assertTrue(cc["power_domain_12"])
        self.assertTrue(cc["mali_and_mem_supply_same_vdd_gpu_s0"])
        self.assertFalse(cc["resets_property_declared_on_gpu"])
        self.assertTrue(cc["interrupt_order_differs_between_nodes"])
        self.assertFalse(rep["thermal"]["has_cooling_maps"])
        self.assertEqual(rep["cru_gpu_assigned_clocks"][0]["assigned_rate_hz"], 200000000)
        # Ensure internal *_int helpers are stripped from serialized reg outputs.
        raw_json = json.dumps(rep)
        self.assertNotIn("base_int", raw_json)
        self.assertNotIn("size_int", raw_json)

    def test_live_dts_redaction_and_summary(self) -> None:
        if not LIVE_DTS.exists():
            self.skipTest("live-redacted.dts not present locally")
        rep = audit_dts_file(LIVE_DTS)
        md = format_chinese_summary(rep)
        keys_seen: set[str] = set()

        def collect_keys(obj: object) -> None:
            if isinstance(obj, dict):
                for k, v in obj.items():
                    keys_seen.add(k)
                    collect_keys(v)
            elif isinstance(obj, list):
                for item in obj:
                    collect_keys(item)

        collect_keys(rep)
        for forbidden in ("serial-number", "local-mac-address", "mac-address", "bootargs", "kaslr-seed", "rng-seed"):
            self.assertNotIn(forbidden, keys_seen)
            self.assertNotIn(forbidden, md)
        self.assertIn("电压三层证据区分", md)
        self.assertLess(len(md), 4000)

    def test_dts_missing_phandle_detected(self) -> None:
        bad = SYNTH_BASE_DTS.replace("mali-supply = <0x84>;", "mali-supply = <0x999>;")
        rep = audit_dts_text(bad, "missing-phandle.dts")
        self.assertEqual(rep["gpu_panthor"]["mali_supply"]["phandle_status"], "missing")
        self.assertTrue(any("missing_phandle:mali-supply:0x999" in e for e in rep["overall_errors"]))

    def test_dts_ambiguous_phandle_detected(self) -> None:
        bad = SYNTH_BASE_DTS.replace("phandle = <0x85>;", "phandle = <0x84>;")
        rep = audit_dts_text(bad, "ambiguous-phandle.dts")
        self.assertIn("0x84", rep["ambiguous_phandles"])
        self.assertTrue(any("ambiguous_phandles:" in e for e in rep["overall_errors"]))
        self.assertEqual(rep["gpu_panthor"]["mali_supply"]["phandle_status"], "ambiguous")

    def test_dts_supply_mismatch_detected(self) -> None:
        bad = SYNTH_BASE_DTS.replace("mem-supply = <0x84>;", "mem-supply = <0x85>;")
        rep = audit_dts_text(bad, "supply-mismatch.dts")
        self.assertFalse(rep["gpu_panthor"]["supplies_point_to_same_rail"])
        self.assertTrue(any("supply_mismatch" in e for e in rep["overall_errors"]))

    def test_dts_mmio_range_mismatch_detected(self) -> None:
        bad = SYNTH_BASE_DTS.replace(
            "reg = <0x00 0xfb000000 0x00 0x200000>;\n        interrupts = <0x00 0x5c",
            "reg = <0x00 0xfb000000 0x00 0x100000>;\n        interrupts = <0x00 0x5c",
        )
        rep = audit_dts_text(bad, "mmio-mismatch.dts")
        self.assertFalse(rep["gpu_panthor"]["mmio_matches_expected"])
        self.assertIn("panthor:mmio_range_mismatch", rep["overall_errors"])

    def test_dts_missing_power_domain_node_detected(self) -> None:
        bad = SYNTH_BASE_DTS.replace("reg = <0x0c>;", "reg = <0x0d>;")
        rep = audit_dts_text(bad, "pd-missing.dts")
        self.assertTrue(any("missing_power_domain_node" in e for e in rep["overall_errors"]))

    def test_dts_cru_assigned_clock_diff_visible(self) -> None:
        rep = audit_dts_text(SYNTH_BASE_DTS, "synth.dts")
        cru_rate = rep["cru_gpu_assigned_clocks"][0]["assigned_rate_hz"]
        gpu_rate = rep["gpu_panthor"]["assigned_clocks"][0]["assigned_rate_hz"]
        self.assertEqual(cru_rate, 200000000)
        self.assertEqual(gpu_rate, 198000000)

    def test_dts_sensitive_props_stripped_even_on_gpu_node(self) -> None:
        injected = SYNTH_BASE_DTS.replace(
            'status = "okay";\n        reg = <0x00 0xfb000000',
            'status = "okay";\n        serial-number = "FAKE_ID";\n        bootargs = "secret";\n        reg = <0x00 0xfb000000',
        )
        rep = audit_dts_text(injected, "sensitive.dts")
        dumped = json.dumps(rep)
        self.assertNotIn("FAKE_ID", dumped)
        self.assertNotIn("secret", dumped)


class G1ProbeNativeTests(unittest.TestCase):
    _tmpdir: tempfile.TemporaryDirectory[str] | None = None
    _bin: Path | None = None

    @classmethod
    def setUpClass(cls) -> None:
        gcc = shutil.which("gcc")
        gxx = shutil.which("g++")
        if not gcc or not gxx:
            raise unittest.SkipTest("gcc/g++ not available")
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="cat_gpu_probe_")
        td = Path(cls._tmpdir.name)
        obj = td / "gpu_probe_core.o"
        exe = td / ("gpu_probe_fake.exe" if os.name == "nt" else "gpu_probe_fake")
        subprocess.run(
            [gcc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic", "-c", str(PROBE_C), "-o", str(obj)],
            check=True,
        )
        subprocess.run(
            [gxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", str(obj), str(PROBE_CPP), "-o", str(exe)],
            check=True,
        )
        cls._bin = exe

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._tmpdir is not None:
            cls._tmpdir.cleanup()

    def _run_scenario(self, name: str) -> dict:
        assert self._bin is not None
        cp = subprocess.run([str(self._bin), "--scenario", name], check=True, capture_output=True, text=True)
        data = json.loads(cp.stdout.strip())
        # Universal safety invariants across EVERY scenario.
        b = data["backend"]
        self.assertEqual(data["write_count"], 0)
        self.assertEqual(b["mmio_writes"], 0)
        self.assertEqual(b["pmu_ops"], 0)
        self.assertEqual(b["cru_ops"], 0)
        self.assertEqual(b["reset_ops"], 0)
        self.assertEqual(b["noc_reads"], 0)
        self.assertEqual(b["l2_ops"], 0)
        self.assertEqual(b["dma_ops"], 0)
        self.assertEqual(b["fw_ops"], 0)
        return data

    def test_c_probe_default_off_zero_access(self) -> None:
        d = self._run_scenario("default_off")
        self.assertEqual(d["status"], "off")
        self.assertEqual(d["backend"]["id_reads"], 0)

    def test_c_probe_check_only_ok_zero_access(self) -> None:
        d = self._run_scenario("check_only_ok")
        self.assertEqual(d["status"], "precondition_ok_no_read")
        self.assertEqual(d["backend"]["id_reads"], 0)

    def test_c_probe_all_unknown_fails_closed(self) -> None:
        d = self._run_scenario("all_unknown")
        self.assertEqual(d["status"], "precondition_failed")
        self.assertNotEqual(d["failed_gates"], 0)
        self.assertEqual(d["backend"]["id_reads"], 0)

    def test_c_probe_supply_and_voltage_gates(self) -> None:
        for sc, expected_reason in (
            ("supply_mismatch", "mali_mem_supply_mismatch"),
            ("voltage_unmeasured", "voltage_unmeasured_or_out_of_range"),
            ("voltage_out_of_range", "voltage_unmeasured_or_out_of_range"),
        ):
            d = self._run_scenario(sc)
            self.assertEqual(d["status"], "precondition_failed", sc)
            self.assertEqual(d["reason"], expected_reason, sc)
            self.assertEqual(d["backend"]["id_reads"], 0, sc)

    def test_c_probe_clock_bus_reset_handoff_stale_gates(self) -> None:
        for sc in ("clock_unknown", "bus_ack_conflict", "reset_unknown", "fw_handoff_missing", "evidence_stale"):
            d = self._run_scenario(sc)
            self.assertEqual(d["status"], "precondition_failed", sc)
            self.assertEqual(d["backend"]["id_reads"], 0, sc)

    def test_c_probe_mmio_range_gates(self) -> None:
        for sc in ("wrong_mmio_base", "wrong_mmio_size"):
            d = self._run_scenario(sc)
            self.assertEqual(d["status"], "precondition_failed", sc)
            self.assertEqual(d["reason"], "mmio_range_mismatch", sc)
            self.assertEqual(d["backend"]["id_reads"], 0, sc)

    def test_c_probe_non_sim_backend_blocked(self) -> None:
        d = self._run_scenario("non_sim_backend_blocked")
        self.assertEqual(d["status"], "precondition_failed")
        self.assertEqual(d["reason"], "non_simulated_backend_blocked")
        self.assertEqual(d["backend"]["id_reads"], 0)

    def test_c_probe_sim_id_ok_reads_once_writes_zero(self) -> None:
        d = self._run_scenario("sim_id_ok")
        self.assertEqual(d["status"], "simulated_id_ok")
        self.assertTrue(d["simulated"])
        self.assertEqual(d["gpu_id"], "0xa8670005")
        self.assertEqual(d["read_count"], 1)
        self.assertEqual(d["backend"]["id_reads"], 1)

    def test_c_probe_bad_ids_and_timeout(self) -> None:
        for sc, exp_status in (
            ("bad_id_zero", "bad_id"),
            ("bad_id_all_f", "bad_id"),
            ("bad_id_wrong_product", "bad_id"),
            ("timeout", "timeout"),
        ):
            d = self._run_scenario(sc)
            self.assertEqual(d["status"], exp_status, sc)
            self.assertEqual(d["backend"]["id_reads"], 1, sc)

    def test_c_probe_repeat_call_blocked_and_hw_phase_forbidden(self) -> None:
        rep = self._run_scenario("repeat_call_blocked")
        self.assertEqual(rep["status"], "repeat_blocked")
        self.assertEqual(rep["read_count"], 0)
        self.assertEqual(rep["backend"]["id_reads"], 1)

        forb = self._run_scenario("hw_power_reset_forbidden")
        self.assertEqual(forb["status"], "forbidden_phase")
        self.assertEqual(forb["backend"]["id_reads"], 0)

        arb = self._run_scenario("arbitrary_access_rejected")
        self.assertTrue(arb["arbitrary_rejected"])
        self.assertEqual(arb["backend"]["id_reads"], 0)


class DraftPatchTests(unittest.TestCase):
    def test_mali_cpp_draft_patch_applies_on_temp_copy_only(self) -> None:
        if not MALI_CPP.exists() or not DRAFT_PATCH.exists():
            self.skipTest("Mali.cpp or draft patch not present")
        orig_bytes = MALI_CPP.read_bytes()
        self.assertEqual(hashlib.sha256(orig_bytes).hexdigest(), EXPECTED_MALI_SHA)
        patch_text = DRAFT_PATCH.read_text(encoding="utf-8")
        self.assertIn("CAT_GPU_G1_PROBE", patch_text)
        self.assertIn("CAT_GPU_MODE_CHECK_ONLY", patch_text)
        added_code = "\n".join(
            l[1:]
            for l in patch_text.splitlines()
            if l.startswith("+") and not l.startswith("+++") and not l[1:].lstrip().startswith(("*", "/*", "//"))
        )
        removed_lines = [l for l in patch_text.splitlines() if l.startswith("-") and not l.startswith("---")]
        self.assertEqual(removed_lines, [])
        self.assertNotIn("mali_start(", added_code)
        self.assertIn("CAT_GPU_PHYS_BASE", added_code)
        self.assertIn("CAT_GPU_MMIO_SIZE", added_code)
        self.assertIn("CAT_GPU_POWER_DOMAIN_ID", added_code)
        with tempfile.TemporaryDirectory(prefix="cat_mali_patch_") as td:
            copy_cpp = Path(td) / "Mali.cpp"
            copy_cpp.write_bytes(orig_bytes)
            subprocess.run(["git", "apply", "--check", str(DRAFT_PATCH)], cwd=td, check=True)
            subprocess.run(["git", "apply", str(DRAFT_PATCH)], cwd=td, check=True)
            patched = copy_cpp.read_text(encoding="utf-8")
            self.assertIn("cat_gpu_g1_probe_entry", patched)
            self.assertIn("cat_gpu_prereq_init_unknown", patched)
        # Upstream input must remain untouched.
        self.assertEqual(hashlib.sha256(MALI_CPP.read_bytes()).hexdigest(), EXPECTED_MALI_SHA)


if __name__ == "__main__":
    unittest.main()
