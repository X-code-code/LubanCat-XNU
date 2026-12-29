"""第 9 轮 source 内核、TrustCache 审计、早期启动参数与看门狗模型回归测试。"""
import hashlib
import hmac
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts' / 'remote'))
import audit_early_boot  # noqa: E402
import audit_image4_amfi_trustcache as trust_audit  # noqa: E402
import audit_version_governance as governance  # noqa: E402
import verify_xnu_source_kernel as vsk  # noqa: E402
import watchdog_model as wdt  # noqa: E402


def make_macho_fixture(text_bytes=b'\xaa' * 64, hmac_value=None, weak=True):
    """Build a minimal arm64 MH_EXECUTE with __fips_hmacs and __text for parser tests."""
    base = 0xFFFFFFF007004000
    text_addr = base + 0x1000
    if hmac_value is None:
        hmac_value = hmac.digest(b'\0', text_bytes, 'sha256')
    # Layout: header+load commands < 0x400; __TEXT file range [0,0x1000); __TEXT_EXEC [0x1000,0x2000).
    segments_size = 72 + 80  # one section per segment
    unixthread_size = 16 + 34 * 8
    symtab_size = 24
    ncmds = 4
    sizeofcmds = segments_size * 2 + unixthread_size + symtab_size
    assert 32 + sizeofcmds < 0x400
    data = bytearray(0x2000)
    struct.pack_into('<8I', data, 0, vsk.MH_MAGIC_64, vsk.CPU_TYPE_ARM64, 0, vsk.MH_EXECUTE,
                     ncmds, sizeofcmds, vsk.MH_NOUNDEFS | vsk.MH_PIE, 0)
    offset = 32

    def add_segment(name, vmaddr, fileoff, filesize, sectname, section_addr, section_size,
                    section_offset, align=0):
        nonlocal offset
        struct.pack_into('<II16s4Q4I', data, offset, vsk.LC_SEGMENT_64, segments_size,
                         name, vmaddr, 0x1000, fileoff, filesize, 1, 1, 1, 0)
        section_field = offset + 72
        struct.pack_into('<16s16sQQIIIIIIII', data, section_field, sectname, name,
                         section_addr, section_size, section_offset, align, 0, 0, 0, 0, 0, 0)
        offset += segments_size

    add_segment(b'__TEXT', base, 0, 0x1000, b'__fips_hmacs', base + 0x400, 32, 0x400)
    add_segment(b'__TEXT_EXEC', text_addr, 0x1000, 0x1000, b'__text', text_addr,
                len(text_bytes), 0x1000, align=12)
    # LC_UNIXTHREAD arm64: x0..x28, fp, lr, sp, pc, cpsr (+ pad) => 34 words.
    struct.pack_into('<IIII', data, offset, vsk.LC_UNIXTHREAD, unixthread_size, 6, 68)
    regs = [0] * 34
    regs[32] = text_addr
    struct.pack_into('<34Q', data, offset + 16, *regs)
    offset += unixthread_size
    # LC_SYMTAB points just after reserved payload area.
    symoff = 0x800
    straw = bytearray(b'\0')
    entries = []

    def add_symbol(name, value, desc):
        string_index = len(straw)
        straw.extend(name.encode() + b'\0')
        entries.append(struct.pack('<IBBHQ', string_index, 0x0F, 1, desc, value))

    add_symbol('__start', text_addr, 0)
    add_symbol('_native_emmc_root_trusted', text_addr + 0x10,
               vsk.N_WEAK_DEF if weak else 0)
    stroff = symoff + 16 * len(entries)
    struct.pack_into('<II4I', data, offset, vsk.LC_SYMTAB, symtab_size,
                     symoff, len(entries), stroff, len(straw))
    for index, entry in enumerate(entries):
        data[symoff + index * 16:symoff + (index + 1) * 16] = entry
    data[stroff:stroff + len(straw)] = straw
    data[0x400:0x420] = hmac_value
    data[0x1000:0x1000 + len(text_bytes)] = text_bytes
    return bytes(data)


