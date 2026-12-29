#!/usr/bin/env python3
"""核查完整 XNU_BOOTSTRAP=0 链接产物：Mach-O MH_EXECUTE/arm64、归档输入与链接日志。

只读取实验树和日志，不执行内核、不联网、不修改树。
"""
import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

KERNEL_REL = 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837.unstripped.noctf'
ARCHIVES = [
    'build/link-stubs/libLinkStubs.a',
    'build/mockfs-fixture/libmockfs_fixture.a',
    'build/libpthread-kernel/libpthread_kernel.a',
    'build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a',
    'build/armdt-platform/libArmDTPlatform.a',
    'build/armcpu/libArmCpu.a',
    'build/apple-key-store-state/libAppleKeyStoreState.a',
    'build/software-aes/libSoftwareAES.a',
]


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def check_macho(path):
    data = Path(path).read_bytes()
    if len(data) < 32:
        raise ValueError('kernel file too short')
    magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, reserved = struct.unpack_from('<IIIIIIII', data, 0)
    if magic != 0xFEEDFACF:
        raise ValueError(f'not 64-bit Mach-O: magic {magic:#x}')
    if cputype != 0x0100000C:
        raise ValueError(f'not arm64 Mach-O: cputype {cputype:#x}')
    if filetype != 2:
        raise ValueError(f'not MH_EXECUTE: filetype {filetype}')
    if 32 + sizeofcmds > len(data):
        raise ValueError('load commands outside file')
    return {
        'path': str(path), 'bytes': len(data), 'sha256': sha256(path),
        'magic': '0xfeedfacf', 'cputype': 'arm64', 'filetype': 'MH_EXECUTE',
        'ncmds': ncmds, 'sizeofcmds': sizeofcmds, 'flags': f'{flags:#x}',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', required=True)
    parser.add_argument('--log', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    tree = Path(args.tree).resolve()
    log = Path(args.log).resolve()
    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f'output directory not empty: {out}')
    out.mkdir(parents=True, exist_ok=True)
    kernel = tree / KERNEL_REL
    if not kernel.is_file():
        print(f'FAIL kernel not found: {kernel}', file=sys.stderr)
        return 1
    try:
        macho = check_macho(kernel)
    except ValueError as error:
        print(f'FAIL Mach-O: {error}', file=sys.stderr)
        return 1
    archives = []
    for rel in ARCHIVES:
        path = tree / rel
        archives.append({'path': rel, 'present': path.is_file(),
                         'bytes': path.stat().st_size if path.is_file() else 0,
                         'sha256': sha256(path) if path.is_file() else None})
    lines = log.read_text(errors='replace').splitlines() if log.is_file() else []
    undefined = [line.strip() for line in lines if '"' in line and 'referenced from' in line.lower() or
                 line.strip().startswith('"_')]
    errors = [line for line in lines if re.match(r'^(clang|ld): (fatal )?error:', line)]
    report = {
        'kernel': macho, 'archives': archives,
        'log': {'path': str(log), 'lines': len(lines),
                'undefined_symbol_lines': undefined[:20],
                'compiler_or_linker_errors': errors[:20]},
        'checks': {
            'kernel_exists': True,
            'kernel_is_arm64_macho_execute': True,
            'all_archives_present': all(a['present'] for a in archives),
            'no_undefined_symbols': not undefined,
            'no_compiler_or_linker_errors': not errors,
        },
    }
    report['all_checks_pass'] = all(report['checks'].values())
    (out / 'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(f"kernel: {macho['bytes']} bytes sha256 {macho['sha256']} (arm64 MH_EXECUTE)")
    print(f"archives present: {sum(a['present'] for a in archives)}/{len(archives)}")
    print(f"undefined lines: {len(undefined)} compiler/linker errors: {len(errors)}")
    print(f"all_checks_pass: {report['all_checks_pass']}")
    return 0 if report['all_checks_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
