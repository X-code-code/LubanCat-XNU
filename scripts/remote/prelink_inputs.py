#!/usr/bin/env python3
"""第 10 轮本地预链接输入预检（纯离线，不调用 UniXNU/IPSW 抓取入口）。

检查顺序：锁定 OS profile -> 候选原版 kernelcache 是否存在 -> Mach-O 格式/版本 ->
SHA-256。只有全部通过才会被显式 --kernelcache 分析入口继续读取 __PRELINK_INFO。
输入缺失、错误版本或哈希不符时输出结构化失败记录并返回非零退出码。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prelink_common as pc  # noqa: E402

SCHEMA = 'r10-prelink-input-check/1'
DEFAULT_PROFILE_REL = (
    'third_party/UniXNU/profiles/os/ipados-17.7.11-21H461/profile.toml'
)
DEFAULT_CANDIDATE_RELS = (
    'experiments/r2/tree-lubancat4/.cache/firmware/kernelcache.macho/'
    'kernelcache.release.ipad7.decompressed',
    'experiments/r2/tree-lubancat4/out/ipsw/21H461/kernelcache.decompressed',
    'experiments/r9/tree-lubancat4/.cache/firmware/kernelcache.macho/'
    'kernelcache.release.ipad7.decompressed',
    'experiments/r9/tree-lubancat4/out/ipsw/21H461/kernelcache.decompressed',
)
STATUS_BY_CODE = {
    'profile_missing': 'blocked_profile_missing',
    'profile_invalid': 'blocked_profile_invalid',
    'identity_mismatch': 'blocked_profile_identity_mismatch',
    'missing_kernelcache': 'blocked_missing_kernelcache',
    'not_regular_file': 'blocked_not_regular_file',
    'empty_file': 'blocked_empty_file',
    'invalid_format': 'blocked_invalid_format',
    'wrong_version': 'blocked_wrong_version',
    'hash_mismatch': 'blocked_hash_mismatch',
}


class CheckFailure(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self):
        return {'code': self.code, 'status': STATUS_BY_CODE.get(self.code, 'blocked'),
                'message': self.message, 'details': self.details}


def cat_root():
    return Path(os.environ.get('CAT_ROOT', Path.cwd()))


def candidate_paths(explicit=None, candidates=None):
    root = cat_root()
    if explicit is not None:
        return [Path(explicit)], True
    if candidates:
        return [Path(item) for item in candidates], False
    return [root / relative for relative in DEFAULT_CANDIDATE_RELS], False


def probe_file(path):
    path = Path(path)
    info = {'path': str(path), 'exists': path.exists()}
    if path.exists():
        info['regular_file'] = path.is_file()
        if path.is_file():
            info['bytes'] = path.stat().st_size
    return info


def validate_kernelcache(path, expected_sha256, expected_xnu_version,
                         expected_darwin, expected_platform=2):
    """Validate format, version and hash before any __PRELINK_INFO access."""
    path = Path(path)
    if not path.exists():
        raise CheckFailure('missing_kernelcache', 'kernelcache not found',
                           {'path': str(path), 'expected_sha256': expected_sha256})
    if not path.is_file():
        raise CheckFailure('not_regular_file', 'kernelcache path is not a regular file',
                           {'path': str(path)})
    size = path.stat().st_size
    if size == 0:
        raise CheckFailure('empty_file', 'kernelcache file is empty', {'path': str(path)})
    data = path.read_bytes()
    try:
        image = pc.parse_macho(data)
    except ValueError as error:
        raise CheckFailure('invalid_format',
                           f'not an ordinary arm64 64-bit Mach-O: {error}',
                           {'path': str(path), 'bytes': size}) from error
    if image['filetype'] != pc.MH_EXECUTE:
        raise CheckFailure('invalid_format',
                           f"expected MH_EXECUTE (2), got filetype {image['filetype']}",
                           {'path': str(path), 'filetype': image['filetype']})
    prelink_info = [segment for segment in image['segments']
                    if segment['name'] == '__PRELINK_INFO']
    if not prelink_info or not any(segment['filesize'] > 0 for segment in prelink_info):
        raise CheckFailure('invalid_format',
                           'kernelcache lacks a non-empty __PRELINK_INFO segment',
                           {'path': str(path)})
    if image['source_version'] != expected_xnu_version:
        raise CheckFailure(
            'wrong_version',
            f"LC_SOURCE_VERSION {image['source_version']!r} does not match "
            f"locked kernelcache source version {expected_xnu_version!r}",
            {'path': str(path), 'source_version': image['source_version'],
             'expected_xnu_version': expected_xnu_version})
    if (image['build_version'] is not None
            and image['build_version']['platform'] != expected_platform):
        raise CheckFailure(
            'wrong_version',
            f"LC_BUILD_VERSION platform {image['build_version']['platform']} is not iOS "
            f"({expected_platform})",
            {'path': str(path), 'build_version': image['build_version'],
             'expected_platform': expected_platform})
    darwin_needle = f'Darwin Kernel Version {expected_darwin}'.encode()
    if not pc.segment_contains(data, image, darwin_needle,
                               ('__TEXT', '__TEXT_EXEC', '__DATA_CONST')):
        raise CheckFailure(
            'wrong_version',
            f'kernel version string {darwin_needle.decode()!r} not found in non-prelink segments',
            {'path': str(path), 'expected_darwin': expected_darwin})
    actual_sha = pc.sha256_bytes(data)
    if actual_sha != expected_sha256.lower():
        raise CheckFailure(
            'hash_mismatch',
            'kernelcache SHA-256 differs from the locked profile digest',
            {'path': str(path), 'actual_sha256': actual_sha,
             'expected_sha256': expected_sha256.lower()})
    return {
        'path': str(path.resolve()),
        'bytes': size,
        'sha256': actual_sha,
        'matches_expected_sha256': True,
        'format': 'arm64 MH_EXECUTE',
        'magic': f"{image['magic']:#x}",
        'cputype': image['cputype'],
        'cpusubtype': image['cpusubtype'],
        'filetype': image['filetype'],
        'flags': f"{image['flags']:#x}",
        'uuid': image['uuid'],
        'source_version': image['source_version'],
        'source_version_raw': (f"{image['source_version_raw']:#x}"
                               if image['source_version_raw'] is not None else None),
        'build_version': image['build_version'],
        'version_min': image['version_min'],
        'darwin_string': darwin_needle.decode(),
        'prelink_info_segment': prelink_info[0]['name'],
        '__PRELINK_INFO_read': False,
    }


def check_profile(profile_path, expected_kernelcache_sha256=None):
    profile_path = Path(profile_path)
    if not profile_path.exists():
        raise CheckFailure('profile_missing', 'OS profile not found',
                           {'path': str(profile_path)})
    if not profile_path.is_file():
        raise CheckFailure('profile_invalid', 'OS profile is not a regular file',
                           {'path': str(profile_path)})
    try:
        profile = pc.load_profile(profile_path)
    except Exception as error:  # tomllib/TOML/value errors are all profile failures
        raise CheckFailure('profile_invalid', f'cannot parse OS profile: {error}',
                           {'path': str(profile_path)}) from error
    try:
        pc.validate_profile_identity(profile, expected_kernelcache_sha256)
    except ValueError as error:
        raise CheckFailure('identity_mismatch', f'profile does not match the lock: {error}',
                           {'path': str(profile_path), 'sha256': profile['sha256']}) from error
    return profile


def hash_entries(entries):
    result = []
    for role, raw_path in entries:
        path = Path(raw_path)
        item = {'role': role, 'path': str(path), 'exists': path.exists()}
        if path.exists():
            item['regular_file'] = path.is_file()
            if path.is_file():
                item['bytes'] = path.stat().st_size
                item['sha256'] = pc.sha256_file(path)
        result.append(item)
    return result


def parse_manifest_spec(spec):
    role, separator, raw_path = spec.partition('=')
    if not separator or not role or not raw_path:
        raise ValueError(f'--manifest expects ROLE=PATH, got {spec!r}')
    return role, raw_path


def check_inputs(profile_path, kernelcache_path=None, candidates=None,
                 native_kernel=None, manifest_specs=(), expected_kernelcache_sha256=None):
    report = {
        'schema': SCHEMA,
        'tool': 'scripts/remote/prelink_inputs.py',
        'offline_only': True,
        'unixnu_prelink_invoked': False,
        'network_or_ipsw_fetch_attempted': False,
        'real_prelink_executed': False,
        'status': None,
        'first_failure': None,
        'checks': [],
        'profile': {},
        'kernelcache': {},
        'native_kernel': None,
        'input_hashes': [],
        'all_checks_pass': False,
    }
    report['input_hashes'] = hash_entries(
        [parse_manifest_spec(item) for item in manifest_specs])
    if native_kernel is not None:
        report['native_kernel'] = probe_file(native_kernel)
        if report['native_kernel'].get('regular_file'):
            report['native_kernel']['sha256'] = pc.sha256_file(native_kernel)

    try:
        profile = check_profile(profile_path, expected_kernelcache_sha256)
    except CheckFailure as failure:
        report['status'] = STATUS_BY_CODE[failure.code]
        report['first_failure'] = failure.as_dict()
        report['checks'].append({'id': 'profile', 'pass': False,
                                 'message': failure.message})
        return report

    report['profile'] = {
        'path': profile['path'], 'sha256': profile['sha256'],
        'name': profile['os']['name'], 'darwin': profile['os']['darwin'],
        'xnu_version': profile['os']['xnu_version'],
        'xnu_revision': profile['os']['xnu_revision'],
        'product': profile['ipsw']['product'], 'build': profile['ipsw']['build'],
        'device_class': profile['ipsw']['device_class'],
        'slide': profile['prelink']['slide'],
        'slide_raw': profile['prelink']['slide_raw'],
        'kernelcache_sha256': profile['prelink']['kernelcache_sha256'],
        'roots_count': len(profile['prelink']['roots']),
        'early_security_init': profile['prelink']['early_security_init'],
        'trust_cache_sha256': profile['trust_cache_sha256'],
    }
    report['checks'].append({'id': 'profile', 'pass': True,
                             'message': 'locked profile identity matched'})

    paths, explicit = candidate_paths(kernelcache_path, candidates)
    candidates_info = [probe_file(path) for path in paths]
    selected = None
    for path, info in zip(paths, candidates_info):
        if info['exists']:
            selected = path
            break
    report['kernelcache'] = {
        'explicit': explicit,
        'expected_sha256': profile['prelink']['kernelcache_sha256'],
        'candidates': candidates_info,
        'selected': str(selected) if selected is not None else None,
        'validation': None,
    }
    if selected is None:
        failure = CheckFailure(
            'missing_kernelcache',
            'locked original decompressed arm64 kernelcache was not found locally; '
            'refusing to enter any UniXNU/IPSW fetching prelink path',
            {'candidates': [str(path) for path in paths],
             'expected_sha256': profile['prelink']['kernelcache_sha256'],
             'search_mode': 'explicit --kernelcache' if explicit else 'default local candidates'})
        report['status'] = STATUS_BY_CODE[failure.code]
        report['first_failure'] = failure.as_dict()
        report['checks'].append({'id': 'kernelcache_exists', 'pass': False,
                                 'message': failure.message})
        return report
    report['checks'].append({'id': 'kernelcache_exists', 'pass': True,
                             'message': f'found local candidate {selected}'})
    try:
        validation = validate_kernelcache(
            selected, profile['prelink']['kernelcache_sha256'],
            pc.EXPECTED_KERNELCACHE_VERSION, profile['os']['darwin'])
    except CheckFailure as failure:
        report['kernelcache']['validation'] = {
            'path': str(selected), 'error': failure.as_dict()}
        report['status'] = STATUS_BY_CODE[failure.code]
        report['first_failure'] = failure.as_dict()
        report['checks'].append({'id': 'kernelcache_validate', 'pass': False,
                                 'message': failure.message})
        return report
    report['kernelcache']['validation'] = validation
    report['checks'].append({'id': 'kernelcache_validate', 'pass': True,
                             'message': 'format, version and SHA-256 matched; '
                                        '__PRELINK_INFO not read'})
    report['status'] = 'input_ready'
    report['all_checks_pass'] = True
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path,
                        default=cat_root() / DEFAULT_PROFILE_REL,
                        help='locked OS profile.toml (default: CAT_ROOT/third_party/...)')
    parser.add_argument('--kernelcache', type=Path,
                        help='explicit local decompressed arm64 kernelcache; never fetched')
    parser.add_argument('--candidate', action='append', type=Path,
                        help='local candidate kernelcache path (repeatable)')
    parser.add_argument('--native-kernel', type=Path,
                        help='optional local native XNU candidate to hash (not executed)')
    parser.add_argument('--manifest', action='append', default=[], metavar='ROLE=PATH',
                        help='record SHA-256 of an input file in the report (repeatable)')
    parser.add_argument('--output', type=Path, help='write the JSON report to this path')
    args = parser.parse_args()
    try:
        for spec in args.manifest:
            parse_manifest_spec(spec)
        report = check_inputs(args.profile, args.kernelcache, args.candidate,
                              args.native_kernel, args.manifest)
    except ValueError as error:
        parser.error(str(error))
    text = json.dumps(report, indent=2, ensure_ascii=False) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    sys.stdout.write(text)
    return 0 if report['all_checks_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
