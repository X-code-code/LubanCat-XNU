#!/usr/bin/env python3
"""为 LubanCat-4 生成并独立回读校验最小单核 XNU 诊断启动载荷包。

设计原则：
  - 不修改 board/lubancat4/board.toml、正式 DTS 或任何上游缓存（third_party/）。
  - 接受任意 --kernel 路径，不硬编码内核大小或哈希（兼容 prelinked 占位及后续 source 内核）。
  - 仅在临时目录编译单段 DRAM DTS 并调用锁定版 UniXNU devicetree.generate() 生成 ADT。
  - 生成严格符合 UniXNULib Toml.c 子集的 \\EFI\\UniXNU\\unixnu.toml（无自动启动、保留退出与 UEFI Shell）。
  - 打包后重新从磁盘独立回读 kernel.macho、kernel.macho.adt、unixnu.toml 与 SHA256SUMS 做完整核对。
  - 不打印、不落盘报告中的 random-seed 原始值；可选 --fat-image 仅生成普通离线文件，禁止操作物理介质。
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[2]
BOARD = ROOT / 'board/lubancat4'

DEFAULT_DRAM_BASE = 0x00200000
DEFAULT_DRAM_SIZE = 0xEFE00000
DEFAULT_OWNED_WINDOW = 0x80000000
DEFAULT_CMDLINE = (
    '-v serial=3 debug=0x10014e -enable_kprintf_spam '
    'cpus=1 sheng-smp=0 startup_debug=1'
)
FAT_EPOCH = 315532800  # 1980-01-01T00:00:00Z
MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
MH_EXECUTE = 2
MH_FILESET = 12
LC_SEGMENT_64 = 0x19
LC_UNIXTHREAD = 0x5
ARM_THREAD_STATE64 = 6
ARM_THREAD_STATE64_COUNT = 68
KERNEL_LIMIT = 256 * 1024 * 1024
DEFAULT_WINDOW_CHECK = 256 * 1024 * 1024
MAX_SEGMENTS = 64
MAX_CMDLINE_BYTES = 1000
EXPECTED_AFFINITY = [0x400, 0x500, 0x600, 0x700, 0x000, 0x100, 0x200, 0x300]
FORBIDDEN_SIDECARS = ('RAMDisk', 'PackedRAMDisk', 'TrustCache', 'GpuAddon', 'RootPolicies')
ALWAYS_FORBIDDEN_SIDECARS = ('RAMDisk', 'PackedRAMDisk', 'GpuAddon', 'RootPolicies')
TRUSTCACHE_LIMIT = 16 * 1024 * 1024
FORBIDDEN_ADT_CHOSEN = (
    'darwinboot-memory-excluded',
    'darwinboot-memory-floor',
    'darwinboot-memory-outside',
    'darwinboot-loader-inputs',
    'root-matching',
)
# Matches UniXNU/scripts/unixnu/payload.py check_args() and DarwinBoot.c CommandLine rules.
ARG_TOKEN_RE = re.compile(r'^[A-Za-z0-9_.\-]+(=[A-Za-z0-9_.,/\-:=]+)?$')
PAYLOAD_REL_TOML = 'EFI/UniXNU/unixnu.toml'
PAYLOAD_REL_KERNEL = 'EFI/UniXNU/Payloads/kernel.macho'
PAYLOAD_REL_ADT = 'EFI/UniXNU/Payloads/kernel.macho.adt'
PAYLOAD_REL_TRUSTCACHE = 'EFI/UniXNU/Payloads/kernel.macho.trustcache'
PAYLOAD_REL_RAMDISK = 'EFI/UniXNU/Payloads/scratch-data.img'
RAMDISK_LIMIT = 2 * 1024 * 1024 * 1024


class PayloadError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_board_checks():
    return runpy.run_path(str(BOARD / 'scripts/check-board.py'))


def validate_board_draft(board_toml_path: Path = BOARD / 'board.toml') -> dict:
    """确保主线正式 board.toml 仍保持安全的不可打包草稿状态。"""
    config = tomllib.loads(board_toml_path.read_text(encoding='utf-8'))
    payload = config.get('payload', {})
    if config.get('board', {}).get('example') is not True:
        raise PayloadError('board/lubancat4/board.toml must keep example = true')
    if 'userdata' in config:
        raise PayloadError('board/lubancat4/board.toml must not define [userdata]')
    if payload.get('dram_size') != '0x0':
        raise PayloadError('board/lubancat4/board.toml must keep payload.dram_size = "0x0"')
    if payload.get('adt'):
        raise PayloadError('board/lubancat4/board.toml must not define [payload.adt]')
    return config


def validate_cmdline(cmdline: str, require_single_core: bool = True) -> list[str]:
    if not cmdline or not cmdline.strip():
        raise PayloadError('kernel command line must not be empty')
    raw = cmdline.encode('ascii', errors='strict')
    if len(raw) > MAX_CMDLINE_BYTES:
        raise PayloadError(f'kernel command line is {len(raw)} bytes (limit {MAX_CMDLINE_BYTES})')
    if any(b < 0x20 or b >= 0x7F for b in raw):
        raise PayloadError('kernel command line contains non-printable ASCII')
    args = cmdline.split()
    for token in args:
        if not ARG_TOKEN_RE.fullmatch(token):
            raise PayloadError(f'unsupported kernel argument token: {token!r}')
    checks = load_board_checks()
    checks['check_console_args'](args)
    if require_single_core:
        if args.count('cpus=1') != 1:
            raise PayloadError('single-core diagnostic payload requires exactly one cpus=1')
        if args.count('sheng-smp=0') != 1:
            raise PayloadError('single-core diagnostic payload requires exactly one sheng-smp=0')
        if any(a.startswith('cpumask=') for a in args):
            raise PayloadError('do not combine cpus=1 with cpumask= in diagnostic payload')
    return args


def parse_macho_arm64(path: Path, window_limit: int = DEFAULT_WINDOW_CHECK) -> dict:
    """按 DarwinBoot.c ParseKernelHeader 规则离线校验 ARM64 Mach-O。"""
    if not path.is_file():
        raise PayloadError(f'kernel file not found: {path}')
    size = path.stat().st_size
    if size < 32 or size > KERNEL_LIMIT:
        raise PayloadError(f'kernel size {size} out of bounds (32..{KERNEL_LIMIT})')
    data = path.read_bytes()
    magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, _flags, _res = struct.unpack_from('<8I', data, 0)
    if magic != MH_MAGIC_64:
        raise PayloadError(f'unexpected Mach-O magic {magic:#x} (expected {MH_MAGIC_64:#x})')
    if cputype != CPU_TYPE_ARM64:
        raise PayloadError(f'unexpected CPU type {cputype:#x} (expected ARM64 {CPU_TYPE_ARM64:#x})')
    base_subtype = cpusubtype & 0x00FFFFFF
    if base_subtype not in (0, 2):
        raise PayloadError(f'unsupported ARM64 subtype {cpusubtype:#x}')
    if filetype not in (MH_EXECUTE, MH_FILESET):
        raise PayloadError(f'unsupported Mach-O filetype {filetype} (expected 2 or 12)')
    if sizeofcmds > size - 32:
        raise PayloadError('sizeofcmds exceeds file size')
    end = 32 + sizeofcmds
    offset = 32
    segments = []
    entry = None
    for _ in range(ncmds):
        if end - offset < 8:
            raise PayloadError('truncated Mach-O load command header')
        cmd, cmdsize = struct.unpack_from('<II', data, offset)
        if cmdsize < 8 or (cmdsize & 7) or cmdsize > end - offset:
            raise PayloadError(f'malformed load command size {cmdsize} at {offset:#x}')
        if cmd == LC_SEGMENT_64:
            if cmdsize < 72:
                raise PayloadError('truncated LC_SEGMENT_64')
            nsects = struct.unpack_from('<I', data, offset + 64)[0]
            if nsects > (cmdsize - 72) // 80:
                raise PayloadError('LC_SEGMENT_64 section count overflow')
            segname = data[offset + 8:offset + 24].rstrip(b'\0').decode('ascii', 'replace')
            vmaddr, vmsize, fileoff, filesize = struct.unpack_from('<QQQQ', data, offset + 24)
            initprot = struct.unpack_from('<I', data, offset + 60)[0]
            if vmsize != 0:
                if len(segments) >= MAX_SEGMENTS:
                    raise PayloadError('too many non-empty segments')
                if vmsize > window_limit or vmaddr > (1 << 64) - 1 - vmsize:
                    raise PayloadError(f'segment {segname} exceeds window or 64-bit space')
                if filesize > vmsize or fileoff > size or filesize > size - fileoff:
                    raise PayloadError(f'segment {segname} file bounds invalid')
                segments.append({
                    'name': segname,
                    'vmaddr': vmaddr,
                    'vmsize': vmsize,
                    'fileoff': fileoff,
                    'filesize': filesize,
                    'initprot': initprot,
                })
        elif cmd == LC_UNIXTHREAD:
            if entry is not None or cmdsize != 288:
                raise PayloadError('invalid or duplicate LC_UNIXTHREAD')
            flavor, count = struct.unpack_from('<II', data, offset + 8)
            if flavor != ARM_THREAD_STATE64 or count != ARM_THREAD_STATE64_COUNT:
                raise PayloadError(f'unexpected thread state flavor={flavor} count={count}')
            entry = struct.unpack_from('<Q', data, offset + 272)[0]
        offset += cmdsize
    if offset != end or entry is None or not segments:
        raise PayloadError('Mach-O missing entry thread state, segments, or load command mismatch')
    # Overlap check and executable entry check.
    executable = False
    for idx, seg in enumerate(segments):
        if seg['vmaddr'] <= entry < seg['vmaddr'] + seg['filesize'] and (seg['initprot'] & 4):
            executable = True
        for other in segments[:idx]:
            if (seg['vmaddr'] < other['vmaddr'] + other['vmsize']
                    and other['vmaddr'] < seg['vmaddr'] + seg['vmsize']):
                raise PayloadError(f'overlapping segments {seg["name"]} and {other["name"]}')
    va_base = min(s['vmaddr'] for s in segments)
    va_end = max(s['vmaddr'] + s['vmsize'] for s in segments)
    if not executable or (entry & 3) or (va_base & 0xFFF):
        raise PayloadError('kernel entry not executable/4B-aligned or base not 4 KiB aligned')
    if va_end - va_base > window_limit - 0x200000:
        raise PayloadError('kernel span exceeds minimal window bound')
    # Inspect informational markers without failing on prelinked kernels.
    markers = {
        'kprintf_initialized': b'kprintf initialized' in data,
        'serial_mode_specified': b'Serial mode specified:' in data,
        'darwin_version_23_6_0': b'Darwin Kernel Version 23.6.0' in data,
        'kernel_bootstrap': b'kernel_bootstrap: %s' in data,
        'arm_cpu_online': b'arm_cpu_init(): cpu %d online' in data,
        'source_corecrypto14_bootstrap': b'source_corecrypto14_bootstrap' in data,
        'trust_cache_runtime_init': b'trust_cache_runtime_init' in data,
    }
    return {
        'bytes': size,
        'sha256': sha256_file(path),
        'magic': f'{magic:#x}',
        'cputype': f'{cputype:#x}',
        'cpusubtype': f'{cpusubtype:#x}',
        'filetype': filetype,
        'is_plain_arm64': base_subtype == 0,
        'segment_count': len(segments),
        'va_base': va_base,
        'va_base_hex': f'{va_base:#x}',
        'va_end': va_end,
        'va_end_hex': f'{va_end:#x}',
        'span': va_end - va_base,
        'span_hex': f'{va_end - va_base:#x}',
        'entry_va': entry,
        'entry_va_hex': f'{entry:#x}',
        'entry_offset': entry - va_base,
        'block32m_offset': va_base & 0x1FFFFFF,
        'block32m_offset_hex': f'{va_base & 0x1FFFFFF:#x}',
        'segments': [
            {
                'name': s['name'],
                'vmaddr': f'{s["vmaddr"]:#x}',
                'vmsize': f'{s["vmsize"]:#x}',
                'fileoff': f'{s["fileoff"]:#x}',
                'filesize': f'{s["filesize"]:#x}',
                'initprot': s['initprot'],
            }
            for s in segments
        ],
        'markers': markers,
    }


def render_unixnu_toml(
    cmdline: str,
    title: str = 'Catintosh LBC4 Diag',
    xnu_title: str = 'XNU single-core diag (manual)',
    confirm: bool = True,
    include_tools: bool = True,
    initrd: str | None = None,
) -> str:
    """生成严格符合 UniXNULib Toml.c 子集的菜单配置（无自动启动、无 shutdown、保留 exit/UEFI Shell）。"""
    def q(value: str) -> str:
        # Basic TOML string escaping (Toml.c supports no multiline strings).
        if '\n' in value or '\r' in value or not value.isascii():
            raise PayloadError(f'TOML string must be single-line ASCII: {value!r}')
        return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'

    lines = [
        '# Generated by scripts/remote/build_diag_payload.py',
        '# Manual single-core diagnostic menu; no auto-boot into XNU.',
        'version = 1',
        '',
        '[boot]',
        'timeout = -1',
        'default = "exit"',
        'fallback_timeout = 10',
        'rotate = 0',
        'connect_all = true',
        '',
        '[ui]',
        f'title = {q(title)}',
        '',
        '[kits]',
        'autoload = false',
        '',
        '[[entry]]',
        'id = "exit"',
        'title = "Return to firmware (UEFI Shell)"',
        'type = "action"',
        'action = "exit"',
        '',
        '[[entry]]',
        'id = "xnu-diag"',
        f'title = {q(xnu_title)}',
        'type = "xnu"',
        'path = "Payloads/kernel.macho"',
        f'args = {q(cmdline)}',
    ]
    if initrd:
        lines.append(f'initrd = {q(initrd)}')
    if confirm:
        lines.append('confirm = "Launch XNU single-core diagnostic kernel? Enter=confirm, other=cancel"')
    lines += [
        '',
        '[[entry]]',
        'id = "reset"',
        'title = "Restart"',
        'type = "action"',
        'action = "reset"',
    ]
    if include_tools:
        lines += [
            '',
            '[[entry]]',
            'id = "tools"',
            'title = "Tools"',
            'type = "action"',
            'action = "tools"',
        ]
    return '\n'.join(lines) + '\n'


def check_toml_c_subset(text: str) -> None:
    """确认配置文件不依赖 UniXNULib Toml.c 不支持的 TOML 语法（多行字符串、浮点、日期）。"""
    if '\r' in text:
        raise PayloadError('unixnu.toml should use LF line endings')
    if '"""' in text or "'''" in text:
        raise PayloadError('unixnu.toml must not use multi-line strings (unsupported by Toml.c)')
    for lineno, raw in enumerate(text.splitlines(), 1):
        if any(ord(ch) >= 0x80 for ch in raw):
            raise PayloadError(f'unixnu.toml:{lineno}: non-ASCII character (Toml.c font renders ?)')
        stripped = raw.strip()
        if not stripped or stripped.startswith('#') or stripped.startswith('['):
            continue
        if '=' not in stripped:
            raise PayloadError(f'unixnu.toml:{lineno}: expected key = value')
        _, val = stripped.split('=', 1)
        val = val.strip()
        if re.fullmatch(r'[+-]?\d+\.\d+', val):
            raise PayloadError(f'unixnu.toml:{lineno}: float unsupported by Toml.c')
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}.*', val):
            raise PayloadError(f'unixnu.toml:{lineno}: date unsupported by Toml.c')


