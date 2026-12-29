#!/usr/bin/env python3
"""使用上游真实 DarwinBoot C 解析器与 15 块实机 MEMMAP 回放复核最终诊断启动载荷。

与 check_native_handoff.py 不同：本脚本直接读取最终交付目录 payload-esp/ 中的
kernel.macho、kernel.macho.adt 与 unixnu.toml，不生成替代性临时 ADT。
不连接开发板、不执行固件或内核；所有分配地址均明确标记为主机模型候选。
"""
import argparse
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent

BOOT_ARGS_OFFSETS = {
    'Revision': 0x00,
    'Version': 0x02,
    'VirtualBase': 0x08,
    'PhysicalBase': 0x10,
    'MemorySize': 0x18,
    'TopOfKernelData': 0x20,
    'Video': 0x28,
    'MachineType': 0x58,
    'DeviceTree': 0x60,
    'DeviceTreeLength': 0x68,
    'CommandLine': 0x6C,
    'BootFlags': 0x470,
    'MemorySizeActual': 0x478,
    'sizeof': 0x480,
}


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_outside_table_absent(adt_blob: bytes) -> bool:
    """复刻 DarwinBoot.c FindOutsideTable：确认树内不存在 darwinboot-memory-outside。"""
    needle = b'darwinboot-memory-outside'.ljust(32, b'\0')
    for off in range(0, len(adt_blob) - 35, 4):
        if adt_blob[off:off + 32] == needle:
            return False
    return True


def validate_trustcache_layout(
    pa: int,
    tree_pa: int,
    tree_len: int,
    tc_pa: int,
    tc_size: int,
    used: int,
) -> dict:
    """校验 DarwinBoot PlaceImage 返回的 TrustCache 槽位与载荷有无一致。"""
    if tc_size < 0:
        raise ValueError(f'negative TrustCache size {tc_size}')
    if tc_pa % 0x4000 != 0:
        raise ValueError(f'TrustCache {tc_pa:#x} not 16 KiB aligned')
    if tc_size == 0:
        return {'present': False, 'trustcache_bytes': 0, 'trustcache_pa_unused': f'{tc_pa:#x}'}
    tree_end_aligned = tree_pa + ((tree_len + 0x3FFF) & ~0x3FFF)
    if tc_pa == 0 or tc_pa < tree_end_aligned:
        raise ValueError(f'TrustCache {tc_pa:#x} missing or overlaps DeviceTree end {tree_end_aligned:#x}')
    if tc_pa + tc_size > pa + used:
        raise ValueError(f'TrustCache [{tc_pa:#x}, {tc_pa + tc_size:#x}) exceeds TopOfKernelData {pa + used:#x}')
    return {'present': True, 'trustcache_bytes': tc_size, 'trustcache_pa': f'{tc_pa:#x}'}


def validate_ramdisk_layout(
    pa: int,
    tree_pa: int,
    tree_len: int,
    ramdisk_pa: int,
    ramdisk_size: int,
    tc_pa: int,
    tc_size: int,
    used: int,
) -> dict:
    """校验 DarwinBoot PlaceImage 返回的 RAMDisk 槽位对齐与无重叠边界。"""
    if ramdisk_size < 0:
        raise ValueError(f'negative RAMDisk size {ramdisk_size}')
    if ramdisk_pa % 0x4000 != 0:
        raise ValueError(f'RAMDisk {ramdisk_pa:#x} not 16 KiB aligned')
    if ramdisk_size == 0:
        return {'present': False, 'ramdisk_bytes': 0, 'ramdisk_pa_unused': f'{ramdisk_pa:#x}'}
    tree_end_aligned = tree_pa + ((tree_len + 0x3FFF) & ~0x3FFF)
    if ramdisk_pa == 0 or ramdisk_pa < tree_end_aligned:
        raise ValueError(f'RAMDisk {ramdisk_pa:#x} missing or overlaps DeviceTree end {tree_end_aligned:#x}')
    if tc_size > 0 and ramdisk_pa < tc_pa + tc_size and tc_pa < ramdisk_pa + ramdisk_size:
        raise ValueError(f'RAMDisk [{ramdisk_pa:#x}, {ramdisk_pa + ramdisk_size:#x}) overlaps TrustCache {tc_pa:#x}')
    if ramdisk_pa + ramdisk_size > pa + used:
        raise ValueError(f'RAMDisk [{ramdisk_pa:#x}, {ramdisk_pa + ramdisk_size:#x}) exceeds TopOfKernelData {pa + used:#x}')
    return {'present': True, 'ramdisk_bytes': ramdisk_size, 'ramdisk_pa': f'{ramdisk_pa:#x}'}