class MachOKernelVerification(unittest.TestCase):
    def test_hmac_matches_and_detects_tamper(self):
        good = make_macho_fixture()
        macho = vsk.parse_macho(good)
        post = vsk.verify_post_seal(good, macho)
        self.assertTrue(post['hmac_matches'])
        self.assertTrue(post['header_relative_mapping'])
        self.assertEqual(post['text_file_offset'], '0x1000')
        self.assertEqual(post['text_align'], 4096)
        tampered_hmac = bytearray(good)
        tampered_hmac[0x400] ^= 1
        result = vsk.verify_post_seal(bytes(tampered_hmac), vsk.parse_macho(bytes(tampered_hmac)))
        self.assertFalse(result['hmac_matches'])
        tampered_text = bytearray(good)
        tampered_text[0x1000] ^= 1
        result = vsk.verify_post_seal(bytes(tampered_text), vsk.parse_macho(bytes(tampered_text)))
        self.assertFalse(result['hmac_matches'])

    def test_symbols_entry_and_weak_flag(self):
        data = make_macho_fixture()
        macho = vsk.parse_macho(data)
        symbols = vsk.macho_symbols(data, macho)
        self.assertEqual(macho['entry_pc'], symbols['__start']['value'])
        self.assertTrue(symbols['_native_emmc_root_trusted']['desc'] & vsk.N_WEAK_DEF)
        strong = make_macho_fixture(weak=False)
        strong_symbols = vsk.macho_symbols(strong, vsk.parse_macho(strong))
        self.assertFalse(strong_symbols['_native_emmc_root_trusted']['desc'] & vsk.N_WEAK_DEF)

    def test_compile_flag_normalization(self):
        arguments = ['clang', '-D', 'XNU_SOURCE_CORECRYPTO14=1', '-U', 'XNU_NATIVE_AES',
                     '-DXNU_NATIVE_PAN=1']
        normalized = vsk.normalize_flags(arguments)
        self.assertIn('-DXNU_SOURCE_CORECRYPTO14=1', normalized)
        self.assertIn('-UXNU_NATIVE_AES', normalized)
        self.assertTrue(vsk.has_define(normalized, 'XNU_SOURCE_CORECRYPTO14=1'))
        self.assertFalse(vsk.has_define(normalized, 'XNU_NATIVE_AES=1'))
        self.assertTrue(vsk.has_undef(normalized, 'XNU_NATIVE_AES'))
        self.assertFalse(vsk.has_undef(normalized, 'XNU_SOURCE_CORECRYPTO14'))


class TrustCacheAudit(unittest.TestCase):
    def test_source_guard_and_missing_callers(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'osfmk/kern').mkdir(parents=True)
            (work / 'bsd/kern').mkdir(parents=True)
            (work / 'libkern/img4').mkdir(parents=True)
            (work / 'libkern/amfi').mkdir(parents=True)
            (work / 'osfmk/kern/startup.c').write_text(
                '#if !defined(BCM2837) || (defined(XNU_NATIVE_TRUST_CACHE) && XNU_NATIVE_TRUST_CACHE)\n'
                '\ttrust_cache_runtime_init();\n\tload_static_trust_cache();\n#endif\n')
            (work / 'bsd/kern/kern_trustcache.c').write_text(
                'void\ntrust_cache_runtime_init(void)\n{\n'
                '\tif (img4if == NULL) {\n\t\tpanic("image4 interface not available");\n\t}\n'
                '\tif (amfi == NULL) {\n\t\tpanic("amfi interface not available");\n\t} else if '
                '(amfi->TrustCache.version < 2) {\n'
                '\t\tpanic("amfi interface is stale: %u", amfi->TrustCache.version);\n\t}\n'
                '\ttrustCacheInitializeRuntime(trust_cache_rt, trust_cache_mut_rt, false, false, false, '
                'IMG4_RUNTIME_DEFAULT);\n}\n'
                'void\nload_static_trust_cache(void)\n{\n'
                '\tif (amfi->TrustCache.version < 1) { return; }\n'
                '\tprintf("unable to find chosen/memory-map in the device tree: %d\\n", 0);\n'
                '\tprintf("no external trust caches found (segment length is zero)\\n");\n\treturn;\n}\n')
            (work / 'libkern/img4/interface.c').write_text(
                'void img4_interface_register(const img4_interface_t *i4) { '
                'if (img4if) panic("img4 interface already set"); img4if = i4; }\n')
            (work / 'libkern/amfi/amfi.c').write_text(
                'void amfi_interface_register(const amfi_t *mfi) { '
                'if (amfi) panic("AppleMobileFileIntegrity interface already set"); amfi = mfi; }\n')
            source = trust_audit.audit_source(work)
            self.assertTrue(source['startup_guard_and_sequence_ok'])
            self.assertTrue(source['default_runtime_has_all_guards'])
            self.assertTrue(source['source_has_no_registration_call_site'])
            self.assertTrue(source['register_definitions']['img4_interface_register_defines_pointer'])
            # Adding a real call site must be reported, not silently accepted.
            (work / 'bsd/kern/caller.c').write_text(
                'void register_all(void)\n{\n    img4_interface_register(&provider);\n}\n')
            source_with_caller = trust_audit.audit_source(work)
            self.assertFalse(source_with_caller['source_has_no_registration_call_site'])
            self.assertEqual(len(source_with_caller['source_registration_call_sites']), 1)


