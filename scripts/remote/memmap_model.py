#!/usr/bin/env python3
"""离线解析 UEFI `MEMMAP:` 串口日志并复算 DarwinBoot 内存窗口模型。

不连接开发板、不改写 board.toml、不执行固件。输入是 UniXNUMemMapDxe 输出的日志文本：
    MEMMAP: <why>, <n> descriptors, <free> MiB conventional, largest run <MiB> MiB at 0x<start>
    MEMMAP:   0x<start>-0x<end>  <MiB> MiB  <type>
输出 JSON：逐块校验结果、空闲/最大连续段、DarwinBoot `AllocateWindow` / `DarwinWindowStart` /
`DarwinWindowExclusions` / `DarwinDynamicHighWindowSize` 的 Python 模型结果，以及
Rk3588Emmc ADMA2 32-bit DMA（< 4 GiB）可达性报告。
"""
import argparse
import json
import re
import sys
from pathlib import Path

PAGE_SIZE = 0x1000
BLOCK_SIZE = 0x2000000          # DarwinBoot.c BLOCK_SIZE = 32 MiB
WINDOW_SIZE = 0x10000000        # DarwinBoot.c WINDOW_SIZE = 256 MiB
MAX_WINDOW = 0x400000000        # 16 GiB
MIN_WINDOW = 0x10000000         # 256 MiB
DMA_LIMIT = 0x100000000         # Rk3588Emmc ADMA2: 32-bit physical address (< 4 GiB)
MAX_U64 = (1 << 64) - 1
ANSI_RE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')

MEM_TYPES = {
    'reserved': 0, 'loader code': 1, 'loader data': 2, 'boot services code': 3,
    'boot services data': 4, 'runtime code': 5, 'runtime data': 6, 'free': 7,
    'unusable': 8, 'acpi reclaim': 9, 'acpi nvs': 10, 'mmio': 11, 'mmio port': 12,
    'pal': 13, 'persistent': 14, 'other': 15,
}
TYPE_NAMES = {value: key for key, value in MEM_TYPES.items()}
CONVENTIONAL = MEM_TYPES['free']
USABLE = {MEM_TYPES['free'], MEM_TYPES['loader code'], MEM_TYPES['loader data']}
RELEASABLE = USABLE | {MEM_TYPES['boot services code'], MEM_TYPES['boot services data']}

HEADER_RE = re.compile(
    r'^MEMMAP: (?P<why>[^,]+), (?P<descriptors>\d+) descriptors, '
    r'(?P<free>\d+) MiB conventional, largest run (?P<best>\d+) MiB at 0x(?P<best_start>[0-9a-fA-F]+)\s*$')
LINE_RE = re.compile(
    r'^MEMMAP:\s+0x(?P<start>[0-9a-fA-F]+)-0x(?P<end>[0-9a-fA-F]+)\s+'
    r'(?P<mib>\d+) MiB\s+(?P<type>[a-z ]+?)\s*$')


class MemmapError(ValueError):
    pass


def parse_memmap_blocks(text):
    """从串口日志文本中提取并校验每个 MEMMAP 块。"""
    blocks = []
    current = None

    def finish():
        nonlocal current
        if current is not None:
            validate_block(current)
            blocks.append(current)
            current = None

    for number, raw in enumerate(text.splitlines(), 1):
        # UEFI may redraw the cursor or print a prompt without a newline.
        # Keep the record itself strict, including its trailing fields.
        line = ANSI_RE.sub('', raw)
        marker = line.find('MEMMAP:')
        if marker < 0:
            if current is not None and line.strip():
                finish()
            continue
        line = line[marker:]
        header = HEADER_RE.match(line)
        if header:
            finish()
            current = {
                'line': number,
                'why': header.group('why'),
                'descriptor_count': int(header.group('descriptors')),
                'free_mib': int(header.group('free')),
                'best_mib': int(header.group('best')),
                'best_start': int(header.group('best_start'), 16),
                'raw_lines': [],
                'descriptors': [],
            }
            continue
        if line.startswith('MEMMAP:   '):
            if current is None:
                raise MemmapError(f'line {number}: descriptor line without header')
            match = LINE_RE.match(line)
            if not match:
                raise MemmapError(f'line {number}: malformed descriptor line: {line}')
            start = int(match.group('start'), 16)
            end = int(match.group('end'), 16)
            mib = int(match.group('mib'))
            type_name = match.group('type')
            if type_name not in MEM_TYPES:
                raise MemmapError(f'line {number}: unknown memory type {type_name!r}')
            if end > MAX_U64:
                raise MemmapError(f'line {number}: range exceeds 64-bit address space')
            if end <= start:
                raise MemmapError(f'line {number}: end {end:#x} <= start {start:#x}')
            if (end - start) >> 20 != mib:
                raise MemmapError(f'line {number}: MiB column {mib} != {(end - start) >> 20}')
            if start % PAGE_SIZE or end % PAGE_SIZE:
                raise MemmapError(f'line {number}: range is not 4 KiB aligned')
            current['raw_lines'].append(line)
            current['descriptors'].append({
                'base': start, 'end': end, 'size': end - start,
                'type': MEM_TYPES[type_name], 'type_name': type_name,
            })
            continue
        raise MemmapError(f'line {number}: malformed MEMMAP record: {line[:160]}')
    finish()
    if not blocks:
        raise MemmapError('no MEMMAP block found')
    return blocks


