"""只读探针审计/模拟与串口日志离线解析器的合成日志测试。"""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC_AUDIT = importlib.util.spec_from_file_location('audit_uefi_probe',
                                                   ROOT / 'scripts/remote/audit_uefi_probe.py')
AUDIT = importlib.util.module_from_spec(SPEC_AUDIT)
SPEC_AUDIT.loader.exec_module(AUDIT)
SPEC_LOG = importlib.util.spec_from_file_location('parse_serial_log',
                                                  ROOT / 'scripts/remote/parse_serial_log.py')
LOG = importlib.util.module_from_spec(SPEC_LOG)
SPEC_LOG.loader.exec_module(LOG)

PROBE = (ROOT / 'src/uefi_probe.c').read_text()

MEMMAP_BLOCK = '\n'.join([
    'MEMMAP: at ExitBootServices, 2 descriptors, 4096 MiB conventional, largest run 4096 MiB at 0x100000000',
    'MEMMAP:   0x40000000-0x80000000  1024 MiB  reserved',
    'MEMMAP:   0x100000000-0x200000000  4096 MiB  free',
])


class ProbeAudit(unittest.TestCase):
    def test_source_audit_passes(self):
        report = AUDIT.audit_probe(PROBE)
        self.assertTrue(report['read_only_audit_passed'], report['errors'])
        self.assertTrue(all(report['checks'].values()))
        self.assertEqual(report['mrs_count'], 2)  # two asm sites: macro + CurrentEL
        self.assertIn('ID_AA64ISAR2_EL1', report['registers_reported'])
        self.assertEqual(report['el2_registers'], ['HCR_EL2', 'SCTLR_EL2', 'TCR_EL2'])

    def test_audit_negatives(self):
        cases = [
            PROBE.replace('"mrs %0, " enc', '"msr " enc'),
            PROBE.replace('__asm__ volatile ("mrs %0, CurrentEL" : "=r"(current_el));',
                          '__asm__ volatile ("mrs %0, CurrentEL" : "=r"(current_el));\n    gBS->ExitBootServices(0, 0);'),
            PROBE.replace('return status ? status : out->output(out, text);',
                          '*out = 0;\n    return status ? status : out->output(out, text);'),
            PROBE.replace('if (((current_el >> 2) & 3ULL) == 2ULL) {', 'if (1) {')
            .replace('REPORT(HCR_EL2);', 'REPORT(HCR_EL2);\n    }\n    REPORT(TCR_EL2); {'),
            'static U64 cached = 0;\n' + PROBE,
            PROBE.replace('if (!table || !table->console_out || !table->console_out->output)',
                          'if (!table)'),
        ]
        for index, bad in enumerate(cases):
            with self.subTest(case=index):
                report = AUDIT.audit_probe(bad)
                self.assertFalse(report['read_only_audit_passed'], report['checks'])

    def test_simulation_el1_and_el2(self):
        el1 = AUDIT.simulate_output(PROBE, 4)
        self.assertFalse(el1['simulation']['el2_lines_included'])
        self.assertEqual(len(el1['simulation']['records']), 19)
        self.assertIn('CLIDR_EL1', LOG.parse_serial_text(''.join(el1['simulation']['lines']))['probe']['registers'])
        self.assertEqual(el1['simulation']['records'][1]['register'], 'MPIDR_EL1')
        self.assertFalse(el1['simulation']['hardware_executed'])
        el2 = AUDIT.simulate_output(PROBE, 8)
        self.assertTrue(el2['simulation']['el2_lines_included'])
        self.assertEqual(len(el2['simulation']['records']), 22)
        self.assertEqual([r['register'] for r in el2['simulation']['records'][-3:]],
                         ['HCR_EL2', 'SCTLR_EL2', 'TCR_EL2'])
        parsed = LOG.parse_serial_text(''.join(el2['simulation']['lines']))
        self.assertTrue(parsed['probe']['announcement'])
        self.assertEqual(parsed['probe']['registers']['CurrentEL'], 8)
        self.assertEqual(parsed['probe']['registers']['MIDR_EL1'],
                         el2['simulation']['records'][2]['value'])
        self.assertTrue(parsed['summary']['el2_registers_present'])


