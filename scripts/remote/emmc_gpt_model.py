#!/usr/bin/env python3
"""只读 eMMC/GPT 分区与 SHNGROOT 窗口模型（主机离线）。

只以 `rb` 模式读取镜像文件，不提供写镜像、格式化、刷写或生成写盘命令的功能。
检查项：保护性 MBR、主/备 GPT 头部 CRC32、分区项 CRC32、分区范围/重叠/边界、
GPT 容量余量，以及 `userdata` 分区内 SHNGROOT manifest 的只读窗口表。
"""
import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

SECTOR = 512
GPT_SIGNATURE = b'EFI PART'
GPT_HEADER_SIZE = 92
GPT_ENTRY_SIZE = 128
GPT_MAX_ENTRIES = 128
PROTECTIVE_TYPE = 0xEE
ROOT_MAGIC = b'SHNGROOT'
ROOT_BYTES = 4096
ROOT_HEADER_BYTES = 24
ROOT_ENTRY_BYTES = 128
ROOT_DIGEST_OFFSET = 4064
ROOT_MAX_WINDOWS = 4
ROOT_READ_ONLY = 1


class StorageError(ValueError):
    pass


def crc32(data):
    return zlib.crc32(data) & 0xFFFFFFFF


def le16(data, offset):
    return struct.unpack_from('<H', data, offset)[0]


def le32(data, offset):
    return struct.unpack_from('<I', data, offset)[0]


def le64(data, offset):
    return struct.unpack_from('<Q', data, offset)[0]


def format_guid(raw):
    order = (3, 2, 1, 0, 5, 4, 7, 6, 8, 9, 10, 11, 12, 13, 14, 15)
    text = ''.join(f'{raw[i]:02x}' for i in order)
    return f'{text[:8]}-{text[8:12]}-{text[12:16]}-{text[16:20]}-{text[20:]}'


def all_zero(data):
    return not any(data)


class ReadOnlyImage:
    """仅提供随机读的文件包装器，拒绝任何写入。"""

    def __init__(self, path):
        self.path = Path(path)
        self._file = open(self.path, 'rb')
        self.size = self.path.stat().st_size

    def close(self):
        self._file.close()

    def read_at(self, offset, length):
        if offset < 0 or length < 0 or offset + length > self.size:
            raise StorageError(f'read outside image: {offset:#x}+{length:#x} > {self.size:#x}')
        self._file.seek(offset)
        data = self._file.read(length)
        if len(data) != length:
            raise StorageError('short read')
        return data

    def write_at(self, *args, **kwargs):
        raise StorageError('model is read-only: write operations are forbidden')


def parse_mbr(sector):
    if len(sector) != SECTOR:
        raise StorageError('short MBR')
    if sector[510:512] != b'\x55\xaa':
        raise StorageError('missing MBR signature 0x55aa')
    entries = []
    for index in range(4):
        raw = sector[446 + index * 16:446 + (index + 1) * 16]
        status, ptype = raw[0], raw[4]
        first_lba, sectors = struct.unpack_from('<II', raw, 8)
        if ptype == 0 and sectors == 0:
            continue
        entries.append({'slot': index, 'status': status, 'type': ptype,
                        'first_lba': first_lba, 'sectors': sectors})
    protective = [e for e in entries if e['type'] == PROTECTIVE_TYPE]
    if len(protective) != 1 or len(entries) != 1:
        raise StorageError('expected a protective MBR without hybrid partitions')
    if protective[0]['first_lba'] != 1 or protective[0]['status'] not in (0, 0x80):
        raise StorageError('invalid protective MBR start or status')
    return entries, protective[0]


