#!/usr/bin/env python3
"""审计 source 内核的 Image4/AMFI/TrustCache 初始化依赖与首个确定性拦截点。

只读取已编译对象、归档、内核与补丁树源码，不执行内核、不伪造或替换接口、
不修改任何配置。审计结论不代表已上板运行。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_xnu_source_kernel as vsk  # noqa: E402

OBJ_REL = vsk.OBJ_REL
KERNEL_REL = vsk.SEALED_REL
REGISTER_SYMBOLS = ('_img4_interface_register', '_amfi_interface_register')
PANIC_STRINGS = (b'image4 interface not available', b'amfi interface not available',
                 b'amfi interface is stale')


def find_tool(*names):
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    cat_root = os.environ.get('CAT_ROOT')
    if cat_root:
        for name in names:
            candidate = Path(cat_root) / 'toolchain/local-extra/usr/bin' / name
            if candidate.is_file():
                return str(candidate)
    return None


def run_tool(tool, args):
    return subprocess.run([tool, *map(str, args)], text=True, capture_output=True)


def scan_undefined(tool, paths, symbols):
    """Return {symbol: [locations]} for undefined references in object/archive paths."""
    hits = {name: [] for name in symbols}
    batch = []
    for path in paths:
        batch.append(str(path))
        if len(batch) >= 200:
            scan_batch(tool, batch, hits, symbols)
            batch = []
    if batch:
        scan_batch(tool, batch, hits, symbols)
    return hits


def scan_batch(tool, batch, hits, symbols):
    result = run_tool(tool, ['-A', '-u', *batch])
    if result.returncode != 0:
        raise RuntimeError(f'{tool} -A -u failed: {result.stderr[-1000:]}')
    for line in result.stdout.splitlines():
        for name in symbols:
            if line.rstrip().endswith(' ' + name) or line.rstrip().endswith('\t' + name):
                location = line.split(':', 1)[0]
                hits[name].append(location)


def function_disassembly(tool, object_path, symbol):
    for candidate in (symbol, symbol.lstrip('_')):
        result = run_tool(tool, ['--macho', '--disassemble-symbols=' + candidate, object_path])
        text = result.stdout + result.stderr
        lines = text.splitlines()
        for index, line in enumerate(lines):
            if line.strip() in (candidate + ':', symbol + ':'):
                body = []
                for next_line in lines[index + 1:]:
                    if next_line and not next_line[0].isspace() and next_line.rstrip().endswith(':'):
                        break
                    body.append(next_line)
                if any(body):
                    return '\n'.join(body)
    return ''


def audit_source(xnu_work):
    result = {}
    startup = (xnu_work / 'osfmk/kern/startup.c').read_text()
    trust = (xnu_work / 'bsd/kern/kern_trustcache.c').read_text()
    result['startup_guard'] = (
        '#if !defined(BCM2837) || (defined(XNU_NATIVE_TRUST_CACHE) && XNU_NATIVE_TRUST_CACHE)' in startup)
    runtime_pos = startup.find('trust_cache_runtime_init();')
    static_pos = startup.find('load_static_trust_cache();')
    result['startup_calls_runtime_then_static'] = bool(0 <= runtime_pos < static_pos)
    result['startup_guard_and_sequence_ok'] = result['startup_guard'] and result['startup_calls_runtime_then_static']
    result['startup_check_snippet'] = {
        'trust_cache_runtime_init_line': startup[:runtime_pos].count('\n') + 1 if runtime_pos >= 0 else None,
        'load_static_trust_cache_line': startup[:static_pos].count('\n') + 1 if static_pos >= 0 else None,
    }

    # Locate the default (non-TXM, non-PPL-monitor) implementation.
    matches = list(re.finditer(r'void\s*\n?trust_cache_runtime_init\(void\)', trust))
    variants = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(trust)
        block = trust[match.start():end]
        variants.append({
            'line': trust[:match.start()].count('\n') + 1,
            'has_img4_null_check': 'if (img4if == NULL)' in block
            and 'panic("image4 interface not available")' in block,
            'has_amfi_null_check': 'if (amfi == NULL)' in block
            and 'panic("amfi interface not available")' in block,
            'has_version_two_check': 'amfi->TrustCache.version < 2' in block
            and 'panic("amfi interface is stale: %u", amfi->TrustCache.version)' in block,
            'uses_trust_cache_initialize_runtime': 'trustCacheInitializeRuntime(' in block,
            'uses_txm_monitor_call': 'txm_kernel_call' in block,
        })
    result['runtime_init_variants'] = variants
    default_variants = [v for v in variants if v['uses_trust_cache_initialize_runtime']
                        and not v['uses_txm_monitor_call']]
    result['default_runtime_has_all_guards'] = bool(
        default_variants and all(v['has_img4_null_check'] and v['has_amfi_null_check']
                                 and v['has_version_two_check'] for v in default_variants))

    load_match = re.search(r'void\s*\nload_static_trust_cache\(void\)', trust)
    result['load_static_trust_cache'] = {}
    if load_match:
        block = trust[load_match.start():load_match.start() + 4000]
        result['load_static_trust_cache'] = {
            'line': trust[:load_match.start()].count('\n') + 1,
            'checks_amfi_version_1': 'amfi->TrustCache.version < 1' in block,
            'handles_missing_memory_map': 'unable to find chosen/memory-map' in block,
            'handles_zero_segment': 'no external trust caches found (segment length is zero)' in block,
            'returns_without_panic_when_no_static_cache': bool(
                'no external trust caches found (segment length is zero)' in block
                and 'return;' in block),
        }

    interface = (xnu_work / 'libkern/img4/interface.c').read_text()
    amfi = (xnu_work / 'libkern/amfi/amfi.c').read_text()
    result['register_definitions'] = {
        'img4_interface_register_defines_pointer': 'img4if = i4;' in interface,
        'amfi_interface_register_defines_pointer': 'amfi = mfi;' in amfi,
        'img4_register_panics_duplicate': 'img4 interface already set' in interface,
        'amfi_register_panics_duplicate': 'AppleMobileFileIntegrity interface already set' in amfi,
    }
    callers = []
    for relative in ('osfmk', 'bsd', 'libkern', 'iokit', 'pexpert', 'security', 'san'):
        directory = xnu_work / relative
        if not directory.is_dir():
            continue
        for path in directory.rglob('*'):
            if path.suffix not in ('.c', '.cpp', '.s') or not path.is_file():
                continue
            try:
                lines = path.read_text(errors='replace').splitlines()
            except OSError:
                continue
            for symbol in ('img4_interface_register', 'amfi_interface_register'):
                for index, line in enumerate(lines):
                    if not re.search(r'\b' + symbol + r'\s*\(', line):
                        continue
                    if line.lstrip().startswith(('*', '//', 'void', 'extern')):
                        continue
                    stripped = line.strip()
                    previous = next((item.strip() for item in reversed(lines[:index])
                                     if item.strip()), '')
                    following = next((item.strip() for item in lines[index + 1:]
                                      if item.strip()), '')
                    # Function declaration/definition, not a call site.
                    if stripped.endswith(')') and (previous.startswith('void ') or
                                                   following.startswith('{')):
                        continue
                    if stripped.endswith(';') and stripped.startswith('extern '):
                        continue
                    callers.append({'file': str(path.relative_to(xnu_work)),
                                    'line': index + 1, 'text': stripped[:160]})
    result['source_registration_call_sites'] = callers
    result['source_has_no_registration_call_site'] = not callers
    result['source_has_no_provider_implementation'] = not any(
        re.search(r'img4_interface_t\s+\w+\s*=|amfi_t\s+\w+\s*=', path.read_text(errors='replace'))
        for directory in (xnu_work / 'osfmk', xnu_work / 'bsd', xnu_work / 'libkern')
        if directory.is_dir() for path in directory.rglob('*')
        if path.suffix in ('.c', '.cpp') and path.is_file())
    return result


def audit_tree(tree, xnu_work=None):
    tree = tree.resolve()
    xnu_work = Path(xnu_work).resolve() if xnu_work else tree / '.cache/xnu-work'
    obj_root = tree / OBJ_REL
    kernel_path = tree / KERNEL_REL
    report = {'tree': str(tree), 'runtime_executed': False, 'security_checks_weakened': False,
              'provider_supplied': False, 'checks': {}}
    checks = report['checks']

    if not obj_root.is_dir() or not kernel_path.is_file():
        raise SystemExit(f'缺少对象目录或内核: {obj_root}, {kernel_path}')

    data = kernel_path.read_bytes()
    macho = vsk.parse_macho(data)
    symbols = vsk.macho_symbols(data, macho)
    defined = {name: entry for name, entry in symbols.items()
               if (entry['type'] & vsk.N_TYPE) == vsk.N_SECT}
    variant_symbols = {
        'default_rt_storage': '_trust_cache_rt_storage' in defined,
        'ppl_rt': '_ppl_trust_cache_rt' in defined,
        'txm_lock': '_txm_trust_cache_lck' in defined,
    }
    if variant_symbols['default_rt_storage'] and not variant_symbols['ppl_rt'] and not variant_symbols['txm_lock']:
        variant = 'default'
    elif variant_symbols['ppl_rt']:
        variant = 'pmap_cs_ppl_monitor'
    elif variant_symbols['txm_lock']:
        variant = 'txm'
    else:
        variant = 'unknown'
    report['kernel'] = {
        'sha256': vsk.sha256_file(kernel_path), 'bytes': len(data),
        'trust_cache_runtime_init': '_trust_cache_runtime_init' in defined,
        'load_static_trust_cache': '_load_static_trust_cache' in defined,
        'img4_interface_register': '_img4_interface_register' in defined,
        'amfi_interface_register': '_amfi_interface_register' in defined,
        'compiled_variant': variant, 'variant_symbols': variant_symbols,
    }
    checks['trust_cache_init_linked'] = bool(
        '_trust_cache_runtime_init' in defined and '_load_static_trust_cache' in defined)
    checks['register_functions_linked'] = bool(
        '_img4_interface_register' in defined and '_amfi_interface_register' in defined)
    checks['trust_cache_default_variant_compiled'] = variant == 'default'

    pointers = {}
    for name in ('_img4if', '_amfi'):
        entry = defined.get(name)
        if not entry:
            pointers[name] = {'present': False}
            continue
        key, section, file_offset = vsk.section_containing(macho, entry['value'])
        initial = None
        if file_offset is not None:
            initial = data[file_offset:file_offset + 8]
        elif section and section['offset']:
            initial = data[section['offset']:section['offset'] + 8]
        pointers[name] = {
            'present': True, 'address': hex(entry['value']), 'section': key,
            'file_offset': hex(file_offset) if file_offset is not None else None,
            'initial_is_null': initial == b'\0' * 8 if initial is not None else None,
        }
    report['interface_pointers'] = pointers
    checks['img4if_and_amfi_initially_null'] = all(
        pointers[name].get('initial_is_null') is True for name in ('_img4if', '_amfi'))

    report['panic_strings'] = {text.decode(): (text in data) for text in PANIC_STRINGS}
    checks['all_three_guards_compiled'] = all(report['panic_strings'].values())

    startup_record_path = obj_root / 'osfmk/DEVELOPMENT/startup.o.json'
    startup_record = vsk.read_json_record(startup_record_path) if startup_record_path.is_file() else {}
    startup_args = vsk.normalize_flags(startup_record.get('arguments', []))
    report['startup_compile_flags'] = {
        'xnu_native_trust_cache_1': vsk.has_define(startup_args, 'XNU_NATIVE_TRUST_CACHE=1'),
    }
    checks['trust_cache_runtime_enabled_in_startup'] = report['startup_compile_flags']['xnu_native_trust_cache_1']

    nm = find_tool('llvm-nm-18', 'llvm-nm')
    objdump = find_tool('llvm-objdump-18', 'llvm-objdump')
    if nm is None or objdump is None:
        raise SystemExit('需要 llvm-nm-18/llvm-nm 与 llvm-objdump-18/llvm-objdump')
    report['tools'] = {'nm': nm, 'objdump': objdump}

    objects = sorted(p for p in obj_root.rglob('*')
                     if p.suffix in ('.o', '.cpo') and p.name != 'genassym.o')
    report['object_count'] = len(objects)
    undefined_objects = scan_undefined(nm, objects, REGISTER_SYMBOLS)
    # Also scan the archives linked into the kernel.
    links_path = tree / vsk.LINKS_REL
    link_tokens = links_path.read_text().split() if links_path.is_file() else []
    archives = []
    for token in link_tokens:
        for part in token.split(','):
            if part.endswith('.a') and Path(part).is_file():
                archives.append(Path(part))
    firehose = Path(tree / '.cache/fakeroot/usr/local/lib/kernel/libfirehose_kernel.a')
    if firehose.is_file() and firehose not in archives:
        archives.append(firehose)
    report['linked_archives'] = [str(path) for path in archives]
    undefined_archives = scan_undefined(nm, archives, REGISTER_SYMBOLS) if archives else {
        name: [] for name in REGISTER_SYMBOLS}
    report['registration_undefined_references'] = {
        'objects': undefined_objects, 'archives': undefined_archives,
        'object_callers': sum(len(v) for v in undefined_objects.values()),
        'archive_callers': sum(len(v) for v in undefined_archives.values()),
    }
    checks['no_direct_registration_callers'] = (
        report['registration_undefined_references']['object_callers'] == 0
        and report['registration_undefined_references']['archive_callers'] == 0)

    # Check the defining objects exist and contain no call to the registration function.
    for relative, symbol in (('libkern/DEVELOPMENT/interface.o', '_img4_interface_register'),
                             ('libkern/DEVELOPMENT/amfi.o', '_amfi_interface_register')):
        path = obj_root / relative
        report.setdefault('definition_objects', {})[relative] = {
            'present': path.is_file(),
            'symbol': symbol,
        }
    # The libkern objects may be merged in different subdirectories; search by symbol via nm.
    def_result = run_tool(nm, ['-A', '-g', '--defined-only', *objects])
    defs = {name: [] for name in REGISTER_SYMBOLS}
    for line in def_result.stdout.splitlines():
        for name in REGISTER_SYMBOLS:
            if line.rstrip().endswith(' ' + name):
                defs[name].append(line.split(':', 1)[0])
    report['registration_definitions'] = defs
    checks['registration_definitions_exist_once'] = all(len(v) == 1 for v in defs.values())

    trust_obj = obj_root / 'bsd/DEVELOPMENT/kern_trustcache.o'
    trust_undefined = scan_undefined(nm, [trust_obj], ('_img4if', '_amfi', '_panic'))
    report['trust_cache_object'] = {
        'undefined': trust_undefined,
        'references_img4if_amfi_panic': all(len(trust_undefined[name]) > 0
                                            for name in ('_img4if', '_amfi', '_panic')),
    }
    checks['trust_cache_object_references_interfaces'] = report['trust_cache_object']['references_img4if_amfi_panic']

    disassembly = function_disassembly(objdump, trust_obj, '_trust_cache_runtime_init')
    report['trust_cache_runtime_init_disassembly'] = {
        'bytes_of_text': len(disassembly),
        'references_img4if': '_img4if' in disassembly,
        'references_amfi': '_amfi' in disassembly,
        'panic_call_sites': disassembly.count('bl\t_panic') + disassembly.count('bl 0x') * 0,
        'has_amfi_version_offset_0x118': '#0x118' in disassembly,
    }
    # Count panic branches via the three string panic columns, independent of exact call syntax.
    report['trust_cache_runtime_init_disassembly']['panic_calls'] = len(
        re.findall(r'\bbl\s+_panic\b', disassembly))
    checks['runtime_init_compiled_with_three_panic_branches'] = bool(
        report['trust_cache_runtime_init_disassembly']['references_img4if']
        and report['trust_cache_runtime_init_disassembly']['references_amfi']
        and report['trust_cache_runtime_init_disassembly']['panic_calls'] >= 3)

    if xnu_work.is_dir():
        report['source'] = audit_source(xnu_work)
        checks['source_guards_intact'] = bool(
            report['source']['startup_guard_and_sequence_ok']
            and report['source']['default_runtime_has_all_guards']
            and report['source']['register_definitions']['img4_interface_register_defines_pointer']
            and report['source']['register_definitions']['amfi_interface_register_defines_pointer']
            and report['source']['source_has_no_registration_call_site'])
    else:
        report['source'] = {'present': False}

    report['provider_supplied'] = False
    report['first_known_startup_blocker'] = {
        'stage': 'kernel_bootstrap_thread after STARTUP_SUB_EARLY_BOOT, before STARTUP_SUB_LOCKDOWN',
        'function': 'trust_cache_runtime_init()',
        'expected_panic': 'image4 interface not available',
        'condition': 'img4if == NULL (no built-in Image4 interface registration caller)',
        'fallback_panic_if_img4_present': 'amfi interface not available',
        'note': '仅在执行到达该阶段时成立；更早的静默故障点见早期启动链路审计。',
    }
    report['boot_blocked_without_real_provider'] = (
        checks.get('no_direct_registration_callers', False)
        and checks.get('img4if_and_amfi_initially_null', False)
        and checks.get('runtime_init_compiled_with_three_panic_branches', False))
    report['all_audit_checks_pass'] = all(checks.values())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', required=True, type=Path)
    parser.add_argument('--xnu-work', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f'output directory not empty: {out}')
    out.mkdir(parents=True, exist_ok=True)
    report = audit_tree(args.tree, args.xnu_work)
    (out / 'image4-amfi-trustcache.json').write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    for name, ok in report['checks'].items():
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    print(f"object callers of registration: {report['registration_undefined_references']['object_callers']}")
    print(f"archive callers of registration: {report['registration_undefined_references']['archive_callers']}")
    print(f"img4if/amfi initially null: {report['interface_pointers']}")
    print(f"expected first blocker: {report['first_known_startup_blocker']['expected_panic']}")
    print(f"boot_blocked_without_real_provider: {report['boot_blocked_without_real_provider']}")
    print(f"all_audit_checks_pass: {report['all_audit_checks_pass']}")
    return 0 if report['all_audit_checks_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
