"""离线测试诊断载荷打包与独立回读校验（不依赖上游树或开发板）。"""
import importlib.util
import os
from pathlib import Path
import struct
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    'build_diag_payload', ROOT / 'scripts/remote/build_diag_payload.py'
)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def make_synthetic_kernel(va_base: int = 0xFFFFFFF007004000, subtype: int = 0, exec_prot: int = 5) -> bytes:
    seg = struct.pack('<II16sQQQQiiII', 0x19, 72, b'__TEXT', va_base, 0x4000, 0, 0x4000, exec_prot, exec_prot, 0, 0)
    thread = bytearray(288)
    struct.pack_into('<4I', thread, 0, 5, 288, 6, 68)
    struct.pack_into('<Q', thread, 272, va_base + 0x1000)
    blob = bytearray(0x4000)
    struct.pack_into('<8I', blob, 0, 0xFEEDFACF, 0x0100000C, subtype, 2, 2, 360, 0, 0)
    blob[32:392] = seg + thread
    marker = b'kprintf initialized\0Serial mode specified: %08X\0Darwin Kernel Version 23.6.0\0'
    blob[0x1200:0x1200 + len(marker)] = marker
    return bytes(blob)


def encode_adt_node(props: list[tuple[str, bytes]], children: list[bytes] = ()) -> bytes:
    out = bytearray(struct.pack('<II', len(props), len(children)))
    for key, val in props:
        out += key.encode('ascii').ljust(32, b'\0')
        out += struct.pack('<I', len(val))
        out += val
        pad = (-len(val)) & 3
        if pad:
            out += bytes(pad)
    for child in children:
        out += child
    return bytes(out)


def make_synthetic_adt(
    dram_base: int = 0x200000,
    dram_size: int = 0xEFE00000,
    owned_size: int = 0x80000000,
    seed: bytes | None = None,
    extra_chosen: tuple[tuple[str, bytes], ...] = (),
    extra_memmap: tuple[tuple[str, bytes], ...] = (),
    extra_defaults: tuple[tuple[str, bytes], ...] = (),
    root_model: bytes | None = None,
    psci_method: bytes = b'smc\0',
    stride: int = 0x20000,
    tb_hz: int = 24000000,
    cpu_order: list[int] | None = None,
) -> bytes:
    if seed is None:
        seed = os.urandom(256)
    if cpu_order is None:
        cpu_order = [0x400, 0x500, 0x600, 0x700, 0x000, 0x100, 0x200, 0x300]
    memmap = encode_adt_node([('name', b'memory-map\0'), *extra_memmap])
    chosen = encode_adt_node(
        [
            ('name', b'chosen\0'),
            ('dram-base', struct.pack('<Q', dram_base)),
            ('dram-size', struct.pack('<Q', dram_size)),
            ('random-seed', seed),
            ('darwinboot-memory-size', struct.pack('<Q', owned_size)),
            *extra_chosen,
        ],
        [memmap],
    )
    cpu_nodes = [
        encode_adt_node([
            ('name', f'cpu{i}\0'.encode()),
            ('reg', struct.pack('<I', mpidr)),
            ('device_type', b'cpu\0'),
            ('timebase-frequency', struct.pack('<I', tb_hz)),
        ])
        for i, mpidr in enumerate(cpu_order)
    ]
    cpus = encode_adt_node([('name', b'cpus\0')], cpu_nodes)
    psci = encode_adt_node([('name', b'psci\0'), ('method', psci_method)])
    intc = encode_adt_node([
        ('name', b'intc\0'),
        ('compatible', b'arm,gic-v3\0'),
        ('reg', struct.pack('<QQQQ', 0x600000, 0x10000, 0x680000, 0x100000)),
        ('redistributor-stride', struct.pack('<Q', stride)),
    ])
    uart = encode_adt_node([
        ('name', b'uart16550\0'),
        ('reg', struct.pack('<QQ', 0xB50000, 0x100)),
        ('reg-shift', struct.pack('<I', 2)),
        ('reg-io-width', struct.pack('<I', 4)),
    ])
    arm_io = encode_adt_node(
        [('name', b'arm-io\0'), ('ranges', struct.pack('<QQQ', 0, 0xFE000000, 0x1000000))],
        [intc, uart],
    )
    defaults = encode_adt_node([
        ('name', b'defaults\0'),
        ('sleep-disabled', struct.pack('<I', 1)),
        ('vmm-present', struct.pack('<I', 1)),
        *extra_defaults,
    ])
    options = encode_adt_node([('name', b'options\0')])
    product = encode_adt_node([('name', b'product\0'), ('model', b'embedfire,rk3588s-lubancat-4\0')])
    root_props = [('name', b'device-tree\0')]
    if root_model is not None:
        root_props.append(('model', root_model))
    return encode_adt_node(
        root_props,
        [chosen, cpus, psci, arm_io, defaults, options, product],
    )


