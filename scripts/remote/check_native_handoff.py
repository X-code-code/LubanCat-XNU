#!/usr/bin/env python3
"""主机复核 LubanCat-4 裸内核与临时 ADT。只运行 DarwinBoot 的主机测试，不产出启动包。"""
import argparse
import ctypes
import hashlib
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[2]
BOARD = ROOT / 'board/lubancat4'
LOW_BASE, LOW_END = 0x200000, 0xF0000000  # docs/14、27 第一段 DRAM，含保留页
WINDOW = 0x80000000
BLOCK = 0x2000000


def generate_test_tree(deps, work):
    """仅在临时 DTS 描述第一段 DRAM。原始板级草稿和启动介质均不写入。"""
    sys.path.insert(0, str(deps / 'UniXNU/scripts'))
    from unixnu.devicetree import generate

    config = tomllib.loads((BOARD / 'board.toml').read_text(encoding='utf-8'))
    payload = config['payload']
    if (not config['board']['example'] or 'userdata' in config
            or payload['dram_size'] != '0x0' or payload.get('adt')):
        raise ValueError('expected the original draft without a storage or ADT policy')
    payload['dram_size'] = hex(LOW_END - LOW_BASE)
    payload['adt'] = {'owned_memory_size': hex(WINDOW)}
    dts = (BOARD / 'dts/lubancat4.dts').read_text(encoding='utf-8')
    dts += f'''
/ {{
    /delete-node/ memory@0;
    memory@{LOW_BASE:x} {{
        device_type = "memory";
        reg = <0 {LOW_BASE:#x} 0 {LOW_END - LOW_BASE:#x}>;
    }};
}};
'''
    dtb = work / 'temporary.dtb'
    subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb', '-i', deps / 'UniXNU-rk3588-common/dts',
                    '-o', dtb, '-'], input=dts.encode(), check=True)
    blob = generate(dtb, config)
    checks = runpy.run_path(str(BOARD / 'scripts/check-board.py'))
    checks['check_console_args'](payload['kernel_args'])
    checks['check_uart_adt'](blob)
    check_nodes(checks['read_adt'](blob))
    return blob


def check_nodes(nodes):
    """核对 ArmCpu::mapGic、PSCI、计时和裸内核的 ADT 输入。"""
    chosen = nodes['/device-tree/chosen']
    if (chosen['dram-base'] != struct.pack('<Q', LOW_BASE)
            or chosen['dram-size'] != struct.pack('<Q', LOW_END - LOW_BASE)
            or len(chosen['random-seed']) != 256
            or set(nodes['/device-tree/chosen/memory-map']) != {'name'}):
        raise ValueError('unexpected DRAM, random seed length or sidecar placeholders')
    arm = '/device-tree/arm-io'
    child, base, size = struct.unpack('<QQQ', nodes[arm]['ranges'])
    gic = nodes[arm + '/intc']
    dist, ds, redist, rs = struct.unpack('<QQQQ', gic['reg'])
    if (child or max(dist + ds, redist + rs) > size
            or (base + dist, ds, base + redist, rs) != (0xFE600000, 0x10000, 0xFE680000, 0x100000)
            or gic['compatible'] != b'arm,gic-v3\0'
            or gic['redistributor-stride'] != struct.pack('<Q', 0x20000)):
        raise ValueError('wrong GICv3 regions or stride')
    if nodes['/device-tree/psci']['method'] != b'smc\0':
        raise ValueError('expected PSCI SMC')
    affinity = [0x400, 0x500, 0x600, 0x700, 0, 0x100, 0x200, 0x300]
    cpu_paths = {p for p in nodes if p.startswith('/device-tree/cpus/')}
    if len(cpu_paths) != len(affinity):
        raise ValueError('expected eight CPUs')
    for i, mpidr in enumerate(affinity):
        cpu = nodes[f'/device-tree/cpus/cpu{i}']
        if (cpu['reg'] != struct.pack('<I', mpidr) or cpu['device_type'] != b'cpu\0'
                or cpu['timebase-frequency'] != struct.pack('<I', 24000000)):
            raise ValueError(f'wrong CPU affinity, type or timebase at cpu{i}')


def check_layout(harness, kernel, address, tree_size):
    # The upstream ParseKernel test has already checked load command and segment bounds.
    data = kernel.read_bytes()
    if struct.unpack_from('<II', data, 8) != (0, 2):
        raise ValueError('expected plain arm64 MH_EXECUTE')
    ranges = []
    pos = 32
    for _ in range(struct.unpack_from('<I', data, 16)[0]):
        command, length = struct.unpack_from('<II', data, pos)
        if command == 0x19:  # LC_SEGMENT_64
            va, size = struct.unpack_from('<QQ', data, pos + 24)
            if size:
                ranges.append((va, va + size))
        pos += length
    base = min(start for start, _ in ranges)
    span = max(end for _, end in ranges) - base
    if address < LOW_BASE or address + WINDOW > LOW_END or address % BLOCK != base % BLOCK:
        raise ValueError('candidate outside low bank or mismatched kernel offset, rerun memmap_model.py')
    out = (ctypes.c_uint64 * 7)()
    harness['lib'].layout_test(address, span, tree_size, 0, 0, 0, 0, out)
    if out[6] > WINDOW - BLOCK or any(a % 0x4000 for a in out[:6]):
        raise ValueError('DarwinBoot PlaceImage size or alignment failure')
    print(f'PASS {kernel.name} sha256={hashlib.sha256(data).hexdigest()} va={base:#x} span={span:#x} '
          f'candidate={address:#x} args={out[0]:#x} tree={out[1]:#x} used={out[6]:#x}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--physical-base', type=lambda s: int(s, 0), required=True,
                        help='从 memmap_model.py 取得的低地址窗口候选起点')
    parser.add_argument('kernels', nargs='+', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('DarwinBoot host tests require Python assertions')
    root = Path(os.environ['CAT_ROOT']).resolve()
    deps = root / 'third_party'
    tests = deps / 'DarwinBoot/Test'
    # Upstream tests compile their C parsers under TemporaryDirectory.
    tempfile.tempdir = str(root / 'experiments')
    os.environ['TMPDIR'] = tempfile.tempdir
    with tempfile.TemporaryDirectory(prefix='handoff-') as tmp:
        blob = generate_test_tree(deps, Path(tmp))
    subprocess.run([sys.executable, '-B', tests / 'test-kernel-parser.py', *args.kernels], check=True)
    # Linux needs the sanitizer runtime for the upstream clang-built shared object.
    ctypes.CDLL('libubsan.so.1', mode=ctypes.RTLD_GLOBAL)
    harness = runpy.run_path(str(tests / 'test-adt-window.py'))
    accepted, size, excluded, count, inputs, floor = harness['parse_all'](blob)
    if (not accepted or size != WINDOW or count or floor or excluded != harness['none']
            or inputs != harness['none']):
        raise ValueError('DarwinBoot rejected the temporary ADT or selected another allocation mode')
    print(f'PASS temporary ADT {len(blob)} bytes, GICv3, PSCI, 8 CPUs, 24 MHz, window={size:#x}')
    for kernel in args.kernels:
        check_layout(harness, kernel, args.physical_base, len(blob))
    print('Host parsers only. No AllocatePages, ExitBootServices or kernel execution.')


if __name__ == '__main__':
    main()
