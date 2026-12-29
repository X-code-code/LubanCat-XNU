"""第 10 轮离线预链接预检、r2 配置审计与显式 kernelcache 分析回归测试。

测试只使用临时目录里的合成 Mach-O/XML/TOML 与锁定 XnuPrelink 的合成 fixture；
不下载固件、不执行内核、不读取真实原版 kernelcache。
"""
import ast
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAT_ROOT = Path(os.environ.get('CAT_ROOT', ROOT))
XNUPRELINK = CAT_ROOT / 'third_party' / 'XnuPrelink'
if not (XNUPRELINK / 'test_emit_prelink.py').is_file() and 'CAT_ROOT' not in os.environ:
    raise unittest.SkipTest('XnuPrelink fixtures are available on the build host')
sys.path.insert(0, str(ROOT / 'scripts' / 'remote'))
sys.path.insert(0, str(XNUPRELINK))

import analyze_prelink as analysis  # noqa: E402
import audit_r2_prelinked as r2_audit  # noqa: E402
import prelink_common as pc  # noqa: E402
import prelink_inputs as inputs  # noqa: E402
from emit_prelink import to_xml  # noqa: E402
from native_prelink import backed_offset, macho, unserialize_xml  # noqa: E402
from test_emit_prelink import images  # noqa: E402

ROOTS_31 = [
    'com.apple.AppleFSCompression.AppleFSCompressionTypeZlib',
    'com.apple.driver.AppleARMPlatform',
    'com.apple.driver.AppleARMWatchdogTimer',
    'com.apple.driver.AppleAudioClockLibs',
    'com.apple.driver.AppleEffaceableStorage',
    'com.apple.driver.AppleIISController',
    'com.apple.driver.AppleM2ScalerCSCDriver',
    'com.apple.driver.AppleMobileFileIntegrity',
    'com.apple.driver.ApplePMGR',
    'com.apple.driver.IODARTFamily',
    'com.apple.filesystems.apfs',
    'com.apple.iokit.CoreAnalyticsFamily',
    'com.apple.iokit.IOAVFamily',
    'com.apple.iokit.IOAudio2Family',
    'com.apple.iokit.IOCECFamily',
    'com.apple.iokit.IOCryptoAcceleratorFamily',
    'com.apple.iokit.IOGPUFamily',
    'com.apple.iokit.IOHDCPFamily',
    'com.apple.iokit.IOMobileGraphicsFamily',
    'com.apple.iokit.IOReportFamily',
    'com.apple.iokit.IOSlowAdaptiveClockingFamily',
    'com.apple.iokit.IOStorageFamily',
    'com.apple.iokit.IOSurface',
    'com.apple.kec.Libm',
    'com.apple.kec.corecrypto',
    'com.apple.kext.AppleMatch',
    'com.apple.kext.CoreTrust',
    'com.apple.security.AppleImage4',
    'com.apple.security.sandbox',
    'com.apple.iokit.IOHIDFamily',
    'com.apple.iokit.IOHIDEventDriver',
]
TRUST_CACHES = [
    '7416ca4f8377146626bb284e2133c76bee6cb4e3ee0af5d648b186235a7323a7',
    '8900d6a93d7a59ce1a872a5c081e559f4240a218f97e12d44d22dda46644d68f',
]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def write_profile(path, kernelcache_sha256, roots=None, slide='-0x1000000',
                  early='com.apple.driver.AppleMobileFileIntegrity=0xfffffff005ab4ae0'):
    roots = ROOTS_31 if roots is None else roots
    text = f'''["os"]
"name" = "ipados-17.7.11-21H461"
"darwin" = "23.6.0"
"xnu_version" = "10063.141.1"
"xnu_revision" = "d8b80295118ef25ac3a784134bcf95cd8e88109f"

["ipsw"]
"product" = "iPad7,1"
"version" = "17.7.11"
"build" = "21H461"
"device_class" = "j120ap"

["kernel"."prelink"]
"tool" = "kits/XnuPrelink/emit_prelink.py"
"kernel" = "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837.unstripped.noctf"
"kernelcache_sha256" = "{kernelcache_sha256}"
"slide" = "{slide}"
"early_security_init" = "{early}"
"roots" = {json.dumps(roots)}

["payload"]
"trust_cache_sha256" = {json.dumps(TRUST_CACHES)}
'''
    path.write_text(text)
    return path


def add_version_commands(original, *, source_version='10063.142.1.703.8', darwin='23.6.0',
                         platform=2):
    data = bytearray(original)
    ncmds, sizeofcmds = struct.unpack_from('<II', data, 16)
    old_end = 32 + sizeofcmds
    parts = [int(part) for part in source_version.split('.')]
    parts += [0] * (5 - len(parts))
    packed = ((parts[0] & 0xFFFFFF) << 40) | ((parts[1] & 0x3FF) << 30) | \
             ((parts[2] & 0x3FF) << 20) | ((parts[3] & 0x3FF) << 10) | (parts[4] & 0x3FF)
    commands = [
        struct.pack('<II16s', 0x1B, 24, bytes(range(16))),
        struct.pack('<IIQ', 0x2A, 16, packed),
        struct.pack('<IIIIII', 0x32, 24, platform, 0x110000, 0x110000, 0),
    ]
    blob = b''.join(commands)
    if old_end + len(blob) >= 0x400:
        raise AssertionError('synthetic header has no room for version commands')
    data[old_end:old_end + len(blob)] = blob
    struct.pack_into('<II', data, 16, ncmds + len(commands), sizeofcmds + len(blob))
    version = f'Darwin Kernel Version {darwin}: synthetic\0'.encode()
    data[0x400:0x400 + len(version)] = version
    return bytes(data)


