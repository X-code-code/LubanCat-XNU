#!/usr/bin/env python3
"""核查第 9 轮 source 模式 XNU 内核：配置、真实密码学提供者、POST 封装与 Mach-O 结构。

只读取实验树、日志和本地归档，不执行内核、不联网、不修改树。
“链接与封装通过”不等于“内核已启动”或“POST 已执行”；报告的 runtime 字段保持未执行标记。
"""
import argparse
import hashlib
import hmac
import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

OBJ_REL = 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
KERNEL_NAME = 'mach.development.bcm2837'
SEALED_REL = f'{OBJ_REL}/{KERNEL_NAME}.unstripped'
NOCTF_REL = f'{OBJ_REL}/{KERNEL_NAME}.unstripped.noctf'
STRIPPED_REL = f'{OBJ_REL}/{KERNEL_NAME}'
HMAC_JSON_REL = f'{SEALED_REL}.crypto-hmac.json'
LINKS_REL = f'{OBJ_REL}/{KERNEL_NAME}.link/{KERNEL_NAME}.linkarchives'
LINK_FILELIST_REL = f'{OBJ_REL}/link.filelist'

LINKED_ARCHIVE_BASENAMES = [
    'libfirehose_kernel.a',
    'libcorecrypto_kernel_noasm-namespaced.a',
    'libArmDTPlatform.a',
    'libArmCpu.a',
    'libpthread_kernel.a',
    'libmockfs_fixture.a',
    'libLinkStubs.a',
]
FORBIDDEN_LINK_BASENAMES = [
    'libcorecrypto_kernel_noasm.a',
    'libSoftwareAES.a',
    'libAppleKeyStoreState.a',
]
REQUIRED_SYMBOLS = [
    '__start', '_start_first_cpu', '_source_corecrypto14_bootstrap',
    '_source_corecrypto14_status', '_corecrypto_kext_start', '_fipspost_post',
    '_fipspost_get_hmac', '_fipspost_precalc_hmac', '_trust_cache_runtime_init',
    '_load_static_trust_cache', '_img4if', '_amfi', '_img4_interface_register',
    '_amfi_interface_register', '_mockfs_mountroot', '_native_emmc_root_trusted',
]
PAGE_SIZE = 0x1000
TEXT_VMADDR = 0xFFFFFFF007004000
N_WEAK_DEF = 0x0080
MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
MH_EXECUTE = 2
MH_NOUNDEFS = 0x1
MH_PIE = 0x200000
LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2
LC_UNIXTHREAD = 0x5
LC_UUID = 0x1B
N_STAB = 0xE0
N_TYPE = 0x0E
N_SECT = 0x0E
N_UNDF = 0x0


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def read_json_record(path):
    return json.loads(path.read_text().strip().rstrip(','))


def normalize_flags(arguments):
    """Return compiler arguments with split -D/-U pairs normalized as -DNAME=VAL / -UNAME."""
    result = []
    index = 0
    while index < len(arguments):
        value = arguments[index]
        if value in ('-D', '-U') and index + 1 < len(arguments):
            result.append(value + arguments[index + 1])
            index += 2
            continue
        result.append(value)
        index += 1
    return result


def record_source(record):
    source = Path(record.get('file', ''))
    if not source.is_absolute():
        source = Path(record.get('directory', '')) / source
    return source.resolve()