def verify_handoff(payload_dir: Path, cat_root: Path, logs: list[Path], out_json: Path | None = None) -> dict:
    if not __debug__:
        raise RuntimeError('DarwinBoot host tests require Python assertions (do not pass -O)')
    payload_mod = load_module('build_diag_payload_mod', HERE / 'build_diag_payload.py')
    memmap_mod = load_module('memmap_model_mod', HERE / 'memmap_model.py')

    payload_dir = payload_dir.resolve()
    cat_root = cat_root.resolve()
    verified = payload_mod.verify_payload_dir(payload_dir)
    kernel_path = payload_dir / payload_mod.PAYLOAD_REL_KERNEL
    adt_path = payload_dir / payload_mod.PAYLOAD_REL_ADT
    adt_blob = adt_path.read_bytes()
    va_base = verified['kernel']['va_base']
    va_end = verified['kernel']['va_end']
    span = va_end - va_base
    entry_va = verified['kernel']['entry_va']
    owned_window = int(verified['adt']['owned_memory_size'], 0)
    cmdline = verified['unixnu_toml']['xnu_args']
    tc_size = verified['trustcache']['bytes'] if verified['trustcache']['present'] else 0
    ramdisk_size = verified['ramdisk']['bytes'] if verified['ramdisk']['present'] else 0

    tests_dir = cat_root / 'third_party/DarwinBoot/Test'
    tmp_base = cat_root / 'experiments/boot-payload/tmp'
    tmp_base.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(tmp_base)
    os.environ['TMPDIR'] = str(tmp_base)

    # 1. Run upstream ParseKernel C test against the final delivered kernel.macho.
    subprocess.run(
        [sys.executable, '-B', str(tests_dir / 'test-kernel-parser.py'), str(kernel_path)],
        check=True,
    )

    # 2. Load upstream AdtNode/AdtWindowConsistent/PlaceImage C test harness.
    ctypes.CDLL('libubsan.so.1', mode=ctypes.RTLD_GLOBAL)
    harness = runpy.run_path(str(tests_dir / 'test-adt-window.py'))
    accepted, window_size, excluded, count, inputs, floor = harness['parse_all'](adt_blob)
    if (not accepted or window_size != owned_window or count != 0 or floor != 0
            or excluded != harness['none'] or inputs != harness['none']):
        raise ValueError(
            f'DarwinBoot rejected final ADT: accepted={accepted} window={window_size:#x} '
            f'excluded_count={count} floor={floor}'
        )
    if not check_outside_table_absent(adt_blob):
        raise ValueError('unexpected darwinboot-memory-outside property found in final ADT')

    # 3. Replay all supplied raw UEFI logs / MEMMAP blocks.
    log_reports = []
    candidates = set()
    total_blocks = 0
    for log_path in logs:
        blocks = memmap_mod.parse_memmap_blocks(log_path.read_text(encoding='utf-8', errors='replace'))
        block_entries = []
        for block in blocks:
            analysis = memmap_mod.analyze_block(
                block,
                window_size=owned_window,
                kernel_base=va_base,
                excluded_slots=0,
            )
            wm = analysis['window_model']
            if wm['start'] is None:
                raise ValueError(f'{log_path.name} line {block["line"]}: no candidate window')
            candidates.add(wm['start'])
            total_blocks += 1
            block_entries.append({
                'line': block['line'],
                'why': block['why'],
                'free_mib': block['free_mib'],
                'largest_run_start': f"{block['best_run']['start']:#x}",
                'largest_run_mib': block['best_run']['bytes'] >> 20,
                'candidate_pa_start': wm['start_hex'],
                'candidate_pa_end_exclusive': f"{wm['end_exclusive']:#x}",
                'allocator': wm['allocator'],
                'window_fully_below_4g': analysis['dma']['window_fully_below_limit'],
            })
        log_reports.append({
            'log_name': log_path.name,
            'log_bytes': log_path.stat().st_size,
            'log_sha256_12': payload_mod.sha256_file(log_path)[:12],
            'block_count': len(blocks),
            'blocks': block_entries,
        })

    if not total_blocks:
        raise ValueError('no MEMMAP blocks replayed')

    # 4. Run DarwinBoot PlaceImage layout check for every distinct candidate PA.
    layouts = []
    block_size = 0x2000000
    for pa in sorted(candidates):
        if pa % block_size != va_base % block_size:
            raise ValueError(f'candidate {pa:#x} misaligned with kernel va_base {va_base:#x}')
        out = (ctypes.c_uint64 * 7)()
        harness['lib'].layout_test(pa, span, len(adt_blob), ramdisk_size, tc_size, 0, 0, out)
        args_pa, tree_pa, ramdisk_pa, tc_pa, addon_pa, pol_pa, used = [int(v) for v in out]
        if used > window_size - block_size:
            raise ValueError(f'PlaceImage used {used:#x} exceeds window - 32 MiB')
        for label, addr in (
            ('Args', args_pa), ('Tree', tree_pa), ('Ramdisk', ramdisk_pa),
            ('TrustCache', tc_pa), ('Addon', addon_pa), ('Policy', pol_pa),
            ('TopOfKernelData', pa + used),
        ):
            if addr % 0x4000 != 0:
                raise ValueError(f'{label} {addr:#x} not 16 KiB aligned')
        if tree_pa - args_pa < 0x4000 or tree_pa < args_pa + BOOT_ARGS_OFFSETS['sizeof']:
            raise ValueError('DeviceTree overlaps BootArgs')
        tc_slot = validate_trustcache_layout(pa, tree_pa, len(adt_blob), tc_pa, tc_size, used)
        rd_slot = validate_ramdisk_layout(pa, tree_pa, len(adt_blob), ramdisk_pa, ramdisk_size, tc_pa, tc_size, used)
        entry_pa = pa + (entry_va - va_base)
        tree_va = va_base + (tree_pa - pa)
        layout_entry = {
            'candidate_physical_base': f'{pa:#x}',
            'candidate_window_end_exclusive': f'{pa + window_size:#x}',
            'kernel_virtual_base': f'{va_base:#x}',
            'kernel_virtual_end': f'{va_end:#x}',
            'kernel_span': f'{span:#x}',
            'kernel_entry_va': f'{entry_va:#x}',
            'candidate_kernel_entry_pa': f'{entry_pa:#x}',
            'boot_args_pa': f'{args_pa:#x}',
            'boot_args_revision_version': [2, 2],
            'device_tree_pa': f'{tree_pa:#x}',
            'device_tree_va': f'{tree_va:#x}',
            'device_tree_length': len(adt_blob),
            'ramdisk_bytes': ramdisk_size,
            'trustcache_bytes': tc_size,
            'addon_pa_unused': f'{addon_pa:#x}',
            'policy_pa_unused': f'{pol_pa:#x}',
            'top_of_kernel_data_pa': f'{pa + used:#x}',
            'used_bytes': used,
            'used_hex': f'{used:#x}',
            'memory_size': f'{window_size:#x}',
            'memory_size_actual': f'{window_size:#x}',
            'command_line': cmdline,
            'command_line_bytes': len(cmdline.encode('ascii')),
            'command_line_fits_1024': len(cmdline.encode('ascii')) < 1024,
            'all_16k_aligned': True,
            'darwin_enter_contract': {
                'x0_boot_args_pa': f'{args_pa:#x}',
                'x1_entry_pa': f'{entry_pa:#x}',
                'x2_owned_pa': f'{pa:#x}',
                'x3_owned_size': f'{window_size:#x}',
                'x4_video_base': 'runtime GOP (0 if no GOP)',
                'x5_video_bytes': 'runtime row*height (0 if no GOP)',
                'requires_current_el': 1,
            },
        }
        if tc_slot['present']:
            layout_entry['trustcache_pa'] = tc_slot['trustcache_pa']
        else:
            layout_entry['trustcache_pa_unused'] = tc_slot['trustcache_pa_unused']
        if rd_slot['present']:
            layout_entry['ramdisk_pa'] = rd_slot['ramdisk_pa']
        else:
            layout_entry['ramdisk_pa_unused'] = rd_slot['ramdisk_pa_unused']
        layouts.append(layout_entry)

    # 5. Source-level contract summary (DarwinBoot.c checks confirmed during audit).
    report = {
        'schema': 'catintosh-darwinboot-handoff-report-v1',
        'host_model_only': True,
        'real_uefi_allocation_executed': False,
        'exit_boot_services_executed': False,
        'kernel_executed': False,
        'payload_verification': {
            'kernel_bytes': verified['kernel']['bytes'],
            'kernel_sha256': verified['kernel']['sha256'],
            'adt_bytes': verified['adt']['bytes'],
            'adt_sha256': verified['adt']['sha256'],
            'trustcache': verified['trustcache'],
            'ramdisk': verified['ramdisk'],
            'toml_sha256': verified['unixnu_toml']['sha256'],
        },
        'upstream_c_tests': {
            'parse_kernel_passed': True,
            'adt_window_passed': True,
            'adt_window_size': f'{window_size:#x}',
            'excluded_table_absent': True,
            'floor_zero': True,
            'inputs_record_absent': True,
            'outside_table_absent': True,
            'boot_args_offsets': {k: f'{v:#x}' for k, v in BOOT_ARGS_OFFSETS.items()},
        },
        'memmap_replay': {
            'log_count': len(log_reports),
            'total_blocks': total_blocks,
            'distinct_candidates': [f'{c:#x}' for c in sorted(candidates)],
            'logs': log_reports,
        },
        'place_image_layouts': layouts,
        'caveat': (
            'Candidate PhysicalBase addresses are host-model results over captured UEFI MEMMAP logs; '
            'real DarwinBoot chooses the live address via AllocatePages during Boot().'
        ),
    }
    if out_json:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payload-dir', type=Path, required=True)
    parser.add_argument('--cat-root', type=Path, default=Path(os.environ.get('CAT_ROOT', '.')))
    parser.add_argument('--logs', nargs='+', type=Path, required=True)
    parser.add_argument('--json-out', type=Path)
    args = parser.parse_args()
    report = verify_handoff(args.payload_dir, args.cat_root, args.logs, args.json_out)
    print(
        f"PASS DarwinBoot handoff host check: logs={report['memmap_replay']['log_count']} "
        f"blocks={report['memmap_replay']['total_blocks']} "
        f"candidates={report['memmap_replay']['distinct_candidates']} "
        f"(host model only; no real AllocatePages/ExitBootServices)"
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