def fixture_images():
    native, original = images()
    original = add_version_commands(original)
    return native, original


def rewrite_metadata(original, mutate):
    data = bytearray(original)
    image = macho(data)
    info = next(segment for segment in image['segments']
                if segment['name'] == '__PRELINK_INFO')
    at = backed_offset(image['segments'], info['va'], info['filesize'], len(data))
    metadata = unserialize_xml(data[at:at + info['filesize']])
    mutate(metadata)
    blob = ET.tostring(to_xml(metadata), encoding='utf-8').replace(b' />', b'/>') + b'\0'
    if len(blob) > info['filesize']:
        raise AssertionError('rewritten metadata exceeds synthetic segment')
    data[at:at + info['filesize']] = blob.ljust(info['filesize'], b'\0')
    return bytes(data)


def synthetic_sources(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    texts = {
        'oskext_cpp': '''OSReturn
OSKext::start(bool startDependenciesFlag)
{
    OSReturn result = kOSReturnError;
    dependency->start(startDependenciesFlag);
    flags.starting = 1;
    result = OSRuntimeInitializeCPP(this);
    result = startfunc(kmod_info, kmodStartData);
    {
        OSObject *earlyInitProperty = getPropertyForHostArch("_NativePrelinkEarlySecurityInit");
        if (result == KERN_SUCCESS && earlyInitProperty != NULL) {
            OSNumber *earlyInit = OSDynamicCast(OSNumber, earlyInitProperty);
            if (!earlyInit || !isPrelinked() || mac_late ||
                getPropertyForHostArch("AppleSecurityExtension") != kOSBooleanTrue ||
                __builtin_add_overflow((uintptr_t)earlyInit->unsigned64BitValue(),
                vm_kernel_slide, &target) || (target & 3)) {
                panic("NativePrelink: invalid early security initializer or phase");
            }
            if (seg->initprot == (VM_PROT_READ | VM_PROT_EXECUTE) &&
                !(seg->maxprot & VM_PROT_WRITE)) { executable = true; }
            if (!executable) {
                panic("NativePrelink: early security initializer outside module code");
            }
            ((void (*)(void))target)();
        }
    }
    flags.starting = 0;
    flags.started = 1;
}
void load_call() { result = start(); }
bool OSKext::isPrelinked(void) { return flags.prelinked ? true : false; }
OSKext::canUnloadKextWithIdentifier() {}
''',
        'startup_c': 'PE_init_iokit(); mac_policy_initmach(); trust_cache_runtime_init(); '
                     'load_static_trust_cache(); OSKextRemoveKextBootstrap(); '
                     'machine_lockdown();',
        'mac_base_c': 'void mac_policy_initmach(void) { '
                      'if (load_security_extensions_function) { '
                      'load_security_extensions_function(); } mac_late = 1; }',
        'bootstrap_cpp': 'load_security_extensions_function = '
                         '&bootstrapLoadSecurityExtensions; '
                         'if (kOSBooleanTrue == theKext->getPropertyForHostArch('
                         'kAppleSecurityExtensionKey)) { '
                         'OSKext::loadKextWithIdentifier(bundleID->getCStringNoCopy(), '
                         '/* allowDefer */ false); }',
        'oskext_h': 'virtual OSReturn start(bool startDependenciesFlag = true);',
    }
    paths = {}
    for key, text in texts.items():
        path = directory / f'{key}.txt'
        path.write_text(text)
        paths[key] = path
    return paths


def segment_command(name, va, size, fileoff, filesize, maxprot, initprot, sections=()):
    command = bytearray(struct.pack('<II16s4Q4I', 0x19, 72 + 80 * len(sections),
                                    name.encode(), va, size, fileoff, filesize,
                                    maxprot, initprot, len(sections), 0))
    for section_name, addr, extent, offset, align in sections:
        command.extend(struct.pack('<16s16sQQIIIIIIII', section_name.encode(),
                                   name.encode(), addr, extent, offset, align,
                                   0, 0, 0, 0, 0, 0))
    return bytes(command)


def make_object(symbols):
    """Build a minimal arm64 MH_OBJECT fixture.

    symbols: iterable of (name, type, value) with type already N_EXT-combined.
    """
    symoff = 0x100
    entries = []
    strings = bytearray(b'\0')
    for name, kind, value in symbols:
        strx = len(strings)
        strings.extend(name.encode() + b'\0')
        entries.append(struct.pack('<IBBHQ', strx, kind, 0, 0, value))
    stroff = symoff + 16 * len(entries)
    symtab = struct.pack('<IIIIII', 0x2, 24, symoff, len(entries), stroff, len(strings))
    total = stroff + len(strings)
    data = bytearray(total)
    header = struct.pack('<8I', pc.MH_MAGIC_64, pc.CPU_TYPE_ARM64, 0, 1, 1,
                         len(symtab), 0, 0)
    data[:32] = header
    data[32:32 + len(symtab)] = symtab
    for index, entry in enumerate(entries):
        data[symoff + index * 16:symoff + (index + 1) * 16] = entry
    data[stroff:stroff + len(strings)] = strings
    return bytes(data)


def make_ar(members):
    output = bytearray(b'!<arch>\n')
    for name, payload in members:
        encoded = name.encode()
        raw_name = f'#1/{len(encoded)}'
        stored = encoded + payload
        header = (f'{raw_name:<16}{0:<12}{0:<6}{0:<6}{"100644":<8}'
                  f'{len(stored):<10}`\n').encode('ascii')
        if len(header) != 60:
            raise AssertionError('invalid synthetic ar header length')
        output.extend(header)
        output.extend(stored)
        if len(stored) % 2:
            output.extend(b'\n')
    return bytes(output)


def make_kernel(symbols, absolute):
    """Build an arm64 MH_EXECUTE kernel fixture with markers and version data."""
    base = 0xFFFFFFF007004000
    text_va, text_size = base, 0x2000
    text_exec_va, text_exec_size = base + 0x2000, 0x1000
    commands = [
        segment_command('__TEXT', text_va, text_size, 0, text_size, 5, 5),
        segment_command('__TEXT_EXEC', text_exec_va, text_exec_size, 0x2000,
                        text_exec_size, 5, 5,
                        [('__text', text_exec_va, text_exec_size, 0x2000, 12)]),
    ]
    symbol_records = []
    for name, value in symbols:
        symbol_records.append((name, 0x0F, value))
    for name, value in absolute.items():
        symbol_records.append((name, 0x03, value))
    len_commands = sum(len(item) for item in commands) + 24 + 16 + 24 + 24
    symoff = 0x3000
    entries = []
    strings = bytearray(b'\0')
    for name, kind, value in symbol_records:
        strx = len(strings)
        strings.extend(name.encode() + b'\0')
        entries.append(struct.pack('<IBBHQ', strx, kind, 0, 0, value))
    stroff = symoff + 16 * len(entries)
    total = stroff + len(strings)
    data = bytearray(total)
    commands.append(struct.pack('<II16s', 0x1B, 24, bytes(range(16))))
    commands.append(struct.pack('<IIQ', 0x2A, 16,
                                (10063 << 40) | (141 << 30) | (1 << 20)))
    commands.append(struct.pack('<IIIIII', 0x32, 24, 2, 0x110000, 0x110000, 0))
    commands.append(struct.pack('<IIIIII', 0x2, 24, symoff, len(entries),
                                stroff, len(strings)))
    blob = b''.join(commands)
    header = struct.pack('<8I', pc.MH_MAGIC_64, pc.CPU_TYPE_ARM64, 0,
                         pc.MH_EXECUTE, len(commands), len(blob),
                         pc.MH_NOUNDEFS | pc.MH_PIE, 0)
    if 32 + len(header) + len(blob) >= 0x1000:
        raise AssertionError('synthetic kernel commands exceed header area')
    data[:32] = header
    data[32:32 + len(blob)] = blob
    struct.pack_into('<II', data, 0x1000, 1, 1)
    version = b'Darwin Kernel Version 23.6.0: synthetic\0'
    data[0x1100:0x1100 + len(version)] = version
    for index, entry in enumerate(entries):
        data[symoff + index * 16:symoff + (index + 1) * 16] = entry
    data[stroff:stroff + len(strings)] = strings
    return bytes(data), base


def build_synthetic_r2_tree(tmp):
    tmp = Path(tmp)
    tree = tmp / 'tree'
    obj = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
    for path in (obj / 'osfmk/DEVELOPMENT', obj / 'iokit/DEVELOPMENT',
                 obj / 'mach.development.bcm2837.link',
                 tree / 'build/software-aes', tree / 'build/corecrypto-2023',
                 tree / 'scripts/data', tree / 'scripts',
                 tree / '.cache/xnu-work/iokit', tmp / 'logs/archives'):
        path.mkdir(parents=True, exist_ok=True)
    (obj / '.page-size-mode').write_text('0\n')
    (obj / 'osfmk/DEVELOPMENT/.crypto-bootstrap-mode').write_text('prelinked\n')
    (obj / 'osfmk/DEVELOPMENT/.trust-cache-mode').write_text('1\n')
    (obj / 'osfmk/DEVELOPMENT/prng_random.o.json').write_text(json.dumps({
        'arguments': ['clang', '-D', 'XNU_SOURCE_CORECRYPTO14=1',
                      '-U', 'XNU_SOURCE_CORECRYPTO14', '-c']}, indent=2) + ',\n')
    (obj / 'osfmk/DEVELOPMENT/prng_random.o').write_bytes(make_object([]))
    (obj / 'iokit/DEVELOPMENT/KernelConfigTables.cpo.json').write_text(json.dumps({
        'arguments': ['clang', '-D', 'XNU_NATIVE_AES=1', '-c']}, indent=2) + ',\n')
    (obj / 'iokit/DEVELOPMENT/KernelConfigTables.cpo').write_bytes(
        b'blob NativeAES IOResources IOResourceMatch\x00')
    (tree / '.cache/xnu-work/iokit/KernelConfigTables.cpp').write_text(
        "#if defined(XNU_NATIVE_AES) && XNU_NATIVE_AES\n"
        "    \"   ,{\"\n"
        "    \"     'IOClass'         = NativeAES;\"\n"
        "    \"     'IOProviderClass' = IOResources;\"\n"
        "#endif\n")
    (tree / 'scripts/build-xnu-4k-baseline.sh').write_text(
        'ARM64_16K_PAGES=${XNU_ARM64_16K_PAGES:-0}\n'
        'EXTRA_MAKE_ARGS+=("prng_random.o_CFLAGS_ADD=-UXNU_SOURCE_CORECRYPTO14")\n')
    (tree / 'scripts/build-software-aes-bindings.py').write_text(
        "recorded = ROOT / 'scripts/data/native-aes-original-bindings.S'\n"
        "if not audit_path.is_file() and recorded.is_file():\n"
        "    print('PASS: native AES bound with the recorded original-kernelcache addresses')\n")
    (tmp / 'logs/archives/build-software-aes-bindings.log').write_text(
        'PASS: native AES bound with the recorded original-kernelcache addresses\n')

    bindings = {}
    for index in range(22):
        name = f'__ZN16IOAESAccelerator{index:02d}methodE'
        bindings[name] = 0xFFFFFFF004A80000 + index * 0x40
    source = ''.join(f'.globl {name}\n.set {name}, {value:#x}\n'
                     for name, value in bindings.items())
    (tree / 'scripts/data/native-aes-original-bindings.S').write_text(source)
    native_undefined = [(name, 0x01, 0) for name in list(bindings)[:2]]
    bindings_object = make_object([(name, 0x03, value)
                                   for name, value in bindings.items()])
    native_object = make_object(native_undefined)
    archive = make_ar([('NativeAES.o', native_object),
                       ('original-bindings.o', bindings_object)])
    archive_path = tree / 'build/software-aes/libSoftwareAES.a'
    archive_path.write_bytes(archive)
    archive_sha = sha256(archive)
    (obj / '.native-aes-link-input').write_text(
        f'1:{archive_sha}|0:disabled|0:disabled\n')

    namespaced = tree / 'build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a'
    namespaced.write_bytes(b'!<arch>\nnamespace-fixture')
    namespaced_sha = sha256(namespaced.read_bytes())
    (tree / 'build/corecrypto-2023/build-report-namespaced.json').write_text(
        json.dumps({'source_revision': '11fba65b12d8830630e248dfa8344caf8b065f26',
                    'compiled_sources': 529, 'failures': 0,
                    'namespace_isolated': True,
                    'kernel_provider_registered': False,
                    'crypto_selftests_passed': False,
                    'archive_sha256': namespaced_sha}, indent=2) + '\n')
    (tree / 'build/corecrypto-2023/link-survey-namespaced.json').write_text(
        json.dumps({'unresolved_external_names': ['_register_and_init_prng',
                                                  '_register_crypto_functions'],
                    'missing_kernel_names': [], 'duplicate_kernel_names': [],
                    'provider_registered': False,
                    'abi_compatibility_proven': False}, indent=2) + '\n')

    defined_symbols = {
        '_kalloc_sparse_prelink_index_version': 0xFFFFFFF007005000,
        '_native_prelink_security_init_version': 0xFFFFFFF007005004,
        '__ZN9NativeAES10gMetaClassE': 0xFFFFFFF007006010,
        '__ZTV9NativeAES': 0xFFFFFFF007006020,
        '__ZN9NativeAES5startEP9IOService': 0xFFFFFFF007006030,
        '_register_crypto_functions': 0xFFFFFFF007006040,
        '_register_and_init_prng': 0xFFFFFFF007006050,
        '_corecrypto_available': 0xFFFFFFF007006060,
        '_amfi_interface_register': 0xFFFFFFF007006070,
        '_img4_interface_register': 0xFFFFFFF007006080,
        '_mac_policy_register': 0xFFFFFFF007006090,
        '_lck_mtx_lock': 0xFFFFFFF0070060A0,
        '_lck_mtx_unlock': 0xFFFFFFF0070060B0,
        '_kprintf': 0xFFFFFFF0070060C0,
        '_IOMallocData_external': 0xFFFFFFF0070060D0,
        '_IOMallocZeroData_external': 0xFFFFFFF0070060E0,
        '_PE_parse_boot_argn': 0xFFFFFFF0070060F0,
        '_strlcpy': 0xFFFFFFF007006100,
        '_memcpy': 0xFFFFFFF007006110,
        '_bzero': 0xFFFFFFF007006120,
        '_IOMallocData': 0xFFFFFFF007006130,
    }
    kernel_bytes, base = make_kernel(list(defined_symbols.items()), bindings)
    # make_kernel packs marker values at base+0x1000/0x1004, so align marker symbol values.
    defined_symbols['_kalloc_sparse_prelink_index_version'] = base + 0x1000
    defined_symbols['_native_prelink_security_init_version'] = base + 0x1004
    kernel_bytes, base = make_kernel(list(defined_symbols.items()), bindings)
    (obj / 'mach.development.bcm2837.unstripped.noctf').write_bytes(kernel_bytes)
    (obj / 'mach.development.bcm2837.link/mach.development.bcm2837.linkarchives').write_text(
        f'-Wl,-force_load,{archive_path.resolve()} {namespaced.resolve()}\n')
    (obj / 'all-kpi.exp').write_text('\n'.join([
        '# comment', '_register_crypto_functions', '_register_and_init_prng',
        '_amfi_interface_register', '_img4_interface_register', '_mac_policy_register',
        '_lck_mtx_lock', '_lck_mtx_unlock', '_kprintf', '_IOMallocData_external',
        '_IOMallocZeroData_external', '_PE_parse_boot_argn', '_strlcpy', '_memcpy',
        '_bzero', '_pmap_iommu_init', '_wild*']) + '\n')
    (obj / 'all-alias.exp').write_text('_IOMallocData_external  _IOMallocData\n')
    reference = tmp / 'reference-audit.json'
    reference.write_text(json.dumps({
        'original_sha256': pc.EXPECTED_KERNELCACHE_SHA256,
        'methods': [{'kernel_names': ['_register_crypto_functions',
                                      '_register_and_init_prng']}]}, indent=2) + '\n')
    profile = write_profile(tmp / 'profile.toml', pc.EXPECTED_KERNELCACHE_SHA256)
    arch = tmp / 'arch-profile.toml'
    arch.write_text('[arch]\nname = "arm64"\npage_size = 4096\n')
    return {
        'tree': tree, 'obj': obj, 'profile': profile, 'arch': arch,
        'reference': reference, 'kernel_sha': sha256(kernel_bytes),
        'archive_path': archive_path, 'bindings': bindings,
    }


class InputPrecheckTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.tmp = Path(self.work.name)

    def test_missing_explicit_kernelcache_blocks(self):
        missing = self.tmp / 'absent.kernelcache'
        profile = self.tmp / 'profile.toml'
        write_profile(profile, pc.EXPECTED_KERNELCACHE_SHA256)
        report = inputs.check_inputs(profile, missing)
        self.assertEqual(report['status'], 'blocked_missing_kernelcache')
        self.assertEqual(report['first_failure']['code'], 'missing_kernelcache')
        self.assertFalse(report['unixnu_prelink_invoked'])
        self.assertFalse(report['network_or_ipsw_fetch_attempted'])
        self.assertFalse(report['real_prelink_executed'])
        self.assertFalse(missing.exists())

    def test_default_candidates_missing_and_manifest(self):
        profile = self.tmp / 'profile.toml'
        write_profile(profile, pc.EXPECTED_KERNELCACHE_SHA256)
        fixture_file = self.tmp / 'present.bin'
        fixture_file.write_bytes(b'abc')
        report = inputs.check_inputs(
            profile, candidates=[self.tmp / 'no1', self.tmp / 'no2'],
            manifest_specs=[f'fixture={fixture_file}',
                            f'missing={self.tmp / "absent"}'])
        self.assertEqual(report['status'], 'blocked_missing_kernelcache')
        self.assertEqual(len(report['kernelcache']['candidates']), 2)
        self.assertEqual(report['input_hashes'][0]['sha256'], sha256(b'abc'))
        self.assertFalse(report['input_hashes'][1]['exists'])

    def test_valid_input_ready_and_prelink_info_not_read(self):
        native, original = fixture_images()
        path = self.tmp / 'kernelcache'
        path.write_bytes(original)
        profile = self.tmp / 'profile.toml'
        write_profile(profile, sha256(original))
        report = inputs.check_inputs(profile, path,
                                     expected_kernelcache_sha256=sha256(original))
        self.assertEqual(report['status'], 'input_ready')
        self.assertTrue(report['all_checks_pass'])
        validation = report['kernelcache']['validation']
        self.assertFalse(validation['__PRELINK_INFO_read'])
        self.assertEqual(validation['source_version'], '10063.142.1.703.8')
        self.assertEqual(report['profile']['xnu_version'], '10063.141.1')

    def test_wrong_version_rejected_before_hash(self):
        _, original = fixture_images()
        variants = {
            'source': add_version_commands(images()[1], source_version='10063.142.1'),
            'native_instead_of_original': add_version_commands(images()[1], source_version='10063.141.1'),
            'darwin': add_version_commands(images()[1], darwin='27.0.0'),
            'platform': add_version_commands(images()[1], platform=1),
        }
        for label, data in variants.items():
            with self.subTest(label=label):
                path = self.tmp / f'wrong-{label}'
                path.write_bytes(data)
                profile = self.tmp / f'profile-{label}.toml'
                write_profile(profile, sha256(data))
                report = inputs.check_inputs(
                    profile, path, expected_kernelcache_sha256=sha256(data))
                self.assertEqual(report['status'], 'blocked_wrong_version')
                self.assertEqual(report['first_failure']['code'], 'wrong_version')

    def test_hash_mismatch_rejected(self):
        _, original = fixture_images()
        path = self.tmp / 'kernelcache'
        path.write_bytes(original)
        profile = self.tmp / 'profile.toml'
        write_profile(profile, '0' * 64)
        report = inputs.check_inputs(profile, path,
                                     expected_kernelcache_sha256='0' * 64)
        self.assertEqual(report['status'], 'blocked_hash_mismatch')
        self.assertEqual(report['first_failure']['code'], 'hash_mismatch')
        self.assertEqual(report['first_failure']['details']['expected_sha256'], '0' * 64)

    def test_invalid_format_and_profile_identity(self):
        path = self.tmp / 'text'
        path.write_bytes(b'not a mach-o file')
        profile = self.tmp / 'profile.toml'
        write_profile(profile, pc.EXPECTED_KERNELCACHE_SHA256)
        report = inputs.check_inputs(profile, path)
        self.assertEqual(report['status'], 'blocked_invalid_format')

        bad_profile = self.tmp / 'bad-profile.toml'
        bad_profile.write_text(profile.read_text().replace('"iPad7,1"', '"iPad7,2"'))
        report = inputs.check_inputs(bad_profile, path)
        self.assertEqual(report['status'], 'blocked_profile_identity_mismatch')

    def test_cli_missing_input_and_no_network_imports(self):
        profile = self.tmp / 'profile.toml'
        write_profile(profile, pc.EXPECTED_KERNELCACHE_SHA256)
        missing = self.tmp / 'missing.kernelcache'
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/remote/prelink_inputs.py'),
             '--profile', str(profile), '--kernelcache', str(missing)],
            capture_output=True, text=True, env=dict(os.environ, CAT_ROOT=str(CAT_ROOT)))
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report['status'], 'blocked_missing_kernelcache')
        self.assertFalse(report['unixnu_prelink_invoked'])
        self.assertFalse(report['network_or_ipsw_fetch_attempted'])
        for name in ('prelink_inputs.py', 'analyze_prelink.py', 'prelink_common.py'):
            tree = ast.parse((ROOT / 'scripts/remote' / name).read_text())
            imports = {alias.name.split('.')[0] for node in ast.walk(tree)
                       if isinstance(node, ast.Import)
                       for alias in node.names}
            imports |= {node.module.split('.')[0] for node in ast.walk(tree)
                        if isinstance(node, ast.ImportFrom) and node.module}
            self.assertFalse(imports & {'urllib', 'http', 'socket', 'requests',
                                        'subprocess', 'unixnu'}, name)


class PrelinkAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.tmp = Path(self.work.name)
        native, original = fixture_images()
        self.native = self.tmp / 'native.macho'
        self.original = self.tmp / 'kernelcache.macho'
        self.native.write_bytes(native)
        self.original.write_bytes(original)
        self.profile = self.tmp / 'profile.toml'
        write_profile(self.profile, sha256(original), roots=['test.component'],
                      slide='0x4000', early='test.component=0x3000')
        self.sources = synthetic_sources(self.tmp)

    def run_analysis(self, *, original_bytes=None, roots=None, slide=0x4000,
                     early=None, kernelcache=None, emit_candidate=None):
        if original_bytes is not None:
            self.original.write_bytes(original_bytes)
        if roots is None:
            roots = ['test.component']
        if early is None:
            early = {'raw': 'test.component=0x3000', 'bundle': 'test.component',
                     'address': 0x3000, 'aligned': True}
        return analysis.analyze_prelink(
            self.native, self.original if kernelcache is None else kernelcache,
            sha256(self.original.read_bytes()),
            pc.EXPECTED_KERNELCACHE_VERSION, '23.6.0', roots, slide, 4096, early,
            XNUPRELINK, source_paths=self.sources, emit_candidate=emit_candidate)

    def test_full_synthetic_analysis_and_emission(self):
        destination = self.tmp / 'candidate.macho'
        report = self.run_analysis(emit_candidate=destination)
        self.assertEqual(report['status'], 'analyzed')
        self.assertTrue(report['all_checks_pass'], json.dumps(report, indent=1)[:3000])
        self.assertEqual(report['prelink']['components'], ['test.component'])
        self.assertEqual(report['prelink']['early_security_init']['slid_address'], '0x7000')
        emission = report['candidate_emission']
        self.assertEqual(emission['early_initializer_metadata'],
                         {'test.component': '0x7000'})
        self.assertEqual(emission['sparse_index']['headers'], [0x6000])
        self.assertTrue(emission['original_executable_sha256'])
        self.assertTrue(destination.is_file())
        self.assertEqual(sha256(destination.read_bytes()), emission['candidate_sha256'])
        self.assertEqual(report['startup_order']['runtime_executed'], False)
        self.assertEqual(report['startup_order']['registration_observed'], False)
        self.assertTrue(report['startup_order']['statically_reachable'])
        self.assertFalse(report['runtime_executed'])
        self.assertFalse(report['real_prelink_executed'])

    def test_missing_kernelcache_cli_blocks_without_prelink(self):
        write_profile(self.profile, pc.EXPECTED_KERNELCACHE_SHA256)
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/remote/analyze_prelink.py'),
             '--profile', str(self.profile), '--native-kernel', str(self.native),
             '--xnu-prelink', str(XNUPRELINK), '--tree', str(self.tmp)],
            capture_output=True, text=True, env=dict(os.environ, CAT_ROOT=str(CAT_ROOT)))
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report['status'], 'blocked_missing_kernelcache')
        self.assertEqual(report['first_failure']['code'], 'missing_kernelcache')
        self.assertFalse(report['unixnu_prelink_invoked'])
        self.assertFalse(report['network_or_ipsw_fetch_attempted'])
        self.assertFalse(report['real_prelink_executed'])

    def test_missing_input_never_imports_xnuprelink(self):
        report = analysis.analyze_prelink(
            self.native, self.tmp / 'absent.macho', pc.EXPECTED_KERNELCACHE_SHA256,
            pc.EXPECTED_KERNELCACHE_VERSION, '23.6.0', ['test.component'], 0x4000, 4096,
            {'raw': 'test.component=0x3000', 'bundle': 'test.component',
             'address': 0x3000, 'aligned': True},
            self.tmp / 'no-such-xnuprelink-directory', source_paths=self.sources)
        self.assertEqual(report['status'], 'blocked_missing_kernelcache')
        self.assertEqual(report['first_failure']['code'], 'missing_kernelcache')
        self.assertFalse(report['unixnu_prelink_invoked'])

    def test_hash_mismatch_blocks_before_metadata_parse(self):
        data = bytearray(self.original.read_bytes())
        data[0x5100:0x5200] = b'\xff' * 0x100  # corrupt __PRELINK_INFO XML
        self.original.write_bytes(bytes(data))
        report = analysis.analyze_prelink(
            self.native, self.original, sha256(fixture_images()[1]),
            pc.EXPECTED_KERNELCACHE_VERSION, '23.6.0', ['test.component'], 0x4000, 4096,
            {'raw': 'test.component=0x3000', 'bundle': 'test.component',
             'address': 0x3000, 'aligned': True},
            XNUPRELINK, source_paths=self.sources)
        self.assertEqual(report['status'], 'blocked_hash_mismatch')
        self.assertEqual(report['first_failure']['code'], 'hash_mismatch')
        self.assertEqual(report['prelink'], {})

    def test_wrong_version_blocks_before_metadata_parse(self):
        native, original = images()
        original = add_version_commands(original, source_version='10063.142.1')
        data = bytearray(original)
        data[0x5100:0x5200] = b'\xff' * 0x100
        self.original.write_bytes(bytes(data))
        report = analysis.analyze_prelink(
            self.native, self.original, sha256(bytes(data)),
            pc.EXPECTED_KERNELCACHE_VERSION, '23.6.0', ['test.component'], 0x4000, 4096,
            {'raw': 'test.component=0x3000', 'bundle': 'test.component',
             'address': 0x3000, 'aligned': True},
            XNUPRELINK, source_paths=self.sources)
        self.assertEqual(report['status'], 'blocked_wrong_version')
        self.assertEqual(report['first_failure']['code'], 'wrong_version')
        self.assertEqual(report['prelink'], {})

    def test_missing_dependency_is_reported(self):
        report = self.run_analysis(roots=['test.missing'])
        self.assertEqual(report['status'], 'blocked_prelink_plan_error')
        self.assertEqual(report['first_failure']['code'], 'missing_declared_dependency')
        closure = report['prelink']['dependency_closure']
        self.assertTrue(closure['missing'])
        self.assertFalse(report['all_checks_pass'])

    def test_embedded_segments_use_parent_virtual_addresses(self):
        data = bytearray(self.original.read_bytes())
        parent = pc.parse_macho(data)['segments']
        cmd = next(s for s in macho(data, 0x1000)['segments'] if s['name'] == '__DATA')['command_offset']
        struct.pack_into('<Q', data, cmd + 40, 0x280a6c0)
        embedded = pc.parse_macho(data, 0x1000, parent_segments=parent)
        self.assertEqual(next(s for s in embedded['segments'] if s['name'] == '__DATA')['fileoff'], 0x4000)
        with self.assertRaisesRegex(ValueError, 'segment file range'):
            pc.parse_macho(data, 0x1000)
        struct.pack_into('<Q', data, cmd + 24, 0x200000)
        with self.assertRaisesRegex(ValueError, 'unbacked address'):
            pc.parse_macho(data, 0x1000, parent_segments=parent)

    def test_unresolved_kernel_symbol_is_reported(self):
        data = bytearray(self.original.read_bytes())
        struct.pack_into('<Q', data, 0x3000, 0xDEADBEEF)
        report = self.run_analysis(original_bytes=bytes(data))
        self.assertEqual(report['status'], 'blocked_prelink_plan_error')
        self.assertEqual(report['first_failure']['code'], 'unresolved_kernel_symbol')
        self.assertIn('native address candidates', report['first_failure']['message'])

    def test_duplicate_relocation_is_reported(self):
        def mutate(metadata):
            metadata['_PrelinkLinkKASLROffsets'] = struct.pack(
                '<5I', 4, 0x2000, 0x2000, 0x30B4, 0x30BC)
        data = rewrite_metadata(self.original.read_bytes(), mutate)
        report = self.run_analysis(original_bytes=data)
        self.assertEqual(report['status'], 'blocked_prelink_plan_error')
        self.assertEqual(report['first_failure']['code'], 'relocation_error')
        self.assertIn('Duplicate pointer relocation site', report['first_failure']['message'])

    def test_early_security_initializer_rejections(self):
        for label, address, expected in (
                ('outside_exec', 0x2000, 'non-writable executable'),
                ('unaligned', 0x3001, '4-byte aligned')):
            with self.subTest(label=label):
                early = {'raw': f'test.component={address:#x}',
                         'bundle': 'test.component', 'address': address,
                         'aligned': address % 4 == 0}
                report = self.run_analysis(early=early)
                self.assertEqual(report['status'], 'analysis_failed')
                check = next(item for item in report['checks']
                             if item['id'] == 'early_security_init')
                self.assertFalse(check['pass'])
                self.assertTrue(any(expected in message
                                    for message in check['details']['errors']))
        report = self.run_analysis(early={
            'raw': 'test.unselected=0x3000', 'bundle': 'test.unselected',
            'address': 0x3000, 'aligned': True})
        check = next(item for item in report['checks']
                     if item['id'] == 'early_security_init')
        self.assertFalse(check['pass'])
        self.assertTrue(any('not a configured root' in message
                            for message in check['details']['errors']))

        def non_security(metadata):
            metadata['_PrelinkInfoDictionary'][0]['AppleSecurityExtension'] = False
        data = rewrite_metadata(self.original.read_bytes(), non_security)
        report = self.run_analysis(original_bytes=data)
        check = next(item for item in report['checks']
                     if item['id'] == 'early_security_init')
        self.assertFalse(check['pass'])
        self.assertTrue(any('AppleSecurityExtension' in message
                            for message in check['details']['errors']))

        def inherited(metadata):
            metadata['_PrelinkInfoDictionary'][0]['_NativePrelinkEarlySecurityInit'] = 0x3000
        data = rewrite_metadata(self.original.read_bytes(), inherited)
        report = self.run_analysis(original_bytes=data)
        check = next(item for item in report['checks']
                     if item['id'] == 'early_security_init')
        self.assertFalse(check['pass'])
        self.assertTrue(any('already supplies' in message
                            for message in check['details']['errors']))

    def test_static_startup_order_detects_reordered_source(self):
        sources = synthetic_sources(self.tmp / 'broken')
        oskext = sources['oskext_cpp']
        text = oskext.read_text()
        text = text.replace('flags.starting = 0;', '', 1)
        oskext.write_text(text)
        report = analysis.audit_startup_sources(sources)
        self.assertFalse(report['pass'])
        self.assertTrue(report['errors'])

    def test_emit_candidate_refuses_overwrite(self):
        destination = self.tmp / 'exists.macho'
        destination.write_bytes(b'do not overwrite')
        report = self.run_analysis(emit_candidate=destination)
        self.assertEqual(report['status'], 'analysis_failed')
        check = next(item for item in report['checks']
                     if item['id'] == 'candidate_emission')
        self.assertFalse(check['pass'])
        self.assertEqual(destination.read_bytes(), b'do not overwrite')

    def test_emit_candidate_protects_existing_record(self):
        destination = self.tmp / 'existing-record.macho'
        record = destination.with_suffix('.json')
        record.write_text('unchanged')
        report = self.run_analysis(emit_candidate=destination)
        self.assertFalse(report['all_checks_pass'])
        self.assertFalse(destination.exists())
        self.assertEqual(record.read_text(), 'unchanged')