def merge_and_sort(descriptors):
    ordered = sorted(descriptors, key=lambda d: (d['base'], d['type']))
    previous_end = None
    for desc in ordered:
        if previous_end is not None and desc['base'] < previous_end:
            raise MemmapError(f'overlapping MEMMAP ranges at {desc["base"]:#x} < {previous_end:#x}')
        previous_end = desc['end']
    return ordered


def validate_block(block):
    descriptors = merge_and_sort(block['descriptors'])
    if not descriptors:
        raise MemmapError(f'block at line {block["line"]}: no descriptors')
    if block['descriptor_count'] < len(descriptors):
        raise MemmapError(f'block at line {block["line"]}: descriptor count {block["descriptor_count"]} '
                          f'< printed {len(descriptors)}')
    free_bytes = sum(d['size'] for d in descriptors if d['type'] == CONVENTIONAL)
    if free_bytes >> 20 != block['free_mib']:
        raise MemmapError(f'block at line {block["line"]}: free summary {block["free_mib"]} MiB != '
                          f'{free_bytes >> 20} MiB')
    best_bytes = 0
    best_start = 0
    run_start = run_end = None
    for desc in descriptors:
        if desc['type'] != CONVENTIONAL:
            run_start = run_end = None
            continue
        if run_start is None or desc['base'] != run_end:
            run_start = desc['base']
        run_end = desc['end']
        if run_end - run_start > best_bytes:
            best_bytes = run_end - run_start
            best_start = run_start
    if best_bytes >> 20 != block['best_mib'] or (best_bytes and best_start != block['best_start']):
        raise MemmapError(f'block at line {block["line"]}: largest run summary '
                          f'{block["best_mib"]} MiB @ {block["best_start"]:#x} != '
                          f'{best_bytes >> 20} MiB @ {best_start:#x}')
    # Validate in address order but preserve the firmware order for AllocateWindow.
    block['free_bytes'] = free_bytes
    block['best_run'] = {'start': best_start, 'bytes': best_bytes}


def _descriptor_range(desc, free_only):
    if free_only:
        if desc['type'] != CONVENTIONAL:
            return None
    elif desc['type'] not in USABLE:
        return None
    if desc['size'] == 0:
        return None
    return desc['base'], desc['end']


def darwin_run_end(descriptors, free_only, address, limit):
    while True:
        extended = False
        for desc in descriptors:
            span = _descriptor_range(desc, free_only)
            if span and address < limit:
                start, end = span
                if start <= address < end:
                    address = end
                    extended = True
        if not (extended and address < limit):
            return min(address, limit)


def darwin_allocate_window(descriptors, offset, size):
    """First whole free run that fits, assuming AllocatePages succeeds."""
    for desc in descriptors:
        span = _descriptor_range(desc, True)
        if not span:
            continue
        start, end = span
        candidate = ((start + BLOCK_SIZE - 1) & ~(BLOCK_SIZE - 1)) + offset
        if candidate + size <= darwin_run_end(descriptors, True, end, MAX_U64):
            return candidate
    return None


