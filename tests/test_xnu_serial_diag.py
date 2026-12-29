"""分阶段 XNU 串口诊断解析器测试（合成日志 + 本地已有真实日志回放）。"""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    'diagnose_xnu_serial', ROOT / 'scripts/remote/diagnose_xnu_serial.py'
)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class XnuSerialDiagTests(unittest.TestCase):
    def test_driver_install_is_not_entry_or_xnu_exec(self):
        log = (
            'UEFI firmware (version 189a9d3-unixnu built at 18:01:51 on Dec 28 2026)\n'
            'DARWINBOOT: loader v2 installed EL1\n'
            'UNIXNU: menu: shown 4 entries, default 0 \'exit\', timeout -1 ms, input yes, rotate 0 ms\n'
        )
        r = MOD.diagnose_serial_text(log)
        m = r['milestones']
        self.assertTrue(m['darwinboot_driver_installed'])
        self.assertFalse(m['entered_darwinboot'])
        self.assertFalse(m['attempted_handoff'])
        self.assertFalse(m['observed_native_xnu_execution'])
        self.assertEqual(r['highest_stage'], 'UniXNU menu')

    def test_handoff_silence_and_watchdog_reset(self):
        log = (
            'UNIXNU: xnu: handing off 0 staged kext(s) to loader\n'
            'DARWINBOOT: ARM64 va=0xfffffff007004000 pa=0x41004000 args=0x41e90000 entry=0x41004800 owned=0x80000000\n'
            'DARWINBOOT: inputs validated; exiting boot services\n'
            'UniXNUBootWdt: ExitBootServices: last kick done, the SoC resets in about 89 s unless the OS kicks 0xfeaf0000\n'
            '\fDARWINBOOT: hand-off to the kernel\n'
            'DDR 9fa84341ce typ 25/02/06\n'
        )
        r = MOD.diagnose_serial_text(log)
        m = r['milestones']
        self.assertTrue(m['entered_darwinboot'])
        self.assertTrue(m['attempted_handoff'])
        self.assertFalse(m['observed_native_xnu_execution'])
        self.assertFalse(m['entered_xnu_kernel_bootstrap'])
        self.assertFalse(m['reached_xnu_userspace'])
        self.assertIn('F06_SILENCE_AFTER_HANDOFF', r['matched_fault_ids'])
        self.assertIn('F07_WATCHDOG_RESET', r['matched_fault_ids'])
        self.assertEqual(r['details']['wdt_window_seconds'], 89)

    def test_config_loaded_is_not_fault(self):
        log = (
            'UNIXNU: UniXNU 0.1.0 starting as firmware boot option\n'
            'UNIXNU: config: loaded \\EFI\\UniXNU\\unixnu.toml\n'
            'UNIXNU: menu: shown 4 entries, default 0 \'exit\', timeout -1 ms, input yes, rotate 0 ms\n'
        )
        r = MOD.diagnose_serial_text(log)
        self.assertNotIn('F02_UNIXNU_CONFIG_NOT_LOADED', r['matched_fault_ids'])

    def test_linux_then_xnu_panic_and_reboot(self):
        log = (
            'reboot: Restarting system\nDDR 9fa84341ce\n'
            'DARWINBOOT: hand-off to the kernel\n'
            'UniXNUBootWdt: ExitBootServices: last kick done, the SoC resets in about 89 s\n'
            'kernel_bootstrap: trust_cache_init\n'
            'panic(cpu 0): image4 interface not available @kern_trustcache.c:472\n'
            'MACH Reboot\r\n\x00\x00 DDR 9fa84341ce\nU-Boot SPL 2017.09\nNOTICE: BL31: v2.3\n'
        )
        r = MOD.diagnose_serial_text(log)
        self.assertEqual(r['matched_fault_ids'], ['F08_EARLY_PANIC'])
        self.assertEqual(r['details']['wdt_reset_events'], [])
        reset, = r['details']['post_handoff_resets']
        self.assertEqual((reset['handoff_line'], reset['mach_reboot_line'], reset['line']), (3, 7, 8))
        self.assertTrue(reset['saw_exception'])

    def test_watchdog_needs_last_kick_and_no_other_reset_evidence(self):
        handoff = 'DARWINBOOT: hand-off to the kernel\n'
        kick = 'UniXNUBootWdt: ExitBootServices: last kick done, the SoC resets in about 89 s\n'
        for extra in ('', kick + 'MACH Reboot\n', kick + 'panic(cpu 0)\n', kick + 'reboot: Restarting system\n'):
            with self.subTest(extra=extra):
                r = MOD.diagnose_serial_text(handoff + extra + 'DDR 9fa84341ce\n')
                self.assertNotIn('F07_WATCHDOG_RESET', r['matched_fault_ids'])
                self.assertEqual(len(r['details']['post_handoff_resets']), int('Restarting' not in extra))

    def test_full_xnu_stages_and_panic_extraction(self):
        log = (
            'DARWINBOOT: hand-off to the kernel\n'
            'kprintf initialized\n'
            'Serial mode specified: 00000003\n'
            'Darwin Kernel Version 23.6.0: Tue Dec 29 11:55:06 CST 2026\n'
            'kernel_bootstrap: thread\n'
            'arm_cpu_init(): cpu 1 online\n'
            'Synchronous Exception ESR_EL1=0x96000006 FAR_EL1=0xdeadbeef ELR_EL1=0xfffffff007123456\n'
            'panic(cpu 0 caller 0xfffffff007054321): trust cache runtime init failed\n'
        )
        r = MOD.diagnose_serial_text(log)
        m = r['milestones']
        self.assertTrue(m['observed_native_xnu_execution'])
        self.assertTrue(m['entered_xnu_kernel_bootstrap'])
        self.assertFalse(m['reached_xnu_userspace'])
        self.assertEqual(r['details']['serial_modes'][0]['mode'], '00000003')
        self.assertEqual(r['details']['bootstrap_steps'][0]['step'], 'thread')
        self.assertEqual(r['details']['online_cpus'][0]['cpu'], 1)
        self.assertIn('F08_EARLY_PANIC', r['matched_fault_ids'])
        exc = r['details']['exceptions'][0]
        self.assertEqual(exc['esr'], '0x96000006')
        self.assertEqual(exc['far'], '0xdeadbeef')
        self.assertEqual(exc['elr'], '0xfffffff007123456')

    def test_userspace_milestone_only_with_launchd(self):
        log = (
            'kprintf initialized\n'
            'kernel_bootstrap: done\n'
            'BSD root: disk0s1\n'
            'Executing /sbin/launchd\n'
        )
        r = MOD.diagnose_serial_text(log)
        self.assertTrue(r['milestones']['reached_xnu_userspace'])
        self.assertEqual(r['highest_stage'], 'XNU userspace')

    def test_replay_existing_real_uefi_launch_log(self):
        log_path = ROOT / 'logs/uart-uefi-launch-20261229-145422-842.log'
        if not log_path.is_file():
            self.skipTest('local raw log absent')
        r = MOD.diagnose_serial_file(log_path)
        self.assertTrue(r['stages']['uboot_boot']['seen'])
        self.assertTrue(r['stages']['uefi_init']['seen'])
        self.assertTrue(r['stages']['unixnu_menu']['seen'])
        self.assertFalse(r['milestones']['attempted_handoff'])
        self.assertFalse(r['milestones']['observed_native_xnu_execution'])
        self.assertIn('F02_UNIXNU_CONFIG_NOT_LOADED', r['matched_fault_ids'])


if __name__ == '__main__':
    unittest.main()