class SerialParser(unittest.TestCase):
    def test_wrapped_uefi_records_keep_line_numbers(self):
        handoff = ('DARWINBOOT: ARM64 va=0xFFFFFFF007004000 pa=0x41004000 '
                   'args=0x42278000 entry=0x414285B8 owned=0x80000')
        args = ('DARWINBOOT: command line: -v serial=3 debug=0x10014e '
                '-enable_kprintf_spam cpus=1 sheng-smp=0 startup')
        log = '\r\n'.join([handoff, '000', args, '_debug=1 kt_fixed_zones=120', 'panic(cpu 0)'])
        report = LOG.parse_serial_text(log)
        self.assertEqual(report['darwinboot']['handoff']['owned'], 0x80000000)
        self.assertTrue(report['darwinboot']['command_line'].endswith('startup_debug=1 kt_fixed_zones=120'))
        self.assertEqual(report['panics'][0]['line'], 5)
        other = LOG.normalize_lines('\n'.join([handoff, 'bad', args, 'MACH Reboot', 'short', '000']))
        self.assertEqual(other, [handoff, 'bad', args, 'MACH Reboot', 'short', '000'])

    def healthy_log(self):
        probe = ''.join(AUDIT.simulate_output(PROBE, 4)['simulation']['lines'])
        return (
            '\x1b[32mCatintoshProbe: BSP read-only CPU ID dump\r\n' +
            ''.join(line + '\r\n' for line in probe.splitlines()[1:]) +
            'DARWINBOOT: loader v2 installed EL1\r\n' +
            '[  12.345] DARWINBOOT: window auto 0xE0000000 (config 0x10000000, high 0x120000000..0x200000000 usable 0xE0000000)\r\n' +
            'DARWINBOOT: ARM64 va=0xfffffff007004000 pa=0x40000000 args=0x42000000 entry=0x40004000 owned=0xE0000000\r\n' +
            'DARWINBOOT: window head=0x4000000 usable=0xD8000000 excluded ranges=1 of 4\r\n' +
            'DARWINBOOT: excluded 0x100000000 + 0x20000000\r\n' +
            'DARWINBOOT: video base=0x80000000 display=1 row=4096 width=1024 height=600 depth=32\r\n' +
            'DARWINBOOT: command line: -v serial=3 debug=0x10014e\r\n' +
            'DARWINBOOT: inputs validated; exiting boot services\r\n' +
            '\fDARWINBOOT: hand-off to the kernel\r\n' +
            MEMMAP_BLOCK.replace('\n', '\r\n') + '\r\n' +
            'rootauth: skipped, the root is the owner\'s eMMC image\r\n'
        )

    def test_healthy_log(self):
        report = LOG.parse_serial_text(self.healthy_log())
        self.assertTrue(report['summary']['probe_seen'])
        self.assertEqual(report['summary']['probe_register_count'], 19)
        self.assertEqual(report['probe']['registers']['MIDR_EL1'], 0x1000000000000003)
        self.assertEqual(report['darwinboot']['loader_el'], 1)
        self.assertEqual(report['darwinboot']['window_auto']['size'], 0xE0000000)
        handoff = report['darwinboot']['handoff']
        self.assertEqual((handoff['va'], handoff['pa'], handoff['entry'], handoff['owned']),
                         (0xFFFFFFF007004000, 0x40000000, 0x40004000, 0xE0000000))
        self.assertEqual(report['darwinboot']['window_head']['excluded_ranges'], 1)
        self.assertEqual(report['darwinboot']['excluded'], [{'base': 0x100000000, 'size': 0x20000000}])
        self.assertEqual(report['darwinboot']['video']['width'], 1024)
        self.assertEqual(report['darwinboot']['command_line'], '-v serial=3 debug=0x10014e')
        self.assertTrue(report['darwinboot']['handoff_to_kernel'])
        self.assertEqual(report['memmap']['block_count'], 1)
        self.assertEqual(report['memmap']['blocks'][0]['best_start'], 0x100000000)
        self.assertEqual(report['summary']['panic_count'], 0)
        self.assertEqual(report['summary']['error_count'], 0)
        self.assertEqual(report['summary']['warning_count'], 0)
        self.assertFalse(report['summary']['el2_registers_present'])

    def test_prompt_embedded_memmap_and_old_probe(self):
        text = ('Catintosh CTR_EL0 0x84448004\r\n' +
                '    \x1b[25;:0H' + MEMMAP_BLOCK + '\r\n' +
                'Shell> \x1b[40m' + MEMMAP_BLOCK + '\r\n' +
                'or any other key to continue.' + MEMMAP_BLOCK)
        report = LOG.parse_serial_text(text)
        self.assertEqual(report['summary']['memmap_block_count'], 3)
        self.assertEqual([b['line'] for b in report['memmap']['blocks']], [2, 5, 8])
        self.assertFalse(report['warnings'])
        self.assertEqual(report['probe']['registers'], {'CTR_EL0': 0x84448004})
        bad = LOG.parse_serial_text(text + '\nShell> MEMMAP: broken\npanic(cpu 0)')
        self.assertIn('line 11', bad['memmap']['error'])
        self.assertEqual(bad['summary']['panic_count'], 1)

    def test_panic_and_refusals(self):
        text = (
            'DARWINBOOT: loader v2 installed EL1\n'
            'DARWINBOOT: boot refused: Out of Resources; firmware retained\n'
            'EBS FAIL(GetMap): status=0x8000000000000009 attempt=1 map=0x100 cap=0x10\n'
            'panic(cpu 0 caller 0xfffffff007123456): Kernel panic\n'
            'Debugger message: panic\n'
            'some trailing log\n'
        )
        report = LOG.parse_serial_text(text)
        self.assertEqual(len(report['darwinboot']['boot_refused']), 1)
        self.assertEqual(len(report['darwinboot']['ebs_fail']), 1)
        self.assertEqual(len(report['panics']), 1)
        self.assertEqual(report['panics'][0]['line'], 4)
        kinds = {e['kind'] for e in report['errors']}
        self.assertEqual(kinds, {'boot_refused', 'ebs_fail', 'panic'})
        self.assertFalse(report['darwinboot']['handoff_to_kernel'])

    def test_malformed_and_truncated_log(self):
        text = (
            'CatintoshProbe: BSP read-only CPU ID dump\n'
            'Catintosh MIDR_EL1 0x00000000412fd050\n'
            'Catintosh MIDR_EL1 0x00000000414fd0b0\n'
            'Catintosh BrokenLine 0xZZ\n'
            'Catintosh TRUNCATED 0x1234567890abcdef0\n'
            'MEMMAP: changed, 1 descriptors, 1 MiB conventional, largest run 2 MiB at 0x0\n'
            'MEMMAP:   0x1000-0x2000  0 MiB  free\n'
        )
        report = LOG.parse_serial_text(text)
        self.assertEqual(report['probe']['registers']['MIDR_EL1'], 0x414FD0B0)
        self.assertEqual(len(report['probe']['duplicate_registers']), 1)
        self.assertEqual(len(report['probe']['malformed_lines']), 2)
        self.assertIsNotNone(report['memmap']['error'])
        self.assertGreaterEqual(len(report['warnings']), 2)
        self.assertEqual(report['summary']['panic_count'], 0)

    def test_minimal_and_el2_probe(self):
        report = LOG.parse_serial_text('hello\n')
        self.assertEqual(report['summary']['probe_register_count'], 0)
        self.assertIsNone(report['darwinboot']['handoff'])
        el2_log = ''.join(AUDIT.simulate_output(PROBE, 8)['simulation']['lines'])
        report = LOG.parse_serial_text(el2_log)
        self.assertTrue(report['summary']['el2_registers_present'])
        self.assertEqual(report['probe']['registers']['HCR_EL2'], 0x2000000000000001)

    def test_cli_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'serial.log'
            out = Path(tmp) / 'serial.json'
            src.write_text(self.healthy_log())
            result = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/remote/parse_serial_log.py'),
                                     '--log', str(src), '--json-out', str(out)],
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('PARSED serial log', result.stdout)
            report = json.loads(out.read_text())
            self.assertTrue(report['darwinboot']['handoff_to_kernel'])


if __name__ == '__main__':
    unittest.main()
