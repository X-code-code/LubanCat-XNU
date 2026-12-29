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

    def test_trustcache_interface_missing_and_stale_variants(self):
        cases = [
            (
                'kernel_bootstrap: trust_cache_init\n'
                'panic(cpu 0 caller 0xfffffff0077683a0): image4 interface not available @kern_trustcache.c:472\n',
                'img4_interface_missing',
                None,
                'not_observed',
            ),
            (
                'kernel_bootstrap: trust_cache_init\n'
                'panic(cpu 0 caller 0xfffffff0077683c0): amfi interface not available @kern_trustcache.c:475\n',
                'amfi_interface_missing',
                None,
                'not_observed',
            ),
            (
                'kernel_bootstrap: trust_cache_init\n'
                'panic(cpu 0 caller 0xfffffff0077683e0): amfi interface is stale: 1 @kern_trustcache.c:478\n',
                'amfi_interface_stale',
                1,
                'not_observed',
            ),
            (
                'kernel_bootstrap: trust_cache_init\n'
                'unable to load static trust cache: interface not supported\n',
                'passed_or_skipped_to_next_step',
                None,
                'interface_unsupported',
            ),
        ]
        for log, expected_rt, expected_ver, expected_static in cases:
            with self.subTest(expected_rt=expected_rt, expected_static=expected_static):
                r = MOD.diagnose_serial_text(log)
                tc = r['details']['trustcache']
                self.assertEqual(tc['runtime_init_result'], expected_rt)
                self.assertEqual(tc['amfi_interface_version'], expected_ver)
                self.assertEqual(tc['static_cache_status'], expected_static)
                cp = r['details']['post_trustcache_checkpoints']['steps']['trust_cache_init']
                self.assertTrue(cp['entered'])
                self.assertFalse(cp['passed'])

    def test_static_trustcache_missing_failed_skipped_and_loaded(self):
        cases = [
            (
                'kernel_bootstrap: trust_cache_init\n'
                'no external trust caches found (segment length is zero)\n'
                'kernel_bootstrap: OSKextRemoveKextBootstrap\n',
                'missing_zero_length',
                True,
            ),
            (
                'kernel_bootstrap: trust_cache_init\n'
                'unable to find chosen/memory-map in the device tree: -1\n',
                'memory_map_missing',
                False,
            ),
            (
                'kernel_bootstrap: trust_cache_init\n'
                'attempting to load 1 external trust cache modules\n'
                'failed to load static trust cache module: 0 @kern_trustcache.c:1200\n',
                'load_failed',
                False,
            ),
            (
                'kernel_bootstrap: trust_cache_init\n'
                'Unexpected /chosen/memory-map/TrustCache property size 8 != 16 @kern_trustcache.c:1001\n',
                'load_failed',
                False,
            ),
            (
                'kernel_bootstrap: trust_cache_init\n'
                'attempting to load 1 external trust cache modules\n'
                'skipping engineering trust cache module: 0\n'
                'completed loading external trust cache modules\n'
                'kernel_bootstrap: OSKextRemoveKextBootstrap\n',
                'skipped_only',
                True,
            ),
            (
                'kernel_bootstrap: trust_cache_init\n'
                'attempting to load 1 external trust cache modules\n'
                'loaded external trust cache module: 0\n'
                'completed loading external trust cache modules\n'
                'kernel_bootstrap: OSKextRemoveKextBootstrap\n',
                'loaded',
                True,
            ),
            (
                'kernel_bootstrap: trust_cache_init\n'
                'kernel_bootstrap: OSKextRemoveKextBootstrap\n',
                'indeterminate_passed_trust_cache_init',
                True,
            ),
        ]
        for log, expected_status, expected_tc_passed in cases:
            with self.subTest(expected_status=expected_status):
                r = MOD.diagnose_serial_text(log)
                tc = r['details']['trustcache']
                self.assertEqual(tc['static_cache_status'], expected_status)
                self.assertEqual(tc['runtime_init_result'], 'passed_or_skipped_to_next_step')
                self.assertEqual(
                    r['details']['post_trustcache_checkpoints']['steps']['trust_cache_init']['passed'],
                    expected_tc_passed,
                )

    def test_post_trustcache_checkpoints_distinguish_enter_vs_pass(self):
        # Enter OSKextRemoveKextBootstrap and panic there: passed trust_cache_init only.
        log1 = (
            'kernel_bootstrap: trust_cache_init\n'
            'kernel_bootstrap: OSKextRemoveKextBootstrap\n'
            'panic(cpu 0): fault during kext bootstrap removal\n'
        )
        cp1 = MOD.diagnose_serial_text(log1)['details']['post_trustcache_checkpoints']
        self.assertEqual(cp1['highest_state'], 'OSKextRemoveKextBootstrap_entered')
        self.assertTrue(cp1['steps']['trust_cache_init']['passed'])
        self.assertTrue(cp1['steps']['OSKextRemoveKextBootstrap']['entered'])
        self.assertFalse(cp1['steps']['OSKextRemoveKextBootstrap']['passed'])
        self.assertFalse(cp1['steps']['machine_lockdown']['entered'])

        # Reach machine_lockdown and panic before PE_lockdown_iokit.
        log2 = (
            'kernel_bootstrap: trust_cache_init\n'
            'kernel_bootstrap: OSKextRemoveKextBootstrap\n'
            'lockdown_mode: lockdown mode in nvram is off\n'
            'kernel_bootstrap: machine_lockdown\n'
            'kernel_do_post - done\n'
            'panic(cpu 0): fault before PE_lockdown_iokit\n'
        )
        cp2 = MOD.diagnose_serial_text(log2)['details']['post_trustcache_checkpoints']
        self.assertEqual(cp2['highest_state'], 'machine_lockdown_entered')
        self.assertTrue(cp2['steps']['OSKextRemoveKextBootstrap']['passed'])
        self.assertTrue(cp2['steps']['machine_lockdown']['entered'])
        self.assertFalse(cp2['steps']['machine_lockdown']['passed'])
        self.assertIsNotNone(cp2['kernel_do_post_done_line'])

        # Enter PE_lockdown_iokit and stop there (panic) -> passed machine_lockdown, NOT PE_lockdown_iokit.
        log3 = (
            'kernel_bootstrap: trust_cache_init\n'
            'kernel_bootstrap: OSKextRemoveKextBootstrap\n'
            'kernel_bootstrap: machine_lockdown\n'
            'kernel_bootstrap: PE_lockdown_iokit\n'
            'panic(cpu 0): fault inside lockdown iokit\n'
        )
        cp3 = MOD.diagnose_serial_text(log3)['details']['post_trustcache_checkpoints']
        self.assertEqual(cp3['highest_state'], 'PE_lockdown_iokit_entered')
        self.assertTrue(cp3['steps']['machine_lockdown']['passed'])
        self.assertTrue(cp3['steps']['PE_lockdown_iokit']['entered'])
        self.assertFalse(cp3['steps']['PE_lockdown_iokit']['passed'])

        # Pass PE_lockdown_iokit into Waiting for root device.
        log4 = (
            'kernel_bootstrap: trust_cache_init\n'
            'kernel_bootstrap: OSKextRemoveKextBootstrap\n'
            'kernel_bootstrap: machine_lockdown\n'
            'kernel_bootstrap: PE_lockdown_iokit\n'
            'Waiting for root device\n'
        )
        cp4 = MOD.diagnose_serial_text(log4)['details']['post_trustcache_checkpoints']
        self.assertEqual(cp4['highest_state'], 'PE_lockdown_iokit_passed')
        self.assertTrue(cp4['steps']['PE_lockdown_iokit']['passed'])

        # Intervening panic prevents claiming passed even if a later string appears.
        log5 = (
            'kernel_bootstrap: trust_cache_init\n'
            'panic(cpu 0): early panic\n'
            'kernel_bootstrap: OSKextRemoveKextBootstrap\n'
        )
        cp5 = MOD.diagnose_serial_text(log5)['details']['post_trustcache_checkpoints']
        self.assertFalse(cp5['steps']['trust_cache_init']['passed'])

    def test_timer_irq_not_inferred_from_clock_init_or_ticks(self):
        log_no_irq = (
            'pe_arm_map_interrupt_controller: failed to find the interrupt-controller.\n'
            'pe_arm_init_debug: failed to find cpu-debug-interface\n'
            'kernel_bootstrap: clock_init\n'
            'FIPSPOST_KEXT [418487723] fipspost_post:141: start\n'
            'FIPSPOST_KEXT [423707546] fipspost_post:186: all tests PASSED (217 ms)\n'
        )
        it = MOD.diagnose_serial_text(log_no_irq)['details']['interrupt_and_timer']
        self.assertEqual(it['pe_arm_missing_interrupt_controller_lines'], [1])
        self.assertEqual(it['pe_arm_missing_cpu_debug_lines'], [2])
        self.assertTrue(it['clock_init_seen'])
        self.assertFalse(it['clock_init_proves_timer_irq'])
        self.assertEqual(it['fipspost_tick_samples'], [418487723, 423707546])
        self.assertFalse(it['counter_advance_proves_timer_irq'])
        self.assertFalse(it['first_timer_irq_observed'])
        self.assertFalse(it['recurring_timer_irq_observed'])

        log_first_irq = 'CAT_TIMER_IRQ cpu=0 intid=27 count=1 cntpct=123456 ctl=0x5\n'
        it2 = MOD.diagnose_serial_text(log_first_irq)['details']['interrupt_and_timer']
        self.assertTrue(it2['first_timer_irq_observed'])
        self.assertFalse(it2['recurring_timer_irq_observed'])

        log_multi_irq = (
            'CAT_TIMER_IRQ cpu=0 intid=27 count=1 cntpct=123456 ctl=0x5\n'
            'CAT_TIMER_IRQ cpu=0 intid=27 count=100 cntpct=24123456 ctl=0x5\n'
            'ArmCpu: unexpected architectural IRQ 29 @ArmCpu.cpp:500\n'
        )
        it3 = MOD.diagnose_serial_text(log_multi_irq)['details']['interrupt_and_timer']
        self.assertTrue(it3['first_timer_irq_observed'])
        self.assertTrue(it3['recurring_timer_irq_observed'])
        self.assertEqual(len(it3['armcpu_irq_errors']), 1)

    def test_timer_requires_armcpu_ppi_and_distinct_counts(self):
        log = 'CAT_TIMER_IRQ cpu=0 intid=30 count=100\n'
        report = MOD.diagnose_serial_text(log)['details']['interrupt_and_timer']
        self.assertFalse(report['first_timer_irq_observed'])
        self.assertFalse(report['recurring_timer_irq_observed'])
        log += 'CAT_TIMER_IRQ cpu=0 intid=27 count=1\n' * 2
        report = MOD.diagnose_serial_text(log)['details']['interrupt_and_timer']
        self.assertTrue(report['first_timer_irq_observed'])
        self.assertFalse(report['recurring_timer_irq_observed'])

    def test_replay_existing_real_xnu_diag_logs(self):
        r2_path = ROOT / 'logs/uart-xnu-diag-20261229-154800-036.log'
        r9_path = ROOT / 'logs/uart-xnu-diag-20261229-162035-611.log'
        if not (r2_path.is_file() and r9_path.is_file()):
            self.skipTest('local real XNU logs absent')
        r2 = MOD.diagnose_serial_file(r2_path)
        self.assertEqual(r2['matched_fault_ids'], ['F08_EARLY_PANIC'])
        self.assertEqual(r2['details']['trustcache']['runtime_init_result'], 'not_observed')
        self.assertEqual(r2['details']['post_trustcache_checkpoints']['highest_state'], 'not_reached')
        self.assertTrue(r2['details']['interrupt_and_timer']['pe_arm_missing_interrupt_controller_lines'])
        self.assertTrue(r2['details']['interrupt_and_timer']['pe_arm_missing_cpu_debug_lines'])
        self.assertFalse(r2['details']['interrupt_and_timer']['clock_init_seen'])
        self.assertFalse(r2['details']['interrupt_and_timer']['first_timer_irq_observed'])

        r9 = MOD.diagnose_serial_file(r9_path)
        self.assertEqual(r9['matched_fault_ids'], ['F08_EARLY_PANIC'])
        tc = r9['details']['trustcache']
        self.assertEqual(tc['runtime_init_result'], 'img4_interface_missing')
        self.assertIsNone(tc['amfi_interface_version'])
        self.assertEqual(tc['static_cache_status'], 'not_observed')
        cp = r9['details']['post_trustcache_checkpoints']
        self.assertEqual(cp['highest_state'], 'trust_cache_init_entered')
        self.assertTrue(cp['steps']['trust_cache_init']['entered'])
        self.assertFalse(cp['steps']['trust_cache_init']['passed'])
        for step in ('OSKextRemoveKextBootstrap', 'machine_lockdown', 'PE_lockdown_iokit'):
            self.assertFalse(cp['steps'][step]['entered'])
            self.assertFalse(cp['steps'][step]['passed'])
        it = r9['details']['interrupt_and_timer']
        self.assertTrue(it['pe_arm_missing_interrupt_controller_lines'])
        self.assertTrue(it['pe_arm_missing_cpu_debug_lines'])
        self.assertFalse(it['pe_arm_missing_timer_lines'])
        self.assertTrue(it['clock_init_seen'])
        self.assertTrue(it['fipspost_tick_samples'])
        self.assertFalse(it['first_timer_irq_observed'])
        self.assertFalse(it['recurring_timer_irq_observed'])

        r10_adt_path = ROOT / 'logs/uart-xnu-diag-20261229-172850-069.log'
        if r10_adt_path.is_file():
            r10 = MOD.diagnose_serial_file(r10_adt_path)
            self.assertIn('F08_EARLY_PANIC', r10['matched_fault_ids'])
            self.assertIn('F10_NO_ROOT_DEVICE', r10['matched_fault_ids'])
            self.assertEqual(r10['details']['trustcache']['runtime_init_result'], 'passed_or_skipped_to_next_step')
            self.assertEqual(r10['details']['trustcache']['static_cache_status'], 'missing_zero_length')
            cp10 = r10['details']['post_trustcache_checkpoints']
            self.assertEqual(cp10['highest_state'], 'PE_lockdown_iokit_passed')
            self.assertIsNotNone(cp10['kernel_do_post_done_line'])
            for step in ('trust_cache_init', 'OSKextRemoveKextBootstrap', 'machine_lockdown', 'PE_lockdown_iokit'):
                self.assertTrue(cp10['steps'][step]['entered'])
                self.assertTrue(cp10['steps'][step]['passed'])
            self.assertFalse(r10['details']['interrupt_and_timer']['first_timer_irq_observed'])
            self.assertFalse(r10['details']['root_and_userspace']['launchd_seen'])
            self.assertFalse(r10['details']['root_and_userspace']['gui_compositor_seen'])

    def test_display_userspace_and_input_stratification(self):
        log_launchd_only = (
            '[DSI0] Preparing Embedfire EBF410173V1RQ (1024x600@60Hz)\n'
            'final DSI-Link bandwidth: 344460 Kbps x 4\n'
            'DARWINBOOT: video base=0xedef0000 size=0x258000 w=1024 h=600\n'
            'BSD root: md0, major 2, minor 0\n'
            'Executing /sbin/launchd\n'
        )
        r = MOD.diagnose_serial_text(log_launchd_only)
        dg = r['details']['display_and_gop']
        self.assertTrue(dg['dsi0_panel_prepared'])
        self.assertTrue(dg['dsi_link_configured'])
        self.assertTrue(dg['gop_nonzero_base'])
        ru = r['details']['root_and_userspace']
        self.assertTrue(ru['bsd_root_seen'])
        self.assertTrue(ru['launchd_seen'])
        self.assertFalse(ru['gui_compositor_seen'])
        self.assertFalse(ru['springboard_seen'])
        self.assertTrue(r['milestones']['reached_xnu_userspace'])
        inp = r['details']['input_devices']
        self.assertFalse(inp['touch_seen'])
        self.assertFalse(inp['usb_hid_seen'])

        log_zero_gop = (
            'DARWINBOOT: video base=0x0 size=0x0\n'
            'backboardd[42]: started\n'
            'SpringBoard[55]: ready\n'
            'Goodix-TS GT911 ready\n'
            'Rk3588Xhci usb keyboard attached\n'
        )
        r2 = MOD.diagnose_serial_text(log_zero_gop)
        self.assertFalse(r2['details']['display_and_gop']['gop_nonzero_base'])
        self.assertTrue(r2['details']['root_and_userspace']['gui_compositor_seen'])
        self.assertTrue(r2['details']['root_and_userspace']['springboard_seen'])
        self.assertTrue(r2['details']['input_devices']['touch_seen'])
        self.assertTrue(r2['details']['input_devices']['usb_hid_seen'])


if __name__ == '__main__':
    unittest.main()
