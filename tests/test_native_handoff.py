"""无硬件、无上游依赖的 ADT 反例。"""
from pathlib import Path
import runpy
import struct
import unittest

ROOT = Path(__file__).resolve().parents[1]
check_nodes = runpy.run_path(str(ROOT / 'scripts/remote/check_native_handoff.py'))['check_nodes']


def fixture():
    nodes = {
        '/device-tree/chosen': {'dram-base': struct.pack('<Q', 0x200000),
                                'dram-size': struct.pack('<Q', 0xEFE00000), 'random-seed': bytes(256)},
        '/device-tree/chosen/memory-map': {'name': b'memory-map\0'},
        '/device-tree/arm-io': {'ranges': struct.pack('<QQQ', 0, 0xFE000000, 0x1000000)},
        '/device-tree/arm-io/intc': {'reg': struct.pack('<QQQQ', 0x600000, 0x10000, 0x680000, 0x100000),
                                    'compatible': b'arm,gic-v3\0',
                                    'redistributor-stride': struct.pack('<Q', 0x20000)},
        '/device-tree/psci': {'method': b'smc\0'},
    }
    for i in range(8):
        nodes[f'/device-tree/cpus/cpu{i}'] = {
            'reg': struct.pack('<I', ((i + 4) % 8) << 8),
            'device_type': b'cpu\0', 'timebase-frequency': struct.pack('<I', 24000000)}
    return nodes


class NativeHandoff(unittest.TestCase):
    def test_hardware_fields(self):
        check_nodes(fixture())
        for path, key, value in [
                ('arm-io/intc', 'redistributor-stride', struct.pack('<Q', 0x30000)),
                ('arm-io/intc', 'reg', bytes(32)), ('psci', 'method', b'hvc\0'),
                ('cpus/cpu4', 'reg', struct.pack('<I', 0x400)),
                ('cpus/cpu7', 'timebase-frequency', struct.pack('<I', 25000000))]:
            nodes = fixture()
            nodes['/device-tree/' + path][key] = value
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                check_nodes(nodes)

    def test_missing_cpu_wrong_bank_or_unmatched_sidecar(self):
        for edit in ('cpu', 'bank', 'sidecar'):
            nodes = fixture()
            if edit == 'cpu':
                del nodes['/device-tree/cpus/cpu4']
            elif edit == 'bank':
                nodes['/device-tree/chosen']['dram-size'] = struct.pack('<Q', 0x80000000)
            else:
                nodes['/device-tree/chosen/memory-map']['RAMDisk'] = bytes(16)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                check_nodes(nodes)