def parse_macho(data):
    """Minimal 64-bit Mach-O parser sufficient for kernels and objects (no external tools)."""
    if len(data) < 32:
        raise ValueError('file shorter than mach_header_64')
    magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, reserved = struct.unpack_from('<8I', data, 0)
    if magic != MH_MAGIC_64:
        raise ValueError(f'not 64-bit Mach-O (magic {magic:#x})')
    if 32 + sizeofcmds > len(data):
        raise ValueError('load commands extend beyond file')
    offset = 32
    segments, sections = [], {}
    symtab = None
    entry_pc = None
    uuid = None
    load_commands = []
    for index in range(ncmds):
        if offset + 8 > len(data):
            raise ValueError('truncated load command header')
        cmd, size = struct.unpack_from('<II', data, offset)
        if size < 8 or offset + size > len(data):
            raise ValueError(f'truncated load command {cmd:#x}')
        load_commands.append(cmd)
        if cmd == LC_SEGMENT_64:
            name, vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, segflags = \
                struct.unpack_from('<16s4Q4I', data, offset + 8)
            seg = {
                'name': name.rstrip(b'\0').decode('ascii', 'replace'),
                'vmaddr': vmaddr, 'vmsize': vmsize, 'fileoff': fileoff, 'filesize': filesize,
                'maxprot': maxprot, 'initprot': initprot, 'nsects': nsects, 'flags': segflags,
                'sections': [],
            }
            segments.append(seg)
            for section_index in range(nsects):
                field = offset + 72 + section_index * 80
                if field + 80 > offset + size:
                    raise ValueError('section header outside LC_SEGMENT_64')
                sectname, segname, addr, size_bytes, file_offset, align, reloff, nreloc, secflags = \
                    struct.unpack_from('<16s16sQQIIIII', data, field)
                section = {
                    'sectname': sectname.rstrip(b'\0').decode('ascii', 'replace'),
                    'segname': segname.rstrip(b'\0').decode('ascii', 'replace'),
                    'addr': addr, 'size': size_bytes, 'offset': file_offset, 'align': align,
                    'reloff': reloff, 'nreloc': nreloc, 'flags': secflags,
                }
                seg['sections'].append(section)
                sections[(section['segname'], section['sectname'])] = section
        elif cmd == LC_SYMTAB:
            symoff, nsyms, stroff, strsize = struct.unpack_from('<4I', data, offset + 8)
            symtab = {'symoff': symoff, 'nsyms': nsyms, 'stroff': stroff, 'strsize': strsize}
        elif cmd == LC_UNIXTHREAD:
            flavor, count = struct.unpack_from('<II', data, offset + 8)
            # arm64 ARM_THREAD_STATE64: 29 x, fp, lr, sp, pc, cpsr (+ pad), 68 words total.
            if flavor == 6 and count == 68 and size >= 16 + 68 * 4:
                words = struct.unpack_from('<34Q', data, offset + 16)
                entry_pc = words[32]
        elif cmd == LC_UUID and size >= 24:
            uuid = data[offset + 8:offset + 24].hex()
        offset += size
    return {
        'header': {'magic': magic, 'cputype': cputype, 'cpusubtype': cpusubtype,
                   'filetype': filetype, 'ncmds': ncmds, 'sizeofcmds': sizeofcmds, 'flags': flags},
        'segments': segments, 'sections': sections, 'symtab': symtab,
        'entry_pc': entry_pc, 'uuid': uuid, 'load_commands': load_commands,
    }


def macho_symbols(data, macho):
    table = macho.get('symtab')
    if not table:
        return {}
    symoff, nsyms, stroff, strsize = (table['symoff'], table['nsyms'], table['stroff'], table['strsize'])
    if symoff + nsyms * 16 > len(data) or stroff + strsize > len(data):
        raise ValueError('symbol table outside file')
    result = {}
    for index in range(nsyms):
        strx, ntype, nsect, ndesc, value = struct.unpack_from('<IBBHQ', data, symoff + index * 16)
        if ntype & N_STAB:
            continue
        start = stroff + strx
        if start >= len(data):
            continue
        end = data.find(b'\0', start, stroff + strsize)
        if end < 0:
            continue
        name = data[start:end].decode('utf-8', 'replace')
        entry = {'value': value, 'type': ntype, 'sect': nsect, 'desc': ndesc}
        # Prefer a defined external record when duplicate local/private records exist.
        if name not in result or (ntype & N_TYPE) == N_SECT and (ntype & 0x01):
            result[name] = entry
    return result


