#!/usr/bin/env python3
"""离线解析 UEFI/DarwinBoot/XNU 串口日志（含只读探针、MEMMAP、panic 与启动拒绝）。

只读取日志文本，不连接开发板、不执行任何固件或内核。输出结构化 JSON 摘要。
"""
import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ANSI_RE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
TIMESTAMP_RE = re.compile(r'^\[\s*\d+(?:\.\d+)?\]\s*')
REG_RE = re.compile(r'^Catintosh ([A-Za-z0-9_]+) 0x([0-9a-fA-F]{1,16})$')
PROBE_ANNOUNCE = 'CatintoshProbe: BSP read-only CPU ID dump'

PATTERNS = {
    'loader': re.compile(r'^DARWINBOOT: loader v2 installed EL(\d+)$'),
    'handoff': re.compile(
        r'^DARWINBOOT: ARM64 va=0x([0-9a-fA-F]+) pa=0x([0-9a-fA-F]+) '
        r'args=0x([0-9a-fA-F]+) entry=0x([0-9a-fA-F]+) owned=0x([0-9a-fA-F]+)$'),
    'window_auto': re.compile(
        r'^DARWINBOOT: window auto 0x([0-9a-fA-F]+) \(config 0x([0-9a-fA-F]+), '
        r'high 0x([0-9a-fA-F]+)\.\.0x([0-9a-fA-F]+) usable 0x([0-9a-fA-F]+)\)$'),
    'window_head': re.compile(
        r'^DARWINBOOT: window head=0x([0-9a-fA-F]+) usable=0x([0-9a-fA-F]+) '
        r'excluded ranges=(\d+) of (\d+)$'),
    'excluded': re.compile(r'^DARWINBOOT: excluded 0x([0-9a-fA-F]+) \+ 0x([0-9a-fA-F]+)$'),
    'outside': re.compile(r'^DARWINBOOT: outside 0x([0-9a-fA-F]+) \+ 0x([0-9a-fA-F]+)$'),
    'video': re.compile(
        r'^DARWINBOOT: video base=0x([0-9a-fA-F]+) display=(\d+) row=(\d+) '
        r'width=(\d+) height=(\d+) depth=(\d+)$'),
    'command_line': re.compile(r'^DARWINBOOT: command line: (.*)$'),
    'boot_refused': re.compile(r'^DARWINBOOT: boot refused: (.*)$'),
    'payload_disk': re.compile(
        r'^DARWINBOOT: payload disk (0x[0-9a-fA-F]+) \+ (0x[0-9a-fA-F]+) type (-?\d+) state ([0-9a-fA-F]+) usable (0x[0-9a-fA-F]+)$'),
    'initrd_buffer': re.compile(
        r'^DARWINBOOT: initrd buffer (0x[0-9a-fA-F]+) \+ (0x[0-9a-fA-F]+) type (-?\d+) state ([0-9a-fA-F]+) usable (0x[0-9a-fA-F]+)$'),
    'outside_summary': re.compile(
        r'^DARWINBOOT: free memory outside the window: (\d+) ranges of (\d+), (0x[0-9a-fA-F]+) bytes '
        r'\(fdt=(0x[0-9a-fA-F]+) bs=(\d+) splash-tail=(0x[0-9a-fA-F]+) pil=(0x[0-9a-fA-F]+)\)$'),
}
PANIC_RE = re.compile(r'^(?:kernel\s+panic\b|panic\b|\*\*\* Panic Report \*\*\*)', re.I)