class EarlyBootAudit(unittest.TestCase):
    def test_recommended_args_decode(self):
        decoded = audit_early_boot.decode_boot_args(
            audit_early_boot.RECOMMENDED_ARGS,
            audit_early_boot.SERIAL_BITS_DEFAULT,
            audit_early_boot.DEBUG_BITS_DEFAULT)
        self.assertTrue(decoded['send_to_uart_possible'])
        self.assertTrue(decoded['recommended_ok'])
        self.assertTrue(decoded['parsed']['debug']['db_kprt'])
        self.assertFalse(decoded['parsed']['debug']['db_halt'])
        self.assertEqual(decoded['parsed']['serial']['value'], 3)
        self.assertTrue(decoded['parsed']['serial']['output_enabled'])
        self.assertTrue(decoded['parsed']['serial']['input_enabled'])
        self.assertTrue(decoded['parsed']['startup_debug']['verbose'])
        self.assertEqual(decoded['parsed']['cpus']['value'], 1)
        self.assertEqual(decoded['parsed']['sheng-smp']['value'], 0)
        self.assertFalse(decoded['parsed']['-v']['resolved_in_this_audit'])
        self.assertEqual({item['bit'] for item in decoded['parsed']['debug']['unknown_or_obsolete_bits']},
                         {'0x2', '0x100'})

    def test_halt_or_missing_spam_rejected(self):
        decoded = audit_early_boot.decode_boot_args(
            ['serial=3', 'debug=0x1', '-enable_kprintf_spam'],
            audit_early_boot.SERIAL_BITS_DEFAULT,
            audit_early_boot.DEBUG_BITS_DEFAULT)
        self.assertFalse(decoded['send_to_uart_possible'])
        self.assertFalse(decoded['recommended_ok'])
        self.assertFalse(decoded['parsed']['debug']['db_kprt'])
        self.assertTrue(decoded['parsed']['debug']['db_halt'])
        no_spam = audit_early_boot.decode_boot_args(
            ['serial=3', 'debug=0x8'], audit_early_boot.SERIAL_BITS_DEFAULT,
            audit_early_boot.DEBUG_BITS_DEFAULT)
        self.assertFalse(no_spam['send_to_uart_possible'])
        both = audit_early_boot.decode_boot_args(
            audit_early_boot.RECOMMENDED_ARGS + ['cpumask=0x1'],
            audit_early_boot.SERIAL_BITS_DEFAULT, audit_early_boot.DEBUG_BITS_DEFAULT)
        self.assertTrue(both['parsed']['cpus']['cpumask_present'])
        self.assertTrue(any('cpumask' in note for note in both['notes']))