class DiagPayloadTests(unittest.TestCase):
    def test_board_draft_remains_safe(self):
        cfg = MOD.validate_board_draft()
        self.assertTrue(cfg['board']['example'])
        self.assertEqual(cfg['payload']['dram_size'], '0x0')
        self.assertNotIn('userdata', cfg)

    def test_cmdline_rules(self):
        args = MOD.validate_cmdline(MOD.DEFAULT_CMDLINE)
        self.assertIn('cpus=1', args)
        self.assertIn('sheng-smp=0', args)
        for bad in (
            '-v serial=3 debug=0x10014e -enable_kprintf_spam sheng-smp=0',  # missing cpus=1
            '-v serial=3 debug=0x10014e -enable_kprintf_spam cpus=1 sheng-smp=1',  # smp enabled
            '-v serial=3 debug=0x10014e -enable_kprintf_spam cpus=1 sheng-smp=0 cpumask=31',  # both
            '-v serial=3 debug=0x100146 -enable_kprintf_spam cpus=1 sheng-smp=0',  # missing DB_KPRT
            '-v serial=0 debug=0x10014e -enable_kprintf_spam cpus=1 sheng-smp=0',  # missing serial bit
            '-v serial=3 debug=0x10014e cpus=1 sheng-smp=0',  # missing spam switch
        ):
            with self.subTest(bad=bad), self.assertRaises((MOD.PayloadError, ValueError)):
                MOD.validate_cmdline(bad)

    def test_macho_parser_and_negatives(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok = Path(tmp) / 'ok.macho'
            ok.write_bytes(make_synthetic_kernel())
            info = MOD.parse_macho_arm64(ok)
            self.assertEqual(info['va_base_hex'], '0xfffffff007004000')
            self.assertEqual(info['block32m_offset_hex'], '0x1004000')
            self.assertTrue(info['markers']['kprintf_initialized'])
            self.assertFalse(info['markers']['source_corecrypto14_bootstrap'])
            bad_exec = Path(tmp) / 'noexec.macho'
            bad_exec.write_bytes(make_synthetic_kernel(exec_prot=3))
            with self.assertRaises(MOD.PayloadError):
                MOD.parse_macho_arm64(bad_exec)

    def test_full_payload_readback_verify_and_negatives(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / 'payload-esp'
            (pdir / 'EFI/UniXNU/Payloads').mkdir(parents=True)
            (pdir / MOD.PAYLOAD_REL_KERNEL).write_bytes(make_synthetic_kernel())
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(make_synthetic_adt())
            (pdir / MOD.PAYLOAD_REL_TOML).write_text(
                MOD.render_unixnu_toml(MOD.DEFAULT_CMDLINE), encoding='utf-8', newline='\n'
            )
            MOD.write_sha256sums(pdir)
            report = MOD.verify_payload_dir(pdir, expected_cmdline=MOD.DEFAULT_CMDLINE)
            self.assertTrue(report['verified'])
            self.assertTrue(report['adt']['random_seed_value_omitted'])
            self.assertEqual(report['adt']['cpu_count'], 8)
            self.assertEqual(report['sha256sums']['verified_count'], 3)

            # Mutate ADT with forbidden sidecar placeholder and check rejection.
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                make_synthetic_adt(extra_memmap=(('RAMDisk', bytes(16)),))
            )
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

            # Mutate ADT with excluded table and zero seed.
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                make_synthetic_adt(extra_chosen=(('darwinboot-memory-excluded', bytes(32)),))
            )
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(make_synthetic_adt(seed=bytes(256)))
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

            # Restore good ADT, then inject unexpected extra file into Payloads/.
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(make_synthetic_adt())
            extra = pdir / 'EFI/UniXNU/Payloads/kernel.macho.trustcache'
            extra.write_bytes(b'dummy')
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)
            extra.unlink()

            # Check TOML negative: auto-boot timeout >= 0, shutdown action, or dtb property.
            bad_toml = MOD.render_unixnu_toml(MOD.DEFAULT_CMDLINE).replace('timeout = -1', 'timeout = 3')
            (pdir / MOD.PAYLOAD_REL_TOML).write_text(bad_toml, encoding='utf-8', newline='\n')
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

            bad_toml2 = MOD.render_unixnu_toml(MOD.DEFAULT_CMDLINE).replace(
                'path = "Payloads/kernel.macho"', 'path = "Payloads/kernel.macho"\ndtb = "foo.dtb"'
            )
            (pdir / MOD.PAYLOAD_REL_TOML).write_text(bad_toml2, encoding='utf-8', newline='\n')
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

    def test_trustcache_sidecar_and_placeholder_consistency(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / 'payload-esp'
            (pdir / 'EFI/UniXNU/Payloads').mkdir(parents=True)
            (pdir / MOD.PAYLOAD_REL_KERNEL).write_bytes(make_synthetic_kernel())
            (pdir / MOD.PAYLOAD_REL_TOML).write_text(
                MOD.render_unixnu_toml(MOD.DEFAULT_CMDLINE), encoding='utf-8', newline='\n'
            )
            tc_path = pdir / MOD.PAYLOAD_REL_TRUSTCACHE

            # 1. Absent sidecar + absent placeholder -> valid.
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(make_synthetic_adt())
            MOD.write_sha256sums(pdir)
            ok_absent = MOD.verify_payload_dir(pdir, expected_cmdline=MOD.DEFAULT_CMDLINE)
            self.assertFalse(ok_absent['trustcache']['present'])
            self.assertFalse(ok_absent['trustcache']['adt_placeholder_present'])
            self.assertIsNone(ok_absent['trustcache']['adt_placeholder_valid'])

            # 2. Absent sidecar + present placeholder -> rejected.
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                make_synthetic_adt(extra_memmap=(('TrustCache', bytes(16)),))
            )
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

            # 3. Present sidecar + absent placeholder -> rejected.
            tc_path.write_bytes(b'TC-DATA-01234567')
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(make_synthetic_adt())
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

            # 4. Present sidecar + wrong placeholder length / non-zero bytes -> rejected.
            for bad_prop in (bytes(8), bytes(24), b'\x01' + bytes(15)):
                (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                    make_synthetic_adt(extra_memmap=(('TrustCache', bad_prop),))
                )
                MOD.write_sha256sums(pdir)
                with self.subTest(bad_len=len(bad_prop), bad_first=bad_prop[0]), \
                        self.assertRaises(MOD.PayloadError):
                    MOD.verify_payload_dir(pdir)

            # 5. Valid 16-byte zero placeholder + empty or oversized sidecar -> rejected.
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                make_synthetic_adt(extra_memmap=(('TrustCache', bytes(16)),))
            )
            for bad_size in (0, MOD.TRUSTCACHE_LIMIT + 1):
                tc_path.write_bytes(bytes(bad_size))
                MOD.write_sha256sums(pdir)
                with self.subTest(bad_tc_size=bad_size), self.assertRaises(MOD.PayloadError):
                    MOD.verify_payload_dir(pdir)

            # 6. Present valid sidecar + 16-byte zero placeholder + complete SHA256SUMS -> valid.
            tc_path.write_bytes(b'TC-SYNTHETIC-PAYLOAD')
            MOD.write_sha256sums(pdir)
            ok_present = MOD.verify_payload_dir(pdir, expected_cmdline=MOD.DEFAULT_CMDLINE)
            self.assertTrue(ok_present['trustcache']['present'])
            self.assertTrue(ok_present['trustcache']['adt_placeholder_present'])
            self.assertTrue(ok_present['trustcache']['adt_placeholder_valid'])
            self.assertTrue(ok_present['trustcache']['consistent'])
            self.assertEqual(ok_present['trustcache']['bytes'], 20)
            self.assertEqual(ok_present['sha256sums']['verified_count'], 4)

            # 7. Missing TrustCache entry from SHA256SUMS -> rejected.
            sums = pdir / 'SHA256SUMS'
            kept = [ln for ln in sums.read_text(encoding='utf-8').splitlines() if 'trustcache' not in ln]
            sums.write_text('\n'.join(kept) + '\n', encoding='utf-8')
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

    def test_darwinboot_trustcache_slot_validation(self):
        vspec = importlib.util.spec_from_file_location(
            'verify_darwinboot_payload', ROOT / 'scripts/remote/verify_darwinboot_payload.py'
        )
        vmod = importlib.util.module_from_spec(vspec)
        vspec.loader.exec_module(vmod)
        # Unused slot (size == 0).
        r0 = vmod.validate_trustcache_layout(0x41004000, 0x4227C000, 12844, 0x42280000, 0, 0x127C000)
        self.assertFalse(r0['present'])
        # Valid non-empty slot after aligned tree end and inside pa + used.
        r1 = vmod.validate_trustcache_layout(0x41004000, 0x4227C000, 12844, 0x42280000, 0x2000, 0x1280000)
        self.assertTrue(r1['present'])
        self.assertEqual(r1['trustcache_pa'], '0x42280000')
        # Negatives: zero PA, misaligned, overlap with tree, overflow past used.
        for tc_pa, tc_size, used in (
            (0, 0x1000, 0x1280000),
            (0x42281000, 0x1000, 0x1280000),
            (0x4227C000, 0x1000, 0x1280000),
            (0x42280000, 0x8000, 0x1280000),
        ):
            with self.subTest(tc_pa=hex(tc_pa), tc_size=tc_size, used=hex(used)), \
                    self.assertRaises(ValueError):
                vmod.validate_trustcache_layout(0x41004000, 0x4227C000, 12844, tc_pa, tc_size, used)

    def test_os_adt_required_fields_verification(self):
        good_chosen = (
            ('osenvironment', b'main\0'),
            ('crypto-hash-method', b'sha2-384\0'),
            ('certificate-production-status', struct.pack('<I', 0)),
            ('effective-production-status-ap', struct.pack('<I', 0)),
            ('certificate-security-mode', struct.pack('<I', 1)),
            ('effective-security-mode-sep', struct.pack('<I', 1)),
            ('amfi-only-platform-code', struct.pack('<I', 1)),
        )
        good_defaults = (('kern.maxvnodes', struct.pack('<I', 66560)),)
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / 'payload-esp'
            (pdir / 'EFI/UniXNU/Payloads').mkdir(parents=True)
            (pdir / MOD.PAYLOAD_REL_KERNEL).write_bytes(make_synthetic_kernel())
            (pdir / MOD.PAYLOAD_REL_TOML).write_text(
                MOD.render_unixnu_toml(MOD.DEFAULT_CMDLINE), encoding='utf-8', newline='\n'
            )
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                make_synthetic_adt(
                    extra_chosen=good_chosen,
                    extra_defaults=good_defaults,
                    root_model=b'iPad7,1\0',
                )
            )
            MOD.write_sha256sums(pdir)
            ok = MOD.verify_payload_dir(pdir, expected_cmdline=MOD.DEFAULT_CMDLINE, require_os_adt=True)
            self.assertEqual(ok['adt']['crypto_hash_method'], 'sha2-384')
            self.assertEqual(ok['adt']['osenvironment'], 'main')
            self.assertEqual(ok['adt']['amfi_only_platform_code'], 1)
            self.assertEqual(ok['adt']['root_model'], 'iPad7,1')
            self.assertTrue(ok['adt']['os_adt_verified'])

            # Missing crypto-hash-method / amfi-only-platform-code rejected under require_os_adt=True.
            for drop_key in ('crypto-hash-method', 'amfi-only-platform-code', 'osenvironment'):
                bad_chosen = tuple(item for item in good_chosen if item[0] != drop_key)
                (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                    make_synthetic_adt(
                        extra_chosen=bad_chosen,
                        extra_defaults=good_defaults,
                        root_model=b'iPad7,1\0',
                    )
                )
                MOD.write_sha256sums(pdir)
                with self.subTest(dropped=drop_key), self.assertRaises(MOD.PayloadError):
                    MOD.verify_payload_dir(pdir, expected_cmdline=MOD.DEFAULT_CMDLINE, require_os_adt=True)

    def test_ramdisk_and_packed_ramdisk_consistency(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / 'payload-esp'
            (pdir / 'EFI/UniXNU/Payloads').mkdir(parents=True)
            (pdir / MOD.PAYLOAD_REL_KERNEL).write_bytes(make_synthetic_kernel())
            rd_path = pdir / MOD.PAYLOAD_REL_RAMDISK
            tc_path = pdir / MOD.PAYLOAD_REL_TRUSTCACHE

            # 1. initrd present in TOML without file -> rejected.
            (pdir / MOD.PAYLOAD_REL_TOML).write_text(
                MOD.render_unixnu_toml(MOD.DEFAULT_CMDLINE, initrd='Payloads/scratch-data.img'),
                encoding='utf-8', newline='\n',
            )
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(make_synthetic_adt())
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

            # 2. RAMDisk file + initrd + TrustCache + both 16-byte zero placeholders -> valid.
            rd_path.write_bytes(b'RD-DATA-' * 64)
            tc_path.write_bytes(b'TC-DATA-' * 8)
            for key in ('RAMDisk', 'PackedRAMDisk'):
                (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                    make_synthetic_adt(extra_memmap=((key, bytes(16)), ('TrustCache', bytes(16))))
                )
                MOD.write_sha256sums(pdir)
                rep = MOD.verify_payload_dir(pdir, expected_cmdline=MOD.DEFAULT_CMDLINE)
                self.assertTrue(rep['ramdisk']['present'])
                self.assertEqual(rep['ramdisk']['adt_placeholder_key'], key)
                self.assertTrue(rep['ramdisk']['adt_placeholder_valid'])
                self.assertTrue(rep['trustcache']['present'])
                self.assertEqual(rep['sha256sums']['verified_count'], 5)

            # 3. Both RAMDisk and PackedRAMDisk simultaneously -> rejected.
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                make_synthetic_adt(extra_memmap=(('RAMDisk', bytes(16)), ('PackedRAMDisk', bytes(16)), ('TrustCache', bytes(16))))
            )
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

            # 4. Non-zero RAMDisk placeholder -> rejected.
            (pdir / MOD.PAYLOAD_REL_ADT).write_bytes(
                make_synthetic_adt(extra_memmap=(('RAMDisk', b'\x02' + bytes(15)), ('TrustCache', bytes(16))))
            )
            MOD.write_sha256sums(pdir)
            with self.assertRaises(MOD.PayloadError):
                MOD.verify_payload_dir(pdir)

    def test_darwinboot_ramdisk_slot_validation(self):
        vspec = importlib.util.spec_from_file_location(
            'verify_darwinboot_payload_rd', ROOT / 'scripts/remote/verify_darwinboot_payload.py'
        )
        vmod = importlib.util.module_from_spec(vspec)
        vspec.loader.exec_module(vmod)
        ok = vmod.validate_ramdisk_layout(0x41004000, 0x4227C000, 13696, 0x42280000, 0x10000, 0x42290000, 0x4000, 0x1290000)
        self.assertTrue(ok['present'])
        self.assertEqual(ok['ramdisk_pa'], '0x42280000')
        # Overlap with TrustCache or beyond TopOfKernelData rejected.
        for rd_pa, rd_sz, tc_pa, tc_sz, used in (
            (0x42280000, 0x14000, 0x42290000, 0x4000, 0x12A0000),
            (0x42280000, 0x20000, 0x42290000, 0x4000, 0x1290000),
            (0x42281000, 0x10000, 0x42290000, 0x4000, 0x12A0000),
        ):
            with self.subTest(rd_pa=hex(rd_pa), rd_sz=hex(rd_sz)), self.assertRaises(ValueError):
                vmod.validate_ramdisk_layout(0x41004000, 0x4227C000, 13696, rd_pa, rd_sz, tc_pa, tc_sz, used)


if __name__ == '__main__':
    unittest.main()