def parse_gpt_header(data, expected_lba=None, name='primary'):
    if len(data) < GPT_HEADER_SIZE:
        raise StorageError(f'{name}: short GPT header')
    if data[:8] != GPT_SIGNATURE:
        raise StorageError(f'{name}: missing EFI PART signature')
    revision = le32(data, 8)
    header_size = le32(data, 12)
    header_crc = le32(data, 16)
    if revision != 0x00010000:
        raise StorageError(f'{name}: unexpected GPT revision {revision:#x}')
    if header_size < GPT_HEADER_SIZE or header_size > SECTOR:
        raise StorageError(f'{name}: invalid GPT header size {header_size}')
    if le32(data, 20) != 0:
        raise StorageError(f'{name}: reserved header field is nonzero')
    copy = bytearray(data[:header_size])
    copy[16:20] = b'\0\0\0\0'
    if crc32(copy) != header_crc:
        raise StorageError(f'{name}: GPT header CRC32 mismatch')
    header = {
        'current_lba': le64(data, 24), 'backup_lba': le64(data, 32),
        'first_usable_lba': le64(data, 40), 'last_usable_lba': le64(data, 48),
        'disk_guid': format_guid(data[56:72]),
        'entries_lba': le64(data, 72), 'entry_count': le32(data, 80),
        'entry_size': le32(data, 84), 'entries_crc32': le32(data, 88),
        'revision': revision, 'header_size': header_size,
    }
    if expected_lba is not None and header['current_lba'] != expected_lba:
        raise StorageError(f'{name}: CurrentLBA {header["current_lba"]} != {expected_lba}')
    if header['entry_size'] != GPT_ENTRY_SIZE:
        raise StorageError(f'{name}: entry size {header["entry_size"]} != {GPT_ENTRY_SIZE}')
    if header['entry_count'] == 0 or header['entry_count'] > GPT_MAX_ENTRIES:
        raise StorageError(f'{name}: unsupported entry count {header["entry_count"]}')
    if header['first_usable_lba'] > header['last_usable_lba']:
        raise StorageError(f'{name}: first usable > last usable')
    return header


def parse_gpt_entries(data, header, name='entries'):
    count, size = header['entry_count'], header['entry_size']
    needed = count * size
    if len(data) < needed:
        raise StorageError(f'{name}: short entry array')
    if crc32(data[:needed]) != header['entries_crc32']:
        raise StorageError(f'{name}: entries CRC32 mismatch')
    entries = []
    for slot in range(count):
        raw = data[slot * size:(slot + 1) * size]
        if all_zero(raw[:16]):
            continue
        first, last = le64(raw, 32), le64(raw, 40)
        if first > last:
            raise StorageError(f'{name}: partition slot {slot} first {first} > last {last}')
        if first < header['first_usable_lba'] or last > header['last_usable_lba']:
            raise StorageError(f'{name}: partition slot {slot} outside usable range '
                               f'{header["first_usable_lba"]}..{header["last_usable_lba"]}')
        chars = []
        for index in range(36):
            unit = le16(raw, 56 + index * 2)
            if unit == 0:
                break
            chars.append(chr(unit) if 0x20 <= unit < 0x7F else '?')
        entries.append({
            'slot': slot, 'type_guid': format_guid(raw[:16]),
            'unique_guid': format_guid(raw[16:32]),
            'first_lba': first, 'last_lba': last,
            'bytes': (last - first + 1) * SECTOR,
            'attributes': f'{le64(raw, 48):#x}', 'name': ''.join(chars),
        })
    entries.sort(key=lambda e: (e['first_lba'], e['last_lba']))
    for previous, current in zip(entries, entries[1:]):
        if current['first_lba'] <= previous['last_lba']:
            raise StorageError(f'overlapping partitions: {previous["name"]!r} and {current["name"]!r}')
    return entries


