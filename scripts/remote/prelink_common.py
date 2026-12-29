"""只读的预链接输入与 Mach-O 检查辅助函数（纯标准库，不联网、不改输入）。

本模块只提供服务给第 10 轮离线预检、r2 配置审计和显式 --kernelcache 分析脚本。
它不导入 UniXNU，也不包含可能触发 IPSW 抓取的代码路径。
"""
from __future__ import annotations

import hashlib
import struct
import tomllib
from pathlib import Path

MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
MH_EXECUTE = 2
MH_FILESET = 12
MH_NOUNDEFS = 0x1
MH_PIE = 0x200000
LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2
LC_UUID = 0x1B
LC_VERSION_MIN_IPHONEOS = 0x25
LC_SOURCE_VERSION = 0x2A
LC_BUILD_VERSION = 0x32

N_STAB = 0xE0
N_TYPE = 0x0E
N_UNDF = 0x0
N_ABS = 0x2
N_SECT = 0x0E
N_EXT = 0x01

# 锁定身份（见 third_party/UniXNU/profiles/os/ipados-17.7.11-21H461/profile.toml 与 docs/35）。
EXPECTED_OS = 'ipados-17.7.11-21H461'
EXPECTED_DARWIN = '23.6.0'
EXPECTED_XNU_VERSION = '10063.141.1'
# 21H461 的交付内核与 OS profile 选择的开放源码基线分别锁定。
EXPECTED_KERNELCACHE_VERSION = '10063.142.1.703.8'
EXPECTED_PRODUCT = 'iPad7,1'
EXPECTED_VERSION = '17.7.11'
EXPECTED_BUILD = '21H461'
EXPECTED_DEVICE_CLASS = 'j120ap'
EXPECTED_KERNELCACHE_SHA256 = (
    'f18b4df865405f2a287b84977d7aca745e056d656d9fc9df1662970ce2969de7'
)
EXPECTED_SLIDE = -0x1000000
EXPECTED_ROOT_COUNT = 31
EXPECTED_EARLY_BUNDLE = 'com.apple.driver.AppleMobileFileIntegrity'
EXPECTED_EARLY_ADDRESS = 0xFFFFFFF005AB4AE0
EXPECTED_PRELINK_TOOL = 'kits/XnuPrelink/emit_prelink.py'
CRITICAL_ROOTS = (
    'com.apple.security.AppleImage4',
    'com.apple.driver.AppleMobileFileIntegrity',
    'com.apple.kec.corecrypto',
    'com.apple.iokit.IOStorageFamily',
    'com.apple.filesystems.apfs',
    'com.apple.security.sandbox',
)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def load_toml(path):
    with open(path, 'rb') as stream:
        return tomllib.load(stream)


def parse_early_security_init(raw):
    """Parse the profile's ``BUNDLE=ORIGINAL_VA`` selector strictly."""
    if raw in (None, ''):
        return None
    if not isinstance(raw, str):
        raise ValueError('early_security_init must be a string')
    identifier, separator, address = raw.partition('=')
    if not separator or not identifier or not address:
        raise ValueError('early_security_init must be BUNDLE=ORIGINAL_VA')
    try:
        value = int(address, 0)
    except ValueError as error:
        raise ValueError(f'early_security_init address is not an integer: {address!r}') from error
    if not 0 <= value < 1 << 64:
        raise ValueError('early_security_init address outside 64-bit range')
    return {'raw': raw, 'bundle': identifier, 'address': value,
            'aligned': value % 4 == 0}