def verify_unixnu_toml(
    path: Path,
    expected_cmdline: str | None = None,
    require_single_core: bool = True,
    expect_initrd: bool = False,
) -> dict:
    text = path.read_text(encoding='utf-8')
    check_toml_c_subset(text)
    data = tomllib.loads(text)
    if data.get('version') != 1:
        raise PayloadError('unixnu.toml must set version = 1')
    boot = data.get('boot', {})
    if boot.get('timeout', 5) >= 0:
        raise PayloadError('unixnu.toml must set [boot] timeout = -1 to disable auto-boot')
    if boot.get('default') != 'exit':
        raise PayloadError('unixnu.toml must set [boot] default = "exit" for safe fallback')
    if data.get('kits', {}).get('autoload', False) is not False:
        raise PayloadError('unixnu.toml must set [kits] autoload = false')
    if 'driver' in data:
        raise PayloadError('unixnu.toml must not inject [[driver]] when loader=firmware')
    entries = data.get('entry', [])
    if not entries:
        raise PayloadError('unixnu.toml has no [[entry]] items')
    ids = [e.get('id') for e in entries]
    if len(ids) != len(set(ids)):
        raise PayloadError('unixnu.toml has duplicate entry ids')
    actions = {e.get('action') for e in entries if e.get('type') == 'action'}
    if 'exit' not in actions or 'reset' not in actions:
        raise PayloadError('unixnu.toml must retain exit and reset actions')
    if 'shutdown' in actions:
        raise PayloadError('unixnu.toml should omit shutdown action to avoid remote power-off')
    xnu_entries = [e for e in entries if e.get('type') == 'xnu']
    if len(xnu_entries) != 1:
        raise PayloadError(f'expected exactly 1 xnu entry, got {len(xnu_entries)}')
    xnu = xnu_entries[0]
    if xnu.get('path') != 'Payloads/kernel.macho':
        raise PayloadError(f'unexpected xnu entry path: {xnu.get("path")!r}')
    for forbidden in ('dtb', 'kext', 'dt_patch', 'variable'):
        if forbidden in xnu:
            raise PayloadError(f'minimal xnu entry must not specify {forbidden!r}')
    initrd_val = xnu.get('initrd')
    if expect_initrd:
        if initrd_val != 'Payloads/scratch-data.img':
            raise PayloadError(f'unixnu.toml expected initrd="Payloads/scratch-data.img", got {initrd_val!r}')
    elif initrd_val is not None:
        raise PayloadError(f'unexpected initrd in unixnu.toml without scratch-data.img: {initrd_val!r}')
    args_str = xnu.get('args', '')
    validate_cmdline(args_str, require_single_core=require_single_core)
    if expected_cmdline is not None and args_str != expected_cmdline:
        raise PayloadError(f'unixnu.toml args mismatch: {args_str!r} != {expected_cmdline!r}')
    return {
        'version': data['version'],
        'timeout': boot.get('timeout'),
        'default': boot.get('default'),
        'fallback_timeout': boot.get('fallback_timeout'),
        'kits_autoload': False,
        'entry_ids': ids,
        'xnu_path': xnu['path'],
        'xnu_initrd': initrd_val,
        'xnu_args': args_str,
        'xnu_args_bytes': len(args_str.encode('ascii')),
        'xnu_confirm_enabled': bool(xnu.get('confirm')),
        'actions': sorted(actions),
        'sha256': sha256_file(path),
        'bytes': path.stat().st_size,
    }


