"""只读 eMMC GPT 分区与 SHNGROOT 窗口模型回归测试。"""
import hashlib
import importlib.util
import json
import struct
import subprocess
import sys
import tempfile
import tomllib
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('emmc_gpt_model', ROOT / 'scripts/remote/emmc_gpt_model.py')
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

SECTOR = MOD.SECTOR


def guid_bytes(prefix):
    return bytes((prefix + i) & 0xFF for i in range(16))


def entry(slot, name, first, last, ptype=0x11):
    raw = bytearray(128)
    raw[:16] = guid_bytes(ptype + slot)
    raw[16:32] = guid_bytes(0x80 + slot)
    struct.pack_into('<QQQ', raw, 32, first, last, 0x8000000000000001)
    encoded = name.encode('utf-16-le')
    raw[56:56 + len(encoded)] = encoded
    return bytes(raw)


def header(lba, backup_lba, entries_lba, entries_crc, disk_bytes, total_lbas, **mutate):
    first_usable = 34
    last_usable = total_lbas - 34
    blob = bytearray(SECTOR)
    blob[:8] = b'EFI PART'
    struct.pack_into('<III', blob, 8, 0x00010000, 92, 0)
    struct.pack_into('<QQQQ', blob, 24, lba, backup_lba, first_usable, last_usable)
    blob[56:72] = guid_bytes(0x40)
    struct.pack_into('<QII', blob, 72, entries_lba, 128, 128)
    struct.pack_into('<I', blob, 88, entries_crc)
    if mutate.get('no_signature'):
        blob[:8] = b'BAD PART'
    if mutate.get('bad_revision'):
        struct.pack_into('<I', blob, 8, 0x00020000)
    if mutate.get('entries_lba') is not None:
        struct.pack_into('<Q', blob, 72, mutate['entries_lba'])
    if mutate.get('entry_size') is not None:
        struct.pack_into('<I', blob, 84, mutate['entry_size'])
    if mutate.get('entry_count') is not None:
        struct.pack_into('<I', blob, 80, mutate['entry_count'])
    struct.pack_into('<I', blob, 16, zlib.crc32(blob[:92]) & 0xFFFFFFFF)
    if mutate.get('bad_header_crc'):
        struct.pack_into('<I', blob, 16, struct.unpack_from('<I', blob, 16)[0] ^ 0x12345678)
    return bytes(blob)


def make_gpt_image(partitions=None, total_lbas=200, *, mutate_primary=None, mutate_backup=None,
                   backup_entries_override=None, mbr_sig=True, mbr_type=0xEE):
    if partitions is None:
        partitions = [('Ubuntu root', 40, 90), ('EFI System', 120, 140)]
    total_bytes = total_lbas * SECTOR
    image = bytearray(total_bytes)
    mbr = bytearray(SECTOR)
    mbr[510:512] = b'\x55\xaa' if mbr_sig else b'\0\0'
    struct.pack_into('<B', mbr, 446 + 4, mbr_type)
    struct.pack_into('<II', mbr, 446 + 8, 1, min(total_lbas - 1, 0xFFFFFFFF))
    image[:SECTOR] = mbr
    entries = bytearray(128 * 128)
    for slot, (name, first, last) in enumerate(partitions):
        entries[slot * 128:(slot + 1) * 128] = entry(slot, name, first, last)
    entries_crc = zlib.crc32(entries) & 0xFFFFFFFF
    primary_entries_lba = 2
    backup_entries_lba = total_lbas - 33
    backup_header_lba = total_lbas - 1
    image[primary_entries_lba * SECTOR:primary_entries_lba * SECTOR + len(entries)] = entries
    backup_bytes = entries if backup_entries_override is None else backup_entries_override
    image[backup_entries_lba * SECTOR:backup_entries_lba * SECTOR + len(backup_bytes)] = backup_bytes
    mutate_primary = mutate_primary or {}
    mutate_backup = mutate_backup or {}
    image[SECTOR:2 * SECTOR] = header(1, backup_header_lba, mutate_primary.get('entries_lba', primary_entries_lba),
                                      entries_crc, total_bytes, total_lbas, **{k: v for k, v in mutate_primary.items() if k != 'entries_lba'})
    image[backup_header_lba * SECTOR:(backup_header_lba + 1) * SECTOR] = header(
        backup_header_lba, 1, mutate_backup.get('entries_lba', backup_entries_lba),
        entries_crc, total_bytes, total_lbas,
        **{k: v for k, v in mutate_backup.items() if k != 'entries_lba'})
    return bytes(image), entries_crc