def load_profile(path):
    """Return the locked fields of an OS profile without merging other profiles."""
    path = Path(path)
    data = load_toml(path)
    os_section = data.get('os') or {}
    ipsw = data.get('ipsw') or {}
    prelink = (data.get('kernel') or {}).get('prelink') or {}
    payload = data.get('payload') or {}
    slide_raw = prelink.get('slide', '0')
    try:
        slide = int(str(slide_raw), 0)
    except ValueError as error:
        raise ValueError(f'invalid kernel.prelink.slide: {slide_raw!r}') from error
    roots = prelink.get('roots')
    if not isinstance(roots, list) or not all(isinstance(item, str) for item in roots):
        raise ValueError('kernel.prelink.roots must be a list of strings')
    sha = prelink.get('kernelcache_sha256')
    if not isinstance(sha, str):
        raise ValueError('kernel.prelink.kernelcache_sha256 must be a string')
    return {
        'path': str(path),
        'sha256': sha256_file(path),
        'os': {key: os_section.get(key)
               for key in ('name', 'darwin', 'xnu_version', 'xnu_revision')},
        'ipsw': {key: ipsw.get(key)
                 for key in ('product', 'version', 'build', 'device_class', 'url')},
        'prelink': {
            'tool': prelink.get('tool'),
            'kernel': prelink.get('kernel'),
            'kernelcache_sha256': sha.lower(),
            'slide': slide,
            'slide_raw': str(slide_raw),
            'roots': list(roots),
            'early_security_init': parse_early_security_init(
                prelink.get('early_security_init')),
        },
        'trust_cache_sha256': list(payload.get('trust_cache_sha256') or []),
    }


def validate_profile_identity(profile, expected_kernelcache_sha256=None):
    """Check the profile matches the one lock described in docs/35.

    Tests may pass a synthetic expected kernelcache digest while keeping every
    other locked identity field identical.
    """
    expected_sha = (expected_kernelcache_sha256 or EXPECTED_KERNELCACHE_SHA256).lower()
    errors = []
    os_section, ipsw, prelink = profile['os'], profile['ipsw'], profile['prelink']
    checks = [
        (os_section.get('name'), EXPECTED_OS, 'os.name'),
        (os_section.get('darwin'), EXPECTED_DARWIN, 'os.darwin'),
        (os_section.get('xnu_version'), EXPECTED_XNU_VERSION, 'os.xnu_version'),
        (ipsw.get('product'), EXPECTED_PRODUCT, 'ipsw.product'),
        (ipsw.get('version'), EXPECTED_VERSION, 'ipsw.version'),
        (ipsw.get('build'), EXPECTED_BUILD, 'ipsw.build'),
        (ipsw.get('device_class'), EXPECTED_DEVICE_CLASS, 'ipsw.device_class'),
        (prelink.get('kernelcache_sha256'), expected_sha,
         'kernel.prelink.kernelcache_sha256'),
        (prelink.get('slide'), EXPECTED_SLIDE, 'kernel.prelink.slide'),
        (prelink.get('tool'), EXPECTED_PRELINK_TOOL, 'kernel.prelink.tool'),
    ]
    for actual, expected, label in checks:
        if actual != expected:
            errors.append(f'{label}: got {actual!r}, expected {expected!r}')
    roots = prelink.get('roots') or []
    if len(roots) != EXPECTED_ROOT_COUNT:
        errors.append(f'roots count: got {len(roots)}, expected {EXPECTED_ROOT_COUNT}')
    if len(set(roots)) != len(roots):
        errors.append('roots contain duplicate bundle identifiers')
    for identifier in CRITICAL_ROOTS:
        if identifier not in roots:
            errors.append(f'required root missing: {identifier}')
    early = prelink.get('early_security_init')
    if not early:
        errors.append('kernel.prelink.early_security_init missing')
    else:
        if early.get('bundle') != EXPECTED_EARLY_BUNDLE:
            errors.append(f"early_security_init bundle: got {early.get('bundle')!r}, "
                          f"expected {EXPECTED_EARLY_BUNDLE!r}")
        if early.get('address') != EXPECTED_EARLY_ADDRESS:
            errors.append(f"early_security_init address: got {early.get('address'):#x}, "
                          f"expected {EXPECTED_EARLY_ADDRESS:#x}")
        if not early.get('aligned'):
            errors.append('early_security_init address is not 4-byte aligned')
        if early.get('bundle') not in roots:
            errors.append('early_security_init bundle is not among the prelink roots')
    trust_caches = profile.get('trust_cache_sha256') or []
    if len(trust_caches) != 2 or not all(
            isinstance(item, str) and len(item) == 64
            and all(ch in '0123456789abcdef' for ch in item.lower())
            for item in trust_caches):
        errors.append('payload.trust_cache_sha256 must contain two SHA-256 digests')
    if errors:
        raise ValueError('; '.join(errors))