def section_containing(macho, address):
    sections = macho['sections']
    for (segname, sectname), section in sections.items():
        if section['size'] and section['addr'] <= address < section['addr'] + section['size']:
            if section['offset'] == 0 and not (section['flags'] & 0xff):
                return (segname, sectname), section, None  # S_ZEROFILL
            return (segname, sectname), section, section['offset'] + (address - section['addr'])
    for seg in macho['segments']:
        if seg['filesize'] and seg['vmaddr'] <= address < seg['vmaddr'] + seg['vmsize']:
            fileoff = seg['fileoff'] + (address - seg['vmaddr'])
            return (seg['name'], None), None, fileoff
    return None, None, None


def verify_post_seal(data, macho):
    """Recompute the source provider's POST HMAC over the first __TEXT(_EXEC)/__text section."""
    text = None
    for key in (('__TEXT', '__text'), ('__TEXT_EXEC', '__text')):
        if key in macho['sections']:
            text = macho['sections'][key]
            break
    if text is None:
        for key, section in macho['sections'].items():
            if key[1] == '__text' and key[0] in ('__TEXT', '__TEXT_EXEC'):
                text = section
                break
    hmac_section = None
    hmac_key = None
    for key, section in macho['sections'].items():
        if key[1] == '__fips_hmacs':
            if hmac_section is not None:
                raise ValueError('multiple __fips_hmacs sections')
            hmac_section, hmac_key = section, key
    if text is None or hmac_section is None:
        raise ValueError('missing __text or __fips_hmacs section')
    if hmac_section['size'] != 32:
        raise ValueError('__fips_hmacs is not 32 bytes')
    if text['offset'] + text['size'] > len(data):
        raise ValueError('__text outside file')
    if hmac_section['offset'] + hmac_section['size'] > len(data):
        raise ValueError('__fips_hmacs outside file')
    computed = hmac.digest(b'\0', data[text['offset']:text['offset'] + text['size']], 'sha256')
    stored = data[hmac_section['offset']:hmac_section['offset'] + 32]
    text_segment = next((seg for seg in macho['segments'] if seg['name'] == text['segname']), None)
    base = next((seg for seg in macho['segments'] if seg['name'] == '__TEXT'), None)
    header_relative_ok = bool(
        text_segment and base and text['addr'] - base['vmaddr'] == text['offset'] - 0)
    return {
        'text_section': f"{text['segname']},{text['sectname']}",
        'text_file_offset': hex(text['offset']), 'text_bytes': text['size'],
        'text_vmaddr': hex(text['addr']), 'text_align': 1 << text['align'] if text['align'] < 32 else None,
        'hmac_section': f'{hmac_key[0]},{hmac_key[1]}',
        'hmac_file_offset': hex(hmac_section['offset']),
        'computed_hmac_sha256': computed.hex(), 'stored_hmac_sha256': stored.hex(),
        'hmac_matches': computed == stored, 'header_relative_mapping': header_relative_ok,
    }


def has_define(arguments, name_value):
    return any(arg == '-D' + name_value or arg == name_value for arg in arguments)


def has_define_prefix(arguments, name):
    return any(arg == '-D' + name or arg.startswith('-D' + name + '=') or
               arg == name or arg.startswith(name + '=')
               for arg in arguments)


def has_undef(arguments, name):
    return any(arg == '-U' + name or arg == name for arg in arguments)


def check_compile_record(tree, relative, required_defines=(), forbidden_defines=(),
                         forbidden_undefs=()):
    path = tree / OBJ_REL / relative
    if not path.is_file():
        return {'present': False, 'path': relative}
    record = read_json_record(path)
    arguments = normalize_flags(record.get('arguments', []))
    source = record_source(record)
    tree_resolved = tree.resolve()
    try:
        source.relative_to(tree_resolved)
        inside = True
    except ValueError:
        inside = False
    return {
        'present': True, 'path': relative,
        'source': str(source), 'source_inside_tree': inside,
        'source_expected': str((tree / '.cache/xnu-work' / {
            'osfmk/DEVELOPMENT/prng_random.o.json': 'osfmk/prng/prng_random.c',
            'osfmk/DEVELOPMENT/startup.o.json': 'osfmk/kern/startup.c',
            'bsd/DEVELOPMENT/vfs_conf.o.json': 'bsd/vfs/vfs_conf.c',
            'iokit/DEVELOPMENT/KernelConfigTables.cpo.json': 'iokit/KernelConfigTables.cpp',
        }.get(relative, '')).resolve()),
        'matching_flags': [arg for arg in arguments
                           if arg.startswith(('-DXNU_', '-UXNU_', '-DMOCKFS=', '-UMOCKFS'))],
        'required_defines_present': {name: has_define(arguments, name) for name in required_defines},
        'forbidden_defines_absent': {name: not has_define_prefix(arguments, name)
                                     for name in forbidden_defines},
        'forbidden_undefs_absent': {name: not has_undef(arguments, name)
                                    for name in forbidden_undefs},
    }


