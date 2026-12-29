#!/usr/bin/env python3
"""第 10 轮：r2 树 prelinked 配置的离线审计（只读；不执行真实预链接）。

核对 4 KiB 页、NativeAES 性格、SoftwareAES 归档与 recorded-address 绑定、
corecrypto 提供者边界、31 个根组件清单和可确定的本机导出。原版 kernelcache
缺失时明确标注未能确认的依赖闭包、重定位和实机注册顺序。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prelink_common as pc  # noqa: E402
import prelink_inputs as inputs  # noqa: E402

SCHEMA = 'r2-prelinked-audit/1'
DEFAULT_TREE_REL = 'experiments/r2/tree-lubancat4'
DEFAULT_ARCH_PROFILE_REL = 'third_party/UniXNU/profiles/arch/arm64/profile.toml'
DEFAULT_REFERENCE_AUDITS = (
    'third_party/UniXNU-opi5plus/scripts/data/opi5plus-storage-interface-audit.json',
    'third_party/UniXNU-evb10/scripts/data/evb10-storage-interface-audit.json',
    'third_party/UniXNU-orangepi5/scripts/data/storage-interface-audit.json',
)
KERNEL_SHA256 = 'b49c423302cb30d1f0f3d7ec770d1b138fc22ebc1797b8ac4a8e1cac5f5ce576'
STRIPPED_SHA256 = '17cbdaee8e652521aee6b95f0afb50769adb05d7ed734cd280fb74fdb73d0310'
KNOWN_ABSENT_KPI_PREFIXES = (
    '__ZN26IOUnifiedAddressTranslator', '__ZTV26IOUnifiedAddressTranslator',
    '_pmap_iommu_', '_pmap_cs_configuration',
    '_pmap_has_iofilter_protected_write', '_nvme_ppl_get_desc',
    '_sart_get_desc', '_t6000dart_', '_t8020dart_', '_t8110dart_',
    '_uat_get_desc',
)
REQUIRED_KPI_EXPORTS = (
    '_register_crypto_functions', '_register_and_init_prng',
    '_amfi_interface_register', '_img4_interface_register', '_mac_policy_register',
    '_lck_mtx_lock', '_lck_mtx_unlock', '_kprintf', '_IOMallocData_external',
    '_IOMallocZeroData_external', '_PE_parse_boot_argn', '_strlcpy', '_memcpy',
    '_bzero',
)


def root_default(relative):
    import os
    return Path(os.environ.get('CAT_ROOT', Path.cwd())) / relative


def read_json(path):
    # Compile record JSON files written by the XNU build end with a trailing comma.
    return json.loads(Path(path).read_text().strip().rstrip(','))


def read_text(path):
    return Path(path).read_text(encoding='utf-8', errors='replace')


def walk_kernel_names(value, result):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'kernel_names' and isinstance(item, list):
                result.update(item)
            else:
                walk_kernel_names(item, result)
    elif isinstance(value, list):
        for item in value:
            walk_kernel_names(item, result)
    return result


def kernel_symbol_index(kernel_bytes):
    image = pc.parse_macho(kernel_bytes)
    records = pc.symbols(kernel_bytes, image)
    defined, defined_external, absolute, undefined = set(), set(), {}, []
    for record in records:
        if record['stab']:
            continue
        if record['defined']:
            defined.add(record['name'])
            if record['external']:
                defined_external.add(record['name'])
                if record['kind'] == pc.N_ABS:
                    if record['name'] in absolute and absolute[record['name']] != record['value']:
                        raise ValueError(f'conflicting absolute symbol {record["name"]}')
                    absolute[record['name']] = record['value']
        elif record['external'] and record['kind'] == pc.N_UNDF and record['name']:
            undefined.append(record['name'])
    return image, records, defined, defined_external, absolute, sorted(set(undefined))


def parse_bindings_source(path):
    names = []
    bindings = {}
    for line in read_text(path).splitlines():
        stripped = line.strip()
        globl = re.match(r'^\.globl\s+(\S+)\s*$', stripped)
        setting = re.match(r'^\.set\s+(\S+)\s*,\s*(0x[0-9a-fA-F]+)\s*$', stripped)
        if globl:
            names.append(globl.group(1))
        elif setting:
            bindings[setting.group(1)] = int(setting.group(2), 16)
    if len(names) != len(bindings) or set(names) != set(bindings):
        raise ValueError('.globl and .set entries disagree')
    return bindings, names


def parse_all_kpi(path):
    literal, comments, wildcards = [], [], []
    for line in read_text(path).splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith('#'):
            comments.append(stripped)
            continue
        token = stripped.split()[0]
        if '*' in token:
            wildcards.append(token)
            continue
        literal.append(token)
    return literal, comments, wildcards


def audit_tree(tree, profile_path, arch_profile_path, reference_audits,
               inference_log_root=None, expected_kernel_sha=KERNEL_SHA256,
               expected_stripped_sha=STRIPPED_SHA256, kernelcache=None):
    tree = Path(tree)
    obj = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
    profile = pc.load_profile(profile_path)
    pc.validate_profile_identity(profile)
    arch_profile = pc.load_toml(arch_profile_path)
    kernel_path = obj / 'mach.development.bcm2837.unstripped.noctf'
    kernel_bytes = kernel_path.read_bytes()
    image, records, defined, defined_external, absolute, undefined = \
        kernel_symbol_index(kernel_bytes)
    kernel_sha = pc.sha256_bytes(kernel_bytes)
    report = {
        'schema': SCHEMA,
        'tool': 'scripts/remote/audit_r2_prelinked.py',
        'tree': str(tree),
        'offline_only': True,
        'real_prelink_executed': False,
        'runtime_executed': False,
        'checks': [],
        'profile': {
            'path': profile['path'], 'sha256': profile['sha256'],
            'os': profile['os'], 'ipsw': profile['ipsw'],
            'slide': profile['prelink']['slide'],
            'kernelcache_sha256': profile['prelink']['kernelcache_sha256'],
            'roots': profile['prelink']['roots'],
            'early_security_init': profile['prelink']['early_security_init'],
            'trust_cache_sha256': profile['trust_cache_sha256'],
        },
        'kernel': {
            'path': str(kernel_path), 'bytes': len(kernel_bytes),
            'sha256': kernel_sha, 'cputype': image['cputype'],
            'filetype': image['filetype'], 'flags': f"{image['flags']:#x}",
            'uuid': image['uuid'], 'source_version': image['source_version'],
            'build_version': image['build_version'],
            'defined_symbol_names': len(defined),
            'defined_external_names': len(defined_external),
            'absolute_symbols': len(absolute),
            'undefined_external_names': undefined,
        },
        'original_kernelcache': {
            'present': False, 'expected_sha256': pc.EXPECTED_KERNELCACHE_SHA256,
            'candidates_checked': [],
        },
        'all_checks_pass': False,
        'status': None,
    }

    def add(identifier, fn):
        try:
            passed, message, details = fn()
        except Exception as error:
            passed, message, details = False, f'check exception: {error}', {
                'error': f'{type(error).__name__}: {error}'}
        report['checks'].append({'id': identifier, 'pass': bool(passed),
                                 'message': message, 'details': details})
        return bool(passed)

    def check_profile_identity():
        pc.validate_profile_identity(profile)
        roots = profile['prelink']['roots']
        early = profile['prelink']['early_security_init']
        return True, 'locked profile identity and 31 roots validated', {
            'roots_count': len(roots), 'roots': roots,
            'critical_roots_present': all(item in roots for item in pc.CRITICAL_ROOTS),
            'early_security_init': early, 'slide': profile['prelink']['slide'],
            'slide_raw': profile['prelink']['slide_raw'],
            'trust_cache_sha256': profile['trust_cache_sha256'],
        }

    def check_page_size():
        arch = arch_profile.get('arch') or {}
        mode_path = obj / '.page-size-mode'
        mode = read_text(mode_path).strip() if mode_path.is_file() else None
        build_script = read_text(tree / 'scripts/build-xnu-4k-baseline.sh')
        default_4k = 'ARM64_16K_PAGES=${XNU_ARM64_16K_PAGES:-0}' in build_script
        prng_record = read_json(obj / 'osfmk/DEVELOPMENT/prng_random.o.json')
        tokens = pc.normalize_compile_arguments(prng_record.get('arguments', []))
        sixteen_k_flag = any(token == '-DXNU_ARM64_16K_PAGES=1' for token in tokens)
        text_section = next(
            (section for segment in image['segments'] if segment['name'] == '__TEXT_EXEC'
             for section in segment['sections'] if section['name'] == '__text'), None)
        text_align = text_section['align'] if text_section else None
        ok = (arch.get('name') == 'arm64' and arch.get('page_size') == 4096
              and mode == '0' and default_4k and not sixteen_k_flag
              and text_align == 12)
        return ok, '4 KiB page mode established from arch profile, build stamp, flags and text align', {
            'arch_profile': arch, 'page_size_mode_stamp': mode,
            'build_script_default_4k': default_4k,
            'compile_uses_16k_flag': sixteen_k_flag,
            'text_section_align_log2': text_align,
        }

    def check_prelinked_mode():
        crypto_mode = read_text(obj / 'osfmk/DEVELOPMENT/.crypto-bootstrap-mode').strip()
        trust_mode = read_text(obj / 'osfmk/DEVELOPMENT/.trust-cache-mode').strip()
        build_script = read_text(tree / 'scripts/build-xnu-4k-baseline.sh')
        prng_undef_rule = ('EXTRA_MAKE_ARGS+=("prng_random.o_CFLAGS_ADD='
                           '-UXNU_SOURCE_CORECRYPTO14")') in build_script
        ok = crypto_mode == 'prelinked' and trust_mode == '1' and prng_undef_rule
        return ok, 'r2 tree is prelinked crypto mode with runtime trust cache enabled', {
            'crypto_bootstrap_mode': crypto_mode, 'trust_cache_mode': trust_mode,
            'prng_undef_rule': prng_undef_rule,
        }

    def check_prng_provider_disabled():
        record = read_json(obj / 'osfmk/DEVELOPMENT/prng_random.o.json')
        arguments = record.get('arguments', [])
        effective = pc.effective_macro(arguments, 'XNU_SOURCE_CORECRYPTO14')
        prng_bytes = (obj / 'osfmk/DEVELOPMENT/prng_random.o').read_bytes()
        prng_image = pc.parse_macho(prng_bytes)
        prng_defined = pc.defined_names(prng_bytes, prng_image)
        prng_undefined = pc.undefined_external_names(prng_bytes, prng_image)
        kernel_source_symbols = sorted(
            name for name in defined if name.startswith('_source_corecrypto14_'))
        ok = (effective == ('undefined', None)
              and not any(name in prng_defined for name in
                          ('_source_corecrypto14_bootstrap',
                           '_source_corecrypto14_status'))
              and '_corecrypto_kext_start' not in prng_undefined
              and '_corecrypto_kext_start' not in defined
              and not kernel_source_symbols)
        return ok, 'source corecrypto bootstrap is compiled out and absent from r2 kernel', {
            'effective_XNU_SOURCE_CORECRYPTO14': effective,
            'prng_defined_source_symbols': sorted(
                name for name in prng_defined if 'source_corecrypto14' in name),
            'prng_undefined_corecrypto_kext_start':
                '_corecrypto_kext_start' in prng_undefined,
            'kernel_has_corecrypto_kext_start':
                '_corecrypto_kext_start' in defined,
            'kernel_source_corecrypto_symbols': kernel_source_symbols,
        }

    def check_native_aes():
        record = read_json(obj / 'iokit/DEVELOPMENT/KernelConfigTables.cpo.json')
        effective = pc.effective_macro(record.get('arguments', []), 'XNU_NATIVE_AES')
        source = read_text(tree / '.cache/xnu-work/iokit/KernelConfigTables.cpp')
        normalized = re.sub(r'\s+', ' ', source)
        cpo = (obj / 'iokit/DEVELOPMENT/KernelConfigTables.cpo').read_bytes()
        marker_names = ('__ZN9NativeAES10gMetaClassE', '__ZTV9NativeAES',
                        '__ZN9NativeAES5startEP9IOService')
        native_names = sorted(name for name in defined if 'NativeAES' in name)
        ok = (effective == ('defined', '1')
              and '#if defined(XNU_NATIVE_AES) && XNU_NATIVE_AES' in source
              and "'IOClass' = NativeAES;" in normalized
              and "'IOProviderClass' = IOResources;" in normalized
              and b'NativeAES' in cpo and b'IOResources' in cpo
              and all(name in defined for name in marker_names))
        return ok, 'NativeAES personality compiled and linked into r2 native kernel', {
            'effective_XNU_NATIVE_AES': effective,
            'source_personality_gate': '#if defined(XNU_NATIVE_AES) && XNU_NATIVE_AES' in source,
            'compiled_cpo_contains_NativeAES': b'NativeAES' in cpo,
            'required_markers_present': all(name in defined for name in marker_names),
            'native_aes_defined_symbol_count': len(native_names),
        }

    def check_software_aes():
        archive_path = tree / 'build/software-aes/libSoftwareAES.a'
        archive_bytes = archive_path.read_bytes()
        archive_sha = pc.sha256_bytes(archive_bytes)
        members = pc.parse_archive(archive_path)
        member_map = {member['name']: member['data'] for member in members}
        member_names = sorted(member_map)
        bindings_path = tree / 'scripts/data/native-aes-original-bindings.S'
        bindings, globl_names = parse_bindings_source(bindings_path)
        bindings_obj = member_map['original-bindings.o']
        bindings_image = pc.parse_macho(bindings_obj)
        archive_abs = pc.absolute_symbols(bindings_obj, bindings_image)
        native_obj = member_map['NativeAES.o']
        native_image = pc.parse_macho(native_obj)
        native_undefined = pc.undefined_external_names(native_obj, native_image)
        native_io_undef = sorted(name for name in native_undefined
                                 if 'IOAESAccelerator' in name)
        stamp = read_text(obj / '.native-aes-link-input').strip()
        stamp_tokens = stamp.split('|')
        linkarchives = read_text(obj / 'mach.development.bcm2837.link/'
                                 'mach.development.bcm2837.linkarchives')
        force_load_ok = any(
            Path(token.split('-Wl,-force_load,', 1)[1]).resolve() == archive_path.resolve()
            for token in linkarchives.split()
            if token.startswith('-Wl,-force_load,'))
        script_text = read_text(tree / 'scripts/build-software-aes-bindings.py')
        recorded_fallback = (
            "recorded = ROOT / 'scripts/data/native-aes-original-bindings.S'" in script_text
            and 'if not audit_path.is_file() and recorded.is_file():' in script_text
            and 'PASS: native AES bound with the recorded original-kernelcache addresses'
            in script_text)
        audit_json_absent = not (tree / 'build/image4-ignition/'
                                 'aes-interface-audit.json').exists()
        bindings_json_absent = not (tree / 'build/software-aes/bindings.json').exists()
        log_candidates = []
        if inference_log_root:
            log_candidates.append(Path(inference_log_root))
        log_candidates += [tree.parent / 'logs/archives/build-software-aes-bindings.log',
                           tree / 'logs/archives/build-software-aes-bindings.log']
        log_path = next((path for path in log_candidates if path.is_file()), None)
        log_text = read_text(log_path) if log_path else ''
        log_pass = 'PASS: native AES bound with the recorded original-kernelcache addresses' in log_text
        kernel_io_abs = {name: value for name, value in absolute.items()
                         if 'IOAESAccelerator' in name}
        addresses_in_original_range = all(
            0xFFFFFFF000000000 <= address < 0xFFFFFFF100000000
            for address in bindings.values())
        ok = (member_names == ['NativeAES.o', 'original-bindings.o']
              and archive_abs == bindings
              and set(native_io_undef) <= set(bindings)
              and len(bindings) == 22
              and stamp_tokens[0] == f'1:{archive_sha}'
              and force_load_ok
              and recorded_fallback and audit_json_absent and bindings_json_absent
              and log_path is not None and log_pass
              and set(kernel_io_abs) <= set(bindings)
              and all(kernel_io_abs[name] == bindings[name] for name in kernel_io_abs)
              and set(native_io_undef) <= set(kernel_io_abs)
              and addresses_in_original_range)
        return ok, ('SoftwareAES archive, recorded absolute bindings and force_load link '
                    'identity match; original layout still unconfirmed'), {
            'archive_path': str(archive_path), 'archive_sha256': archive_sha,
            'members': member_names,
            'native_aes_link_stamp_first_token': stamp_tokens[0],
            'link_force_load': force_load_ok,
            'recorded_fallback_script': recorded_fallback,
            'audit_json_absent': audit_json_absent,
            'bindings_json_absent': bindings_json_absent,
            'build_log': str(log_path) if log_path else None,
            'build_log_recorded_fallback': log_pass,
            'bindings_declared': len(globl_names),
            'bindings_archive_abs_match_source': archive_abs == bindings,
            'native_aes_undefined_ioaes': native_io_undef,
            'kernel_absolute_ioaes_count': len(kernel_io_abs),
            'kernel_absolute_ioaes_matches_source': all(
                kernel_io_abs[name] == bindings[name] for name in kernel_io_abs),
            'unreferenced_binding_names': sorted(set(bindings) - set(kernel_io_abs)),
            'addresses_in_original_range': addresses_in_original_range,
            'original_layout_confirmed': False,
            'runtime_ioaes_service_wait_confirmed': False,
        }

    def check_corecrypto():
        report_ns = read_json(tree / 'build/corecrypto-2023/build-report-namespaced.json')
        survey_ns = read_json(tree / 'build/corecrypto-2023/link-survey-namespaced.json')
        archive_ns = tree / 'build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a'
        archive_sha = pc.sha256_file(archive_ns)
        unresolved = survey_ns.get('unresolved_external_names', [])
        missing_unresolved = sorted(name for name in unresolved if name not in defined)
        linkarchives = read_text(obj / 'mach.development.bcm2837.link/'
                                 'mach.development.bcm2837.linkarchives')
        namespaced_linked = str(archive_ns.resolve()) in linkarchives
        namespaced_force_loaded = ('-Wl,-force_load,'
                                   + str(archive_ns.resolve())) in linkarchives
        cc14 = sorted(name for name in defined if '_cc14_' in name)
        required = ('_register_crypto_functions', '_register_and_init_prng',
                    '_corecrypto_available')
        kernel_provider_registered = report_ns.get(
            'kernel_provider_registered', report_ns.get('provider_registered'))
        ok = (archive_sha == report_ns.get('archive_sha256')
              and report_ns.get('compiled_sources') == 529
              and report_ns.get('failures') == 0
              and report_ns.get('namespace_isolated') is True
              and kernel_provider_registered is False
              and report_ns.get('crypto_selftests_passed') is False
              and survey_ns.get('missing_kernel_names') == []
              and survey_ns.get('duplicate_kernel_names') == []
              and survey_ns.get('provider_registered') is False
              and survey_ns.get('abi_compatibility_proven') is False
              and not missing_unresolved
              and namespaced_linked and not namespaced_force_loaded
              and all(name in defined for name in required)
              and '_corecrypto_kext_start' not in defined
              and not cc14)
        return ok, ('namespaced corecrypto archive is unregistered/unforced and kernel '
                    'provides its required exports; original provider unverified'), {
            'namespaced_archive_sha256': archive_sha,
            'source_revision': report_ns.get('source_revision'),
            'compiled_sources': report_ns.get('compiled_sources'),
            'namespace_isolated': report_ns.get('namespace_isolated'),
            'kernel_provider_registered': kernel_provider_registered,
            'crypto_selftests_passed': report_ns.get('crypto_selftests_passed'),
            'missing_kernel_names': survey_ns.get('missing_kernel_names'),
            'duplicate_kernel_names': survey_ns.get('duplicate_kernel_names'),
            'unresolved_external_names': len(unresolved),
            'unresolved_external_names_missing_from_kernel': missing_unresolved,
            'namespaced_archive_linked_without_force_load': (
                namespaced_linked and not namespaced_force_loaded),
            'kernel_exports_required_for_corecrypto': {
                name: name in defined for name in required},
            'kernel_corecrypto_kext_start_present': '_corecrypto_kext_start' in defined,
            'kernel_cc14_symbols': cc14,
            'expected_provider_from_original_corecrypto_kext': True,
            'original_provider_verified': False,
        }

    def check_kernel_contract():
        nocf = obj / 'mach.development.bcm2837.unstripped.noctf'
        unstripped = obj / 'mach.development.bcm2837.unstripped'
        stripped = obj / 'mach.development.bcm2837'
        nocf_sha = pc.sha256_file(nocf)
        unstripped_sha = pc.sha256_file(unstripped) if unstripped.is_file() else None
        stripped_sha = pc.sha256_file(stripped) if stripped.is_file() else None
        markers = {}
        for name in ('_kalloc_sparse_prelink_index_version',
                     '_native_prelink_security_init_version'):
            hits = [record for record in records
                    if not record['stab'] and record['defined']
                    and record['name'] == name]
            if len(hits) != 1:
                markers[name] = {'present': False, 'hit_count': len(hits)}
            else:
                value = pc.read_u32(kernel_bytes, image, hits[0]['value'])
                markers[name] = {'present': True, 'address': hex(hits[0]['value']),
                                 'value': value}
        darwin_present = pc.segment_contains(
            kernel_bytes, image,
            f'Darwin Kernel Version {pc.EXPECTED_DARWIN}'.encode(),
            ('__TEXT', '__TEXT_EXEC', '__DATA_CONST'))
        ok = (nocf_sha == expected_kernel_sha
              and unstripped_sha in (None, expected_kernel_sha)
              and (stripped_sha is None or stripped_sha == expected_stripped_sha)
              and image['filetype'] == pc.MH_EXECUTE
              and bool(image['flags'] & pc.MH_NOUNDEFS)
              and bool(image['flags'] & pc.MH_PIE)
              and image['source_version'] == pc.EXPECTED_XNU_VERSION
              and image['build_version']
              and image['build_version']['platform'] == 2
              and darwin_present
              and markers['_kalloc_sparse_prelink_index_version'].get('value') == 1
              and markers['_native_prelink_security_init_version'].get('value') == 1
              and not undefined)
        return ok, 'r2 native Mach-O matches locked prelink ABI markers and has zero undefined symbols', {
            'nocf_sha256': nocf_sha, 'unstripped_sha256': unstripped_sha,
            'stripped_sha256': stripped_sha, 'flags': f"{image['flags']:#x}",
            'uuid': image['uuid'], 'source_version': image['source_version'],
            'build_version': image['build_version'],
            'darwin_version_string_present': darwin_present,
            'prelink_abi_markers': markers,
            'undefined_external_symbols': undefined,
        }

    def check_roots_exports():
        roots = profile['prelink']['roots']
        reference_names = set()
        reference_files = []
        for raw in reference_audits:
            path = Path(raw)
            if not path.is_file():
                continue
            data = read_json(path)
            if data.get('original_sha256') != pc.EXPECTED_KERNELCACHE_SHA256:
                raise ValueError(f'reference audit names another original: {path}')
            walk_kernel_names(data, reference_names)
            reference_files.append(str(path))
        missing_reference = sorted(name for name in reference_names if name not in defined)
        kpi_literals, kpi_comments, kpi_wildcards = parse_all_kpi(obj / 'all-kpi.exp')
        kpi_unique = sorted(set(kpi_literals))
        kpi_missing = sorted(name for name in kpi_unique if name not in defined)
        kpi_unexpected = sorted(
            name for name in kpi_missing
            if not name.startswith(KNOWN_ABSENT_KPI_PREFIXES))
        required_missing = sorted(
            name for name in REQUIRED_KPI_EXPORTS
            if name not in set(kpi_literals) or name not in defined)
        alias_tokens = []
        for line in read_text(obj / 'all-alias.exp').splitlines():
            for token in line.split():
                if token.startswith('_'):
                    alias_tokens.append(token)
        alias_missing = sorted(set(alias_tokens) - defined)
        ok = (len(roots) == pc.EXPECTED_ROOT_COUNT
              and bool(reference_files) and not missing_reference
              and not kpi_unexpected and not required_missing and not alias_missing)
        return ok, ('31 roots and known local export contracts match r2 kernel; full '
                    'component import closure awaits original kernelcache'), {
            'roots_count': len(roots), 'roots': roots,
            'reference_audit_files': reference_files,
            'reference_kernel_names': len(reference_names),
            'reference_kernel_names_missing': missing_reference,
            'all_kpi_literal_entries': len(kpi_literals),
            'all_kpi_unique_literals': len(kpi_unique),
            'all_kpi_duplicates': sorted(
                {name for name in kpi_literals if kpi_literals.count(name) > 1}),
            'all_kpi_comment_lines': len(kpi_comments),
            'all_kpi_wildcard_entries': kpi_wildcards,
            'all_kpi_defined': len(kpi_unique) - len(kpi_missing),
            'all_kpi_missing': kpi_missing,
            'all_kpi_known_config_absent': kpi_missing,
            'all_kpi_unexpected_missing': kpi_unexpected,
            'required_kpi_exports_missing': required_missing,
            'all_alias_tokens': len(set(alias_tokens)),
            'all_alias_missing': alias_missing,
            'full_31_root_import_closure_available': False,
            'original_prelink_metadata_available': False,
        }

    def check_original_state():
        candidates = [Path(kernelcache)] if kernelcache is not None else [
            tree / '.cache/firmware/kernelcache.macho/kernelcache.release.ipad7.decompressed',
            tree / 'out/ipsw/21H461/kernelcache.decompressed',
        ]
        checked = []
        present = []
        for path in candidates:
            item = {'path': str(path), 'exists': path.exists()}
            if path.is_file():
                item['bytes'] = path.stat().st_size
                item['sha256'] = pc.sha256_file(path)
                present.append(path)
            checked.append(item)
        report['original_kernelcache'] = {
            'present': bool(present),
            'expected_sha256': pc.EXPECTED_KERNELCACHE_SHA256,
            'candidates_checked': checked,
        }
        valid = any(entry.get('sha256') == pc.EXPECTED_KERNELCACHE_SHA256 for entry in checked)
        return valid or (kernelcache is None and not present), 'original kernelcache availability and hash', {
            'present': bool(present), 'candidates_checked': checked,
            'matches_locked_sha256': valid,
            'expected_sha256': pc.EXPECTED_KERNELCACHE_SHA256,
            'real_prelink_executed': False,
        }

    add('profile_identity_and_roots', check_profile_identity)
    add('page_size_4k', check_page_size)
    add('prelinked_mode', check_prelinked_mode)
    add('prng_source_provider_disabled', check_prng_provider_disabled)
    add('native_aes_personality', check_native_aes)
    add('software_aes_archive_and_bindings', check_software_aes)
    add('corecrypto_provider_boundary', check_corecrypto)
    add('kernel_macho_contract', check_kernel_contract)
    add('roots_local_exports', check_roots_exports)
    add('original_kernelcache_state', check_original_state)
    report['all_checks_pass'] = all(check['pass'] for check in report['checks'])
    present = report['original_kernelcache']['present']
    report['status'] = ('local_audit_pass_original_missing'
                        if report['all_checks_pass'] and not present
                        else 'local_audit_pass' if report['all_checks_pass']
                        else 'local_audit_failed')
    report['limitations'] = [
        '此脚本仅审计本机输入，不执行预链接。',
        '未读取 31 个根组件的 OSBundleLibraries/未解析符号/重定位/注册调用代码。',
        'SoftwareAES 的绝对绑定地址未与原版组件布局核对，IOAESAccelerator 运行期等待未验证。',
        'corecrypto 真实提供者应为原版 com.apple.kec.corecrypto；本审计未验证其启动与 selftest。',
        '静态检查不等于实机执行；r10 未上板、未运行内核。',
    ]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, default=root_default(DEFAULT_TREE_REL))
    parser.add_argument('--profile', type=Path,
                        default=root_default(inputs.DEFAULT_PROFILE_REL))
    parser.add_argument('--arch-profile', type=Path,
                        default=root_default(DEFAULT_ARCH_PROFILE_REL))
    parser.add_argument('--reference-audit', action='append', type=Path,
                        help='reference storage interface audit JSON (repeatable)')
    parser.add_argument('--build-log', type=Path,
                        help='optional SoftwareAES bindings build log override')
    parser.add_argument('--kernelcache', type=Path, help='verify an explicit local 21H461 kernelcache digest')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    references = args.reference_audit or [
        root_default(relative) for relative in DEFAULT_REFERENCE_AUDITS]
    try:
        report = audit_tree(args.tree, args.profile, args.arch_profile, references,
                            args.build_log, kernelcache=args.kernelcache)
    except Exception as error:
        report = {'schema': SCHEMA, 'status': 'local_audit_error',
                  'first_failure': {'code': type(error).__name__, 'message': str(error)},
                  'all_checks_pass': False, 'checks': []}
    text = json.dumps(report, indent=2, ensure_ascii=False) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    sys.stdout.write(text)
    return 0 if report.get('all_checks_pass') else 1


if __name__ == '__main__':
    sys.exit(main())