def format_source_version(value):
    """Decode LC_SOURCE_VERSION's A.B.C.D.E bitfields, trimming trailing zero components."""
    parts = [(value >> 40) & 0xFFFFFF, (value >> 30) & 0x3FF,
             (value >> 20) & 0x3FF, (value >> 10) & 0x3FF, value & 0x3FF]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return '.'.join(str(part) for part in parts)


def decode_build_version(value):
    return f'{(value >> 16) & 0xFFFF}.{(value >> 8) & 0xFF}.{value & 0xFF}'


def parse_macho(data, at=0, *, parent_segments=None):
    """Strictly parse an ordinary 64-bit little-endian ARM64 Mach-O image.

    Only header/load-command metadata is returned; section/segment contents are addressed
    through explicit ``backed_offset`` reads by callers.
    """
    if at < 0 or at + 32 > len(data):
        raise ValueError('Mach-O header outside image')
    magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, reserved = \
        struct.unpack_from('<8I', data, at)
    if magic != MH_MAGIC_64:
        raise ValueError(f'not a 64-bit Mach-O (magic {magic:#x})')
    if cputype != CPU_TYPE_ARM64 or cpusubtype != 0:
        raise ValueError(f'not ordinary arm64 (cputype {cputype:#x}, cpusubtype {cpusubtype:#x})')
    if parent_segments is not None and filetype != 11:
        raise ValueError('expected MH_KEXT_BUNDLE in coalesced kernelcache')
    if 32 + sizeofcmds > len(data) - at:
        raise ValueError('load commands extend beyond image')
    end = at + 32 + sizeofcmds
    offset = at + 32
    commands, segments, symtabs = [], [], []
    uuid = None
    source_version_raw = None
    build_version = None
    version_min = None
    for _ in range(ncmds):
        if offset + 8 > end:
            raise ValueError('truncated load command header')
        command, length = struct.unpack_from('<II', data, offset)
        if length < 8 or length % 8 or offset + length > end:
            raise ValueError('invalid load command extent')
        commands.append({'cmd': command, 'offset': offset, 'size': length})
        if command == LC_SEGMENT_64:
            if length < 72:
                raise ValueError('truncated LC_SEGMENT_64')
            name, vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, segflags = \
                struct.unpack_from('<16s4Q4I', data, offset + 8)
            if length != 72 + 80 * nsects or filesize > vmsize or vmaddr + vmsize > 1 << 64:
                raise ValueError('invalid segment extent')
            if filesize and parent_segments is not None:
                # 合并后的 kext 各段不再相对其头部连续存放。按父映像的 VA 唯一映射。
                fileoff = backed_offset(parent_segments, vmaddr, filesize, len(data))
            elif filesize and (fileoff > len(data) - at or filesize > len(data) - at - fileoff):
                raise ValueError('segment file range outside image')
            segment = {
                'name': name.rstrip(b'\0').decode('ascii', 'replace'),
                'va': vmaddr, 'size': vmsize, 'fileoff': fileoff, 'filesize': filesize,
                'maxprot': maxprot, 'initprot': initprot, 'nsects': nsects,
                'flags': segflags, 'command_offset': offset, 'sections': [],
            }
            for index in range(nsects):
                section_at = offset + 72 + index * 80
                section_name, _, address, extent, section_offset, align = \
                    struct.unpack_from('<16s16sQQII', data, section_at)
                if extent and not vmaddr <= address <= address + extent <= vmaddr + vmsize:
                    raise ValueError('section outside segment')
                segment['sections'].append({
                    'name': section_name.rstrip(b'\0').decode('ascii', 'replace'),
                    'va': address, 'size': extent, 'fileoff': section_offset,
                    'align': align, 'command_offset': section_at,
                })
            segments.append(segment)
        elif command == LC_SYMTAB:
            if length != 24:
                raise ValueError('invalid LC_SYMTAB size')
            symoff, nsyms, stroff, strsize = struct.unpack_from('<4I', data, offset + 8)
            if parent_segments is not None and (nsyms or strsize):
                raise ValueError('nonempty embedded kext symbol tables require separate linkedit mapping')
            if symoff + nsyms * 16 > len(data) or stroff + strsize > len(data):
                raise ValueError('symbol table outside image')
            symtabs.append({'symoff': symoff, 'nsyms': nsyms,
                            'stroff': stroff, 'strsize': strsize})
        elif command == LC_UUID:
            if length != 24:
                raise ValueError('invalid LC_UUID size')
            raw = data[offset + 8:offset + 24].hex().upper()
            uuid = f'{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}'
        elif command == LC_SOURCE_VERSION:
            if length != 16:
                raise ValueError('invalid LC_SOURCE_VERSION size')
            source_version_raw = struct.unpack_from('<Q', data, offset + 8)[0]
        elif command == LC_BUILD_VERSION:
            if length < 24:
                raise ValueError('invalid LC_BUILD_VERSION size')
            platform, minos, sdk, ntools = struct.unpack_from('<4I', data, offset + 8)
            build_version = {
                'platform': platform, 'minos': decode_build_version(minos),
                'sdk': decode_build_version(sdk), 'ntools': ntools,
            }
        elif command == LC_VERSION_MIN_IPHONEOS:
            if length != 16:
                raise ValueError('invalid LC_VERSION_MIN_IPHONEOS size')
            version, sdk = struct.unpack_from('<2I', data, offset + 8)
            version_min = {'version': decode_build_version(version),
                           'sdk': decode_build_version(sdk)}
        offset += length
    if offset != end:
        raise ValueError('load command size mismatch')
    return {
        'magic': magic, 'cputype': cputype, 'cpusubtype': cpusubtype,
        'filetype': filetype, 'ncmds': ncmds, 'sizeofcmds': sizeofcmds, 'flags': flags,
        'segments': segments, 'commands': commands, 'symtabs': symtabs,
        'uuid': uuid,
        'source_version_raw': source_version_raw,
        'source_version': (format_source_version(source_version_raw)
                           if source_version_raw is not None else None),
        'build_version': build_version, 'version_min': version_min,
    }