def darwin_usable_next(descriptors, address, limit):
    result = limit
    for desc in descriptors:
        span = _descriptor_range(desc, False)
        if not span:
            continue
        start, end = span
        if end > address and start < result:
            result = start if start > address else address
    return result


def darwin_window_usable(descriptors, base, size):
    limit = base + size
    if limit > MAX_U64:
        raise MemmapError('window overflows 64-bit address space')
    cursor = base
    usable = 0
    while cursor < limit:
        cursor = darwin_usable_next(descriptors, cursor, limit)
        end = darwin_run_end(descriptors, False, cursor, limit)
        if end <= cursor:
            break
        usable += end - cursor
        cursor = end
    return usable


def darwin_window_start(descriptors, block, offset, head, size, floor=0,
                        skip_usable=MAX_U64, skip_address=0):
    """MemoryWindow.h DarwinWindowStart() 的逐分支移植。"""
    if head == 0 or head > size:
        return 0, 0
    best = 0
    best_usable = 0
    for desc in descriptors:
        span = _descriptor_range(desc, True)
        if not span:
            continue
        start, end = span
        if start < floor:
            start = floor
        if start >= end or start > MAX_U64 - 2 * block:
            continue
        candidate = ((start + block - 1) & ~(block - 1)) + offset
        if candidate >= end or candidate > MAX_U64 - size:
            continue
        if darwin_run_end(descriptors, True, candidate, candidate + head) != candidate + head:
            continue
        usable = darwin_window_usable(descriptors, candidate, size)
        if usable > skip_usable or (usable == skip_usable and candidate <= skip_address):
            continue
        if best == 0 or usable > best_usable or (usable == best_usable and candidate < best):
            best = candidate
            best_usable = usable
    return best, best_usable


def darwin_window_exclusions(descriptors, base, size, capacity):
    """MemoryWindow.h DarwinWindowExclusions() 的移植；返回 (表, 排除字节数)。"""
    if capacity <= 0:
        raise MemmapError('excluded table capacity must be positive')
    limit = base + size
    table = [[0, 0] for _ in range(capacity)]
    count = 0
    excluded = 0
    cursor = base
    while cursor < limit and capacity:
        cursor = darwin_run_end(descriptors, False, cursor, limit)
        if cursor >= limit:
            break
        next_cursor = darwin_usable_next(descriptors, cursor, limit)
        if count < capacity:
            table[count] = [cursor, next_cursor - cursor]
            count += 1
            cursor = next_cursor
            continue
        join = capacity - 1
        least = cursor - (table[join][0] + table[join][1])
        for index in range(capacity - 1):
            gap = table[index + 1][0] - (table[index][0] + table[index][1])
            if gap < least:
                least = gap
                join = index
        if join == capacity - 1:
            table[join][1] = next_cursor - table[join][0]
        else:
            table[join][1] = table[join + 1][0] + table[join + 1][1] - table[join][0]
            for index in range(join + 1, capacity - 1):
                table[index] = list(table[index + 1])
            table[capacity - 1] = [cursor, next_cursor - cursor]
        cursor = next_cursor
    for index in range(capacity):
        if index < count:
            excluded += table[index][1]
        else:
            table[index] = [0, 0]
    return table, excluded, count


def darwin_dynamic_high_window_size(descriptors, block=BLOCK_SIZE, min_window=MIN_WINDOW,
                                    max_window=MAX_WINDOW, fallback_size=WINDOW_SIZE):
    """MemoryWindow.h DarwinDynamicHighWindowSize() 的移植；只用 >= 4 GiB 的可用内存。"""
    if block == 0 or block & (block - 1):
        return fallback_size, {'found': False, 'usable': 0}
    min_start = MAX_U64
    max_end = 0
    usable = 0
    found = False
    for desc in descriptors:
        span = _descriptor_range(desc, False)
        if not span:
            continue
        start, end = span
        if end <= 0x100000000:
            continue
        start = max(start, 0x100000000)
        min_start = min(min_start, start)
        max_end = max(max_end, end)
        usable += end - start
        found = True
    if not found or usable < 0x40000000 or max_end <= min_start:
        return fallback_size, {'found': found, 'min_start': min_start if found else 0,
                               'max_end': max_end, 'usable': usable}
    aligned_start = min_start & ~(block - 1)
    if max_end > MAX_U64 - (block - 1):
        return fallback_size, {'found': found, 'usable': usable}
    aligned_end = (max_end + block - 1) & ~(block - 1)
    span = aligned_end - aligned_start
    if span > max_window:
        span = max_window & ~(block - 1)
    if span < min_window or span & (block - 1):
        return fallback_size, {'found': found, 'min_start': min_start, 'max_end': max_end,
                               'usable': usable}
    return span, {'found': found, 'min_start': min_start, 'max_end': max_end, 'usable': usable}