def verify_adt_file(
    adt_path: Path,
    dram_base: int = DEFAULT_DRAM_BASE,
    dram_size: int = DEFAULT_DRAM_SIZE,
    owned_window: int = DEFAULT_OWNED_WINDOW,
    expect_trustcache: bool = False,
    expect_ramdisk: bool = False,
    require_os_adt: bool = False,
) -> dict:
    """独立回读最终落盘的 kernel.macho.adt 并核实全部关键节点与安全约束（不输出种子）。"""
    checks = load_board_checks()
    blob = adt_path.read_bytes()
    checks['check_uart_adt'](blob)
    nodes = checks['read_adt'](blob)
    required_nodes = (
        '/device-tree/chosen',
        '/device-tree/chosen/memory-map',
        '/device-tree/cpus',
        '/device-tree/psci',
        '/device-tree/arm-io',
        '/device-tree/arm-io/intc',
        '/device-tree/arm-io/uart16550',
        '/device-tree/defaults',
        '/device-tree/options',
        '/device-tree/product',
    )
    for node_path in required_nodes:
        if node_path not in nodes:
            raise PayloadError(f'missing required ADT node: {node_path}')
    chosen = nodes['/device-tree/chosen']
    actual_base = struct.unpack('<Q', chosen['dram-base'])[0]
    actual_size = struct.unpack('<Q', chosen['dram-size'])[0]
    if actual_base != dram_base or actual_size != dram_size:
        raise PayloadError(
            f'ADT DRAM mismatch: base={actual_base:#x} size={actual_size:#x} '
            f'(expected {dram_base:#x}, {dram_size:#x})'
        )
    seed = chosen.get('random-seed', b'')
    if len(seed) != 256:
        raise PayloadError(f'ADT /chosen/random-seed length {len(seed)} != 256')
    if seed == bytes(256) or len(set(seed)) < 32:
        raise PayloadError('ADT /chosen/random-seed failed non-zero/diversity check')
    if 'darwinboot-memory-size' not in chosen or len(chosen['darwinboot-memory-size']) != 8:
        raise PayloadError('missing or invalid /chosen/darwinboot-memory-size')
    actual_owned = struct.unpack('<Q', chosen['darwinboot-memory-size'])[0]
    if actual_owned != owned_window:
        raise PayloadError(f'ADT owned window {actual_owned:#x} != {owned_window:#x}')
    for prop in FORBIDDEN_ADT_CHOSEN:
        if prop in chosen:
            raise PayloadError(f'unexpected /chosen/{prop} in minimal diagnostic ADT')
    memmap = nodes['/device-tree/chosen/memory-map']
    for prop in ('GpuAddon', 'RootPolicies'):
        if prop in memmap:
            raise PayloadError(f'forbidden placeholder /chosen/memory-map/{prop}')
    allowed_memmap_keys = {'name'}
    tc_placeholder_present = 'TrustCache' in memmap
    tc_placeholder_valid = False
    if expect_trustcache:
        if not tc_placeholder_present:
            raise PayloadError('TrustCache sidecar present but /chosen/memory-map/TrustCache placeholder missing')
        tc_prop = memmap['TrustCache']
        if len(tc_prop) != 16 or tc_prop != bytes(16):
            raise PayloadError(
                f'/chosen/memory-map/TrustCache must be 16-byte zero placeholder (got {len(tc_prop)} B)'
            )
        tc_placeholder_valid = True
        allowed_memmap_keys.add('TrustCache')
    elif tc_placeholder_present:
        raise PayloadError('forbidden placeholder /chosen/memory-map/TrustCache without TrustCache sidecar')

    rd_keys = [k for k in ('RAMDisk', 'PackedRAMDisk') if k in memmap]
    rd_placeholder_key = rd_keys[0] if len(rd_keys) == 1 else None
    rd_placeholder_valid = False
    if len(rd_keys) > 1:
        raise PayloadError(f'ADT /chosen/memory-map must not contain both RAMDisk and PackedRAMDisk: {rd_keys}')
    if expect_ramdisk:
        if not rd_keys:
            raise PayloadError('RAMDisk sidecar present but /chosen/memory-map/{RAMDisk,PackedRAMDisk} missing')
        rd_prop = memmap[rd_placeholder_key]
        if len(rd_prop) != 16 or rd_prop != bytes(16):
            raise PayloadError(
                f'/chosen/memory-map/{rd_placeholder_key} must be 16-byte zero placeholder (got {len(rd_prop)} B)'
            )
        rd_placeholder_valid = True
        allowed_memmap_keys.add(rd_placeholder_key)
    elif rd_keys:
        raise PayloadError(f'forbidden placeholder /chosen/memory-map/{rd_keys[0]} without scratch-data.img')

    if set(memmap.keys()) != allowed_memmap_keys:
        raise PayloadError(f'unexpected /chosen/memory-map properties: {sorted(memmap.keys())}')
    arm = nodes['/device-tree/arm-io']
    child, base, span = struct.unpack('<QQQ', arm['ranges'])
    gic = nodes['/device-tree/arm-io/intc']
    dist, ds, redist, rs = struct.unpack('<QQQQ', gic['reg'])
    stride = struct.unpack('<Q', gic['redistributor-stride'])[0]
    if (child != 0 or max(dist + ds, redist + rs) > span
            or (base + dist, ds, base + redist, rs) != (0xFE600000, 0x10000, 0xFE680000, 0x100000)
            or gic['compatible'] != b'arm,gic-v3\0' or stride != 0x20000):
        raise PayloadError('ADT GICv3 region/compatible/stride mismatch')
    uart = nodes['/device-tree/arm-io/uart16550']
    u_off, u_sz = struct.unpack('<QQ', uart['reg'])
    if (base + u_off, u_sz) != (0xFEB50000, 0x100):
        raise PayloadError('ADT UART2 address/size mismatch')
    reg_shift = struct.unpack('<I', uart['reg-shift'])[0] if 'reg-shift' in uart else None
    reg_io_width = struct.unpack('<I', uart['reg-io-width'])[0] if 'reg-io-width' in uart else None
    if reg_shift not in (None, 2) or reg_io_width not in (None, 4):
        raise PayloadError(f'ADT UART2 unexpected reg-shift={reg_shift} reg-io-width={reg_io_width}')
    if nodes['/device-tree/psci'].get('method') != b'smc\0':
        raise PayloadError('ADT /psci/method must be smc')
    cpu_paths = sorted(p for p in nodes if p.startswith('/device-tree/cpus/'))
    if len(cpu_paths) != len(EXPECTED_AFFINITY):
        raise PayloadError(f'expected 8 CPU nodes, got {len(cpu_paths)}')
    affinities = []
    timebases = set()
    for idx, mpidr in enumerate(EXPECTED_AFFINITY):
        cpu = nodes[f'/device-tree/cpus/cpu{idx}']
        reg = struct.unpack('<I', cpu['reg'])[0]
        tb = struct.unpack('<I', cpu['timebase-frequency'])[0]
        if reg != mpidr or cpu.get('device_type') != b'cpu\0' or tb != 24000000:
            raise PayloadError(f'ADT cpu{idx} mismatch: reg={reg:#x} tb={tb}')
        affinities.append(f'{reg:#x}')
        timebases.add(tb)
    defaults = nodes['/device-tree/defaults']
    if (defaults.get('sleep-disabled') != struct.pack('<I', 1)
            or defaults.get('vmm-present') != struct.pack('<I', 1)):
        raise PayloadError('ADT /defaults missing sleep-disabled=1 or vmm-present=1')
    product = nodes['/device-tree/product']
    model = product.get('model', b'').rstrip(b'\0').decode('ascii', 'replace')
    if model != 'embedfire,rk3588s-lubancat-4':
        raise PayloadError(f'unexpected ADT /product/model: {model!r}')
    crypto_hash = (
        chosen['crypto-hash-method'].rstrip(b'\0').decode('ascii', 'replace')
        if 'crypto-hash-method' in chosen else None
    )
    os_env = (
        chosen['osenvironment'].rstrip(b'\0').decode('ascii', 'replace')
        if 'osenvironment' in chosen else None
    )
    amfi_platform_only = (
        struct.unpack('<I', chosen['amfi-only-platform-code'])[0]
        if 'amfi-only-platform-code' in chosen and len(chosen['amfi-only-platform-code']) == 4
        else None
    )
    root_node = nodes.get('/device-tree', {})
    root_model = (
        root_node['model'].rstrip(b'\0').decode('ascii', 'replace')
        if 'model' in root_node else None
    )
    if require_os_adt:
        if chosen.get('crypto-hash-method') != b'sha2-384\0':
            raise PayloadError(
                f'ADT /chosen/crypto-hash-method must be NUL-terminated sha2-384 (got {crypto_hash!r})'
            )
        if chosen.get('osenvironment') != b'main\0':
            raise PayloadError(f'ADT /chosen/osenvironment must be main (got {os_env!r})')
        if chosen.get('amfi-only-platform-code') != struct.pack('<I', 1):
            raise PayloadError(
                f'ADT /chosen/amfi-only-platform-code must be u32(1) (got {amfi_platform_only!r})'
            )
        for prop, expected_val in (
            ('certificate-production-status', 0),
            ('effective-production-status-ap', 0),
            ('certificate-security-mode', 1),
            ('effective-security-mode-sep', 1),
        ):
            if chosen.get(prop) != struct.pack('<I', expected_val):
                raise PayloadError(f'ADT /chosen/{prop} must be u32({expected_val})')
        if defaults.get('kern.maxvnodes') != struct.pack('<I', 66560):
            raise PayloadError('ADT /defaults/kern.maxvnodes must be u32(66560)')
        if root_node.get('model') != b'iPad7,1\0':
            raise PayloadError(f'ADT /device-tree/model must be iPad7,1 (got {root_model!r})')
    return {
        'bytes': len(blob),
        'sha256': sha256_file(adt_path),
        'node_count': len(nodes),
        'dram_base': f'{actual_base:#x}',
        'dram_size': f'{actual_size:#x}',
        'dram_end_exclusive': f'{actual_base + actual_size:#x}',
        'owned_memory_size': f'{actual_owned:#x}',
        'random_seed_len': len(seed),
        'random_seed_nonzero': True,
        'random_seed_unique_bytes': len(set(seed)),
        'random_seed_value_omitted': True,
        'memory_map_props': sorted(memmap.keys()),
        'chosen_props': sorted(chosen.keys()),
        'forbidden_sidecars_absent': True,
        'trustcache_placeholder_present': tc_placeholder_present,
        'trustcache_placeholder_valid': tc_placeholder_valid if expect_trustcache else None,
        'ramdisk_placeholder_key': rd_placeholder_key,
        'ramdisk_placeholder_valid': rd_placeholder_valid if expect_ramdisk else None,
        'forbidden_window_tables_absent': True,
        'uart_pa': f'{base + u_off:#x}',
        'uart_size': f'{u_sz:#x}',
        'uart_reg_shift_effective': 2 if reg_shift is None else reg_shift,
        'uart_reg_shift_explicit': reg_shift is not None,
        'uart_reg_io_width_effective': 4 if reg_io_width is None else reg_io_width,
        'uart_reg_io_width_explicit': reg_io_width is not None,
        'gicd_pa': f'{base + dist:#x}',
        'gicr_pa': f'{base + redist:#x}',
        'gicr_stride': f'{stride:#x}',
        'psci_method': 'smc',
        'cpu_count': len(cpu_paths),
        'cpu_affinities': affinities,
        'timebase_hz': sorted(timebases),
        'defaults': {'sleep-disabled': 1, 'vmm-present': 1},
        'options_props': sorted(nodes['/device-tree/options'].keys()),
        'product_model': model,
        'root_model': root_model,
        'crypto_hash_method': crypto_hash,
        'osenvironment': os_env,
        'amfi_only_platform_code': amfi_platform_only,
        'os_adt_verified': require_os_adt,
    }