def backed_offset(segments, address, length, data_length):
    matches = [segment['fileoff'] + address - segment['va'] for segment in segments
               if segment['va'] <= address and address + length <= segment['va'] + segment['filesize']]
    if len(matches) != 1 or matches[0] + length > data_length or matches[0] < 0:
        raise ValueError(f'ambiguous or unbacked address {address:#x}+{length:#x}')
    return matches[0]


def symbols(data, image):
    """Decode every LC_SYMTAB entry into a list of records."""
    if not image['symtabs']:
        return []
    if len(image['symtabs']) != 1:
        raise ValueError('expected at most one LC_SYMTAB')
    table = image['symtabs'][0]
    strings = data[table['stroff']:table['stroff'] + table['strsize']]
    result = []
    for index in range(table['nsyms']):
        strx, kind, sect, desc, value = struct.unpack_from(
            '<IBBHQ', data, table['symoff'] + index * 16)
        if strx >= table['strsize']:
            raise ValueError('symbol name outside string table')
        end = strings.find(b'\0', strx)
        if end < 0:
            raise ValueError('unterminated symbol name')
        name = strings[strx:end].decode('utf-8', 'replace')
        stab = bool(kind & N_STAB)
        external = bool(kind & N_EXT)
        kind_bits = kind & N_TYPE
        defined = not stab and kind_bits != N_UNDF
        result.append({
            'name': name, 'type': kind, 'sect': sect, 'desc': desc, 'value': value,
            'external': external, 'stab': stab, 'defined': defined, 'kind': kind_bits,
        })
    return result


def symbol_index(data, image):
    index = {}
    for symbol in symbols(data, image):
        if symbol['stab']:
            continue
        index.setdefault(symbol['name'], []).append(symbol)
    return index