def load_memmap_model():
    path = HERE / 'memmap_model.py'
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location('memmap_model_for_serial', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def normalize_lines(text):
    text = ANSI_RE.sub('', text)
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    lines = []
    for raw in text.split('\n'):
        raw = TIMESTAMP_RE.sub('', raw).strip('\x00')
        if '\f' in raw:
            for piece in raw.split('\f'):
                lines.append(piece.strip())
        else:
            lines.append(raw)
    # 本板 UEFI 控制台在第 100 列折行。只合并已知字段，留空续行以保留后续事件行号。
    for i in range(len(lines) - 1):
        line, tail = lines[i], lines[i + 1]
        if len(line) != 100:
            continue
        handoff = PATTERNS['handoff'].fullmatch(line)
        if handoff and re.fullmatch(r'[0-9a-fA-F]{1,4}', tail):
            owned = int(handoff.group(5) + tail, 16)
            # DarwinBoot WindowSize.h：256 MiB 至 16 GiB，按 2 MiB 对齐。
            if not (0x10000000 <= owned <= 0x400000000 and owned % 0x200000 == 0):
                continue
        elif not (PATTERNS['command_line'].fullmatch(line) and re.fullmatch(
                r'[A-Za-z0-9_-]*=\S+(?: +(?:[\w.-]+=\S+|-[\w.-]+))*', tail)):
            continue
        lines[i], lines[i + 1] = line + tail, ''
    return lines


def parse_serial_text(text, source='<text>'):
    lines = normalize_lines(text)
    report = {
        'source': source, 'lines_total': len(lines),
        'probe': {'announcement': False, 'registers': {}, 'duplicate_registers': [],
                  'malformed_lines': []},
        'darwinboot': {
            'loader_el': None, 'handoff': None, 'window_auto': None, 'window_head': None,
            'excluded': [], 'outside': [], 'video': None, 'command_line': None,
            'handoff_to_kernel': False, 'boot_refused': [], 'ebs_fail': [],
            'payload_disk': None, 'initrd_buffer': None, 'outside_summary': None,
        },
        'memmap': {'block_count': 0, 'blocks': [], 'error': None},
        'panics': [], 'errors': [], 'warnings': [], 'events': [],
    }
    for number, line in enumerate(lines, 1):
        if not line:
            continue
        if line == PROBE_ANNOUNCE or line.startswith(PROBE_ANNOUNCE):
            report['probe']['announcement'] = True
            report['events'].append({'line': number, 'kind': 'probe_announce'})
            continue
        match = REG_RE.match(line)
        if match:
            name, hex_value = match.group(1), match.group(2)
            value = int(hex_value, 16)
            if name in report['probe']['registers']:
                report['probe']['duplicate_registers'].append({'line': number, 'register': name,
                                                               'value': value})
            report['probe']['registers'][name] = value
            report['events'].append({'line': number, 'kind': 'probe_register', 'register': name})
            continue
        if line.startswith('Catintosh ') and ' 0x' in line:
            report['probe']['malformed_lines'].append({'line': number, 'text': line[:200]})
            report['warnings'].append({'line': number, 'kind': 'malformed_probe_line'})
            continue
        if line == 'DARWINBOOT: hand-off to the kernel' or line.startswith('DARWINBOOT: hand-off to the kernel'):
            report['darwinboot']['handoff_to_kernel'] = True
            report['events'].append({'line': number, 'kind': 'darwinboot_handoff'})
            continue
        if line.startswith('EBS FAIL') or line.startswith('DARWINBOOT: EBS FAIL'):
            report['darwinboot']['ebs_fail'].append({'line': number, 'text': line})
            report['errors'].append({'line': number, 'kind': 'ebs_fail', 'text': line})
            continue
        matched = False
        for kind, pattern in PATTERNS.items():
            match = pattern.match(line)
            if not match:
                continue
            matched = True
            groups = match.groups()
            if kind == 'loader':
                report['darwinboot']['loader_el'] = int(groups[0])
            elif kind == 'handoff':
                keys = ('va', 'pa', 'args', 'entry', 'owned')
                report['darwinboot']['handoff'] = {
                    key: int(value, 16) for key, value in zip(keys, groups)}
            elif kind == 'window_auto':
                report['darwinboot']['window_auto'] = {
                    'size': int(groups[0], 16), 'config': int(groups[1], 16),
                    'high_min': int(groups[2], 16), 'high_max': int(groups[3], 16),
                    'usable': int(groups[4], 16)}
            elif kind == 'window_head':
                report['darwinboot']['window_head'] = {
                    'head': int(groups[0], 16), 'usable': int(groups[1], 16),
                    'excluded_ranges': int(groups[2]), 'capacity': int(groups[3])}
            elif kind in ('excluded', 'outside'):
                report['darwinboot'][kind].append(
                    {'base': int(groups[0], 16), 'size': int(groups[1], 16)})
            elif kind == 'video':
                report['darwinboot']['video'] = {
                    'base': int(groups[0], 16), 'display': int(groups[1]), 'row_bytes': int(groups[2]),
                    'width': int(groups[3]), 'height': int(groups[4]), 'depth': int(groups[5])}
            elif kind == 'command_line':
                report['darwinboot']['command_line'] = groups[0]
            elif kind == 'boot_refused':
                report['darwinboot']['boot_refused'].append({'line': number, 'text': groups[0]})
                report['errors'].append({'line': number, 'kind': 'boot_refused', 'text': line})
            elif kind in ('payload_disk', 'initrd_buffer'):
                report['darwinboot'][kind] = {
                    'base': int(groups[0], 16), 'size': int(groups[1], 16),
                    'type': int(groups[2]), 'state': groups[3], 'usable': int(groups[4], 16)}
            elif kind == 'outside_summary':
                report['darwinboot']['outside_summary'] = {
                    'ranges': int(groups[0]), 'capacity': int(groups[1]), 'bytes': int(groups[2], 16),
                    'fdt': int(groups[3], 16), 'boot_services': int(groups[4]),
                    'splash_tail': int(groups[5], 16), 'pil': int(groups[6], 16)}
            report['events'].append({'line': number, 'kind': 'darwinboot_' + kind})
            break
        if matched:
            continue
        if line.startswith('DARWINBOOT:'):
            report['events'].append({'line': number, 'kind': 'darwinboot_other', 'text': line[:200]})
            continue
        if PANIC_RE.match(line):
            report['panics'].append({'line': number, 'text': line})
            report['errors'].append({'line': number, 'kind': 'panic', 'text': line})
            report['events'].append({'line': number, 'kind': 'panic'})
            continue
    module = load_memmap_model()
    if module is not None:
        try:
            blocks = module.parse_memmap_blocks('\n'.join(lines))
            report['memmap']['block_count'] = len(blocks)
            report['memmap']['blocks'] = [{
                'line': block['line'], 'why': block['why'],
                'descriptor_count': block['descriptor_count'], 'free_mib': block['free_mib'],
                'best_mib': block['best_mib'], 'best_start': block['best_start'],
            } for block in blocks]
        except module.MemmapError as error:
            if 'no MEMMAP block found' not in str(error):
                report['memmap']['error'] = str(error)
                report['warnings'].append({'kind': 'memmap_parse_error', 'text': str(error)})
    report['summary'] = {
        'probe_seen': report['probe']['announcement'] or bool(report['probe']['registers']),
        'probe_register_count': len(report['probe']['registers']),
        'el2_registers_present': all(reg in report['probe']['registers']
                                     for reg in ('HCR_EL2', 'SCTLR_EL2', 'TCR_EL2')),
        'darwinboot_handoff_seen': bool(report['darwinboot']['handoff']),
        'handoff_to_kernel': report['darwinboot']['handoff_to_kernel'],
        'memmap_block_count': report['memmap']['block_count'],
        'panic_count': len(report['panics']),
        'error_count': len(report['errors']),
        'warning_count': len(report['warnings']),
    }
    return report


def parse_serial_file(path):
    return parse_serial_text(Path(path).read_text(encoding='utf-8', errors='replace'), str(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log', required=True)
    parser.add_argument('--json-out')
    args = parser.parse_args()
    try:
        report = parse_serial_file(args.log)
    except OSError as error:
        print(f'FAIL serial log: {error}', file=sys.stderr)
        return 1
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    summary = report['summary']
    print(f"PARSED serial log: lines={report['lines_total']} probe_regs={summary['probe_register_count']} "
          f"memmap_blocks={summary['memmap_block_count']} handoff={summary['handoff_to_kernel']} "
          f"panics={summary['panic_count']} errors={summary['error_count']} warnings={summary['warning_count']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