def dma_report(descriptors, window_base, window_size, limit=DMA_LIMIT):
    """Rk3588Emmc ADMA2 32 位 DMA（<4 GiB）可达性模型。"""
    free_below = [d for d in descriptors if d['type'] == CONVENTIONAL and d['base'] < limit]
    usable_below = [d for d in descriptors if d['type'] in USABLE and d['base'] < limit]
    def clipped_bytes(items):
        return sum(min(d['end'], limit) - d['base'] for d in items)
    runs = []
    for desc in sorted(free_below, key=lambda d: d['base']):
        end = min(desc['end'], limit)
        if runs and desc['base'] == runs[-1][0] + runs[-1][1]:
            runs[-1][1] = end - runs[-1][0]
        else:
            runs.append([desc['base'], end - desc['base']])
    largest = max(runs, key=lambda r: r[1]) if runs else [0, 0]
    window_end = window_base + window_size
    return {
        'adma2_address_bits': 32,
        'dma_limit': limit,
        'free_bytes_below_limit': clipped_bytes(free_below),
        'usable_bytes_below_limit': clipped_bytes(usable_below),
        'free_runs_below_limit': runs,
        'largest_free_run_below_limit': {'base': largest[0], 'bytes': largest[1]},
        'window_fully_below_limit': window_end <= limit,
        'window_part_below_limit': max(0, min(window_end, limit) - window_base),
        'bounce_buffer_possible': largest[1] >= 0x10000,
        'window_dma_safe_without_bounce': window_end <= limit,
    }