def check_tree(tree, bootstrap_log=None, link_log=None):
    tree = tree.resolve()
    checks = {}
    report = {'tree': str(tree), 'checks': checks, 'runtime_selftests_executed': False,
              'boot_verified': False}

    mode_path = tree / OBJ_REL / 'osfmk/DEVELOPMENT/.crypto-bootstrap-mode'
    mode = mode_path.read_text().strip() if mode_path.is_file() else None
    report['crypto_bootstrap_mode'] = mode
    checks['crypto_bootstrap_mode_is_source'] = mode == 'source'

    prng = check_compile_record(tree, 'osfmk/DEVELOPMENT/prng_random.o.json',
                                required_defines=['XNU_SOURCE_CORECRYPTO14=1'],
                                forbidden_undefs=['XNU_SOURCE_CORECRYPTO14'])
    report['prng_random_record'] = prng
    checks['prng_random_source_provider_compiled'] = bool(
        prng.get('present') and prng.get('source_inside_tree')
        and all(prng.get('required_defines_present', {}).values())
        and all(prng.get('forbidden_undefs_absent', {}).values()))

    startup = check_compile_record(tree, 'osfmk/DEVELOPMENT/startup.o.json',
                                   required_defines=['XNU_NATIVE_TRUST_CACHE=1'])
    vfs = check_compile_record(tree, 'bsd/DEVELOPMENT/vfs_conf.o.json', required_defines=['MOCKFS=1'])
    kct = check_compile_record(tree, 'iokit/DEVELOPMENT/KernelConfigTables.cpo.json',
                               forbidden_defines=['XNU_NATIVE_AES'])
    report['startup_record'] = startup
    report['vfs_conf_record'] = vfs
    report['kernel_config_tables_record'] = kct
    checks['trust_cache_runtime_enabled'] = bool(
        startup.get('present') and all(startup.get('required_defines_present', {}).values()))
    checks['mockfs_enabled'] = bool(vfs.get('present') and all(vfs.get('required_defines_present', {}).values()))
    checks['native_aes_personality_absent'] = bool(
        kct.get('present') and all(kct.get('forbidden_defines_absent', {}).values()))

    # Every compile record must resolve inside this tree (no stale r2 paths).
    records = list((tree / OBJ_REL).rglob('*.o.json')) + list((tree / OBJ_REL).rglob('*.cpo.json'))
    outside, malformed, compilers, record_sources = [], [], set(), 0
    for path in records:
        try:
            record = read_json_record(path)
            source = record_source(record)
            source.relative_to(tree)
            args = normalize_flags(record.get('arguments', []))
            if args:
                compilers.add(args[0])
            record_sources += 1
        except Exception as error:  # noqa: BLE001 - report malformed/outside records
            text = str(path.relative_to(tree / OBJ_REL)).replace('\\', '/')
            if 'outside' in str(error) or isinstance(error, ValueError) and 'not in the subpath' in str(error):
                outside.append({'record': text, 'error': str(error)})
            else:
                malformed.append({'record': text, 'error': str(error)})
    # Recompute outside explicitly to keep the error classification simple.
    outside = []
    for path in records:
        try:
            record_source(read_json_record(path)).relative_to(tree)
        except ValueError:
            outside.append(str(path.relative_to(tree / OBJ_REL)))
        except Exception:  # noqa: BLE001 - malformed already counted
            pass
    report['compile_records'] = {
        'total': len(records), 'sources_inside_tree': record_sources,
        'sources_outside_tree': outside[:20], 'malformed': malformed[:20],
        'compilers': sorted(compilers),
    }
    checks['all_compile_sources_inside_tree'] = bool(records) and not outside and not malformed
    checks['clang24_compiler_used'] = bool(compilers) and all(
        c.endswith('/toolchain/unixnu-linux/llvm/bin/clang-24') for c in compilers)

    archives = []
    for rel in ('build/link-stubs/libLinkStubs.a', 'build/mockfs-fixture/libmockfs_fixture.a',
                'build/libpthread-kernel/libpthread_kernel.a',
                'build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a',
                'build/armdt-platform/libArmDTPlatform.a', 'build/armcpu/libArmCpu.a'):
        path = tree / rel
        archives.append({'path': rel, 'present': path.is_file(),
                         'bytes': path.stat().st_size if path.is_file() else 0,
                         'sha256': sha256_file(path) if path.is_file() else None})
    report['archives'] = archives
    checks['required_archives_present'] = all(item['present'] for item in archives)

    links_path = tree / LINKS_REL
    link_tokens = links_path.read_text().split() if links_path.is_file() else []
    basenames = []
    for token in link_tokens:
        for part in token.split(','):
            if part.endswith('.a'):
                basenames.append(part.rsplit('/', 1)[-1])
    report['link_archives'] = {'file_present': links_path.is_file(), 'tokens': link_tokens,
                               'basenames': basenames}
    firehose_linked = ('libfirehose_kernel.a' in basenames or '-lfirehose_kernel' in link_tokens)
    checks['linked_archives_expected'] = bool(
        links_path.is_file() and firehose_linked
        and all(name in basenames for name in LINKED_ARCHIVE_BASENAMES
                if name != 'libfirehose_kernel.a'))
    checks['forbidden_archives_absent_from_link'] = all(
        name not in basenames for name in FORBIDDEN_LINK_BASENAMES)

    sealed = tree / SEALED_REL
    noctf = tree / NOCTF_REL
    stripped = tree / STRIPPED_REL
    hmac_json = tree / HMAC_JSON_REL
    artifacts = {}
    for label, path in (('sealed', sealed), ('noctf', noctf), ('stripped', stripped)):
        artifacts[label] = {'path': str(path), 'present': path.is_file(),
                            'bytes': path.stat().st_size if path.is_file() else 0,
                            'sha256': sha256_file(path) if path.is_file() else None}
    report['artifacts'] = artifacts
    checks['sealed_kernel_present'] = sealed.is_file()

    if not sealed.is_file():
        report['all_checks_pass'] = False
        return report
    data = sealed.read_bytes()
    macho = parse_macho(data)
    symbols = macho_symbols(data, macho)
    header = macho['header']
    report['macho'] = {
        'magic': hex(header['magic']), 'cputype': hex(header['cputype']),
        'filetype': header['filetype'], 'flags': hex(header['flags']),
        'ncmds': header['ncmds'], 'sizeofcmds': header['sizeofcmds'],
        'uuid': macho['uuid'], 'entry_pc': hex(macho['entry_pc']) if macho['entry_pc'] is not None else None,
        'segments': [{key: seg[key] for key in ('name', 'vmaddr', 'vmsize', 'fileoff', 'filesize',
                                                 'maxprot', 'initprot', 'nsects')}
                     for seg in macho['segments'] if seg['vmsize'] or seg['filesize']],
        'text': None, 'fips_hmac': None,
    }
    checks['arm64_mh_execute'] = (
        header['cputype'] == CPU_TYPE_ARM64 and header['filetype'] == MH_EXECUTE)
    checks['noundefs_pie_flags'] = bool(
        header['flags'] & MH_NOUNDEFS and header['flags'] & MH_PIE)
    text_segment = next((seg for seg in macho['segments'] if seg['name'] == '__TEXT'), None)
    report['macho']['text'] = text_segment and {
        'vmaddr': hex(text_segment['vmaddr']), 'vmsize': hex(text_segment['vmsize']),
        'fileoff': hex(text_segment['fileoff']), 'filesize': hex(text_segment['filesize'])}
    checks['text_vmaddr_expected'] = bool(text_segment and text_segment['vmaddr'] == TEXT_VMADDR)

    nonempty_segments = [seg for seg in macho['segments'] if seg['vmsize']]
    report['page_alignment'] = {
        'page_size': PAGE_SIZE,
        'misaligned_vmaddr': [seg['name'] for seg in nonempty_segments if seg['vmaddr'] % PAGE_SIZE],
        'misaligned_fileoff': [seg['name'] for seg in nonempty_segments
                               if seg['filesize'] and seg['fileoff'] % PAGE_SIZE],
    }
    checks['segments_page_aligned'] = (not report['page_alignment']['misaligned_vmaddr']
                                       and not report['page_alignment']['misaligned_fileoff'])

    try:
        post = verify_post_seal(data, macho)
        report['macho']['fips_hmac'] = post
        checks['post_hmac_matches_text'] = bool(post['hmac_matches'] and post['header_relative_mapping'])
        checks['text_page_aligned'] = bool(post['text_align'] == PAGE_SIZE)
        report['post_seal'] = post
    except ValueError as error:
        report['post_seal_error'] = str(error)
        checks['post_hmac_matches_text'] = False
        checks['text_page_aligned'] = False

    if hmac_json.is_file():
        try:
            meta = json.loads(hmac_json.read_text())
        except Exception as error:  # noqa: BLE001
            meta = {'error': str(error)}
    else:
        meta = None
    report['hmac_metadata'] = meta
    checks['hmac_metadata_matches_kernel'] = bool(
        isinstance(meta, dict) and meta.get('kernel_sha256') == artifacts['sealed']['sha256']
        and meta.get('hmac_sha256') == report.get('post_seal', {}).get('computed_hmac_sha256')
        and meta.get('hmac_file_offset') == report.get('post_seal', {}).get('hmac_file_offset')
        and meta.get('code_file_offset') == report.get('post_seal', {}).get('text_file_offset')
        and meta.get('code_bytes') == report.get('post_seal', {}).get('text_bytes')
        and meta.get('runtime_selftests_executed') is False)
    report['static_if_sites_prepatched'] = meta.get('static_if_sites_prepatched') if isinstance(meta, dict) else None
    report['static_if_setup_present'] = '_static_if_tests_setup' in symbols

    defined = {name: entry for name, entry in symbols.items()
               if (entry['type'] & N_TYPE) == N_SECT}
    missing = [name for name in REQUIRED_SYMBOLS if name not in defined]
    report['required_symbols'] = {'missing': missing,
                                  'values': {name: hex(defined[name]['value'])
                                             for name in REQUIRED_SYMBOLS if name in defined}}
    checks['required_symbols_present'] = not missing
    checks['source_provider_bootstrap_in_kernel'] = (
        '_source_corecrypto14_bootstrap' in defined and '_corecrypto_kext_start' in defined)
    checks['native_emmc_hook_is_weak'] = bool(
        '_native_emmc_root_trusted' in defined
        and defined['_native_emmc_root_trusted']['desc'] & N_WEAK_DEF)
    checks['entry_pc_is_start'] = bool(
        macho['entry_pc'] is not None and '__start' in defined
        and macho['entry_pc'] == defined['__start']['value'])

    pointer_state = {}
    for name in ('_img4if', '_amfi'):
        if name not in defined:
            pointer_state[name] = {'present': False}
            continue
        address = defined[name]['value']
        section_key, section, file_offset = section_containing(macho, address)
        if file_offset is None:
            initial = None
            if section and section_key and section_key[1] in ('__const', '__data') and section['offset']:
                initial = data[section['offset']:section['offset'] + 8]
            pointer_state[name] = {'present': True, 'address': hex(address),
                                   'section': section_key, 'file_offset': file_offset,
                                   'initial_is_null': initial == b'\0' * 8 if initial is not None else None}
        else:
            initial = data[file_offset:file_offset + 8]
            pointer_state[name] = {'present': True, 'address': hex(address),
                                   'section': section_key, 'file_offset': hex(file_offset),
                                   'initial_u64': int.from_bytes(initial, 'little'),
                                   'initial_is_null': initial == b'\0' * 8}
    report['interface_pointers'] = pointer_state
    checks['image4_amfi_null_at_link'] = all(
        pointer_state[name].get('initial_is_null') is True for name in ('_img4if', '_amfi'))

    report['native_aes_bytes_in_kernel'] = b'NativeAES' in data
    checks['native_aes_absent_from_kernel'] = not report['native_aes_bytes_in_kernel']

    # Object-level evidence: prng_random.o defines the bootstrap and imports the real corecrypto entry.
    prng_obj = tree / OBJ_REL / 'osfmk/DEVELOPMENT/prng_random.o'
    prng_symbols = {}
    if prng_obj.is_file():
        prng_data = prng_obj.read_bytes()
        prng_macho = parse_macho(prng_data)
        prng_symbols = macho_symbols(prng_data, prng_macho)
    report['prng_object'] = {
        'present': prng_obj.is_file(),
        'defines_bootstrap': '_source_corecrypto14_bootstrap' in prng_symbols and
                             prng_symbols['_source_corecrypto14_bootstrap']['type'] & N_TYPE == N_SECT,
        'references_corecrypto_kext_start': '_corecrypto_kext_start' in prng_symbols and
                                           prng_symbols['_corecrypto_kext_start']['type'] & N_TYPE == N_UNDF,
    }
    checks['prng_object_source_provider'] = bool(
        report['prng_object']['present'] and report['prng_object']['defines_bootstrap']
        and report['prng_object']['references_corecrypto_kext_start'])

    if link_log is not None and link_log.is_file():
        text = link_log.read_text(errors='replace')
        undefined = bool(re.search(r'Undefined symbols|symbol\(s\) not found|referenced from:', text))
        errors = [line for line in text.splitlines() if re.match(r'^(clang|ld): (fatal )?error:', line)]
        report['link_log'] = {'path': str(link_log), 'lines': len(text.splitlines()),
                              'undefined_symbols': undefined, 'errors': errors[:10],
                              'post_seal_line': 'Source kernel POST integrity field populated' in text}
        checks['link_log_clean'] = not undefined and not errors
        checks['link_log_show_post_seal'] = report['link_log']['post_seal_line']
    if bootstrap_log is not None and bootstrap_log.is_file():
        text = bootstrap_log.read_text(errors='replace')
        report['bootstrap_log'] = {
            'path': str(bootstrap_log),
            'has_source_corecrypto_undefined': bool(
                '_corecrypto_kext_start' in text and '_source_corecrypto14_bootstrap' in text
                and 'prng_random.o' in text),
            'expected_mockfs_and_root_hooks': all(
                name in text for name in ('_mockfs_mountroot', '_mockfs_vfsops',
                                          '_mockfs_vnodeop_opv_desc', '_native_emmc_root_trusted')),
        }
        checks['bootstrap_log_exposes_source_provider_gap'] = bool(
            report['bootstrap_log']['has_source_corecrypto_undefined']
            and report['bootstrap_log']['expected_mockfs_and_root_hooks'])

    report['all_checks_pass'] = all(checks.values())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', required=True, type=Path)
    parser.add_argument('--bootstrap-log', type=Path)
    parser.add_argument('--link-log', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f'output directory not empty: {out}')
    out.mkdir(parents=True, exist_ok=True)
    report = check_tree(args.tree, args.bootstrap_log, args.link_log)
    payload = json.dumps(report, indent=2, ensure_ascii=False) + '\n'
    (out / 'source-kernel.json').write_text(payload)
    for name, ok in report['checks'].items():
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    for key in ('sealed', 'noctf', 'stripped'):
        item = report['artifacts'][key]
        print(f"{key}: {item['bytes']} bytes {item['sha256']}")
    if report.get('post_seal'):
        print(f"POST HMAC: {report['post_seal']['computed_hmac_sha256']} match={report['post_seal']['hmac_matches']}")
    print(f"all_checks_pass: {report['all_checks_pass']}")
    return 0 if report['all_checks_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
