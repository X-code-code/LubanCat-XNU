"""显示/GPU/USB/网络源码配置与 DTS 差异对比的离线测试。"""
import importlib.util
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAT_ROOT = Path(os.environ.get('CAT_ROOT', str(Path.home() / 'workspace/LubanCat-XNU')))
SPEC = importlib.util.spec_from_file_location('compare_board_features',
                                              ROOT / 'scripts/remote/compare_board_features.py')
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def fdt_node(name, props, children=()):
    return {'name': name, 'props': props, 'children': list(children)}


def build_fdt(children):
    strings = bytearray()
    offsets = {}

    def string_offset(name):
        if name not in offsets:
            offsets[name] = len(strings)
            strings.extend(name.encode() + b'\0')
        return offsets[name]

    body = bytearray()

    def pad():
        body.extend(bytes(-len(body) % 4))

    def emit(node):
        body.extend(struct.pack('>I', 1))  # BEGIN_NODE
        body.extend(node['name'].encode() + b'\0')
        pad()
        for key, value in node['props'].items():
            raw = value.encode() + b'\0' if isinstance(value, str) else value
            body.extend(struct.pack('>III', 3, len(raw), string_offset(key)))
            body.extend(raw)
            pad()
        for child in node['children']:
            emit(child)
        body.extend(struct.pack('>I', 2))  # END_NODE

    emit(fdt_node('', {'compatible': 'rockchip,rk3588'}, children))
    body.extend(struct.pack('>I', 9))
    header_size = 40
    rsvmap = bytes(16)
    off_struct = header_size + len(rsvmap)
    off_strings = off_struct + len(body)
    total = off_strings + len(strings)
    header = struct.pack('>IIIIIIIIII', 0xD00DFEED, total, off_struct, off_strings,
                         header_size, 17, 16, 0, len(strings), len(body))
    return header + rsvmap + bytes(body) + bytes(strings)


class FdtParser(unittest.TestCase):
    def test_parse_and_classify(self):
        blob = build_fdt([
            fdt_node('soc', {}, [
                fdt_node('uplink000', {'compatible': 'rockchip,rk3588-dwc3', 'status': 'okay'}),
                fdt_node('vop@fdd90000', {'compatible': 'rockchip,rk3588-vop', 'status': 'disabled'}),
                fdt_node('hdmi@fde80000', {'compatible': 'rockchip,rk3588-dw-hdmi', 'status': 'disabled'}),
                fdt_node('gpu@fb000000', {'compatible': 'rockchip,rk3588-mali', 'status': 'disabled'}),
                fdt_node('gmac@fe1b0000', {'compatible': 'rockchip,rk3588-gmac'}),
                fdt_node('wlan', {'compatible': 'brcm,bcm4329-fmac', 'status': 'okay'}),
            ]),
        ])
        root = MOD.parse_fdt(blob)
        self.assertEqual(root['path'], '/')
        paths = [node['path'] for node in MOD.walk_nodes(root)]
        self.assertIn('/soc/gpu@fb000000', paths)
        features = MOD.summarize_fdt(blob)
        self.assertEqual([n['path'] for n in features['display']['disabled']],
                         ['/soc/hdmi@fde80000', '/soc/vop@fdd90000'])
        self.assertEqual(features['display']['enabled'], [])
        self.assertEqual([n['path'] for n in features['gpu']['disabled']], ['/soc/gpu@fb000000'])
        self.assertEqual([n['path'] for n in features['network']['enabled']],
                         ['/soc/gmac@fe1b0000', '/soc/wlan'])
        self.assertEqual(len(features['usb']['enabled']), 1)

    def test_parser_negatives(self):
        valid = build_fdt([fdt_node('soc', {}, [fdt_node('gpu@1', {'status': 'disabled'})])])
        cases = [
            b'not a dtb',
            valid[:10] + b'\xff' * 10,
            valid[:36] + struct.pack('>I', len(valid) + 100),
            valid[:-8],
            valid[:56] + struct.pack('>I', 0x99) + valid[60:],
        ]
        for index, bad in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(MOD.FeatureDiffError):
                MOD.parse_fdt(bad)