def write_sha256sums(payload_dir: Path) -> Path:
    entries = []
    for path in sorted(payload_dir.rglob('*')):
        if not path.is_file() or path.name == 'SHA256SUMS':
            continue
        rel = path.relative_to(payload_dir).as_posix()
        entries.append(f'{sha256_file(path)}  {rel}')
    sums_path = payload_dir / 'SHA256SUMS'
    sums_path.write_text('\n'.join(entries) + '\n', encoding='utf-8')
    return sums_path


def verify_sha256sums(payload_dir: Path) -> dict:
    sums_path = payload_dir / 'SHA256SUMS'
    if not sums_path.is_file():
        raise PayloadError(f'missing SHA256SUMS in {payload_dir}')
    listed = {}
    for lineno, raw in enumerate(sums_path.read_text(encoding='utf-8').splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            raise PayloadError(f'SHA256SUMS:{lineno}: malformed line')
        digest, rel = parts[0].lower(), parts[1].lstrip('*')
        if rel in listed:
            raise PayloadError(f'SHA256SUMS:{lineno}: duplicate entry {rel}')
        listed[rel] = digest
    actual_files = {
        p.relative_to(payload_dir).as_posix()
        for p in payload_dir.rglob('*')
        if p.is_file() and p.name != 'SHA256SUMS'
    }
    if set(listed.keys()) != actual_files:
        raise PayloadError(
            f'SHA256SUMS file set mismatch: listed={sorted(listed)} actual={sorted(actual_files)}'
        )
    for rel, digest in sorted(listed.items()):
        actual = sha256_file(payload_dir / rel)
        if actual != digest:
            raise PayloadError(f'SHA256 mismatch for {rel}: {actual} != {digest}')
    return {'verified_count': len(listed), 'files': sorted(listed.keys())}


def verify_payload_dir(
    payload_dir: Path,
    expected_cmdline: str | None = None,
    dram_base: int = DEFAULT_DRAM_BASE,
    dram_size: int = DEFAULT_DRAM_SIZE,
    owned_window: int = DEFAULT_OWNED_WINDOW,
    require_single_core: bool = True,
    require_os_adt: bool = False,
) -> dict:
    """对最终生成的 payload 目录进行独立回读核验（校验有无 TrustCache 附件与 ADT 占位一致）。"""
    payload_dir = Path(payload_dir)
    tc_path = payload_dir / PAYLOAD_REL_TRUSTCACHE
    rd_path = payload_dir / PAYLOAD_REL_RAMDISK
    if tc_path.is_symlink() or (tc_path.exists() and not tc_path.is_file()):
        raise PayloadError(f'invalid TrustCache sidecar path (must be regular file): {tc_path}')
    if rd_path.is_symlink() or (rd_path.exists() and not rd_path.is_file()):
        raise PayloadError(f'invalid RAMDisk sidecar path (must be regular file): {rd_path}')
    has_trustcache = tc_path.is_file()
    has_ramdisk = rd_path.is_file()
    expected_files = {PAYLOAD_REL_TOML, PAYLOAD_REL_KERNEL, PAYLOAD_REL_ADT}
    if has_trustcache:
        expected_files.add(PAYLOAD_REL_TRUSTCACHE)
    if has_ramdisk:
        expected_files.add(PAYLOAD_REL_RAMDISK)
    actual_files = {
        p.relative_to(payload_dir).as_posix()
        for p in payload_dir.rglob('*')
        if p.is_file() and p.name != 'SHA256SUMS'
    }
    if actual_files != expected_files:
        raise PayloadError(
            f'unexpected payload file set: actual={sorted(actual_files)} expected={sorted(expected_files)}'
        )
    tc_info = {'present': False, 'bytes': 0, 'sha256': None}
    if has_trustcache:
        tc_size = tc_path.stat().st_size
        if tc_size <= 0 or tc_size > TRUSTCACHE_LIMIT:
            raise PayloadError(
                f'TrustCache sidecar size {tc_size} out of bounds (1..{TRUSTCACHE_LIMIT})'
            )
        tc_info = {
            'present': True,
            'bytes': tc_size,
            'sha256': sha256_file(tc_path),
        }
    rd_info = {'present': False, 'bytes': 0, 'sha256': None}
    if has_ramdisk:
        rd_size = rd_path.stat().st_size
        if rd_size <= 0 or rd_size > RAMDISK_LIMIT:
            raise PayloadError(
                f'RAMDisk sidecar size {rd_size} out of bounds (1..{RAMDISK_LIMIT})'
            )
        rd_info = {
            'present': True,
            'bytes': rd_size,
            'sha256': sha256_file(rd_path),
        }
    toml_info = verify_unixnu_toml(
        payload_dir / PAYLOAD_REL_TOML,
        expected_cmdline=expected_cmdline,
        require_single_core=require_single_core,
        expect_initrd=has_ramdisk,
    )
    kernel_info = parse_macho_arm64(payload_dir / PAYLOAD_REL_KERNEL)
    adt_info = verify_adt_file(
        payload_dir / PAYLOAD_REL_ADT,
        dram_base=dram_base,
        dram_size=dram_size,
        owned_window=owned_window,
        expect_trustcache=has_trustcache,
        expect_ramdisk=has_ramdisk,
        require_os_adt=require_os_adt,
    )
    sums_info = verify_sha256sums(payload_dir)
    tc_info['adt_placeholder_present'] = adt_info['trustcache_placeholder_present']
    tc_info['adt_placeholder_valid'] = adt_info['trustcache_placeholder_valid']
    tc_info['consistent'] = True
    rd_info['adt_placeholder_key'] = adt_info['ramdisk_placeholder_key']
    rd_info['adt_placeholder_valid'] = adt_info['ramdisk_placeholder_valid']
    rd_info['consistent'] = True
    return {
        'payload_dir': str(payload_dir),
        'verified': True,
        'unixnu_toml': toml_info,
        'kernel': kernel_info,
        'adt': adt_info,
        'trustcache': tc_info,
        'ramdisk': rd_info,
        'sha256sums': sums_info,
    }


def generate_staging_adt(
    cat_root: Path,
    dram_base: int,
    dram_size: int,
    owned_window: int,
    merge_os_adt: bool = False,
    has_trustcache: bool = False,
    has_ramdisk: bool = False,
    packed_ramdisk: bool = False,
) -> bytes:
    """在不改动仓库文件的前提下编译临时单段 DRAM DTS 并调用 UniXNU 生成 ADT。"""
    if not 0x10000000 <= owned_window <= 0x400000000 or owned_window % 0x200000:
        raise PayloadError('owned_memory_size must be 256 MiB..16 GiB in 2 MiB steps')
    if dram_base % 0x1000 or dram_size % 0x1000 or dram_size <= 0:
        raise PayloadError('DRAM bank must be positive and 4 KiB aligned')
    config = validate_board_draft()
    deps = cat_root / 'third_party'
    sys.path.insert(0, str(deps / 'UniXNU/scripts'))
    try:
        from unixnu.devicetree import generate
        from unixnu.profiles import merge as profile_merge
    finally:
        sys.path.pop(0)
    # Use a shallow copy dict for temporary ADT generation only.
    temp_config = dict(config)
    if merge_os_adt:
        os_name = config['board']['os_profile']
        os_profile_path = deps / 'UniXNU/profiles/os' / os_name / 'profile.toml'
        if not os_profile_path.is_file():
            raise PayloadError(f'OS profile not found for --merge-os-adt: {os_profile_path}')
        os_profile = tomllib.loads(os_profile_path.read_text(encoding='utf-8'))
        os_adt = os_profile.get('adt') or {}
        if not os_adt:
            raise PayloadError(f'OS profile {os_name} contains no [adt] section')
        temp_config['adt'] = profile_merge(os_adt, config.get('adt', {}))
    temp_payload = dict(config['payload'])
    temp_payload['dram_size'] = hex(dram_size)
    temp_payload['adt'] = {'owned_memory_size': hex(owned_window)}
    if packed_ramdisk:
        temp_payload['adt']['packed_data_ramdisk'] = True
    temp_config['payload'] = temp_payload
    dts = (BOARD / 'dts/lubancat4.dts').read_text(encoding='utf-8')
    dts += f'''
/ {{
    /delete-node/ memory@0;
    memory@{dram_base:x} {{
        device_type = "memory";
        reg = <0 {dram_base:#x} 0 {dram_size:#x}>;
    }};
}};
'''
    with tempfile.TemporaryDirectory(prefix='lbc4-diag-dts-') as tmp:
        dtb = Path(tmp) / 'diag.dtb'
        subprocess.run(
            ['dtc', '-I', 'dts', '-O', 'dtb', '-i', str(deps / 'UniXNU-rk3588-common/dts'), '-o', str(dtb), '-'],
            input=dts.encode('utf-8'),
            check=True,
        )
        return generate(dtb, temp_config, data=has_ramdisk, trust=has_trustcache)


def build_offline_fat_image(payload_dir: Path, image_path: Path, cat_root: Path, label: str, size_mib: int) -> dict:
    """使用 mtools 仅创建离线普通文件 FAT 镜像，禁止指向块设备或物理路径。"""
    if image_path.exists():
        st = image_path.lstat()
        if not stat.S_ISREG(st.st_mode):
            raise PayloadError(f'refusing to write non-regular path: {image_path}')
    if str(image_path).startswith('/dev/'):
        raise PayloadError('refusing to write under /dev/')
    if size_mib < 16 or size_mib > 512:
        raise PayloadError('offline FAT image size_mib must be 16..512')
    extra_bin = cat_root / 'toolchain/local-extra/usr/bin'
    mformat = shutil.which('mformat') or str(extra_bin / 'mformat')
    mcopy = shutil.which('mcopy') or str(extra_bin / 'mcopy')
    if not (Path(mformat).is_file() and Path(mcopy).is_file()):
        raise PayloadError('mformat/mcopy not found for --fat-image')
    env = dict(os.environ, MTOOLS_SKIP_CHECK='1', TZ='UTC')
    sectors = size_mib * 2048
    image_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.fat-', dir=image_path.parent) as tmp:
        candidate = Path(tmp) / image_path.name
        subprocess.run(
            [mformat, '-C', '-F', '-T', str(sectors), '-v', label[:11], '-N', '4c424334', '-i', str(candidate), '::'],
            env=env, check=True, capture_output=True,
        )
        efi_dir = payload_dir / 'EFI'
        subprocess.run(
            [mcopy, '-i', str(candidate), '-s', '-Q', '-m', str(efi_dir), '::/'],
            env=env, check=True, capture_output=True,
        )
        candidate.replace(image_path)
    return {
        'path': str(image_path),
        'bytes': image_path.stat().st_size,
        'sha256': sha256_file(image_path),
        'label': label[:11],
        'size_mib': size_mib,
        'offline_regular_file_only': True,
    }


def build_payload(
    kernel_path: Path,
    out_dir: Path,
    cat_root: Path,
    cmdline: str = DEFAULT_CMDLINE,
    dram_base: int = DEFAULT_DRAM_BASE,
    dram_size: int = DEFAULT_DRAM_SIZE,
    owned_window: int = DEFAULT_OWNED_WINDOW,
    title: str = 'Catintosh LBC4 Diag',
    confirm: bool = True,
    include_tools: bool = True,
    kernel_role: str = 'prelinked-host-only',
    make_fat_image: bool = False,
    fat_size_mib: int = 64,
    fat_label: str = 'LBC4DIAG',
    require_single_core: bool = True,
    merge_os_adt: bool = False,
    trustcache_path: Path | None = None,
    ramdisk_path: Path | None = None,
    packed_ramdisk: bool = False,
) -> dict:
    validate_board_draft()
    validate_cmdline(cmdline, require_single_core=require_single_core)
    if packed_ramdisk and ramdisk_path is None:
        raise PayloadError('--packed-ramdisk requires --ramdisk')
    source_kernel_info = parse_macho_arm64(kernel_path)
    if trustcache_path is not None:
        if not trustcache_path.is_file() or trustcache_path.stat().st_size <= 0 or trustcache_path.stat().st_size > TRUSTCACHE_LIMIT:
            raise PayloadError(f'invalid --trustcache file: {trustcache_path}')
    if ramdisk_path is not None:
        if not ramdisk_path.is_file() or ramdisk_path.stat().st_size <= 0 or ramdisk_path.stat().st_size > RAMDISK_LIMIT:
            raise PayloadError(f'invalid --ramdisk file: {ramdisk_path}')
    adt_blob = generate_staging_adt(
        cat_root,
        dram_base,
        dram_size,
        owned_window,
        merge_os_adt=merge_os_adt,
        has_trustcache=trustcache_path is not None,
        has_ramdisk=ramdisk_path is not None,
        packed_ramdisk=packed_ramdisk,
    )
    toml_text = render_unixnu_toml(
        cmdline,
        title=title,
        confirm=confirm,
        include_tools=include_tools,
        initrd='Payloads/scratch-data.img' if ramdisk_path is not None else None,
    )
    check_toml_c_subset(toml_text)

    out_dir = Path(out_dir)
    payload_dir = out_dir / 'payload-esp'
    if payload_dir.exists():
        raise PayloadError(f'output payload dir already exists (refusing to overwrite): {payload_dir}')
    payloads_dir = payload_dir / 'EFI/UniXNU/Payloads'
    payloads_dir.mkdir(parents=True, exist_ok=False)

    shutil.copyfile(kernel_path, payloads_dir / 'kernel.macho')
    (payloads_dir / 'kernel.macho.adt').write_bytes(adt_blob)
    if trustcache_path is not None:
        shutil.copyfile(trustcache_path, payload_dir / PAYLOAD_REL_TRUSTCACHE)
    if ramdisk_path is not None:
        shutil.copyfile(ramdisk_path, payload_dir / PAYLOAD_REL_RAMDISK)
    (payload_dir / PAYLOAD_REL_TOML).write_text(toml_text, encoding='utf-8', newline='\n')
    for path in [payload_dir, *payload_dir.rglob('*')]:
        os.utime(path, (FAT_EPOCH, FAT_EPOCH))
    write_sha256sums(payload_dir)

    # Independent readback check of the exact final files on disk.
    verification = verify_payload_dir(
        payload_dir,
        expected_cmdline=cmdline,
        dram_base=dram_base,
        dram_size=dram_size,
        owned_window=owned_window,
        require_single_core=require_single_core,
        require_os_adt=merge_os_adt,
    )
    if verification['kernel']['sha256'] != source_kernel_info['sha256']:
        raise PayloadError('copied kernel.macho SHA-256 differs from source kernel')

    fat_info = None
    if make_fat_image:
        fat_info = build_offline_fat_image(
            payload_dir, out_dir / 'diag-esp.fat.img', cat_root, fat_label, fat_size_mib
        )

    report = {
        'schema': 'catintosh-diag-payload-v1',
        'kernel_role': kernel_role,
        'runtime_ready': False if kernel_role in ('prelinked-host-only', 'prelinked-diag') else None,
        'note': (
            'Bare prelinked kernel used for host format, menu, ADT, and loader validation only; '
            'not claimed to possess full runtime/source crypto dependencies.'
            if kernel_role == 'prelinked-host-only'
            else 'Diagnostic payload; requires independent DarwinBoot and on-board verification.'
        ),
        'board_draft_unchanged': True,
        'host_only': True,
        'hardware_executed': False,
        'dram_bank': {
            'base': f'{dram_base:#x}',
            'size': f'{dram_size:#x}',
            'end_exclusive': f'{dram_base + dram_size:#x}',
        },
        'owned_memory_size': f'{owned_window:#x}',
        'verification': verification,
        'offline_fat_image': fat_info,
    }
    report_path = out_dir / 'predeploy-report.json'
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, help='输入的 ARM64 Mach-O 内核路径')
    parser.add_argument('--out', type=Path, help='输出目录（须尚不存在 payload-esp 子目录）')
    parser.add_argument('--cat-root', type=Path, default=Path(os.environ.get('CAT_ROOT', '.')),
                        help='包含 third_party/ 的工作站项目根目录')
    parser.add_argument('--cmdline', default=DEFAULT_CMDLINE)
    parser.add_argument('--dram-base', type=lambda s: int(s, 0), default=DEFAULT_DRAM_BASE)
    parser.add_argument('--dram-size', type=lambda s: int(s, 0), default=DEFAULT_DRAM_SIZE)
    parser.add_argument('--owned-memory-size', type=lambda s: int(s, 0), default=DEFAULT_OWNED_WINDOW)
    parser.add_argument('--title', default='Catintosh LBC4 Diag')
    parser.add_argument('--no-confirm', action='store_true', help='不在 xnu-diag 项启用二次 Enter 确认')
    parser.add_argument('--no-tools', action='store_true', help='省略 Tools 菜单项')
    parser.add_argument('--kernel-role', choices=['prelinked-host-only', 'source-diag', 'prelinked-diag'],
                        default='prelinked-host-only')
    parser.add_argument('--merge-os-adt', action='store_true',
                        help='合并锁定 OS profile 的 [adt] 字段（含 crypto-hash-method 与 amfi-only-platform-code）')
    parser.add_argument('--require-os-adt', action='store_true',
                        help='--verify-only 时强制校验 OS profile [adt] 字段')
    parser.add_argument('--trustcache', type=Path, help='可选 kernel.macho.trustcache 附件路径')
    parser.add_argument('--ramdisk', type=Path, help='可选 scratch-data.img RAMDisk 附件路径')
    parser.add_argument('--packed-ramdisk', action='store_true', help='在 ADT 中使用 PackedRAMDisk 占位')
    parser.add_argument('--fat-image', action='store_true', help='额外生成离线 FAT 镜像文件')
    parser.add_argument('--fat-size-mib', type=int, default=64)
    parser.add_argument('--fat-label', default='LBC4DIAG')
    parser.add_argument('--verify-only', type=Path, help='仅独立回读校验已有 payload-esp 目录')
    parser.add_argument('--json-out', type=Path, help='--verify-only 时可选 JSON 输出')
    args = parser.parse_args()
    try:
        if args.verify_only:
            result = verify_payload_dir(
                args.verify_only,
                dram_base=args.dram_base,
                dram_size=args.dram_size,
                owned_window=args.owned_memory_size,
                require_os_adt=args.require_os_adt,
            )
            if args.json_out:
                args.json_out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
            print(
                f"PASS verify payload: kernel={result['kernel']['bytes']} B "
                f"adt={result['adt']['bytes']} B "
                f"trustcache={'present' if result['trustcache']['present'] else 'absent'} "
                f"files={result['sha256sums']['verified_count']}"
            )
            return 0
        if not args.kernel or not args.out:
            parser.error('--kernel and --out are required unless --verify-only is used')
        report = build_payload(
            kernel_path=args.kernel,
            out_dir=args.out,
            cat_root=args.cat_root.resolve(),
            cmdline=args.cmdline,
            dram_base=args.dram_base,
            dram_size=args.dram_size,
            owned_window=args.owned_memory_size,
            title=args.title,
            confirm=not args.no_confirm,
            include_tools=not args.no_tools,
            kernel_role=args.kernel_role,
            make_fat_image=args.fat_image,
            fat_size_mib=args.fat_size_mib,
            fat_label=args.fat_label,
            merge_os_adt=args.merge_os_adt,
            trustcache_path=args.trustcache,
            ramdisk_path=args.ramdisk,
            packed_ramdisk=args.packed_ramdisk,
        )
    except (PayloadError, OSError, subprocess.CalledProcessError, ValueError) as error:
        print(f'FAIL diag payload: {error}', file=sys.stderr)
        return 1
    v = report['verification']
    print(
        f"PASS build & verify payload: role={report['kernel_role']} "
        f"kernel={v['kernel']['bytes']} B sha256={v['kernel']['sha256']} "
        f"adt={v['adt']['bytes']} B sha256={v['adt']['sha256']} "
        f"toml={v['unixnu_toml']['sha256']}"
    )
    if report['offline_fat_image']:
        f = report['offline_fat_image']
        print(f"PASS offline FAT image: {f['bytes']} B sha256={f['sha256']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
