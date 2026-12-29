"""U-Boot 2017.09 非持久化诊断启动脚本生成器与静态/CRC 校验测试。"""
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    'uboot_diag_script', ROOT / 'scripts/remote/uboot_diag_script.py'
)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class UbootDiagScriptTests(unittest.TestCase):
    def test_generate_and_verify_both_table_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = MOD.render_diag_script()
            for table_end in (0, 0xFFFFFFFF):
                scr = Path(tmp) / f'boot-{table_end:x}.scr'
                scr.write_bytes(MOD.pack_legacy_script(text, table_end=table_end))
                report = MOD.verify_legacy_script_file(scr, expected_table_end=table_end)
                self.assertTrue(report['static_checks']['no_write_commands'])
                self.assertTrue(report['static_checks']['no_hardcoded_fdt_blob'])
                self.assertTrue(report['static_checks']['validates_fdt_header'])
                self.assertTrue(report['static_checks']['stops_on_missing_fdt'])

    def test_reject_corrupt_crc(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = MOD.render_diag_script()
            blob = bytearray(MOD.pack_legacy_script(text, table_end=0))
            blob[-10] ^= 0x01
            scr = Path(tmp) / 'bad.scr'
            scr.write_bytes(blob)
            with self.assertRaises(MOD.ScriptError):
                MOD.verify_legacy_script_file(scr, expected_table_end=0)

    def test_reject_forbidden_commands_and_hardcoded_fdt(self):
        base = MOD.render_diag_script()
        for bad in (
            base + '\nsaveenv\n',
            base + '\nfatwrite mmc 0:1 0x0a000000 foo 0x100\n',
            base + '\nmmc write 0x0a000000 0x4000 1\n',
            base + '\nbooti 0x0a000000 - 0xeb9f9978\n',
            base.replace('fdt addr "${cat_fdt_use}"', 'true'),
        ):
            with self.subTest(bad=bad.splitlines()[-1]), self.assertRaises(MOD.ScriptError):
                MOD.verify_script_text(bad)


if __name__ == '__main__':
    unittest.main()