class BoardConfig(unittest.TestCase):
    def test_config_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            board = Path(tmp)
            (board / 'configs').mkdir()
            (board / 'board.toml').write_text('''
schema_version = 2
[board]
name = "demo"
example = true
[kernel]
defconfig = "demo_defconfig"
archives = ["build-demo-display.py", "build-mali-firmware.py", "build-rk3588-xhci.py", "build-demo-wifinet.py"]
[payload]
dram_size = "0x0"
kernel_args = ["mali=8", "rk3588-vop-direct=1", "opi5-usb=5", "opi5-eth=1"]
[components]
include = ["GopFramebuffer"]
''')
            (board / 'configs/demo_defconfig').write_text(
                'CONFIG_XNU_NATIVE_LEGACY_DISPLAY=y\n'
                'CONFIG_XNU_NATIVE_MOBILE_DISPLAY=n\n'
                'CONFIG_XNU_EXTRA_LD_ARCHIVES="-Wl,-force_load,{tree}/build/mali/libMali.a '
                '-Wl,-force_load,{tree}/build/demo-usb/libDemoUsb.a {tree}/build/demo-eth/libDemoEth.a"\n')
            (board / 'configs/demo_display_defconfig').write_text(
                'CONFIG_XNU_NATIVE_LEGACY_DISPLAY=y\n')
            report = MOD.summarize_board_config(board)
            self.assertTrue(report['example'])
            self.assertEqual(report['archive_features']['display'], ['build-demo-display.py'])
            self.assertEqual(report['archive_features']['gpu'], ['build-mali-firmware.py'])
            self.assertEqual(report['archive_features']['usb'], ['build-rk3588-xhci.py'])
            self.assertEqual(report['archive_features']['network'], ['build-demo-wifinet.py'])
            self.assertEqual(report['arg_features']['gpu'], ['mali=8'])
            self.assertIn('opi5-eth=1', report['arg_features']['network'])
            self.assertEqual(sorted(report['display_enabled_configs']),
                             ['demo_defconfig', 'demo_display_defconfig'])
            self.assertEqual(sorted(report['default_config']['extra_archive_libs']),
                             ['libDemoEth.a', 'libDemoUsb.a', 'libMali.a'])
            self.assertTrue(report['display_enabled_in_any_defconfig'])

    def test_lubancat_config_has_no_enabled_features(self):
        board = ROOT / 'board/lubancat4'
        before = (board / 'board.toml').read_bytes()
        report = MOD.summarize_board_config(board)
        self.assertEqual(report['name'], 'lubancat4')
        self.assertTrue(report['example'])
        for category in MOD.CATEGORIES:
            self.assertEqual(report['archive_features'][category], [])
            self.assertEqual(report['arg_features'][category], [])
        self.assertFalse(report['display_enabled_in_any_defconfig'])
        self.assertEqual(report['default_config']['legacy_display'], False)
        self.assertEqual(report['default_config']['mobile_display'], False)
        self.assertEqual(report['default_config']['extra_archive_libs'], ['libLinkStubs.a'])
        self.assertFalse(report['has_userdata'])
        self.assertEqual(report['dram_size'], '0x0')
        self.assertEqual((board / 'board.toml').read_bytes(), before)
        parsed = tomllib.loads(before.decode())
        self.assertIn('GopFramebuffer', parsed['components']['include'])

    @unittest.skipUnless(shutil.which('dtc'), 'dtc not available')
    def test_lubancat_dts_features_disabled(self):
        board = ROOT / 'board/lubancat4'
        soc_dts = CAT_ROOT / 'third_party/UniXNU-rk3588-common/dts'
        report = MOD.summarize_board('lubancat4', board, soc_dts if soc_dts.is_dir() else None)
        self.assertNotIn('error', report['dts'], report['dts'])
        counts = report['dts']['counts']
        for category in MOD.CATEGORIES:
            self.assertEqual(counts[category]['enabled'], 0, category)
        self.assertGreaterEqual(counts['gpu']['disabled'], 1)
        self.assertGreaterEqual(counts['display']['disabled'], 2)
        self.assertEqual(counts['usb']['disabled'], 0)
        self.assertEqual(counts['network']['disabled'], 0)

    @unittest.skipUnless(shutil.which('dtc') and (CAT_ROOT / 'third_party/UniXNU-orangepi5').is_dir(),
                         'reference board DTS/dtc not available')
    def test_reference_dts_compiles_and_differs(self):
        report = MOD.summarize_board(
            'orangepi5', CAT_ROOT / 'third_party/UniXNU-orangepi5',
            CAT_ROOT / 'third_party/UniXNU-rk3588-common/dts')
        self.assertNotIn('error', report['dts'], report['dts'])
        self.assertEqual(report['dts']['counts']['gpu']['disabled'], 1)
        self.assertGreaterEqual(len(report['config']['archive_features']['gpu']), 1)


if __name__ == '__main__':
    unittest.main()