class WatchdogModel(unittest.TestCase):
    def test_window_and_uefi_handoff(self):
        window = wdt.window_seconds(wdt.DEFAULT_RATE_HZ)
        self.assertAlmostEqual(window, 0x7FFFFFFF / 24_000_700, places=9)
        self.assertEqual(wdt.uefi_driver_window_integer(wdt.DEFAULT_RATE_HZ), 89)
        no_keeper = wdt.simulate_no_keeper_after_ebs()
        self.assertTrue(no_keeper['expired'])
        self.assertAlmostEqual(no_keeper['seconds_after_ebs'], window, places=6)

    def test_bounded_keeper(self):
        keeper = wdt.simulate_bounded_keeper(duration_s=300.0)
        self.assertTrue(keeper['safe_during_feed'])
        self.assertFalse(keeper['expired_during_feed_window'])
        self.assertTrue(keeper['bounded_reset_after_stop'])
        self.assertAlmostEqual(keeper['max_kick_gap_seconds'], 5.0)
        self.assertGreaterEqual(keeper['kicks_sent'], 59)
        late = wdt.simulate_bounded_keeper(start_delay_s=wdt.window_seconds(wdt.DEFAULT_RATE_HZ) + 1.0)
        self.assertTrue(late['expired_before_first_kick'])
        self.assertFalse(late['safe_during_feed'])
        missed = wdt.simulate_bounded_keeper(period_s=wdt.window_seconds(wdt.DEFAULT_RATE_HZ) + 1.0,
                                             duration_s=400.0)
        self.assertTrue(missed['expired_during_feed_window'])

    def test_watchdog_cannot_be_disarmed(self):
        watchdog = wdt.DesignWareWatchdog().arm()
        watchdog.kick()
        self.assertTrue(watchdog.enabled)
        with self.assertRaises(ValueError):
            watchdog.arm()

    def test_source_audit_clock_only_crr_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            launcher = root / 'launcher.S'
            launcher.write_text('movz x1, #0xfeaf, lsl #16\nstr wzr, [x1, #0x00]\n'
                                'mov w2, #0xf\nstr w2, [x1, #0x04]\n'
                                'mov w2, #0x76\nstr w2, [x1, #0x0c]\n'
                                'mov w2, #0x9\nstr w2, [x1, #0x00]\n')
            driver = root / 'wdt.c'
            driver.write_text('#define WDT_BASE      0xFEAF0000ULL\n'
                              '#define WDT_CR_ARM    0x09\n#define WDT_TORR_MAX  0x0F\n'
                              '#define WDT_KICK      0x76\n#define WDT_COUNTS    0x7FFFFFFFULL\n'
                              '#define KICK_PERIOD_100NS  (5ULL * 10 * 1000 * 1000)\n'
                              '#define SAMPLE_US          10000\n'
                              'ExitBootServicesNotify: gBS->SetTimer (mKickEvent, TimerCancel, 0); Kick ();\n'
                              'MeasureWindow: WDT_COUNTS / Rate; kicked every 5 s until ExitBootServices\n')
            emmc = root / 'emmc.cpp'
            emmc.write_text('constexpr uint64_t kWdtPhys = 0xFEAF0000ull;\n'
                            'constexpr uint32_t kWdtFeedMs = 5000;\n'
                            'constexpr uint32_t kWdtRestart = 0x76;\n'
                            'regs[kWdtCrr / 4] = kWdtRestart;\n'
                            'regs[kWdtCr / 4]; regs[kWdtTorr / 4]; regs[kWdtCcvr / 4]; regs[kWdtStat / 4];\n'
                            'const uint64_t end = nowUs() + static_cast<uint64_t>(seconds) * 1000000ull;\n'
                            'while (nowUs() < end) {}\n'
                            'bool NativeEmmc::start(IOService *provider) {\n'
                            '  if (uint32_t kick = bootArg("wdt-kick", 0)) {\n'
                            '    kernel_thread_start(wdtKicker, nullptr, &thread);\n  }\n}\n')
            audit = wdt.audit_source_files(launcher, driver, emmc)
            self.assertTrue(all(audit['checks'].values()), audit)


class VersionGovernance(unittest.TestCase):
    def test_catalog_mismatch_detection(self):
        manifest = {'A': {'repository': 'x', 'revision': '1'},
                    'B': {'repository': 'y', 'revision': '2'}}
        catalog = {'A': '1', 'B': '9', 'C': '3'}
        self.assertEqual(governance.catalog_mismatches(manifest, catalog), ['B'])
        self.assertEqual(governance.SOURCE_MODE_FLAGS['XNU_NATIVE_AES'], '0')
        self.assertEqual(governance.SOURCE_MODE_FLAGS['XNU_CRYPTO_BOOTSTRAP'], 'source')


class BuildScriptContract(unittest.TestCase):
    def test_source_build_script_contract(self):
        script = (ROOT / 'scripts/remote/build-xnu-source-kernel.sh').read_text()
        for required in (
            'XNU_CRYPTO_BOOTSTRAP=source', 'XNU_SOURCE_CORECRYPTO14=1', 'XNU_NATIVE_AES=0',
            'XNU_ARMCPU=1', 'XNU_ARM_DT_PLATFORM=1', 'XNU_SOURCE_PTHREAD=1',
            'XNU_SOURCE_MOCKFS=1', 'XNU_NATIVE_ARCH_TIMER=1', 'XNU_NATIVE_PAN=1',
            'XNU_TRUST_CACHE_RUNTIME=1', 'KERNEL_BUILD_DATE', 'MAKEFLAGS=',
            'XCRUN=', 'HOST_CODESIGN=', 'HOST_OS_VERSION=23.6.0', 'PLUTIL=',
            'build-link-stubs.py', 'build-mockfs-fixture.py', 'build-corecrypto-14.py --namespace',
            'apply-armcpu-patches.py', 'verify_xnu_source_kernel.py'):
            with self.subTest(required=required):
                self.assertIn(required, script)
        for forbidden in ('sudo ', 'curl ', 'wget ', 'git clone', 'pip install'):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, script)
        self.assertIn('--jobs must be between 1 and 8', script)
        self.assertIn('refusing to clean outside tree', script)
        self.assertIn('Source kernel POST integrity field populated', script)


if __name__ == '__main__':
    unittest.main()
