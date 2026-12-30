#!/usr/bin/env python3
"""只读核对 Run #13 的 Ubuntu 原布局，试算离线副本上的 userdata 边界。"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import sys

if __package__:
    from . import emmc_gpt_model as gpt
else:
    import emmc_gpt_model as gpt


SECTOR = 512
MIB = 1 << 20
ALIGN = MIB // SECTOR
DISK_BYTES = 122_159_104 * SECTOR
CAPACITY = gpt.capacity_report(DISK_BYTES, SECTOR)
FIRST = CAPACITY['first_usable_lba']
LAST = CAPACITY['last_usable_lba']
P1_START, P1_SIZE = 32_768, 1_048_576
P2_START = P1_START + P1_SIZE
XBOOTLDR = 'bc13c2ff-59e6-4262-a352-b275fd6f7172'
LINUX_FS = '0fc63daf-8483-4772-8e79-3d69d8477de4'
BUDGET_MIB = {'shngroot': 8948, 'gap': 64, 'data_header': 1, 'data': 2048}
MAX_JSON = MIB
ORDER = '仅限独立副本演练。先离线检查、缩小并复核 ext4，再考虑调整 GPT，保留 p1 和 p2 起点。'
FALLBACK = '任一条件未满足即保留 Ubuntu 原布局；演练失败从已验证的整盘冷备重建副本，不能仅回退 GPT。'


class LayoutError(ValueError):
    """只含可公开的错误说明，不拼入输入内容。"""


def positive(value):
    if type(value) is not int or not 0 < value < 2**64:
        raise LayoutError('容量、扇区、文件系统下限和余量必须是正的 64 位无符号整数。')
    return value


@contextmanager
def regular_file(path):
    """先检查路径和文件类型，打开后再核对同一个普通文件。"""
    raw = os.fspath(path)
    win = PureWindowsPath(raw)
    normalized = raw.replace('\\', '/').casefold()
    if (raw in ('', '-') or normalized.startswith(
            ('//', '/??/', '/device/', '/globalroot/', '/dev/', '/sys/', '/proc/'))
            or ':' in raw[len(win.drive):]
            or any(PureWindowsPath(part).is_reserved() for part in win.parts)):
        raise LayoutError('仅接受本地普通文件，不接受设备路径、管道或标准输入。')
    path = Path(raw)
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        attrs = getattr(info, 'st_file_attributes', 0) or 0
        if stat.S_ISLNK(info.st_mode) or attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise LayoutError('不接受符号链接或重解析点。')
    if not stat.S_ISREG(info.st_mode):
        raise LayoutError('只接受普通文件。')
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        current = os.fstat(stream.fileno())
        if not stat.S_ISREG(current.st_mode) or not os.path.samestat(info, current):
            raise LayoutError('文件类型或身份发生变化。')
        yield stream


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise LayoutError('JSON 含重复字段。')
    return result


def reject_constant(_):
    raise LayoutError('JSON 包含非法数值。')


def sfdisk_table(stream, disk_bytes):
    if disk_bytes is None or positive(disk_bytes) != DISK_BYTES:
        raise LayoutError('必须独立提供与本板一致的用户区字节容量。')
    raw = stream.read(MAX_JSON + 1)
    if len(raw) > MAX_JSON:
        raise LayoutError('分区表 JSON 超过 1 MiB。')
    try:
        doc = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_keys, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise LayoutError('分区表 JSON 无效。') from None
    table = doc.get('partitiontable') if isinstance(doc, dict) else None
    if not isinstance(table, dict) or table.get('label') != 'gpt' or table.get('unit') != 'sectors':
        raise LayoutError('需要 sfdisk 的 GPT 扇区表。')
    for key, expected in (('disk_bytes', DISK_BYTES), ('total_lbas', DISK_BYTES // SECTOR),
                          ('sectors', DISK_BYTES // SECTOR)):
        if key in table and positive(table[key]) != expected:
            raise LayoutError('分区表声明的容量与独立容量不符。')
    return table


class Image:
    """向既有 GPT 模型提供同一只读文件句柄，不重新按路径打开。"""

    def __init__(self, stream):
        self.stream = stream
        self.size = os.fstat(stream.fileno()).st_size

    def read_at(self, offset, length):
        if offset < 0 or length < 0 or offset + length > self.size:
            raise LayoutError('GPT 读取超出镜像。')
        self.stream.seek(offset)
        data = self.stream.read(length)
        if len(data) != length:
            raise LayoutError('镜像读取不完整。')
        return data


def image_table(image):
    if image.size != DISK_BYTES:
        raise LayoutError('整盘镜像字节容量与本板不符。')
    try:
        result = gpt.parse_gpt_stream(image)
    except gpt.StorageError:
        # 原模型的错误可能含来自镜像的分区名。
        raise LayoutError('保护 MBR、主备 GPT 或 CRC32 核对失败。') from None
    header = result['header']
    entries = result['partitions']
    if header['entry_count'] != 128 or [p['slot'] for p in entries] != [0, 1]:
        raise LayoutError('GPT 条目数量或槽位与原盘不符。')
    return {
        'sectorsize': result['sector_bytes'], 'firstlba': header['first_usable_lba'],
        'lastlba': header['last_usable_lba'],
        'partitions': [{'start': p['first_lba'], 'size': p['last_lba'] - p['first_lba'] + 1,
                        'type': p['type_guid'], 'name': p['name']} for p in entries],
    }


def validate_table(table):
    if [positive(table.get(k)) for k in ('sectorsize', 'firstlba', 'lastlba')] != [SECTOR, FIRST, LAST]:
        raise LayoutError('逻辑扇区大小或 GPT 可用区与本板不符。')
    items = table.get('partitions')
    if not isinstance(items, list) or len(items) != 2 or not all(isinstance(p, dict) for p in items):
        raise LayoutError('原盘必须恰有 p1、p2 两个分区。')
    previous_end = FIRST
    for i, (p, expected_type) in enumerate(zip(items, (XBOOTLDR, LINUX_FS)), 1):
        start, size = positive(p.get('start')), positive(p.get('size'))
        if start < previous_end or start + size > LAST + 1:
            raise LayoutError('分区顺序错误、重叠或越界。')
        previous_end = start + size
        if not isinstance(p.get('type'), str) or p['type'].lower() != expected_type:
            raise LayoutError('分区类型不符合本板 XBOOTLDR / Linux filesystem 基线。')
        name = p.get('name', '')
        if not isinstance(name, str) or name.strip().casefold() == 'userdata':
            raise LayoutError('已有 userdata 名称冲突或分区名无效。')
        if 'node' in p and (not isinstance(p['node'], str) or not p['node'].endswith(str(i))
                            or p['node'][:-1][-1:].isdigit()):
            raise LayoutError('分区设备编号与槽位顺序不符。')
    if (items[0]['start'], items[0]['size'], items[1]['start'], previous_end) != (
            P1_START, P1_SIZE, P2_START, LAST + 1):
        raise LayoutError('当前几何与 Run #13 的 Ubuntu 原布局不符。')


def region(start, end):
    """内部统一用半开区间，报告 LBA 末端为闭区间。"""
    return {'first_lba': start, 'last_lba': end - 1, 'sectors': end - start, 'bytes': (end - start) * SECTOR}


def plan(table, *, userdata_mib=12 * 1024, ext4_min_mib=None, margin_mib=None):
    validate_table(table)
    required = sum(BUDGET_MIB.values())
    end = (LAST + 1) // ALIGN * ALIGN
    start = end - positive(userdata_mib) * ALIGN
    if userdata_mib < required or start <= P2_START:
        raise LayoutError('userdata 容量不足以容纳内容，或未给 p2 留下空间。')
    p2_limit = (start - P2_START) // ALIGN
    if (ext4_min_mib is None) != (margin_mib is None):
        raise LayoutError('必须成对提供 ext4 下限和额外余量。')
    fits = None
    if ext4_min_mib is not None:
        fits = positive(ext4_min_mib) + positive(margin_mib) <= p2_limit
    return {
        'read_only': True, 'simulation_only': True, 'write_permitted': False, 'write_commands': [],
        'disk_bytes': DISK_BYTES, 'sector_bytes': SECTOR, 'total_lbas': DISK_BYTES // SECTOR,
        'first_usable_lba': FIRST, 'last_usable_lba': LAST, 'alignment_sectors': ALIGN,
        'protected_prefix': region(0, P1_START), 'backup_gpt': region(LAST + 1, DISK_BYTES // SECTOR),
        'current': {'p1': region(P1_START, P2_START), 'p2': region(P2_START, LAST + 1),
                    'allocatable_sectors': 0},
        'simulation': {
            'p1': region(P1_START, P2_START), 'p2_max': region(P2_START, start),
            'p2_release_sectors': LAST + 1 - start, 'p2_release_bytes': (LAST + 1 - start) * SECTOR,
            'userdata': region(start, end), 'tail_padding_sectors': LAST + 1 - end,
        },
        'budget_mib': {**BUDGET_MIB, 'required': required, 'remaining': userdata_mib - required},
        'ext4': {'verified': False, 'offline_shrink_before_gpt': True, 'min_mib': ext4_min_mib,
                 'margin_mib': margin_mib, 'min_plus_margin_limit_mib': p2_limit,
                 'min_plus_margin_fits': fits},
        'order': ORDER, 'fallback': FALLBACK,
    }


def inspect_file(path, *, image=False, disk_bytes=None, **options):
    if image and disk_bytes is not None:
        raise LayoutError('镜像容量由文件本身确定。')
    with regular_file(path) as stream:
        table = image_table(Image(stream)) if image else sfdisk_table(stream, disk_bytes)
    report = plan(table, **options)
    report['source'] = 'image' if image else 'sfdisk'
    report['primary_and_backup_gpt_verified'] = True if image else None
    return report


def summary(report):
    sim, ext4, budget = report['simulation'], report['ext4'], report['budget_mib']
    source = '镜像主备 GPT 及 CRC32 通过' if report.get('primary_and_backup_gpt_verified') else '只核对布局，未验证主备 GPT 与 CRC32'
    fits = {None: '未提供下限与额外余量', True: '仅算术满足', False: '不满足，停止'}[ext4['min_plus_margin_fits']]

    def describe(part):
        return f"{part['first_lba']}..{part['last_lba']}（{part['sectors']} 扇区，{part['bytes']} B）"

    return '\n'.join([
        f"只读模拟，禁止写盘。{source}。{report['total_lbas']} × {SECTOR} B，可用 LBA {FIRST}..{LAST}。",
        f"前 16 MiB 保留，p1 {describe(sim['p1'])}，原 p2 {describe(report['current']['p2'])}。可分配 0 扇区。",
        f"p2 新上限 {describe(sim['p2_max'])}，须让出 {sim['p2_release_sectors']} 扇区（{sim['p2_release_bytes']} B）。",
        f"userdata {describe(sim['userdata'])}，按 {ALIGN} 扇区对齐，尾隙 {sim['tail_padding_sectors']} 扇区，避开备用 GPT。",
        f"SHNGROOT {budget['shngroot']} + 间距 {budget['gap']} + Data 头 {budget['data_header']} + Data {budget['data']} "
        f"= {budget['required']} MiB，余 {budget['remaining']} MiB。",
        f"ext4 未验证。最小容量 + 额外余量须 <= {ext4['min_plus_margin_limit_mib']} MiB，{fits}。",
        ORDER, FALLBACK,
    ])


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '参数无效，请查看 --help。\n')


def main(argv=None):
    parser = Parser(prog='plan_emmc_layout.py', description=__doc__, allow_abbrev=False)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--sfdisk-json', metavar='FILE', help='普通文件，须配合 --disk-bytes')
    inputs.add_argument('--image', metavar='FILE', help='未压缩的普通整盘镜像文件')
    parser.add_argument('--disk-bytes', type=int, help='独立核对的用户区字节数，仅用于 JSON')
    parser.add_argument('--userdata-mib', type=int, default=12288, help='模拟容量，默认 12288 MiB')
    parser.add_argument('--ext4-min-mib', type=int, help='假设的 ext4 最小容量，向上取整')
    parser.add_argument('--margin-mib', type=int, help='独立的正余量，与 ext4 下限成对使用')
    parser.add_argument('--json', action='store_true', help='向标准输出打印脱敏 JSON')
    args = parser.parse_args(argv)
    try:
        report = inspect_file(args.image if args.image is not None else args.sfdisk_json,
                              image=args.image is not None, disk_bytes=args.disk_bytes,
                              userdata_mib=args.userdata_mib, ext4_min_mib=args.ext4_min_mib,
                              margin_mib=args.margin_mib)
    except (OSError, ValueError) as error:
        print(str(error) if isinstance(error, LayoutError) else '无法只读访问普通文件。', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else summary(report))
    return 1 if report['ext4']['min_plus_margin_fits'] is False else 0


if __name__ == '__main__':
    sys.exit(main())