class SyntheticR2AuditTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.tmp = Path(self.work.name)
        self.fixture = build_synthetic_r2_tree(self.tmp)

    def run_audit(self):
        return r2_audit.audit_tree(
            self.fixture['tree'], self.fixture['profile'], self.fixture['arch'],
            [self.fixture['reference']],
            expected_kernel_sha=self.fixture['kernel_sha'])

    def test_synthetic_r2_audit_passes(self):
        report = self.run_audit()
        self.assertTrue(report['all_checks_pass'],
                        json.dumps([c for c in report['checks'] if not c['pass']],
                                   indent=1)[:4000])
        self.assertEqual(report['status'], 'local_audit_pass_original_missing')
        self.assertFalse(report['original_kernelcache']['present'])
        self.assertFalse(report['real_prelink_executed'])
        ids = {check['id'] for check in report['checks']}
        self.assertIn('native_aes_personality', ids)
        self.assertIn('software_aes_archive_and_bindings', ids)
        self.assertIn('corecrypto_provider_boundary', ids)
        self.assertIn('roots_local_exports', ids)

    def test_native_aes_disable_flag_fails_check(self):
        record = self.fixture['obj'] / 'iokit/DEVELOPMENT/KernelConfigTables.cpo.json'
        record.write_text(json.dumps({
            'arguments': ['clang', '-D', 'XNU_NATIVE_AES=1',
                          '-U', 'XNU_NATIVE_AES', '-c']}, indent=2) + ',\n')
        report = self.run_audit()
        check = next(item for item in report['checks']
                     if item['id'] == 'native_aes_personality')
        self.assertFalse(check['pass'])
        self.assertEqual(check['details']['effective_XNU_NATIVE_AES'],
                         ('undefined', None))

    def test_missing_binding_symbol_fails_check(self):
        bindings_path = self.fixture['tree'] / 'scripts/data/native-aes-original-bindings.S'
        lines = bindings_path.read_text().splitlines()
        bindings_path.write_text('\n'.join(lines[:-1]) + '\n')
        report = self.run_audit()
        check = next(item for item in report['checks']
                     if item['id'] == 'software_aes_archive_and_bindings')
        self.assertFalse(check['pass'])

    def test_wrong_prelink_marker_value_fails_kernel_contract(self):
        obj = self.fixture['obj']
        kernel_path = obj / 'mach.development.bcm2837.unstripped.noctf'
        data = bytearray(kernel_path.read_bytes())
        # The marker data is at 0x1000/base+0x1000: overwrite value 1 with 2.
        image = pc.parse_macho(data)
        address = None
        for record in pc.symbols(data, image):
            if record['name'] == '_kalloc_sparse_prelink_index_version':
                address = record['value']
        offset = pc.backed_offset(image['segments'], address, 4, len(data))
        struct.pack_into('<I', data, offset, 2)
        kernel_path.write_bytes(bytes(data))
        self.fixture['kernel_sha'] = sha256(bytes(data))
        report = self.run_audit()
        check = next(item for item in report['checks']
                     if item['id'] == 'kernel_macho_contract')
        self.assertFalse(check['pass'])
        self.assertEqual(check['details']['prelink_abi_markers'][
            '_kalloc_sparse_prelink_index_version']['value'], 2)


if __name__ == '__main__':
    unittest.main()
