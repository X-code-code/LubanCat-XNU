"""Run #13 布局试算。真实文件均为小型临时夹具，完整容量仅在内存中模拟。"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    from scripts.remote import plan_emmc_layout as layout
finally:
    sys.path.pop(0)

DISK = 62_545_461_248
SECTORS = 122_159_104
BOOT = 'BC13C2FF-59E6-4262-A352-B275FD6F7172'
LINUX = '0FC63DAF-8483-4772-8E79-3D69D8477DE4'
PRIVATE = 'masked-fixture-value'


def table():
    return {
        'label': 'gpt', 'id': PRIVATE, 'device': PRIVATE, 'serial': PRIVATE, 'unit': 'sectors',
        'firstlba': 34, 'lastlba': 122159070, 'sectorsize': 512,
        'partitions': [
            {'node': PRIVATE + 'p1', 'start': 32768, 'size': 1048576,
             'type': BOOT, 'name': PRIVATE, 'uuid': PRIVATE},
            {'node': PRIVATE + 'p2', 'start': 1081344, 'size': 121077727,
             'type': LINUX.lower(), 'name': PRIVATE, 'uuid': PRIVATE},
        ],
    }


def read_json(data, size=DISK):
    return layout.sfdisk_table(io.BytesIO(data), size)


def encoded(t):
    return json.dumps({'partitiontable': t}).encode()


class Arithmetic(unittest.TestCase):
    def test_original(self):
        r = layout.plan(table())
        self.assertEqual((r['disk_bytes'], r['total_lbas'], r['sector_bytes']), (DISK, SECTORS, 512))
        self.assertEqual((r['first_usable_lba'], r['last_usable_lba']), (34, 122159070))
        self.assertEqual(r['current']['allocatable_sectors'], 0)
        self.assertEqual(r['protected_prefix']['bytes'], 16 << 20)
        self.assertEqual(r['current']['p2']['sectors'], 121077727)

    def test_tail_alignment_and_backup(self):
        r = layout.plan(table())
        sim = r['simulation']
        self.assertEqual(sim['userdata'], {'first_lba': 96991232, 'last_lba': 122157055,
                                           'sectors': 25165824, 'bytes': 12 << 30})
        self.assertEqual(sim['tail_padding_sectors'], 2015)
        self.assertEqual(r['backup_gpt']['sectors'], 33)
        self.assertEqual(r['backup_gpt']['first_lba'], sim['userdata']['last_lba'] + 2016)
        self.assertEqual(r['backup_gpt']['last_lba'], SECTORS - 1)

    def test_release_includes_padding(self):
        r = layout.plan(table())
        sim = r['simulation']
        self.assertEqual(sim['p1'], r['current']['p1'])
        self.assertEqual(sim['p2_max'], {'first_lba': 1081344, 'last_lba': 96991231,
                                         'sectors': 95909888, 'bytes': 49105862656})
        self.assertEqual(sim['p2_release_sectors'], 25167839)
        self.assertEqual(sim['p2_release_bytes'], 12885933568)
        self.assertEqual(sim['p2_release_bytes'] + sim['p2_max']['bytes'], r['current']['p2']['bytes'])

    def test_budget(self):
        self.assertEqual(layout.plan(table())['budget_mib'],
                         {'shngroot': 8948, 'gap': 64, 'data_header': 1, 'data': 2048,
                          'required': 11061, 'remaining': 1227})
        self.assertEqual(layout.plan(table(), userdata_mib=11061)['budget_mib']['remaining'], 0)
        with self.assertRaises(layout.LayoutError):
            layout.plan(table(), userdata_mib=11060)

    def test_no_space_for_p2(self):
        with self.assertRaises(layout.LayoutError):
            layout.plan(table(), userdata_mib=59119)

    def test_shrink_unverified_until_offline(self):
        r = layout.plan(table())
        self.assertTrue(r['ext4']['offline_shrink_before_gpt'])
        self.assertIsNone(r['ext4']['min_plus_margin_fits'])
        self.assertFalse(r['ext4']['verified'])
        self.assertEqual(r['ext4']['min_plus_margin_limit_mib'], 46831)

    def test_ext4_boundary_is_not_write_permission(self):
        for minimum, expected in [(45807, True), (45808, False)]:
            with self.subTest(minimum=minimum):
                r = layout.plan(table(), ext4_min_mib=minimum, margin_mib=1024)
                self.assertIs(r['ext4']['min_plus_margin_fits'], expected)
                self.assertFalse(r['ext4']['verified'])
                self.assertTrue(r['read_only'] and r['simulation_only'])
                self.assertFalse(r['write_permitted'])
                self.assertEqual(r['write_commands'], [])

    def test_incomplete_or_invalid_estimate(self):
        for opts in ({'margin_mib': 1}, {'ext4_min_mib': 1},
                     {'ext4_min_mib': 1, 'margin_mib': 0}, {'ext4_min_mib': True, 'margin_mib': 1}):
            with self.subTest(opts=opts), self.assertRaises(layout.LayoutError):
                layout.plan(table(), **opts)

    def test_simulation_does_not_change_source(self):
        t = table()
        r = layout.plan(t, ext4_min_mib=46831, margin_mib=1)
        self.assertEqual(t, table())
        self.assertIn('整盘冷备', r['fallback'])
        self.assertIn('不能仅回退 GPT', r['fallback'])
        self.assertIn('停止', layout.summary(r))


class TableValidation(unittest.TestCase):
    def test_independent_capacity_required(self):
        for size in (None, DISK - 512, DISK + 1, 64 << 30, str(DISK), float(DISK), True):
            with self.subTest(size=size), self.assertRaises(layout.LayoutError):
                read_json(encoded(table()), size)

    def test_conflicting_capacity(self):
        for field in ('disk_bytes', 'total_lbas', 'sectors'):
            with self.subTest(field=field), self.assertRaises(layout.LayoutError):
                read_json(encoded({**table(), field: 1}))

    def test_sector_size_and_bounds(self):
        for key, value in [('sectorsize', 4096), ('firstlba', 33), ('lastlba', 122159071),
                           ('firstlba', True), ('lastlba', None)]:
            with self.subTest(key=key), self.assertRaises(layout.LayoutError):
                layout.plan({**table(), key: value})

    def test_invalid_table_format(self):
        for bad in (b'[]', b'{', b'{}', b'{"partitiontable":null}', b'{"x":1,"x":2}',
                    b'{"x":NaN}', b' ' * (layout.MAX_JSON + 1),
                    encoded({**table(), 'label': 'dos'}), encoded({**table(), 'unit': 'bytes'})):
            with self.assertRaises(layout.LayoutError):
                read_json(bad)

    def test_partition_count_and_order(self):
        entries = table()['partitions']
        for parts in (None, {}, [None, None], [], entries[:1], entries + entries, entries[::-1]):
            with self.assertRaises(layout.LayoutError):
                layout.plan({**table(), 'partitions': parts})

    def test_partition_overlap_out_of_bounds(self):
        for index, field, value in [(0, 'start', 33), (0, 'size', 1048577), (1, 'start', 1081343),
                                    (1, 'size', 121077728)]:
            t = table()
            t['partitions'][index][field] = value
            with self.subTest(index=index, field=field), self.assertRaisesRegex(layout.LayoutError, '重叠'):
                layout.plan(t)

    def test_unexpected_gap_and_shift(self):
        for index, field, value in [(0, 'start', 32767), (0, 'size', 1048575), (1, 'size', 121077726)]:
            t = table()
            t['partitions'][index][field] = value
            with self.assertRaisesRegex(layout.LayoutError, '原布局'):
                layout.plan(t)

    def test_wrong_type_or_name_or_slot(self):
        for index, field, value in [(0, 'type', 'C12A7328-F81F-11D2-BA4B-00A0C93EC93B'),
                                    (1, 'type', BOOT), (1, 'type', None), (1, 'name', 'USERDATA'),
                                    (0, 'node', 'p11'), (1, 'node', 'p3')]:
            t = table()
            t['partitions'][index][field] = value
            with self.subTest(index=index, field=field), self.assertRaises(layout.LayoutError):
                layout.plan(t)

    def test_invalid_numbers(self):
        for bad in (0, -1, False, True, 32768.0, '32768', None, [], 1 << 64):
            t = table()
            t['partitions'][0]['start'] = bad
            with self.subTest(bad=bad), self.assertRaises(layout.LayoutError):
                layout.plan(t)
            with self.assertRaises(layout.LayoutError):
                layout.plan(table(), userdata_mib=bad)


class VirtualDisk:
    """仅存储保护 MBR、两个 GPT 表头和两份条目数组，不分配盘身。"""

    size = DISK

    def __init__(self, overlap=False, second_slot=1):
        mbr = bytearray(512)
        mbr[510:] = b'\x55\xaa'
        mbr[450] = 0xee
        struct.pack_into('<II', mbr, 454, 1, SECTORS - 1)
        entries = bytearray(128 * 128)
        for slot, item in zip((0, second_slot), table()['partitions']):
            start = item['start']
            if slot and overlap:
                start -= 1
            struct.pack_into('<16s16sQQ', entries, slot * 128, UUID(item['type']).bytes_le,
                             bytes([slot + 1]) * 16, start, start + item['size'] - 1)
            name = PRIVATE.encode('utf-16-le')
            entries[slot * 128 + 56:slot * 128 + 56 + len(name)] = name

        def header(current, other, array_lba):
            data = bytearray(512)
            struct.pack_into('<8sIIIIQQQQ16sQIII', data, 0, b'EFI PART', 0x10000, 92, 0, 0,
                             current, other, 34, SECTORS - 34, b'x' * 16, array_lba, 128, 128, zlib.crc32(entries))
            struct.pack_into('<I', data, 16, zlib.crc32(data[:92]))
            return data

        self.blocks = {0: mbr, 1: header(1, SECTORS - 1, 2), 2: entries,
                       SECTORS - 33: entries.copy(), SECTORS - 1: header(SECTORS - 1, 1, SECTORS - 33)}
        self.reads = []

    def read_at(self, offset, length):
        self.reads.append((offset, length))
        block = self.blocks[offset // 512]
        if offset % 512 or length != len(block):
            raise AssertionError('非预期的镜像读取范围')
        return bytes(block)


class ImageValidation(unittest.TestCase):
    def test_both_gpts_read(self):
        disk = VirtualDisk()
        r = layout.plan(layout.image_table(disk))
        self.assertEqual(sum(n for _, n in disk.reads), 67 * 512)
        self.assertEqual(r['simulation']['userdata']['first_lba'], 96991232)

    def test_bad_primary_and_backup_crc(self):
        for lba in (1, 2, SECTORS - 33, SECTORS - 1):
            disk = VirtualDisk()
            disk.blocks[lba][16] ^= 1
            with self.subTest(lba=lba), self.assertRaisesRegex(layout.LayoutError, 'CRC32'):
                layout.image_table(disk)

    def test_bad_mbr_and_wrong_gpt_slot(self):
        bad = VirtualDisk()
        bad.blocks[0][510] = 0
        for disk in (bad, VirtualDisk(second_slot=2)):
            with self.assertRaises(layout.LayoutError):
                layout.image_table(disk)

    def test_gpt_errors_do_not_disclose_names(self):
        with self.assertRaises(layout.LayoutError) as caught:
            layout.image_table(VirtualDisk(overlap=True))
        self.assertNotIn(PRIVATE, str(caught.exception))


class FileAndCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / PRIVATE
        self.data = encoded(table())
        self.path.write_bytes(self.data)
        self.args = ['--sfdisk-json', str(self.path), '--disk-bytes', str(DISK)]

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = layout.main(args)
        for secret in (PRIVATE, str(self.path.parent), BOOT.lower(), LINUX.lower()):
            self.assertNotIn(secret.lower(), (out.getvalue() + err.getvalue()).lower())
        self.assertEqual(self.path.read_bytes(), self.data)
        return code, out.getvalue(), err.getvalue()

    def test_cli_json_and_summary(self):
        code, out, err = self.cli(*self.args, '--json')
        self.assertEqual((code, err), (0, ''))
        r = json.loads(out)
        self.assertIsNone(r['primary_and_backup_gpt_verified'])
        code, out, _ = self.cli(*self.args)
        self.assertEqual(code, 0)
        self.assertIn('96991232', out)
        self.assertIn('禁止写盘', out)

    def test_image_cli_without_large_files(self):
        with patch.object(layout, 'Image', return_value=VirtualDisk()):
            code, out, err = self.cli('--image', str(self.path), '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(json.loads(out)['primary_and_backup_gpt_verified'])

    def test_cli_exit_codes(self):
        code, out, _ = self.cli(*self.args, '--ext4-min-mib', '46831', '--margin-mib', '1', '--json')
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)['ext4']['min_plus_margin_fits'])
        for args in (self.args[:2], ['--image', str(self.path)], ['--image', str(self.path) + '.missing'],
                     [*self.args, '--margin-mib', '0']):
            code, out, err = self.cli(*args)
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err)

    def test_real_cli_argument_errors_redacted(self):
        result = subprocess.run([sys.executable, '-B', '-X', 'utf8', layout.__file__, *self.args,
                                 '--' + PRIVATE], capture_output=True, encoding='utf-8')
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(PRIVATE, result.stderr + result.stdout)

    def test_device_names_rejected_before_stat(self):
        with patch.object(Path, 'lstat', side_effect=AssertionError('禁止查询设备路径')):
            for raw in ('-', '/dev/test', r'\\.\PhysicalDrive0', r'\\?\GLOBALROOT\fake',
                        r'\\.\pipe\fake', r'\??\fake', '//host/share/test', 'NUL', 'COM1.txt',
                        'CONOUT$', 'file:stream'):
                with self.subTest(raw=raw), self.assertRaises(layout.LayoutError):
                    layout.inspect_file(raw, image=True)

    def test_special_files_rejected_before_open(self):
        with patch.object(os, 'open', side_effect=AssertionError('禁止打开特殊文件')):
            for kind in (stat.S_IFBLK, stat.S_IFCHR, stat.S_IFIFO, stat.S_IFLNK, stat.S_IFSOCK, stat.S_IFDIR):
                info = os.stat_result((kind,) + (0,) * 9)
                with patch.object(Path, 'lstat', return_value=info), self.assertRaises(layout.LayoutError):
                    layout.inspect_file('mock.img', image=True)


if __name__ == '__main__':
    unittest.main()
