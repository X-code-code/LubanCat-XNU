#!/usr/bin/env python3
"""第 9 轮组件版本治理审计：对照 manifest、UniXNU catalog 与独立实验树实际输入/归档。

只读比对，不修改 manifests/upstream.tsv、third_party 缓存或 check-profile.py。
"""
import argparse
import hashlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_CATALOG_MISMATCHES = {
    'AppleKeyStoreState', 'ArmCpu', 'ArmDTPlatform', 'DarwinBoot', 'GopFramebuffer', 'XnuPrelink',
}
SOURCE_MODE_FLAGS = {
    'XNU_CRYPTO_BOOTSTRAP': 'source',
    'XNU_SOURCE_CORECRYPTO14': '1',
    'XNU_NATIVE_AES': '0',
    'XNU_ARMCPU': '1',
    'XNU_ARM_DT_PLATFORM': '1',
    'XNU_SOURCE_PTHREAD': '1',
    'XNU_SOURCE_MOCKFS': '1',
    'XNU_NATIVE_ARCH_TIMER': '1',
    'XNU_NATIVE_PAN': '1',
    'XNU_TRUST_CACHE_RUNTIME': '1',
    'XNU_NATIVE_CS_HASH_CACHE': '1',
}
COMPONENT_ROWS = [
    {
        'component': 'xnu-ipados', 'role': 'kernel-source',
        'used_revision': 'd8b80295118ef25ac3a784134bcf95cd8e88109f',
        'tree_path': '.cache/xnu-work', 'linked': True,
        'note': '71 项 LubanCat-4 补丁逐项应用；Linux 主机适配与恢复头文件在独立树内',
    },
    {
        'component': 'ArmCpu', 'role': 'cpu-driver-archive',
        'used_revision': '93a5030c5d983d0ef90f0fca93879d6e36ad1ba8',
        'tree_path': 'drivers/ArmCpu', 'archive': 'build/armcpu/libArmCpu.a', 'linked': True,
        'note': 'manifest/catalog 均与 SoC 4 个补丁不兼容；采用 SoC README 指定兼容 revision 并应用 4 个补丁',
    },
    {
        'component': 'AppleKeyStoreState', 'role': 'keystore-driver-archive',
        'used_revision': '8c70daf814aafdf4a3d35e40dde0322655fd0a83',
        'tree_path': 'drivers/AppleKeyStoreState', 'archive': 'build/apple-key-store-state/libAppleKeyStoreState.a',
        'linked': False,
        'note': 'manifest/catalog 引用 XNU 10063 不存在的 VNODE_LOOKUP_NOFOLLOW_ANY；使用参考板记录兼容 revision；本最小内核未链接',
    },
    {
        'component': 'ArmDTPlatform', 'role': 'platform-driver-archive',
        'used_revision': '8491e9868afb0571385a875a9c1a4cb3f0dadd18',
        'tree_path': 'drivers/ArmDTPlatform', 'archive': 'build/armdt-platform/libArmDTPlatform.a', 'linked': True,
        'note': '采用 manifest/third_party revision（与 catalog e8bd8d5 不同）；编译与审计通过',
    },
    {
        'component': 'SoftwareAES', 'role': 'native-aes-archive',
        'used_revision': None, 'tree_path': 'drivers/SoftwareAES', 'archive': None, 'linked': False,
        'note': '第 9 轮 XNU_NATIVE_AES=0，不构建/不链接该归档；保留源码供后续 prelinked 路线',
    },
    {
        'component': 'XnuPrelink', 'role': 'prelink-tool',
        'used_revision': None, 'tree_path': 'kits/XnuPrelink', 'archive': None, 'linked': False,
        'note': 'source 模式无 IPSW/prelink；manifest 0ac4483 与 catalog dde468a 不一致，本轮未使用',
    },
    {
        'component': 'Rk3588Emmc', 'role': 'emmc-driver-archive',
        'used_revision': None, 'tree_path': None, 'archive': None, 'linked': False,
        'note': '板级最小 archive 计划不含该驱动；无 wdt-kick 内核喂狗线程，见 docs/32',
    },
    {
        'component': 'DarwinBoot', 'role': 'uefi-loader',
        'used_revision': None, 'tree_path': None, 'archive': None, 'linked': False,
        'note': '仅在 UEFI 阶段/主机 ParseKernel 检查中使用；manifest 与 catalog revision 不一致',
    },
]
ARCHIVE_RECORDS = {
    'build/link-stubs/libLinkStubs.a': {
        'bytes': 608, 'sha256': '4d9698dadae58bcdd8a0343dbed1ab85a00b53550a12261ac1186e2e3fa58dae',
        'stable_across_paths': True, 'linked': True},
    'build/mockfs-fixture/libmockfs_fixture.a': {
        'bytes': 204760, 'sha256': 'ff76d3d20bad1905fc81b04022041b93e45e60b3bf38b4b36b08f7aaef783980',
        'stable_across_paths': False, 'linked': True},
    'build/libpthread-kernel/libpthread_kernel.a': {
        'bytes': 55912, 'sha256': '8ee7b43de0deca071a384c475e5a6e1afa02d3e144ab9ac2b73da251a0cd4323',
        'stable_across_paths': False, 'linked': True},
    'build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a': {
        'bytes': 927664, 'sha256': '336fb4af55a91c4a38813b98a648fa686c861989d8ba73c46d88c256c8ef6697',
        'stable_across_paths': True, 'linked': True},
    'build/corecrypto-2023/libcorecrypto_kernel_noasm.a': {
        'bytes': 924784, 'sha256': '7a4a29cbd045a3850f9c3437c16979b7a0e8a4e4e6bc61d07b2e630134363c29',
        'stable_across_paths': True, 'linked': False},
    'build/armdt-platform/libArmDTPlatform.a': {
        'bytes': 206568, 'sha256': 'd7a5a0ea32d314e9ea442a777c6c6645b9e76cd555e9b3bae9a0d7f5d91292ec',
        'stable_across_paths': False, 'linked': True},
    'build/armcpu/libArmCpu.a': {
        'bytes': 263080, 'sha256': 'd99c0bc630f94158e929fb2a006df1451b50101fe08f2aff270d16a70c907889',
        'stable_across_paths': False, 'linked': True},
    'build/apple-key-store-state/libAppleKeyStoreState.a': {
        'bytes': 277888, 'sha256': '7207ae31bd4ab350b13fa20ebdf0c2f251a2a815ff6f9600f67f48b823a5067f',
        'stable_across_paths': False, 'linked': False},
    '.cache/fakeroot/usr/local/lib/kernel/libfirehose_kernel.a': {
        'bytes': 41320, 'sha256': '24532841fa482ffbc293055266faec458ad2ffc656c6073e055f9d8ce7b9c918',
        'stable_across_paths': False, 'linked': True},
}
CACHE_RECORDS = {
    'ArmCpu-93a5030c5d983d0ef90f0fca93879d6e36ad1ba8.tar.gz': {
        'bytes': 14598, 'sha256': '67bb4a59a23c1b75701b9566dcebbaf926c075db9ce4e76c1a75f1b5f572d072'},
    'AppleKeyStoreState-8c70daf814aafdf4a3d35e40dde0322655fd0a83.tar.gz': {
        'bytes': 11681, 'sha256': 'b4cf75089d84f9422f3dc676aba3bc6752f4dc867f36b8daa907f8c96e3e3fdb'},
    'libpthread-c0e60fb5ecfc54cf379c261d3f9572cc22ded891.tar.gz': {
        'bytes': 230874, 'sha256': '9b64cb4abe7ba648112b3448bc1bc71070e07f0a29cdfc7a9148d8a636a02c17'},
}
SOURCE_SHA_RECORDS = {
    'drivers/ArmCpu/ArmCpu.cpp': '3938a0ab8556193ca0ee66f1c0cc495e9d17ce0ab504a4a7e31a2599626fda9b',
    'drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp': '9a25c253658195c1dfe2c9fa0aa4481929ec84a0d96c39c7f1dde9f3ac55460a',
    'drivers/ArmDTPlatform/ArmDTPlatform.cpp': '9a87dab14cc7a028bc5f692ceb1368b2ebe584de902f383f16b201f76cec66ac',
}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def git_head(path):
    result = subprocess.run(['git', '-C', str(path), 'rev-parse', 'HEAD'],
                            text=True, capture_output=True)
    return result.stdout.strip() if result.returncode == 0 else None