def parse_gpt_stream(image):
    if image.size < 34 * SECTOR or image.size % SECTOR:
        raise StorageError('invalid whole-disk image size')
    total_lbas = image.size // SECTOR
    mbr_entries, protective = parse_mbr(image.read_at(0, SECTOR))
    if protective['sectors'] != min(total_lbas - 1, 0xFFFFFFFF):
        raise StorageError('protective MBR does not cover the disk')
    primary = parse_gpt_header(image.read_at(SECTOR, SECTOR), expected_lba=1, name='primary GPT')
    if primary['backup_lba'] >= total_lbas:
        raise StorageError(f'backup LBA {primary["backup_lba"]} outside disk of {total_lbas} LBAs')
    if primary['backup_lba'] != total_lbas - 1:
        # A truncated image or a partition dump is not a whole GPT disk.
        raise StorageError(f'backup LBA {primary["backup_lba"]} != last disk LBA {total_lbas - 1}')
    entries_bytes = primary['entry_count'] * primary['entry_size']
    blocks = (entries_bytes + SECTOR - 1) // SECTOR
    if primary['entries_lba'] < 2 or primary['entries_lba'] + blocks > primary['first_usable_lba']:
        raise StorageError('primary GPT array overlaps header or usable space')
    primary_raw = image.read_at(primary['entries_lba'] * SECTOR, entries_bytes)
    primary_entries = parse_gpt_entries(primary_raw, primary, 'primary entries')
    backup = parse_gpt_header(image.read_at(primary['backup_lba'] * SECTOR, SECTOR),
                              expected_lba=primary['backup_lba'], name='backup GPT')
    if backup['backup_lba'] != primary['current_lba']:
        raise StorageError('backup GPT does not point back to primary LBA 1')
    for key in ('header_size', 'first_usable_lba', 'last_usable_lba', 'disk_guid',
                'entry_count', 'entry_size', 'entries_crc32'):
        if backup[key] != primary[key]:
            raise StorageError(f'backup GPT field {key} differs from primary')
    if (backup['entries_lba'] <= backup['last_usable_lba']
            or backup['entries_lba'] + blocks > backup['current_lba']):
        raise StorageError('backup GPT array overlaps usable space or header')
    backup_raw = image.read_at(backup['entries_lba'] * SECTOR, entries_bytes)
    parse_gpt_entries(backup_raw, backup, 'backup entries')
    if backup_raw != primary_raw:
        raise StorageError('backup GPT entries differ from primary entries')
    gaps = []
    cursor = primary['first_usable_lba']
    for entry in primary_entries:
        if entry['first_lba'] > cursor:
            gaps.append({'first_lba': cursor, 'last_lba': entry['first_lba'] - 1,
                         'bytes': (entry['first_lba'] - cursor) * SECTOR})
        cursor = entry['last_lba'] + 1
    if cursor <= primary['last_usable_lba']:
        gaps.append({'first_lba': cursor, 'last_lba': primary['last_usable_lba'],
                     'bytes': (primary['last_usable_lba'] - cursor + 1) * SECTOR})
    return {
        'read_only': True, 'write_commands': [], 'disk_bytes': image.size,
        'total_lbas': total_lbas, 'sector_bytes': SECTOR,
        'protective_mbr': {'entries': mbr_entries, 'protective': protective},
        'header': primary, 'backup_header': backup, 'partitions': primary_entries,
        'gaps': gaps, 'gpt_overhead_sectors': 34,
        'usable_lbas': primary['last_usable_lba'] - primary['first_usable_lba'] + 1,
    }


def parse_gpt_bytes(blob):
    class MemoryImage:
        size = len(blob)

        def read_at(self, offset, length):
            if offset < 0 or length < 0 or offset + length > self.size:
                raise StorageError('read outside in-memory image')
            return blob[offset:offset + length]

    return parse_gpt_stream(MemoryImage())


def parse_gpt_file(path):
    image = ReadOnlyImage(path)
    try:
        return parse_gpt_stream(image)
    finally:
        image.close()


def capacity_report(disk_bytes, sector_bytes=512):
    """只读容量模型：不构造任何写盘/分区命令。"""
    if disk_bytes <= 0 or sector_bytes != SECTOR or disk_bytes % sector_bytes:
        raise StorageError('invalid disk capacity or sector size')
    total_lbas = disk_bytes // SECTOR
    if total_lbas < 34:
        raise StorageError('disk too small for GPT')
    first_usable, last_usable = 34, total_lbas - 34
    if last_usable < first_usable:
        raise StorageError('no usable LBAs after GPT overhead')
    return {
        'read_only': True, 'bytes': disk_bytes, 'sector_bytes': SECTOR, 'total_lbas': total_lbas,
        'first_usable_lba': first_usable, 'last_usable_lba': last_usable,
        'usable_bytes': (last_usable - first_usable + 1) * SECTOR,
        'gpt_reserved_bytes': 34 * SECTOR,
        'write_commands': [],
    }


