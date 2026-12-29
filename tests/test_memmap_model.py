"""MEMMAP 解析器、DarwinBoot 内存窗口模型与 DMA 模型回归测试。"""
import importlib.util
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('memmap_model', ROOT / 'scripts/remote/memmap_model.py')
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def desc(base, size, kind):
    return {'base': base, 'end': base + size, 'size': size, 'type': kind,
            'type_name': MOD.TYPE_NAMES[kind]}


def header(why, count, free_mib, best_mib, best_start):
    return (f'MEMMAP: {why}, {count} descriptors, {free_mib} MiB conventional, '
            f'largest run {best_mib} MiB at 0x{best_start:x}')


def line(base, end, kind_name=None):
    mib = (end - base) >> 20
    return f'MEMMAP:   0x{base:x}-0x{end:x}  {mib} MiB  {kind_name}'


SAMPLE = '\n'.join([
    header('at ExitBootServices', 3, 6656, 3584, 0x120000000),
    line(0x40000000, 0x100000000, 'free'),
    line(0x100000000, 0x120000000, 'reserved'),
    line(0x120000000, 0x200000000, 'free'),
]) + '\n'
KERNEL_BASE = 0xFFFFFFF007004000


class MemmapParsing(unittest.TestCase):
    def test_parse_and_summary(self):
        blocks = MOD.parse_memmap_blocks(SAMPLE)
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block['why'], 'at ExitBootServices')
        self.assertEqual(block['descriptor_count'], 3)
        self.assertEqual(block['free_bytes'], 6656 << 20)
        self.assertEqual(block['best_run'], {'start': 0x120000000, 'bytes': 3584 << 20})
        self.assertEqual(len(block['descriptors']), 3)

    def test_multiple_blocks(self):
        other = SAMPLE.replace('at ExitBootServices', 'changed').replace(
            '6656 MiB conventional, largest run 3584 MiB at 0x120000000',
            '3072 MiB conventional, largest run 3072 MiB at 0x40000000').replace(
            line(0x120000000, 0x200000000, 'free'), line(0x120000000, 0x200000000, 'reserved'))
        text = 'boot log\n' + SAMPLE + 'between\n' + other
        blocks = MOD.parse_memmap_blocks(text)
        self.assertEqual([b['why'] for b in blocks], ['at ExitBootServices', 'changed'])
        self.assertEqual(blocks[1]['free_bytes'], 3072 << 20)

    def test_uefi_screen_prefixes_keep_line_numbers_and_checks(self):
        text = 'boot\r\n\x1b[25;:0H' + SAMPLE + 'Shell>    \x1b[40m' + SAMPLE
        text += 'or any other key to continue.' + SAMPLE.replace('MEMMAP:   ', '\x1b[1mMEMMAP:   ')
        self.assertEqual([b['line'] for b in MOD.parse_memmap_blocks(text)], [2, 6, 10])
        for record in ['Shell> MEMMAP: truncated', '\x1b[40mMEMMAP:   0x0-invalid']:
            with self.subTest(record=record), self.assertRaisesRegex(MOD.MemmapError, 'line 14'):
                MOD.parse_memmap_blocks(text + record)

    def test_errors(self):
        cases = [
            'no memmap here\n',
            SAMPLE.replace('6656 MiB conventional', '6655 MiB conventional'),
            SAMPLE.replace('3584 MiB at 0x120000000', '3072 MiB at 0x120000000'),
            SAMPLE.replace('3584 MiB at 0x120000000', '3584 MiB at 0x121000000'),
            SAMPLE.replace(line(0x100000000, 0x120000000, 'reserved'),
                           line(0xF0000000, 0x120000000, 'reserved')),
            SAMPLE.replace('  reserved', '  bogus'),
            SAMPLE.replace('3584 MiB', '3534 MiB'),
            SAMPLE.replace('  free\n', '  free trailing\n'),
            SAMPLE.replace('MEMMAP:   0x40000000', 'MEMMAP: 0x40000000'),
            line(0x1000, 0x2000, 'free') + '\n',
        ]
        for bad in cases:
            with self.subTest(text=bad[:80]), self.assertRaises(MOD.MemmapError):
                MOD.parse_memmap_blocks(bad)