def analyze_block(block, window_size=WINDOW_SIZE, head_size=0x4000000, floor=0,
                  excluded_slots=0, kernel_base=0, window_auto=True):
    if not MIN_WINDOW <= window_size <= MAX_WINDOW or window_size % 0x200000:
        raise MemmapError('window size must be 256 MiB to 16 GiB in 2 MiB steps')
    if not 0 <= kernel_base <= MAX_U64 - window_size or kernel_base % PAGE_SIZE:
        raise MemmapError('kernel base must be 4 KiB aligned and fit with the window in 64 bits')
    if not 0 <= excluded_slots <= 4096:
        raise MemmapError('expected 0..4096 excluded slots')
    if not 0 <= floor <= MAX_U64 or (floor and not excluded_slots):
        raise MemmapError('a nonzero window floor requires an excluded table and a valid address')
    if excluded_slots and (head_size <= 0 or head_size % 0x4000):
        raise MemmapError('span head size must be positive and 16 KiB aligned')
    descriptors = block['descriptors']
    offset = kernel_base & (BLOCK_SIZE - 1)
    dynamic_size, dynamic_detail = darwin_dynamic_high_window_size(descriptors, fallback_size=window_size)
    effective_size = window_size
    exclusions = None
    excluded_bytes = 0
    if not excluded_slots:
        candidate = darwin_allocate_window(descriptors, offset, window_size)
        candidate_usable = window_size if candidate is not None else 0
    else:
        if window_auto and kernel_base <= MAX_U64 - dynamic_size:
            effective_size = dynamic_size
        candidate, candidate_usable = darwin_window_start(
            descriptors, BLOCK_SIZE, offset, head_size, effective_size, floor=floor)
        if not candidate and effective_size != window_size:
            # AllocateSpan retries the configured size with a recomputed reserve.
            head_size += max(BLOCK_SIZE, window_size // 64) - max(BLOCK_SIZE, effective_size // 64)
            effective_size = window_size
            if head_size > 0:
                candidate, candidate_usable = darwin_window_start(
                    descriptors, BLOCK_SIZE, offset, head_size, effective_size, floor=floor)
        if candidate:
            table, excluded_bytes, count = darwin_window_exclusions(
                descriptors, candidate, effective_size, excluded_slots)
            exclusions = {'capacity': excluded_slots, 'count': count,
                          'bytes': excluded_bytes, 'ranges': table[:count]}
        else:
            candidate = None
    return {
        'why': block['why'],
        'line': block['line'],
        'descriptor_count': block['descriptor_count'],
        'printed_descriptors': len(descriptors),
        'free_mib': block['free_mib'],
        'largest_run': {'start': block['best_run']['start'], 'mib': block['best_run']['bytes'] >> 20},
        'dynamic_high_window': {'size': dynamic_size, **dynamic_detail},
        'window_model': {
            'allocator': 'AllocateSpan' if excluded_slots else 'AllocateWindow',
            'kernel_base': kernel_base,
            'offset': offset,
            'config_size': window_size,
            'effective_size': effective_size,
            'head_size': head_size if excluded_slots else None,
            'floor': floor,
            'start': candidate,
            'start_hex': f'{candidate:#x}' if candidate is not None else None,
            'end_exclusive': candidate + effective_size if candidate is not None else None,
            'usable_bytes': candidate_usable,
            'excluded': exclusions,
            'excluded_bytes': excluded_bytes,
            'usable_after_exclusions': effective_size - excluded_bytes if candidate is not None else 0,
        },
        'dma': dma_report(descriptors, candidate, effective_size) if candidate is not None else None,
    }


def _to_jsonable_descriptor(desc):
    return {**desc, 'base': f'{desc["base"]:#x}', 'end': f'{desc["end"]:#x}', 'size': desc['size']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log', required=True, help='含 MEMMAP 块的串口日志文件')
    parser.add_argument('--block', choices=['last', 'all'], default='last')
    parser.add_argument('--window-size', type=lambda x: int(x, 0), default=WINDOW_SIZE)
    parser.add_argument('--kernel-base', type=lambda x: int(x, 0), default=0,
                        help='Mach-O 最低非空段虚拟地址，默认按 0 偏移模拟')
    parser.add_argument('--head-size', type=lambda x: int(x, 0), default=0x4000000,
                        help='仅 AllocateSpan 使用，含初次尝试的预留空间')
    parser.add_argument('--no-window-auto', action='store_true', help='模拟 window-auto=0')
    parser.add_argument('--floor', type=lambda x: int(x, 0), default=0)
    parser.add_argument('--excluded-slots', type=int, default=0)
    parser.add_argument('--json-out', help='可选 JSON 报告输出')
    args = parser.parse_args()
    try:
        blocks = parse_memmap_blocks(Path(args.log).read_text(encoding='utf-8', errors='replace'))
        selected = blocks if args.block == 'all' else [blocks[-1]]
        analyses = [analyze_block(block, args.window_size, args.head_size, args.floor,
                                  args.excluded_slots, args.kernel_base, not args.no_window_auto)
                    for block in selected]
    except (OSError, MemmapError) as error:
        print(f'FAIL memmap: {error}', file=sys.stderr)
        return 1
    report = {
        'log': str(args.log), 'block_count': len(blocks), 'selected_blocks': len(selected),
        'blocks': analyses,
        'board_policy': {'writes_board_toml': False, 'example_required': True, 'dram_size_required': '0x0'},
    }
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    failed = False
    for index, analysis in enumerate(analyses, 1):
        window = analysis['window_model']
        status = 'PASS' if window['start'] is not None else 'FAIL'
        failed |= status == 'FAIL'
        print(f"{status} MEMMAP block {index}: why={analysis['why']!r} "
              f"free={analysis['free_mib']} MiB largest={analysis['largest_run']['mib']} MiB "
              f"@{analysis['largest_run']['start']:#x} window={window['start_hex']} "
              f"dynamic={analysis['dynamic_high_window']['size']:#x}")
        if analysis['dma']:
            dma = analysis['dma']
            print(f"  DMA(<4GiB): window_fully_below={dma['window_fully_below_limit']} "
                  f"largest_free={dma['largest_free_run_below_limit']['bytes']:#x} "
                  f"bounce={dma['bounce_buffer_possible']}")
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