def defined_names(data, image):
    return {record['name'] for record in symbols(data, image)
            if not record['stab'] and record['defined']}


def external_defined_symbols(data, image):
    result = {}
    for record in symbols(data, image):
        if (not record['stab'] and record['defined'] and record['external']):
            result.setdefault(record['name'], []).append(record)
    return result


def absolute_symbols(data, image):
    """External absolute symbols keyed by name (value must be unique per name)."""
    result = {}
    for symbol in symbols(data, image):
        if (not symbol['stab'] and symbol['external']
                and symbol['kind'] == N_ABS):
            if symbol['name'] in result and result[symbol['name']] != symbol['value']:
                raise ValueError(f'conflicting absolute symbol {symbol["name"]}')
            result[symbol['name']] = symbol['value']
    return result


def undefined_external_names(data, image):
    names = []
    for symbol in symbols(data, image):
        if (not symbol['stab'] and symbol['external']
                and symbol['kind'] == N_UNDF and symbol['name']):
            names.append(symbol['name'])
    return sorted(set(names))


def segment_contains(data, image, needle, segment_names):
    for segment in image['segments']:
        if segment['name'] not in segment_names or not segment['filesize']:
            continue
        start = segment['fileoff']
        end = start + segment['filesize']
        if needle in data[start:end]:
            return True
    return False


def read_u32(data, image, address):
    offset = backed_offset(image['segments'], address, 4, len(data))
    return struct.unpack_from('<I', data, offset)[0]


def parse_archive(path):
    """Parse a BSD/GNU ar archive enough to retrieve member names and bytes."""
    blob = Path(path).read_bytes()
    if not blob.startswith(b'!<arch>\n'):
        raise ValueError('not an ar archive')
    position = 8
    members = []
    long_names = b''
    while position + 60 <= len(blob):
        header = blob[position:position + 60]
        if header[58:60] != b'`\n':
            raise ValueError('invalid ar member header')
        raw_name = header[:16].decode('ascii', 'replace').rstrip()
        try:
            size = int(header[48:58].decode('ascii').strip())
        except ValueError as error:
            raise ValueError('invalid ar member size') from error
        data_at = position + 60
        data_end = data_at + size
        if data_end > len(blob):
            raise ValueError('ar member extends beyond file')
        name = raw_name
        payload = blob[data_at:data_end]
        if raw_name.startswith('#1/'):
            length = int(raw_name[3:])
            if length > len(payload):
                raise ValueError('invalid BSD ar extended name')
            name = payload[:length].rstrip(b'\0').decode('utf-8', 'replace')
            payload = payload[length:]
        elif raw_name == '//':
            long_names = payload
            position = data_end + (data_end & 1)
            continue
        elif raw_name.startswith('/') and raw_name[1:].isdigit():
            offset = int(raw_name[1:])
            end = long_names.find(b'/\n', offset)
            if end < 0:
                end = long_names.find(b'\0', offset)
            name = long_names[offset:end if end >= 0 else None].decode('utf-8', 'replace')
        else:
            name = raw_name.rstrip('/')
        if name not in ('/', '/SYM64/', '__.SYMDEF', '__.SYMDEF SORTED'):
            members.append({'name': name, 'data': payload, 'size': len(payload)})
        position = data_end + (data_end & 1)
    if position != len(blob):
        raise ValueError('trailing bytes after ar members')
    return members


def normalize_compile_arguments(arguments):
    """Turn split ``-D NAME`` / ``-U NAME`` pairs into individual tokens."""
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


def effective_macro(arguments, name):
    """Return ``('defined', value)`` / ``('undefined', None)`` after ordered -D/-U flags."""
    state = None
    for token in normalize_compile_arguments(arguments):
        if token.startswith('-D'):
            definition = token[2:]
            macro, separator, value = definition.partition('=')
            if macro == name:
                state = ('defined', value if separator else '1')
        elif token.startswith('-U'):
            if token[2:] == name:
                state = ('undefined', None)
    return state