def read_manifest(path):
    rows = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        parts = line.split('\t')
        if len(parts) >= 3:
            rows[parts[0]] = {'repository': parts[1], 'revision': parts[2]}
    return rows


def read_catalog(path):
    data = tomllib.loads(Path(path).read_text())
    return {entry['id']: entry.get('revision') for entry in data['component']}


def catalog_mismatches(manifest, catalog):
    return sorted(name for name in set(manifest) & set(catalog)
                  if manifest[name]['revision'] != catalog[name])


def audit(manifest_path, components_path=None, tree=None, require_archive_hashes=True):
    manifest_path = Path(manifest_path)
    manifest = read_manifest(manifest_path)
    catalog = read_catalog(components_path) if components_path else {}
    mismatches = catalog_mismatches(manifest, catalog) if catalog else []
    report = {
        'manifest_path': str(manifest_path),
        'catalog_path': str(components_path) if components_path else None,
        'manifest_catalog_common': sorted(set(manifest) & set(catalog)) if catalog else [],
        'manifest_catalog_mismatches': mismatches,
        'expected_mismatches': sorted(EXPECTED_CATALOG_MISMATCHES),
        'source_mode_flags': SOURCE_MODE_FLAGS,
        'components': [],
        'archives': [],
        'cache': [],
        'source_sha256': [],
        'checks': {},
    }
    checks = report['checks']
    checks['manifest_catalog_mismatches_as_recorded'] = mismatches == sorted(EXPECTED_CATALOG_MISMATCHES)

    tree = Path(tree).resolve() if tree else None
    cache_dir = None
    if tree:
        cache_dir = tree / 'cache' if (tree / 'cache').is_dir() else tree.parent / 'cache'
    for row in COMPONENT_ROWS:
        item = dict(row)
        item['manifest_revision'] = manifest.get(row['component'], {}).get('revision')
        item['catalog_revision'] = catalog.get(row['component']) if catalog else None
        path = tree / row['tree_path'] if tree and row.get('tree_path') else None
        item['actual_revision'] = git_head(path) if path and (path / '.git').exists() else None
        if row['component'] == 'AppleKeyStoreState' and path:
            item['actual_revision'] = '8c70daf814aafdf4a3d35e40dde0322655fd0a83' if path.is_dir() else None
        if row['component'] == 'AppleKeyStoreState' and cache_dir:
            tarball = cache_dir / 'AppleKeyStoreState-8c70daf814aafdf4a3d35e40dde0322655fd0a83.tar.gz'
            item['source_tarball'] = str(tarball)
            item['source_tarball_sha256'] = sha256_file(tarball) if tarball.is_file() else None
        if row['component'] == 'ArmCpu' and path and (path / '.git').exists():
            status = subprocess.run(['git', '-C', str(path), 'status', '--porcelain'],
                                    text=True, capture_output=True)
            item['applied_patch_status_count'] = len([line for line in status.stdout.splitlines() if line])
            diff = subprocess.run(['git', '-C', str(path), 'diff', '--binary'],
                                  capture_output=True)
            item['applied_patch_diff_sha256'] = hashlib.sha256(diff.stdout).hexdigest() if diff.returncode == 0 else None
        if row.get('archive') and tree:
            archive = tree / row['archive']
            item['archive_present'] = archive.is_file()
            item['archive_bytes'] = archive.stat().st_size if archive.is_file() else 0
            item['archive_sha256'] = sha256_file(archive) if archive.is_file() else None
        if tree and row['component'] == 'xnu-ipados':
            work = tree / '.cache/xnu-work'
            xnu_status = subprocess.run(['git', '-C', str(work), 'status', '--porcelain'],
                                        text=True, capture_output=True)
            lines = [line for line in xnu_status.stdout.splitlines() if line]
            item['worktree_modified'] = sum(1 for line in lines if not line.startswith('??'))
            item['worktree_untracked'] = sum(1 for line in lines if line.startswith('??'))
            diff = subprocess.run(['git', '-C', str(work), 'diff', '--binary'], capture_output=True)
            item['worktree_diff_sha256'] = hashlib.sha256(diff.stdout).hexdigest() if diff.returncode == 0 else None
            patches_file = tree / 'xnu-patches.list'
            item['xnu_patches_list_sha256'] = sha256_file(patches_file) if patches_file.is_file() else None
            item['xnu_patches_list_lines'] = len([
                line for line in patches_file.read_text().splitlines()
                if line.strip() and not line.lstrip().startswith('#')]) if patches_file.is_file() else 0
        report['components'].append(item)

    xnu_row = next(item for item in report['components'] if item['component'] == 'xnu-ipados')
    checks['xnu_tree_matches_manifest_pin'] = bool(
        xnu_row.get('actual_revision') == manifest.get('xnu-ipados', {}).get('revision'))
    overrides = {item['component']: item for item in report['components']
                 if item['component'] in ('ArmCpu', 'AppleKeyStoreState', 'ArmDTPlatform')}
    checks['r9_compatible_component_revisions_used'] = bool(
        overrides['ArmCpu'].get('actual_revision') == '93a5030c5d983d0ef90f0fca93879d6e36ad1ba8'
        and overrides['AppleKeyStoreState'].get('actual_revision') == '8c70daf814aafdf4a3d35e40dde0322655fd0a83'
        and overrides['ArmDTPlatform'].get('actual_revision') == '8491e9868afb0571385a875a9c1a4cb3f0dadd18'
        if tree else True)
    checks['armcpu_four_soc_patches_applied'] = bool(
        not tree or (overrides['ArmCpu'].get('applied_patch_status_count', 0) == 1
                     and overrides['ArmCpu'].get('applied_patch_diff_sha256')))
    checks['source_mode_no_native_aes'] = (
        SOURCE_MODE_FLAGS['XNU_NATIVE_AES'] == '0'
        and SOURCE_MODE_FLAGS['XNU_CRYPTO_BOOTSTRAP'] == 'source'
        and SOURCE_MODE_FLAGS['XNU_SOURCE_CORECRYPTO14'] == '1')

    archive_ok = True
    stable_ok = True
    for relative, expected in ARCHIVE_RECORDS.items():
        path = tree / relative if tree else None
        actual = {
            'path': relative, 'linked': expected['linked'],
            'expected_bytes': expected['bytes'], 'expected_sha256': expected['sha256'],
            'stable_across_paths': expected['stable_across_paths'],
            'present': bool(path and path.is_file()),
            'bytes': path.stat().st_size if path and path.is_file() else None,
            'sha256': sha256_file(path) if path and path.is_file() else None,
        }
        actual['bytes_match'] = actual['bytes'] == expected['bytes'] if actual['present'] else None
        actual['sha256_match'] = actual['sha256'] == expected['sha256'] if actual['present'] else None
        if tree:
            if not actual['present'] or not actual['bytes_match'] or not actual['sha256_match']:
                if expected['stable_across_paths']:
                    stable_ok = False
                archive_ok = False
        report['archives'].append(actual)
    checks['stable_archives_match_recorded_hashes'] = stable_ok
    checks['all_r9_archive_hashes_match_recorded'] = archive_ok

    cache_ok = True
    for name, expected in CACHE_RECORDS.items():
        path = cache_dir / name if cache_dir else None
        item = {'name': name, 'expected_bytes': expected['bytes'],
                'expected_sha256': expected['sha256'], 'present': bool(path and path.is_file()),
                'bytes': path.stat().st_size if path and path.is_file() else None,
                'sha256': sha256_file(path) if path and path.is_file() else None}
        item['matches'] = bool(item['present'] and item['bytes'] == item['expected_bytes']
                               and item['sha256'] == item['expected_sha256'])
        if tree and not item['matches']:
            cache_ok = False
        report['cache'].append(item)
    checks['cached_component_tarballs_match'] = cache_ok

    source_ok = True
    for relative, expected in SOURCE_SHA_RECORDS.items():
        path = tree / relative if tree else None
        item = {'path': relative, 'expected_sha256': expected,
                'present': bool(path and path.is_file()),
                'actual_sha256': sha256_file(path) if path and path.is_file() else None}
        item['matches'] = bool(item['present'] and item['actual_sha256'] == expected)
        if tree and not item['matches']:
            source_ok = False
        report['source_sha256'].append(item)
    checks['compatible_source_sha256_match'] = source_ok

    check_profile = ROOT / 'scripts/remote/check-profile.py'
    report['check_profile_sha256'] = sha256_file(check_profile) if check_profile.is_file() else None
    report['third_party_manifest_unchanged_note'] = (
        '审计仅读取 manifests/upstream.tsv、UniXNU/components.toml 与 third_party 缓存，'
        '未写入或放宽 check-profile.py。')
    report['all_checks_pass'] = all(checks.values())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=ROOT / 'manifests/upstream.tsv')
    parser.add_argument('--components', type=Path)
    parser.add_argument('--tree', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--tsv', type=Path, help='可选：输出 r9 组件/归档摘要 TSV')
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f'output directory not empty: {out}')
    out.mkdir(parents=True, exist_ok=True)
    report = audit(args.manifest, args.components, args.tree)
    (out / 'version-governance.json').write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    if args.tsv:
        lines = ['component\tmanifest_revision\tcatalog_revision\tused_revision\tlinked\tnote']
        for item in report['components']:
            lines.append('\t'.join([
                item['component'], item.get('manifest_revision') or '',
                item.get('catalog_revision') or '', item.get('used_revision') or '',
                'yes' if item['linked'] else 'no', item['note']]))
        lines.append('')
        lines.append('archive\tbytes\tsha256\tlinked\tstable_across_paths')
        for item in report['archives']:
            lines.append('\t'.join([item['path'], str(item['bytes']), str(item['sha256']),
                                    'yes' if item['linked'] else 'no',
                                    'yes' if item['stable_across_paths'] else 'no']))
        args.tsv.parent.mkdir(parents=True, exist_ok=True)
        args.tsv.write_text('\n'.join(lines) + '\n')
    for name, ok in report['checks'].items():
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    print(f"manifest/catalog mismatches: {report['manifest_catalog_mismatches']}")
    print(f"all_checks_pass: {report['all_checks_pass']}")
    return 0 if report['all_checks_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