class WindowModel(unittest.TestCase):
    def test_lubancat_shell_window_and_descriptor_order(self):
        ranges = [line(0x40000000, 0xED1E0000, 'free'), line(0x100000000, 0x200000000, 'free')]
        for order, expected in [(ranges, 0x41004000), (ranges[::-1], 0x101004000)]:
            text = '\n'.join([header('changed', 2, 6865, 4096, 0x100000000), *order])
            block, = MOD.parse_memmap_blocks(text)
            analysis = MOD.analyze_block(block, 0x80000000, kernel_base=KERNEL_BASE)
            window = analysis['window_model']
            self.assertEqual(window['allocator'], 'AllocateWindow')
            self.assertEqual(window['offset'], 0x1004000)
            self.assertEqual(window['start'], expected)
            self.assertEqual(window['end_exclusive'], expected + 0x80000000)
            self.assertEqual(analysis['dma']['window_dma_safe_without_bounce'], expected < MOD.DMA_LIMIT)

    def test_whole_window_requires_contiguous_free_pages_including_offset(self):
        left = desc(0x40000000, 0x40000000, MOD.CONVENTIONAL)
        right = desc(0x80000000, 0x40000000, MOD.CONVENTIONAL)
        self.assertEqual(MOD.darwin_allocate_window([right, left], 0, 0x80000000), left['base'])
        self.assertIsNone(MOD.darwin_allocate_window([left, right], 0x1004000, 0x80000000))
        block, = MOD.parse_memmap_blocks(SAMPLE)
        report = MOD.analyze_block(block, 0x100000000)
        self.assertIsNone(report['window_model']['start'])
        self.assertIsNone(report['dma'])
        # Even loader data is unavailable to AllocatePages, unlike DescribeWindow.
        loaded = desc(0x80000000, 0x40000000, MOD.MEM_TYPES['loader data'])
        self.assertIsNone(MOD.darwin_allocate_window([left, loaded], 0, 0x80000000))

    def test_excluded_span_offset_fallback_and_real_usable_count(self):
        block, = MOD.parse_memmap_blocks(SAMPLE)
        w = MOD.analyze_block(block, excluded_slots=4, kernel_base=KERNEL_BASE)['window_model']
        self.assertEqual(w['allocator'], 'AllocateSpan')
        self.assertEqual(w['start'], 0x121004000)
        self.assertEqual(w['excluded_bytes'], 0x1004000)
        self.assertEqual(w['usable_after_exclusions'], 0xE0000000 - 0x1004000)
        w = MOD.analyze_block(block, excluded_slots=1, window_auto=False)['window_model']
        self.assertEqual(w['effective_size'], MOD.WINDOW_SIZE)
        self.assertEqual(w['start'], 0x40000000)
        low, = MOD.parse_memmap_blocks('\n'.join([
            header('changed', 1, 768, 768, 0x40000000), line(0x40000000, 0x70000000, 'free')]))
        w = MOD.analyze_block(low, 0x20000000, excluded_slots=1)['window_model']
        self.assertEqual(w['effective_size'], 0x20000000)

    def test_span_retries_config_size_with_smaller_reserve(self):
        # Force a dynamic 4 GiB window over a sparse high bank with no 80 MiB run.
        starts = [0x100000000 + i * 0x8000000 for i in range(32)]
        block, = MOD.parse_memmap_blocks('\n'.join([
            header('changed', 34, 33 * 48 + 1, 48, 0x40000000),
            line(0x40000000, 0x43000000, 'free'),
            *(line(start, start + 0x3000000, 'free') for start in starts),
            line(0x1FFF00000, 0x200000000, 'free')]))
        w = MOD.analyze_block(block, head_size=0x5000000, excluded_slots=4)['window_model']
        self.assertEqual((w['effective_size'], w['head_size'], w['start']),
                         (MOD.WINDOW_SIZE, 0x3000000, 0x1F0000000))
        self.assertEqual(w['usable_after_exclusions'], 97 << 20)

    def test_invalid_adt_window_options(self):
        block, = MOD.parse_memmap_blocks(SAMPLE)
        for args in [dict(window_size=0), dict(window_size=0x10001000), dict(window_size=MOD.MAX_WINDOW + 1),
                     dict(kernel_base=0x123), dict(kernel_base=0xFFFFFFFFFFFFF000),
                     dict(floor=0x100000000), dict(excluded_slots=-1), dict(excluded_slots=4097),
                     dict(excluded_slots=1, head_size=0x1001)]:
            with self.subTest(args=args), self.assertRaises(MOD.MemmapError):
                MOD.analyze_block(block, **args)

    def test_dma_limit_is_exclusive(self):
        for extra, safe in [(0, True), (0x1000, False)]:
            dma = MOD.dma_report([], 0x80000000, 0x80000000 + extra)
            self.assertEqual(dma['window_dma_safe_without_bounce'], safe)
            self.assertEqual(dma['window_fully_below_limit'], safe)
            self.assertEqual(dma['window_part_below_limit'], 0x80000000)

    def test_usable_and_run_end(self):
        map_ = [
            desc(0x0, 0x10000000, MOD.CONVENTIONAL),
            desc(0x10000000, 0x1000000, MOD.MEM_TYPES['reserved']),
            desc(0x11000000, 0x0F000000, MOD.CONVENTIONAL),
            desc(0x20000000, 0x1000000, MOD.MEM_TYPES['loader code']),
        ]
        self.assertEqual(MOD.darwin_window_usable(map_, 0, 0x20000000), 0x10000000 + 0x0F000000)
        self.assertEqual(MOD.darwin_run_end(map_, False, 0, 0x30000000), 0x10000000)
        self.assertEqual(MOD.darwin_run_end(map_, True, 0, 0x30000000), 0x10000000)
        self.assertEqual(MOD.darwin_usable_next(map_, 0x10000000, 0x30000000), 0x11000000)

    def test_window_start_alignment_and_floor(self):
        map_ = [desc(0x20000000, 0x20000000, MOD.CONVENTIONAL)]
        start, usable = MOD.darwin_window_start(map_, MOD.BLOCK_SIZE, 0x100000, 0x4000000, 0x10000000)
        self.assertEqual(start, 0x20100000)
        self.assertEqual(usable, 0x10000000)
        start, usable = MOD.darwin_window_start(map_, MOD.BLOCK_SIZE, 0x100000, 0x4000000, 0x10000000,
                                                floor=0x28000000)
        self.assertEqual(start, 0x28100000)  # floor is itself aligned, offset added
        self.assertEqual(usable, 0x10000000)
        self.assertEqual(MOD.darwin_window_start(map_, MOD.BLOCK_SIZE, 0, 0x50000000, 0x10000000),
                         (0, 0))
        # head must be one contiguous free run
        split = [desc(0x20000000, 0x02000000, MOD.CONVENTIONAL),
                 desc(0x22000000, 0x02000000, MOD.MEM_TYPES['reserved']),
                 desc(0x24000000, 0x02000000, MOD.CONVENTIONAL)]
        self.assertEqual(MOD.darwin_window_start(split, MOD.BLOCK_SIZE, 0, 0x4000000, 0x10000000),
                         (0, 0))
        # usable ranking prefers a window with more usable bytes, then lower address
        ranked = [desc(0x10000000, 0x10000000, MOD.CONVENTIONAL),
                  desc(0x20000000, 0x08000000, MOD.CONVENTIONAL),
                  desc(0x28000000, 0x10000000, MOD.MEM_TYPES['reserved'])]
        start, usable = MOD.darwin_window_start(ranked, MOD.BLOCK_SIZE, 0, 0x4000000, 0x10000000)
        self.assertEqual(start, 0x10000000)
        self.assertEqual(usable, 0x10000000)

    def test_exclusions_and_capacity_join(self):
        map_ = [
            desc(0x0, 0x10000000, MOD.CONVENTIONAL),
            desc(0x10000000, 0x1000000, MOD.MEM_TYPES['reserved']),
            desc(0x11000000, 0x0F000000, MOD.CONVENTIONAL),
        ]
        table, excluded, count = MOD.darwin_window_exclusions(map_, 0, 0x20000000, 4)
        self.assertEqual(count, 1)
        self.assertEqual(excluded, 0x1000000)
        self.assertEqual(table[:count], [[0x10000000, 0x1000000]])
        self.assertTrue(all(pair == [0, 0] for pair in table[1:]))
        # capacity 1 joins the 16 MiB reserved range with the following usable? It can only keep one range;
        # with one exclusion and no overflow the range stays 16 MiB.
        table, excluded, count = MOD.darwin_window_exclusions(map_, 0, 0x20000000, 1)
        self.assertEqual((count, excluded, table), (1, 0x1000000, [[0x10000000, 0x1000000]]))
        # Two gaps with capacity 1: the later gap joins the first or replaces it with least-gap rule.
        map2 = [
            desc(0x0, 0x01000000, MOD.CONVENTIONAL),
            desc(0x01000000, 0x00100000, MOD.MEM_TYPES['reserved']),  # small gap
            desc(0x01100000, 0x01000000, MOD.CONVENTIONAL),
            desc(0x02100000, 0x01000000, MOD.MEM_TYPES['reserved']),  # large gap
            desc(0x03100000, 0x01000000, MOD.CONVENTIONAL),
        ]
        table, excluded, count = MOD.darwin_window_exclusions(map2, 0, 0x04100000, 1)
        self.assertEqual(count, 1)
        self.assertEqual(excluded, 0x02100000)  # covers both gaps and everything between

    def test_dynamic_high_window_and_dma(self):
        size, detail = MOD.darwin_dynamic_high_window_size([
            desc(0x100000000, 0x08000000, MOD.CONVENTIONAL),
            desc(0x180000000, 0x01000000, MOD.CONVENTIONAL),
        ])
        self.assertEqual(detail['found'], True)
        self.assertGreaterEqual(size, MOD.MIN_WINDOW)
        self.assertEqual(size % MOD.BLOCK_SIZE, 0)
        fallback, detail = MOD.darwin_dynamic_high_window_size([
            desc(0x100000000, 0x00100000, MOD.CONVENTIONAL),
        ])
        self.assertEqual(fallback, MOD.WINDOW_SIZE)
        self.assertFalse(detail['found'] and detail['usable'] >= 0x40000000)
        dma = MOD.dma_report([desc(0x40000000, 0x30000000, MOD.CONVENTIONAL)], 0x40000000, 0x10000000)
        self.assertTrue(dma['window_fully_below_limit'])
        self.assertTrue(dma['bounce_buffer_possible'])
        high = MOD.dma_report([desc(0x100000000, 0x40000000, MOD.CONVENTIONAL)], 0x100000000, 0x10000000)
        self.assertFalse(high['window_fully_below_limit'])
        self.assertEqual(high['free_bytes_below_limit'], 0)
        self.assertFalse(high['bounce_buffer_possible'])

    def test_cli_and_board_invariants(self):
        board = ROOT / 'board/lubancat4/board.toml'
        before = board.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'serial.log'
            out = Path(tmp) / 'report.json'
            out_excluded = Path(tmp) / 'report-excluded.json'
            log.write_text('prefix\n' + SAMPLE)
            result = subprocess.run(
                [sys.executable, '-B', str(ROOT / 'scripts/remote/memmap_model.py'),
                 '--log', str(log), '--json-out', str(out)],
                text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('PASS MEMMAP', result.stdout)
            report = json.loads(out.read_text())
            analysis = report['blocks'][0]
            self.assertEqual(analysis['window_model']['start'], 0x40000000)
            self.assertIsNone(analysis['window_model']['excluded'])
            self.assertTrue(analysis['dma']['window_fully_below_limit'])
            # excluded-range tables enable DarwinBoot's dynamic high-bank window: 3.5 GiB
            # window over 4 GiB wins, while a 3 GiB free run below 4 GiB still allows a
            # 64 KiB bounce buffer.
            result = subprocess.run(
                [sys.executable, '-B', str(ROOT / 'scripts/remote/memmap_model.py'),
                 '--log', str(log), '--json-out', str(out_excluded), '--excluded-slots', '4'],
                text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            excluded = json.loads(out_excluded.read_text())['blocks'][0]
            self.assertEqual(excluded['dynamic_high_window']['size'], 0xE0000000)
            self.assertEqual(excluded['window_model']['start'], 0x120000000)
            self.assertFalse(excluded['dma']['window_fully_below_limit'])
            self.assertTrue(excluded['dma']['bounce_buffer_possible'])
        self.assertEqual(board.read_bytes(), before)
        parsed = tomllib.loads(before.decode())
        self.assertIs(parsed['board']['example'], True)
        self.assertEqual(parsed['payload']['dram_size'], '0x0')


if __name__ == '__main__':
    unittest.main()