def parse_root_manifest(page, partition_bytes):
    """RootManifest.h 的只读移植：返回 SHNGROOT 窗口表。"""
    if len(page) < ROOT_BYTES:
        raise StorageError('short root manifest page')
    page = page[:ROOT_BYTES]
    if page[:8] != ROOT_MAGIC:
        raise StorageError('no SHNGROOT magic')
    version, count = le32(page, 8), le32(page, 12)
    image_bytes = le64(page, 16)
    if version != 1 or count == 0 or count > ROOT_MAX_WINDOWS:
        raise StorageError('unsupported SHNGROOT version or window count')
    digest = hashlib.sha256(page[:ROOT_DIGEST_OFFSET]).digest()
    if digest != page[ROOT_DIGEST_OFFSET:ROOT_BYTES]:
        raise StorageError('SHNGROOT manifest digest mismatch')
    if image_bytes < ROOT_BYTES or image_bytes & 0xFFF or image_bytes > partition_bytes:
        raise StorageError('SHNGROOT image_bytes outside partition or unaligned')
    windows = []
    names = set()
    for index in range(count):
        entry = page[ROOT_HEADER_BYTES + ROOT_ENTRY_BYTES * index:
                     ROOT_HEADER_BYTES + ROOT_ENTRY_BYTES * (index + 1)]
        offset, size = le64(entry, 32), le64(entry, 40)
        block_size, flags = le32(entry, 48), le32(entry, 52)
        if block_size != 512 or flags != ROOT_READ_ONLY:
            raise StorageError(f'window {index}: block size/flags are not read-only 512-byte sectors')
        rounded = (size + 4095) // 4096 * 4096
        if offset & 0xFFF or offset < ROOT_BYTES or size & 511 or size == 0 or \
                offset >= image_bytes or size > image_bytes - offset or rounded > image_bytes - offset:
            raise StorageError(f'window {index}: bounds invalid')
        raw_name = entry[:32]
        length = 0
        while length < 32 and 0x20 <= raw_name[length] <= 0x7E:
            length += 1
        if length == 0 or length == 32 or raw_name[length] != 0:
            raise StorageError(f'window {index}: bad name')
        name = raw_name[:length].decode('ascii')
        if name in names:
            raise StorageError(f'window {index}: repeated name {name!r}')
        names.add(name)
        windows.append({'name': name, 'offset': offset, 'size': size,
                        'block_size': block_size, 'flags': flags,
                        'sha256': entry[56:88].hex(), 'read_only': True})
    windows.sort(key=lambda w: w['offset'])
    for previous, current in zip(windows, windows[1:]):
        prev_end = previous['offset'] + ((previous['size'] + 4095) // 4096 * 4096)
        if current['offset'] < prev_end:
            raise StorageError('overlapping SHNGROOT windows')
    return {'read_only': True, 'write_commands': [], 'image_bytes': image_bytes,
            'partition_bytes': partition_bytes, 'windows': windows}


def parse_root_manifest_file(path, partition_bytes):
    image = ReadOnlyImage(path)
    try:
        return parse_root_manifest(image.read_at(0, ROOT_BYTES), partition_bytes)
    finally:
        image.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', help='只读检查的磁盘镜像（GPT）')
    parser.add_argument('--root-manifest', help='只读检查的 SHNGROOT manifest 镜像/分区镜像')
    parser.add_argument('--partition-bytes', type=lambda x: int(x, 0),
                        help='--root-manifest 所用分区的字节大小')
    parser.add_argument('--capacity-bytes', type=lambda x: int(x, 0),
                        help='只输出容量模型（例如实测 eMMC 62,545,461,248）')
    parser.add_argument('--json-out')
    args = parser.parse_args()
    try:
        report = {'read_only': True, 'write_commands': []}
        if args.image:
            report['gpt'] = parse_gpt_file(args.image)
        if args.root_manifest:
            if args.partition_bytes is None:
                parser.error('--root-manifest needs --partition-bytes')
            report['root_manifest'] = parse_root_manifest_file(args.root_manifest, args.partition_bytes)
        if args.capacity_bytes is not None:
            report['capacity'] = capacity_report(args.capacity_bytes)
        if len(report) == 2:
            parser.error('pass --image, --root-manifest, or --capacity-bytes')
    except (OSError, StorageError) as error:
        print(f'FAIL storage model: {error}', file=sys.stderr)
        return 1
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    if 'gpt' in report:
        gpt = report['gpt']
        print(f"PASS read-only GPT: {gpt['disk_bytes']} bytes, {len(gpt['partitions'])} partitions, "
              f"{len(gpt['gaps'])} gaps, header/entries CRC valid")
        for p in gpt['partitions']:
            print(f"  LBA {p['first_lba']}..{p['last_lba']}  {p['bytes']} B  {p['name']}")
    if 'root_manifest' in report:
        print(f"PASS read-only SHNGROOT: {len(report['root_manifest']['windows'])} windows")
    if 'capacity' in report:
        cap = report['capacity']
        print(f"PASS capacity: {cap['bytes']} bytes / {cap['sector_bytes']} B = "
              f"{cap['total_lbas']} LBAs, usable {cap['usable_lbas'] if 'usable_lbas' in cap else cap['last_usable_lba'] - cap['first_usable_lba'] + 1} LBAs")
    print('  write_commands: none (read-only model)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
