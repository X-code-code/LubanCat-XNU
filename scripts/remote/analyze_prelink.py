#!/usr/bin/env python3
"""显式 --kernelcache 的离线预链接分析（不联网、不执行内核、不修改输入）。

只有本地 kernelcache 通过格式、版本与锁定 SHA-256 校验后，才会读取其
__PRELINK_INFO 并调用只读的 XnuPrelink plan/emit 逻辑检查：
依赖闭包、未解析符号、KASLR 指针重定位、AMFI 早期安全初始化、候选元数据，
以及 OSKext/startup/mac_base 的静态调用顺序。
“静态可达”绝不表述为实机执行；报告始终带 runtime_executed=false。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prelink_common as pc  # noqa: E402
import prelink_inputs as inputs  # noqa: E402

SCHEMA = 'r10-prelink-analysis/1'
DEFAULT_TREE_REL = 'experiments/r2/tree-lubancat4'
DEFAULT_XNUPRELINK_REL = 'third_party/XnuPrelink'
DEFAULT_NATIVE_REL = (
    'experiments/r2/tree-lubancat4/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/'
    'mach.development.bcm2837.unstripped.noctf'
)
DEFAULT_SOURCE_RELS = {
    'oskext_cpp': '.cache/xnu-work/libkern/c++/OSKext.cpp',
    'startup_c': '.cache/xnu-work/osfmk/kern/startup.c',
    'mac_base_c': '.cache/xnu-work/security/mac_base.c',
    'bootstrap_cpp': '.cache/xnu-work/libsa/bootstrap.cpp',
    'oskext_h': '.cache/xnu-work/libkern/libkern/c++/OSKext.h',
}


def cat_root():
    return Path(os.environ.get('CAT_ROOT', Path.cwd()))


def import_xnu_prelink(directory):
    directory = str(Path(directory).resolve())
    if directory not in sys.path:
        sys.path.insert(0, directory)
    import native_prelink
    import emit_prelink
    return native_prelink, emit_prelink


def base_report():
    return {
        'schema': SCHEMA,
        'tool': 'scripts/remote/analyze_prelink.py',
        'offline_only': True,
        'unixnu_prelink_invoked': False,
        'network_or_ipsw_fetch_attempted': False,
        'real_prelink_executed': False,
        'runtime_executed': False,
        'status': None,
        'first_failure': None,
        'kernelcache_validation': None,
        'checks': [],
        'prelink': {},
        'candidate_emission': {},
        'startup_order': {},
        'all_checks_pass': False,
    }


def blocked(report, code, message, details=None, status=None):
    report['status'] = status or inputs.STATUS_BY_CODE.get(code, 'blocked')
    report['first_failure'] = {'code': code, 'message': message,
                               'details': details or {}}
    report['all_checks_pass'] = False
    return report


def add_check(report, identifier, passed, message, details=None):
    report['checks'].append({'id': identifier, 'pass': bool(passed),
                             'message': message, 'details': details or {}})
    return passed


def dependency_closure(entries, roots):
    selected, interfaces, missing, cycles = [], [], [], []
    visiting, visited = set(), set()

    def visit(identifier, chain):
        if identifier in visited:
            return
        if identifier in visiting:
            cycles.append(' -> '.join([*chain, identifier]))
            return
        entry = entries.get(identifier)
        if entry is None:
            missing.append({'identifier': identifier,
                            'required_by': chain[-1] if chain else None})
            return
        if entry.get('OSKernelResource') is True:
            if identifier not in interfaces:
                interfaces.append(identifier)
            visited.add(identifier)
            return
        visiting.add(identifier)
        libraries = entry.get('OSBundleLibraries') or {}
        if isinstance(libraries, dict):
            for dependency in sorted(libraries):
                visit(dependency, [*chain, identifier])
        visiting.remove(identifier)
        visited.add(identifier)
        selected.append(identifier)

    for root in roots:
        visit(root, [])
    return {'selected_order': selected, 'kernel_interfaces': interfaces,
            'missing': missing, 'cycles': cycles}


def read_prelink_metadata(original_bytes, np):
    image = pc.parse_macho(original_bytes)
    segments = [segment for segment in image['segments']
                if segment['name'] == '__PRELINK_INFO']
    if len(segments) != 1 or not segments[0]['filesize']:
        raise ValueError('expected one non-empty __PRELINK_INFO segment')
    info = segments[0]
    offset = pc.backed_offset(image['segments'], info['va'], info['filesize'],
                              len(original_bytes))
    blob = original_bytes[offset:offset + info['filesize']]
    metadata = np.unserialize_xml(blob)
    entries = {}
    for entry in metadata['_PrelinkInfoDictionary']:
        identifier = entry.get('CFBundleIdentifier')
        if not isinstance(identifier, str) or not identifier:
            raise ValueError('prelink metadata entry lacks CFBundleIdentifier')
        if identifier in entries:
            raise ValueError(f'duplicate prelink identifier: {identifier}')
        entries[identifier] = entry
    return image, metadata, entries


def component_modules(original_bytes, entries, components, np):
    image = pc.parse_macho(original_bytes)
    modules = {}
    for identifier in components:
        entry = entries[identifier]
        va = entry.get('_PrelinkExecutableLoadAddr')
        if va is None or not entry.get('_PrelinkExecutableSize'):
            continue
        header = np.backed_offset(image['segments'], va, 32, len(original_bytes))
        module_image = pc.parse_macho(original_bytes, header, parent_segments=image['segments'])
        modules[identifier] = (va, header, module_image)
    return modules


def audit_unresolved(native_bytes, original_bytes, native_image, plan_report,
                     entries, components, modules, np):
    native_undefined = pc.undefined_external_names(native_bytes, native_image)
    native_exports = np.exports(native_bytes, np.macho(native_bytes))
    native_by_name = {}
    for addr, names in native_exports.items():
        for name in names:
            native_by_name.setdefault(name, set()).add(addr)
    kernel_names = set(native_by_name)
    original_exports = np.exports(original_bytes, np.macho(original_bytes))
    kernel_bindings = []
    for binding in plan_report['bindings']:
        if binding['kind'] != 'kernel':
            continue
        names = original_exports.get(binding['target'], [])
        choices = {address for name in names for address in native_by_name.get(name, ())}
        kernel_bindings.append({
            'module': binding['module'], 'site': f"{binding['site']:#x}",
            'target': f"{binding['target']:#x}", 'names': names,
            'resolved_in_native': choices == {binding['new_target']},
        })
    unresolved_bindings = [item for item in kernel_bindings
                           if not item['resolved_in_native']]

    component_defs = {}
    component_undefined = {}
    for identifier in components:
        module = modules.get(identifier)
        if not module:
            continue
        va, header, module_image = module
        try:
            records = pc.symbols(original_bytes, module_image)
        except ValueError as error:
            component_undefined[identifier] = {'symbol_table_error': str(error)}
            continue
        defined = {record['name'] for record in records
                   if not record['stab'] and record['defined']}
        undefined = sorted({record['name'] for record in records
                            if not record['stab'] and record['external']
                            and record['kind'] == pc.N_UNDF and record['name']})
        if not records:
            continue
        component_defs[identifier] = defined
        component_undefined[identifier] = {'undefined': undefined,
                                           'symbol_count': len(records)}
    component_missing = {}
    symbol_errors = {name: info['symbol_table_error'] for name, info in component_undefined.items()
                     if 'symbol_table_error' in info}
    all_component_defs = set().union(*component_defs.values()) if component_defs else set()
    for identifier, info in component_undefined.items():
        if 'undefined' not in info:
            continue
        missing = [name for name in info['undefined']
                   if name not in kernel_names and name not in all_component_defs]
        component_undefined[identifier]['unresolved'] = missing
        if missing:
            component_missing[identifier] = missing
    return {
        'native_kernel_mh_noundefs': bool(native_image['flags'] & pc.MH_NOUNDEFS),
        'native_undefined_external_symbols': native_undefined,
        'native_undefined_count': len(native_undefined),
        'kernel_binding_sites': len(kernel_bindings),
        'kernel_binding_targets': kernel_bindings,
        'unresolved_kernel_bindings': unresolved_bindings,
        'component_symbol_tables': component_undefined,
        'components_without_symbols': sorted(set(modules) - set(component_undefined)),
        'symbol_table_errors': symbol_errors,
        'unresolved_component_symbols': component_missing,
        'pass': (not native_undefined and not unresolved_bindings
                 and not component_missing and not symbol_errors),
    }


def audit_relocations(metadata, plan_report):
    packed = metadata.get('_PrelinkLinkKASLROffsets')
    errors = []
    if not isinstance(packed, bytes) or len(packed) < 4:
        errors.append('_PrelinkLinkKASLROffsets missing or truncated')
        offsets = []
    else:
        count, = struct.unpack_from('<I', packed)
        if len(packed) != 4 + count * 4:
            errors.append('_PrelinkLinkKASLROffsets extent mismatch')
        offsets = list(struct.unpack_from(f'<{max(0, (len(packed) - 4) // 4)}I',
                                          packed, 4))
        if len(set(offsets)) != len(offsets):
            errors.append('duplicate pointer relocation site')
    modules = {}
    for binding in plan_report['bindings']:
        modules[binding['module']] = modules.get(binding['module'], 0) + 1
    return {
        'declared_pointer_offsets': len(offsets),
        'declared_offsets_unique': len(set(offsets)) == len(offsets),
        'selected_pointer_bindings': len(plan_report['bindings']),
        'pointer_counts': plan_report.get('pointer_counts', {}),
        'bindings_by_module': modules,
        'errors': errors,
        'pass': not errors,
    }


def audit_early_security_init(entries, modules, early, slide, roots):
    result = {'configured': bool(early), 'raw': early.get('raw') if early else None,
              'errors': [], 'pass': False}
    if not early:
        result['pass'] = True
        result['note'] = 'no early_security_init configured'
        return result
    identifier = early['bundle']
    address = early['address']
    result.update({'bundle': identifier, 'address': hex(address),
                   'address_aligned': address % 4 == 0,
                   'in_roots': identifier in roots})
    if identifier not in roots:
        result['errors'].append('early initializer bundle is not a configured root')
    entry = entries.get(identifier)
    if entry is None:
        result['errors'].append('early initializer bundle is not in original metadata')
    else:
        result['apple_security_extension'] = entry.get('AppleSecurityExtension')
        if entry.get('AppleSecurityExtension') is not True:
            result['errors'].append('component lacks AppleSecurityExtension=true')
        if '_NativePrelinkEarlySecurityInit' in entry:
            result['errors'].append('input metadata already supplies '
                                    '_NativePrelinkEarlySecurityInit')
    if address % 4:
        result['errors'].append('address is not 4-byte aligned')
    module = modules.get(identifier)
    if module:
        _, _, module_image = module
        matches = []
        for segment in module_image['segments']:
            if (segment['name'] == '__TEXT_EXEC' and segment['initprot'] == 5
                    and not (segment['maxprot'] & 2)
                    and segment['va'] <= address
                    and address + 4 <= segment['va'] + segment['filesize']):
                matches.append(segment)
        if matches:
            segment = matches[0]
            result['target_segment'] = {
                'name': segment['name'], 'va': hex(segment['va']),
                'filesize': segment['filesize'], 'initprot': segment['initprot'],
                'maxprot': segment['maxprot'],
            }
        else:
            result['errors'].append(
                'address is not in a non-writable executable __TEXT_EXEC segment '
                'of the original component')
    else:
        result['errors'].append('component has no executable Mach-O module')
    slid = address + slide
    result['slid_address'] = hex(slid) if 0 <= slid < 1 << 64 else None
    if not 0 <= slid < 1 << 64:
        result['errors'].append('slid address outside 64-bit range')
    result['pass'] = not result['errors']
    return result


def verify_candidate(candidate_bytes, emitted_report, early, slide, np):
    errors = []
    try:
        candidate, _, entries = read_prelink_metadata(candidate_bytes, np)
    except ValueError as error:
        return {'pass': False, 'errors': [f'candidate metadata unreadable: {error}']}
    holders = {identifier: entry['_NativePrelinkEarlySecurityInit']
               for identifier, entry in entries.items()
               if '_NativePrelinkEarlySecurityInit' in entry}
    result = {'early_initializer_metadata': {key: hex(value)
                                             for key, value in holders.items()},
              'original_executable_sha256': emitted_report.get(
                  'original_executable_sha256', {}),
              'sparse_index': emitted_report.get('sparse_index', {}),
              'errors': errors}
    if early:
        expected = early['address'] + slide
        if holders.get(early['bundle']) != expected:
            errors.append('candidate metadata does not carry the expected slid '
                          'early initializer address')
        if set(holders) != {early['bundle']}:
            errors.append('candidate metadata adds an unexpected early initializer')
    elif holders:
        errors.append('candidate metadata unexpectedly contains early initializer')
    headers = emitted_report.get('sparse_index', {}).get('headers', [])
    if len(headers) != len(emitted_report.get('components', [])):
        errors.append('sparse index header count differs from executable components')
    if not emitted_report.get('original_executable_sha256'):
        errors.append('emitted report lacks original executable hashes')
    if pc.sha256_bytes(candidate_bytes) != emitted_report['candidate_sha256']:
        errors.append('candidate digest differs from emitter report')
    # 回读成品，核对指针实际写入值，避免只复述计划中的绑定数量。
    checked = 0
    for binding in emitted_report['bindings']:
        offset = pc.backed_offset(candidate['segments'], binding['new_site'], 8, len(candidate_bytes))
        if struct.unpack_from('<Q', candidate_bytes, offset)[0] != binding['new_target']:
            errors.append(f"pointer mismatch at {binding['new_site']:#x}")
            break
        checked += 1
    result['verified_pointer_count'] = checked
    result['pass'] = not errors
    return result


def _normalized(text):
    return re.sub(r'\s+', ' ', text)


def _line_at(text, position):
    return text.count('\n', 0, position) + 1


def audit_startup_sources(paths):
    """Check static OSKext::start early-init placement and boot call order."""
    report = {
        'runtime_executed': False,
        'registration_observed': False,
        'statically_reachable': False,
        'anchors': {},
        'static_order': [
            'startup.c: PE_init_iokit() initializes IOKit/OSKext before mac_policy_initmach()',
            'startup.c: mac_policy_initmach() calls load_security_extensions_function() '
            'before mac_late=1',
            'libsa/bootstrap.cpp: KLDBootstrap::loadSecurityExtensions() starts each '
            'AppleSecurityExtension kext via OSKext::loadKextWithIdentifier(allowDefer=false)',
            'OSKext.cpp: OSKext::start() runs dependencies, OSRuntimeInitializeCPP(), startfunc(), '
            'then _NativePrelinkEarlySecurityInit while mac_late is still 0',
            'startup.c: trust_cache_runtime_init() and load_static_trust_cache() run later',
        ],
        'errors': [],
        'pass': False,
    }
    texts = {}
    for name, path in paths.items():
        path = Path(path)
        if not path.is_file():
            report['errors'].append(f'missing source file {name}: {path}')
        else:
            texts[name] = path.read_text(encoding='utf-8', errors='replace')

    oskext = texts.get('oskext_cpp')
    if oskext is not None:
        match = re.search(r'OSKext::start\s*\(\s*bool\s+startDependenciesFlag\s*\)', oskext)
        if not match:
            report['errors'].append('OSKext::start(bool startDependenciesFlag) not found')
            start_body = oskext
            base = 0
        else:
            report['anchors']['oskex_start_definition'] = _line_at(oskext, match.start())
            start_body = oskext[match.start():]
            end = start_body.find('OSKext::canUnloadKextWithIdentifier')
            if end > 0:
                start_body = start_body[:end]
            base = match.start()
        patterns = [
            ('flags_starting_1', r'flags\.starting\s*=\s*1;'),
            ('runtime_cpp_init', r'OSRuntimeInitializeCPP\s*\('),
            ('startfunc', r'startfunc\s*\(\s*kmod_info'),
            ('early_property', r'_NativePrelinkEarlySecurityInit'),
            ('flags_starting_0', r'flags\.starting\s*=\s*0;'),
            ('flags_started_1', r'flags\.started\s*=\s*1;'),
        ]
        positions = {}
        for identifier, pattern in patterns:
            found = re.search(pattern, start_body)
            if not found:
                report['errors'].append(f'OSKext::start anchor missing: {identifier}')
                continue
            positions[identifier] = base + found.start()
            report['anchors'][identifier] = _line_at(oskext, positions[identifier])
        order = ['flags_starting_1', 'runtime_cpp_init', 'startfunc',
                 'early_property', 'flags_starting_0', 'flags_started_1']
        if all(item in positions for item in order):
            if not all(positions[left] < positions[right]
                       for left, right in zip(order, order[1:])):
                report['errors'].append('OSKext::start anchor order changed')
        dependency = re.search(r'dependency->start\s*\(\s*startDependenciesFlag\s*\)',
                               start_body)
        if dependency:
            report['anchors']['dependency_start_recursion'] = _line_at(
                oskext, base + dependency.start())
            if 'flags_starting_1' in positions and base + dependency.start() > positions['flags_starting_1']:
                report['errors'].append('dependency start is not before flags.starting=1')
        else:
            report['errors'].append('OSKext::start dependency recursion missing')
        if 'early_property' in positions and 'flags_starting_0' in positions:
            block_start = max(0, positions['early_property'] - base - 400)
            block = start_body[block_start:positions['flags_starting_0'] - base]
            normalized = _normalized(block)
            required = [
                'result == KERN_SUCCESS', 'earlyInitProperty != NULL',
                'isPrelinked()', 'mac_late', 'AppleSecurityExtension',
                'unsigned64BitValue()', 'vm_kernel_slide', 'target & 3',
                'VM_PROT_READ | VM_PROT_EXECUTE',
                '!(seg->maxprot & VM_PROT_WRITE)', '((void (*)(void))target)();',
            ]
            for token in required:
                if token not in normalized:
                    report['errors'].append(f'early initializer guard missing: {token}')
            if 'mac_late' in normalized and 'panic("NativePrelink:' not in normalized:
                report['errors'].append('early initializer refusal panics missing')
        if 'result = start();' not in _normalized(oskext):
            report['errors'].append('OSKext::load start() call not found')
        is_prelinked = re.search(r'OSKext::isPrelinked\s*\(', oskext)
        if is_prelinked:
            report['anchors']['is_prelinked'] = _line_at(oskext, is_prelinked.start())
        else:
            report['errors'].append('OSKext::isPrelinked not found')

    oskext_h = texts.get('oskext_h')
    if oskext_h is not None:
        match = re.search(r'start\s*\(\s*bool\s+startDependenciesFlag\s*=\s*true\s*\)',
                          oskext_h)
        if match:
            report['anchors']['oskex_start_default_true'] = _line_at(oskext_h, match.start())
        else:
            report['errors'].append('OSKext.h start() default true not found')

    mac_base = texts.get('mac_base_c')
    if mac_base is not None:
        call = re.search(r'load_security_extensions_function\s*\(\s*\)\s*;', mac_base)
        late = re.search(r'mac_late\s*=\s*1\s*;', mac_base)
        if call and late:
            report['anchors']['load_security_extensions_call'] = _line_at(mac_base, call.start())
            report['anchors']['mac_late_assignment'] = _line_at(mac_base, late.start())
            if call.start() > late.start():
                report['errors'].append('security extensions load after mac_late=1')
        else:
            report['errors'].append('mac_base.c security extension load/mac_late anchors missing')

    bootstrap = texts.get('bootstrap_cpp')
    if bootstrap is not None:
        normalized = _normalized(bootstrap)
        for token in ('kAppleSecurityExtensionKey',
                      'OSKext::loadKextWithIdentifier(bundleID->getCStringNoCopy(), '
                      '/* allowDefer */ false)',
                      'load_security_extensions_function = '
                      '&bootstrapLoadSecurityExtensions'):
            if token not in normalized:
                report['errors'].append(f'bootstrap.cpp anchor missing: {token}')
        match = re.search(r'kAppleSecurityExtensionKey', bootstrap)
        if match:
            report['anchors']['security_extension_load'] = _line_at(bootstrap, match.start())

    startup = texts.get('startup_c')
    if startup is not None:
        ordered = [
            ('PE_init_iokit', r'PE_init_iokit\s*\(\s*\)\s*;'),
            ('mac_policy_initmach', r'mac_policy_initmach\s*\(\s*\)\s*;'),
            ('trust_cache_runtime_init', r'trust_cache_runtime_init\s*\(\s*\)\s*;'),
            ('load_static_trust_cache', r'load_static_trust_cache\s*\(\s*\)\s*;'),
            ('OSKextRemoveKextBootstrap', r'OSKextRemoveKextBootstrap\s*\(\s*\)\s*;'),
            ('machine_lockdown', r'machine_lockdown\s*\(\s*\)\s*;'),
        ]
        found_positions = []
        for identifier, pattern in ordered:
            match = re.search(pattern, startup)
            if not match:
                report['errors'].append(f'startup.c anchor missing: {identifier}')
                continue
            report['anchors'][identifier] = _line_at(startup, match.start())
            found_positions.append((identifier, match.start()))
        if len(found_positions) == len(ordered):
            if not all(left[1] < right[1] for left, right in zip(found_positions,
                                                                  found_positions[1:])):
                report['errors'].append('startup.c bootstrap order changed')

    report['statically_reachable'] = not report['errors']
    report['pass'] = report['statically_reachable']
    return report


def analyze_prelink(native_kernel, kernelcache_path, expected_sha256,
                    expected_xnu_version, expected_darwin, roots, slide,
                    page_size, early_security_init, xnu_prelink_dir,
                    source_paths=None, emit_candidate=None):
    report = base_report()
    if kernelcache_path is None:
        return blocked(report, 'missing_kernelcache',
                       'no explicit --kernelcache was provided; refusing to search or fetch',
                       {'expected_sha256': expected_sha256,
                        'explicit_kernelcache_provided': False})
    try:
        validation = inputs.validate_kernelcache(
            kernelcache_path, expected_sha256, expected_xnu_version, expected_darwin)
    except inputs.CheckFailure as failure:
        report['first_failure'] = failure.as_dict()
        report['status'] = failure.as_dict()['status']
        report['checks'].append({'id': 'input_validation', 'pass': False,
                                 'message': failure.message})
        return report
    report['kernelcache_validation'] = validation
    add_check(report, 'input_validation', True,
              'format, version and SHA-256 passed before __PRELINK_INFO read')

    native_path = Path(native_kernel)
    if not native_path.is_file():
        return blocked(report, 'missing_native_kernel',
                       'native kernel candidate not found', {'path': str(native_path)})
    native_bytes = native_path.read_bytes()
    try:
        native_image = pc.parse_macho(native_bytes)
    except ValueError as error:
        return blocked(report, 'invalid_native_kernel', str(error),
                       {'path': str(native_path)})
    if native_image['filetype'] != pc.MH_EXECUTE:
        return blocked(report, 'invalid_native_kernel',
                       f"native kernel is not MH_EXECUTE ({native_image['filetype']})",
                       {'path': str(native_path)})
    add_check(report, 'native_kernel_format', True,
              'native kernel is an ordinary arm64 MH_EXECUTE',
              {'sha256': pc.sha256_bytes(native_bytes), 'bytes': len(native_bytes),
               'mh_noundefs': bool(native_image['flags'] & pc.MH_NOUNDEFS)})

    np, ep = import_xnu_prelink(xnu_prelink_dir)
    original_bytes = Path(kernelcache_path).read_bytes()
    if pc.sha256_bytes(original_bytes) != validation['sha256']:
        return blocked(report, 'input_changed', 'kernelcache changed after validation')
    try:
        original_image, metadata, entries = read_prelink_metadata(original_bytes, np)
    except Exception as error:
        return blocked(report, 'invalid_prelink_metadata',
                       f'cannot parse __PRELINK_INFO after validation: {error}',
                       {'path': str(kernelcache_path)})
    closure = dependency_closure(entries, roots)
    dependency_ok = not closure['missing'] and not closure['cycles']
    add_check(report, 'dependency_closure', dependency_ok,
              'root dependency closure resolves all declared OSBundleLibraries'
              if dependency_ok else 'root dependency closure has missing or cyclic entries',
              {'roots': list(roots), 'selected_order': closure['selected_order'],
               'kernel_interfaces': closure['kernel_interfaces'],
               'missing': closure['missing'], 'cycles': closure['cycles']})
    report['prelink'] = {
        'slide': slide, 'slide_raw': hex(slide), 'page_size': page_size,
        'roots': list(roots),
        'metadata_entries': len(entries),
        'dependency_closure': closure,
    }
    if not dependency_ok:
        return blocked(report, 'missing_declared_dependency'
                       if closure['missing'] else 'dependency_cycle',
                       'root dependency closure failed', closure,
                       status='blocked_prelink_plan_error')

    try:
        plan_report = np.plan(native_bytes, original_bytes, roots, slide,
                              page_size=page_size)
    except Exception as error:
        message = str(error)
        code = 'plan_error'
        if 'Missing declared dependency' in message:
            code = 'missing_declared_dependency'
        elif 'Undeclared pointer dependency' in message:
            code = 'undeclared_pointer_dependency'
        elif 'native address candidates' in message or 'Native export' in message:
            code = 'unresolved_kernel_symbol'
        elif 'pointer' in message.lower() or 'KASLR' in message:
            code = 'relocation_error'
        report['prelink']['plan_error'] = message
        add_check(report, 'prelink_plan', False, message)
        return blocked(report, code, message, {'path': str(kernelcache_path)},
                       status='blocked_prelink_plan_error')
    report['prelink'].update({
        'components': plan_report['components'],
        'codeless_components': plan_report['codeless_components'],
        'kernel_interfaces': plan_report['kernel_interfaces'],
        'native_sha256': plan_report['native_sha256'],
        'original_sha256': plan_report['original_sha256'],
    })
    add_check(report, 'prelink_plan', True,
              'XnuPrelink plan resolved components, kernel interfaces and pointer table',
              {'components': len(plan_report['components']),
               'codeless_components': len(plan_report['codeless_components']),
               'kernel_interfaces': len(plan_report['kernel_interfaces']),
               'pointer_counts': plan_report['pointer_counts']})

    try:
        modules = component_modules(original_bytes, entries, plan_report['components'], np)
    except (ValueError, KeyError) as error:
        return blocked(report, 'invalid_component_layout', str(error))
    unresolved = audit_unresolved(native_bytes, original_bytes, native_image,
                                  plan_report, entries, plan_report['components'],
                                  modules, np)
    add_check(report, 'unresolved_symbols', unresolved['pass'],
              'native symbols, available component symbols and kernel bindings checked'
              if unresolved['pass']
              else 'unresolved symbols or kernel bindings remain', unresolved)
    report['prelink']['unresolved_symbols'] = unresolved

    relocations = audit_relocations(metadata, plan_report)
    add_check(report, 'relocations', relocations['pass'],
              'KASLR pointer table and bindings are consistent'
              if relocations['pass'] else 'relocation table errors', relocations)
    report['prelink']['relocations'] = relocations

    early = audit_early_security_init(entries, modules, early_security_init,
                                      slide, roots)
    add_check(report, 'early_security_init', early['pass'],
              'early initializer target is valid in the original component'
              if early['pass'] else 'early initializer rejected', early)
    report['prelink']['early_security_init'] = early

    emission = {'errors': [], 'pass': False}
    if early['pass']:
        early_map = ({early_security_init['bundle']: early_security_init['address']}
                     if early_security_init else {})
        try:
            candidate_bytes, emitted_report = ep.emit(
                native_bytes, original_bytes, roots, slide,
                early_map or None, page_size=page_size)
            emission = {
                'candidate_sha256': emitted_report.get('candidate_sha256'),
                'candidate_bytes': emitted_report.get('candidate_bytes'),
                'components': emitted_report.get('components'),
                'codeless_components': emitted_report.get('codeless_components'),
                'early_security_initializers': emitted_report.get(
                    'early_security_initializers', {}),
                'pointer_counts': emitted_report.get('pointer_counts', {}),
                'source_inputs_modified': emitted_report.get(
                    'source_inputs_modified'),
                'runtime_qualified': emitted_report.get('runtime_qualified'),
                'loadable': emitted_report.get('loadable'),
                'errors': [],
            }
            verification = verify_candidate(candidate_bytes, emitted_report,
                                            early_security_init, slide, np)
            emission.update(verification)
            emission['pass'] = verification['pass']
        except Exception as error:
            emission['errors'].append(str(error))
            emission['pass'] = False
    else:
        emission['errors'].append('candidate emission skipped: early initializer rejected')
    if source_paths is None:
        tree = cat_root() / DEFAULT_TREE_REL
        source_paths = {key: tree / relative
                        for key, relative in DEFAULT_SOURCE_RELS.items()}
    startup = audit_startup_sources(source_paths)
    add_check(report, 'startup_order_static', startup['pass'],
              'OSKext::start early-init placement and boot order verified statically; '
              'runtime execution not observed' if startup['pass']
              else 'static startup order audit failed', startup)
    report['startup_order'] = startup

    if emit_candidate and emission['pass'] and all(check['pass'] for check in report['checks']):
        destination = Path(emit_candidate)
        record = destination.with_suffix('.json')
        try:
            if (destination == record or os.path.lexists(destination) or os.path.lexists(record)):
                raise FileExistsError(f'refuse to overwrite candidate or record: {destination}')
            destination.parent.mkdir(parents=True, exist_ok=True)
            with record.open('x', encoding='utf-8') as fp:
                json.dump(emitted_report, fp, indent=2)
                fp.write('\n')
            with destination.open('xb') as fp:
                fp.write(candidate_bytes)
            emission['written_candidate'] = str(destination)
        except OSError as error:
            emission['errors'].append(str(error))
            emission['pass'] = False
    add_check(report, 'candidate_emission', emission['pass'],
              'candidate generated in memory and verified'
              if emission['pass'] else 'candidate emission failed', emission)
    report['candidate_emission'] = emission
    report['all_checks_pass'] = all(check['pass'] for check in report['checks'])
    report['status'] = 'analyzed' if report['all_checks_pass'] else 'analysis_failed'
    report['runtime_executed'] = False
    report['real_prelink_executed'] = (validation['sha256'] == pc.EXPECTED_KERNELCACHE_SHA256
                                       and bool(emission.get('candidate_sha256')))
    report['note'] = ('Static analysis only; no kernel was executed and no runtime '
                      'registration was observed.')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path,
                        default=cat_root() / inputs.DEFAULT_PROFILE_REL)
    parser.add_argument('--kernelcache', type=Path,
                        help='explicit local original kernelcache; required for analysis')
    parser.add_argument('--native-kernel', type=Path,
                        default=cat_root() / DEFAULT_NATIVE_REL)
    parser.add_argument('--tree', type=Path, default=cat_root() / DEFAULT_TREE_REL,
                        help='r2 tree providing OSKext/startup source anchors')
    parser.add_argument('--xnu-prelink', type=Path,
                        default=cat_root() / DEFAULT_XNUPRELINK_REL)
    parser.add_argument('--page-size', type=lambda value: int(value, 0),
                        choices=(4096, 16384), default=4096)
    parser.add_argument('--slide', type=lambda value: int(value, 0),
                        help='override profile slide (default: kernel.prelink.slide)')
    parser.add_argument('--root', action='append', default=[],
                        help='override profile roots (repeatable; tests only)')
    parser.add_argument('--early-security-init', metavar='BUNDLE=ORIGINAL_VA',
                        help='override profile early_security_init')
    parser.add_argument('--emit-candidate', type=Path,
                        help='write the emitted candidate and .json only after validation')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        profile = inputs.check_profile(args.profile)
    except Exception as error:
        report = base_report()
        report['status'] = 'blocked_profile_invalid'
        report['first_failure'] = {'code': 'profile_invalid',
                                   'message': f'cannot load profile: {error}'}
        text = json.dumps(report, indent=2, ensure_ascii=False) + '\n'
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text)
        sys.stdout.write(text)
        return 1
    roots = args.root or profile['prelink']['roots']
    slide = args.slide if args.slide is not None else profile['prelink']['slide']
    try:
        early = (pc.parse_early_security_init(args.early_security_init)
                 if args.early_security_init is not None
                 else profile['prelink']['early_security_init'])
    except ValueError as error:
        parser.error(str(error))
    source_paths = {key: args.tree / relative
                    for key, relative in DEFAULT_SOURCE_RELS.items()}
    report = analyze_prelink(
        args.native_kernel, args.kernelcache,
        profile['prelink']['kernelcache_sha256'],
        pc.EXPECTED_KERNELCACHE_VERSION, profile['os']['darwin'],
        roots, slide, args.page_size, early, args.xnu_prelink,
        source_paths=source_paths, emit_candidate=args.emit_candidate)
    report['profile'] = {'path': profile['path'], 'sha256': profile['sha256'],
                         'os': profile['os'], 'ipsw': profile['ipsw']}
    text = json.dumps(report, indent=2, ensure_ascii=False) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    sys.stdout.write(text)
    return 0 if report['all_checks_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