def make_manifest(windows=None, *, image_bytes=0x10000, partition_bytes=0x20000, digest_ok=True,
                  magic=MOD.ROOT_MAGIC, version=1, flags_override=None, block_override=None):
    page = bytearray(MOD.ROOT_BYTES)
    page[:8] = magic
    struct.pack_into('<IIQ', page, 8, version, len(windows), image_bytes)
    for index, (name, offset, size) in enumerate(windows):
        base = 24 + 128 * index
        encoded = name.encode('ascii')
        page[base:base + len(encoded)] = encoded
        struct.pack_into('<QQ', page, base + 32, offset, size)
        struct.pack_into('<II', page, base + 48, 512 if block_override is None else block_override,
                         1 if flags_override is None else flags_override)
        page[base + 56:base + 88] = bytes([index + 1]) * 32
    digest = hashlib.sha256(page[:MOD.ROOT_DIGEST_OFFSET]).digest()
    if not digest_ok:
        digest = bytes([digest[0] ^ 1]) + digest[1:]
    page[MOD.ROOT_DIGEST_OFFSET:MOD.ROOT_BYTES] = digest
    return bytes(page)


class GptModel(unittest.TestCase):
    def test_valid_gpt(self):
        blob, _ = make_gpt_image()
        report = MOD.parse_gpt_bytes(blob)
        self.assertTrue(report['read_only'])
        self.assertEqual(report['write_commands'], [])
        self.assertEqual(report['total_lbas'], 200)
        self.assertEqual([p['name'] for p in report['partitions']], ['Ubuntu root', 'EFI System'])
        self.assertEqual(report['partitions'][0]['bytes'], 51 * SECTOR)
        self.assertEqual(len(report['gaps']), 3)
        self.assertEqual(report['gaps'][0], {'first_lba': 34, 'last_lba': 39, 'bytes': 6 * SECTOR})
        self.assertEqual(report['header']['disk_guid'], report['backup_header']['disk_guid'])

    def test_gpt_negatives(self):
        cases = []
        cases.append(make_gpt_image(mbr_sig=False)[0])
        cases.append(make_gpt_image(mbr_type=0x07)[0])
        cases.append(make_gpt_image(mutate_primary={'bad_header_crc': True})[0])
        cases.append(make_gpt_image(mutate_backup={'bad_header_crc': True})[0])
        cases.append(make_gpt_image(mutate_primary={'no_signature': True})[0])
        cases.append(make_gpt_image(mutate_primary={'bad_revision': True})[0])
        cases.append(make_gpt_image(mutate_primary={'entries_lba': 3})[0])  # CRC read from wrong place
        cases.append(make_gpt_image(mutate_primary={'entry_size': 64})[0])
        cases.append(make_gpt_image(mutate_primary={'entry_count': 0})[0])
        cases.append(make_gpt_image(total_lbas=40)[0])
        cases.append(make_gpt_image([('A', 40, 80), ('B', 70, 100)])[0])  # overlap
        cases.append(make_gpt_image([('A', 20, 80)])[0])  # before first usable
        cases.append(make_gpt_image([('A', 40, 190)])[0])  # past last usable
        blob, crc = make_gpt_image()
        bad_entries = bytearray(128 * 128)
        bad_entries[:128] = entry(0, 'Changed', 40, 90)
        cases.append(make_gpt_image(backup_entries_override=bytes(bad_entries))[0])
        for index, bad in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(MOD.StorageError):
                MOD.parse_gpt_bytes(bad)

    def test_protective_mbr_and_alignment(self):
        blob, _ = make_gpt_image()
        with self.assertRaisesRegex(MOD.StorageError, 'image size'):
            MOD.parse_gpt_bytes(blob + b'!')
        for offset, value in [(446 + 8, 0), (446 + 12, 198), (462 + 4, 0x83)]:
            bad = bytearray(blob)
            bad[offset] = value
            with self.subTest(offset=offset), self.assertRaisesRegex(MOD.StorageError, 'MBR'):
                MOD.parse_gpt_bytes(bad)

    def test_metadata_in_usable_space_with_valid_crc(self):
        for which, start in [('primary', 4), ('backup', 150)]:
            blob, _ = make_gpt_image(**{'mutate_' + which: {'entries_lba': start}})
            # Keep both array CRCs valid even though the target overlaps usable LBAs.
            bad = bytearray(blob)
            bad[start * SECTOR:(start + 32) * SECTOR] = blob[2 * SECTOR:34 * SECTOR]
            with self.subTest(which=which), self.assertRaisesRegex(MOD.StorageError, which + ' GPT array'):
                MOD.parse_gpt_bytes(bad)

    def test_reject_oversized_array_before_read(self):
        blob, _ = make_gpt_image(mutate_primary={'entry_count': 0xFFFFFFFF})
        with self.assertRaisesRegex(MOD.StorageError, 'entry count'):
            MOD.parse_gpt_bytes(blob)

    def test_capacity_model(self):
        cap = MOD.capacity_report(62_545_461_248)
        self.assertEqual(cap['total_lbas'], 122_159_104)
        self.assertEqual(cap['first_usable_lba'], 34)
        self.assertEqual(cap['last_usable_lba'], 122_159_070)
        self.assertEqual(cap['usable_bytes'], (122_159_070 - 34 + 1) * 512)
        self.assertEqual(cap['write_commands'], [])
        for bad in [(0, 512), (62_545_461_249, 512), (4096, 4096), (1024, 512)]:
            with self.subTest(args=bad), self.assertRaises(MOD.StorageError):
                MOD.capacity_report(*bad)

    def test_read_only_file_access(self):
        blob, _ = make_gpt_image()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'disk.img'
            path.write_bytes(blob)
            report = MOD.parse_gpt_file(path)
            self.assertEqual(report['partitions'][0]['name'], 'Ubuntu root')
            self.assertEqual(path.read_bytes(), blob)
            image = MOD.ReadOnlyImage(path)
            try:
                with self.assertRaises(MOD.StorageError):
                    image.write_at(0, b'x')
            finally:
                image.close()
        source = (ROOT / 'scripts/remote/emmc_gpt_model.py').read_text(encoding='utf-8')
        self.assertIn("open(self.path, 'rb')", source)
        for forbidden in ("'wb'", "'r+'", "'ab'", 'rkdeveloptool', 'dd if='):
            self.assertNotIn(forbidden, source)

    def test_cli_does_not_modify_board(self):
        board = ROOT / 'board/lubancat4/board.toml'
        before = board.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'capacity.json'
            result = subprocess.run(
                [sys.executable, '-X', 'utf8', '-B', str(ROOT / 'scripts/remote/emmc_gpt_model.py'),
                 '--capacity-bytes', '62545461248', '--json-out', str(out)],
                encoding='utf-8', capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('write_commands: none', result.stdout)
            report = json.loads(out.read_text())
            self.assertTrue(report['read_only'])
            self.assertEqual(report['write_commands'], [])
            help_result = subprocess.run(
                [sys.executable, '-X', 'utf8', '-B', str(ROOT / 'scripts/remote/emmc_gpt_model.py'), '--help'],
                encoding='utf-8', capture_output=True)
            self.assertEqual(help_result.returncode, 0, help_result.stderr)
            self.assertNotIn('--write', help_result.stdout)
        self.assertEqual(board.read_bytes(), before)
        parsed = tomllib.loads(before.decode())
        self.assertIs(parsed['board']['example'], True)
        self.assertEqual(parsed['payload']['dram_size'], '0x0')
        self.assertNotIn('userdata', parsed)


class RootManifestModel(unittest.TestCase):
    def test_valid_manifest(self):
        page = make_manifest([('OS', 0x1000, 0x3000), ('SystemOS', 0x4000, 0x2000)])
        manifest = MOD.parse_root_manifest(page, 0x20000)
        self.assertTrue(manifest['read_only'])
        self.assertEqual(manifest['write_commands'], [])
        self.assertEqual([w['name'] for w in manifest['windows']], ['OS', 'SystemOS'])
        self.assertTrue(all(w['read_only'] and w['block_size'] == 512 for w in manifest['windows']))

    def test_manifest_negatives(self):
        window = [('OS', 0x1000, 0x3000)]
        cases = [
            make_manifest(window, digest_ok=False),
            make_manifest(window, magic=b'BADMAGIC'),
            make_manifest(window, version=2),
            make_manifest([('A', 0x100, 0x1000)]),  # unaligned offset
            make_manifest([('A', 0x1000, 0x3001)]),  # unaligned size
            make_manifest([('A', 0x1000, 0x3000)], image_bytes=0x2000),  # beyond image
            make_manifest([('A', 0x1000, 0x3000)], flags_override=0),
            make_manifest([('A', 0x1000, 0x3000)], block_override=4096),
            make_manifest([('A', 0x1000, 0x3000), ('A', 0x4000, 0x1000)]),  # duplicate name
            make_manifest([('A', 0x1000, 0x3000), ('B', 0x2000, 0x1000)]),  # overlap
            make_manifest([('', 0x1000, 0x3000)]),
            make_manifest([('A', 0x1000, 0x3000)] * 5, partition_bytes=0x40000),  # too many windows
            b'SHNGROOT' + bytes(10),
        ]
        for index, bad in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(MOD.StorageError):
                MOD.parse_root_manifest(bad, 0x20000)


if __name__ == '__main__':
    unittest.main()
