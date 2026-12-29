#!/usr/bin/env python3
"""核查一次独立 XNU_BOOTSTRAP=1 编译树与日志，输出对象清单和首个链接失败报告。

只读取实验构建树、日志和本机已有依赖，不联网、不改写构建树。输出目录必须不存在或为空。
本脚本验证的是“编译阶段产出了哪些真实对象、链接停在哪里”，不把链接失败当作完整内核构建成功。
"""
import argparse
import hashlib
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OBJ_REL = 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
PINS = {
    'xnu': 'd8b80295118ef25ac3a784134bcf95cd8e88109f',
    'libplatform': 'a00a4cc36da2110578bcf3b8eeeeb93dcc7f4e11',
    'libdispatch': '30fe6a7d945340ce69cef121132f049e810089a5',
    'AvailabilityVersions': '933f9360f1b70dfbda5548386a3d65e0358b4f7d',
}
LINK_SEPARATE = {
    'lastkernelconstructor.o', 'lastkerneldataconst.o', 'nonlto.o', 'version.o',
}
HOST_HELPERS = {'genassym.o'}


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def git(directory, *args):
    proc = subprocess.run(['git', '-C', str(directory), *args], text=True, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f'git -C {directory} {" ".join(args)} failed: {proc.stderr.strip()}')
    return proc.stdout.strip()


def ar_members(path):
    data = path.read_bytes()
    if not data.startswith(b'!<arch>\n'):
        return []
    position, names = 8, []
    while position + 60 <= len(data):
        header = data[position:position + 60]
        name = header[:16].decode('ascii', 'replace').strip()
        try:
            size = int(header[48:58].decode('ascii').strip() or 0)
        except ValueError:
            break
        body = data[position + 60:position + 60 + size]
        if name.startswith('#1/'):
            length = int(name[3:])
            names.append(body[:length].rstrip(b'\0').decode('ascii', 'replace'))
        elif name not in ('/', '//', '/SYM64/'):
            names.append(name.rstrip('/'))
        position += 60 + size + (size & 1)
    return [n for n in names if n != '__.SYMDEF SORTED']


def check_xnu_work(tree):
    work = tree / '.cache/xnu-work'
    result = {'path': str(work), 'present': (work / '.git').is_dir()}
    if not result['present']:
        return result
    result['head'] = git(work, 'rev-parse', 'HEAD')
    result['head_matches_pin'] = result['head'] == PINS['xnu']
    status = git(work, 'status', '--porcelain')
    lines = [line for line in status.splitlines() if line]
    result['status_count'] = len(lines)
    result['modified_tracked'] = sum(1 for line in lines if not line.startswith('??'))
    result['untracked'] = sum(1 for line in lines if line.startswith('??'))
    result['doconf_shebang_adapted'] = (work / 'SETUP/config/doconf').read_text().startswith(
        '#!/usr/bin/env -S tcsh -f\n')
    restored = work.parent / 'sources/xnu-restored-headers.json'
    if restored.is_file():
        entries = json.loads(restored.read_text())
        result['restored_headers'] = len(entries)
        result['restored_header_tags'] = sorted({e['source_tag'] for e in entries})
        result['restored_header_blob_verified'] = all(
            re.fullmatch(r'[0-9a-f]{40}', e.get('git_blob', '')) for e in entries)
    return result


def check_dependencies(tree):
    result = {}
    for name in ('libplatform', 'libdispatch', 'AvailabilityVersions'):
        path = tree / 'refer' / name
        row = {'present': (path / '.git').is_dir()}
        if row['present']:
            row['head'] = git(path, 'rev-parse', 'HEAD')
            row['pinned'] = PINS[name]
            row['head_matches_pin'] = row['head'] == row['pinned']
            row['clean'] = git(path, 'status', '--porcelain') == ''
        result[name] = row
    return result


def check_artifacts(tree):
    fakeroot = tree / '.cache/fakeroot'
    framework = fakeroot / 'System/Library/Frameworks/Kernel.framework/Versions/A'
    cc_kext = fakeroot / 'usr/local/lib/kernel/libcc_kext.a'
    firehose = fakeroot / 'usr/local/lib/kernel/libfirehose_kernel.a'
    availability = fakeroot / 'usr/local/libexec/availability.pl'
    target_conditional = fakeroot / 'usr/include/TargetConditionals.h'

    def archive(path):
        if not path.is_file():
            return {'present': False}
        return {'present': True, 'bytes': path.stat().st_size, 'sha256': sha256_file(path),
                'members': ar_members(path)}

    return {
        'availability_pl': {'present': availability.is_file(),
                            'bytes': availability.stat().st_size if availability.is_file() else 0,
                            'sha256': sha256_file(availability) if availability.is_file() else None},
        'headers_clock': (framework / 'Headers/kern/clock.h').is_file(),
        'target_conditionals': target_conditional.is_file(),
        'fakeroot_entries': sum(1 for p in fakeroot.rglob('*') if p.is_file() or p.is_symlink()),
        'libcc_kext': archive(cc_kext),
        'libfirehose_kernel': archive(firehose),
    }


def display_path(path, base):
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(path)


def scan_objects(tree, cat_root):
    obj_root = tree / OBJ_REL
    if not obj_root.is_dir():
        raise RuntimeError(f'缺少对象目录: {obj_root}')
    objects = sorted(p for p in obj_root.rglob('*')
                     if p.suffix in ('.o', '.cpo') and p.name not in HOST_HELPERS)
    rows, top_counts, suffix_counts = [], {}, {}
    arm64 = total_bytes = 0
    compilers = set()
    missing_records, bad_records = [], []
    sources_outside = []
    xnu_work = str((tree / '.cache/xnu-work').resolve())
    for obj in objects:
        relative = obj.relative_to(obj_root).as_posix()
        data = obj.read_bytes()
        magic, cputype, _ = struct.unpack_from('<IIi', data, 0) if len(data) >= 12 else (0, 0, 0)
        is_arm64 = magic == 0xfeedfacf and cputype == 0x0100000c
        if is_arm64:
            arm64 += 1
        total_bytes += len(data)
        top = relative.split('/', 1)[0]
        top_counts[top] = top_counts.get(top, 0) + 1
        suffix_counts[obj.suffix] = suffix_counts.get(obj.suffix, 0) + 1
        record = obj.with_name(obj.name + '.json')
        source = compiler = ''
        if not record.is_file():
            missing_records.append(relative)
        else:
            try:
                meta = json.loads(record.read_text().strip().rstrip(','))
                source = meta.get('file', '')
                arguments = meta.get('arguments', [])
                compiler = arguments[0] if arguments else ''
                if compiler:
                    compilers.add(display_path(compiler, cat_root))
                if source and not str(Path(source).resolve()).startswith(xnu_work + '/'):
                    sources_outside.append(relative)
            except Exception as error:  # noqa: BLE001 - report malformed records
                bad_records.append({'object': relative, 'error': str(error)})
        rows.append({
            'relative_path': relative, 'bytes': len(data), 'sha256': sha256_bytes(data),
            'format': 'arm64-macho' if is_arm64 else 'other',
            'source': display_path(source, tree) if source else '',
            'compiler': display_path(compiler, cat_root) if compiler else '',
            'compile_record': record.is_file(),
        })
    link_list = obj_root / 'link.filelist'
    link_lines = [line.strip() for line in link_list.read_text().splitlines() if line.strip()] \
        if link_list.is_file() else []
    object_set = {str(p.resolve()) for p in objects}
    link_set = set(link_lines)
    separate = {str((obj_root / name).resolve()) for name in LINK_SEPARATE}
    return {
        'object_root': str(obj_root),
        'kernel_objects': len(objects),
        'by_suffix': suffix_counts,
        'arm64_macho_objects': arm64,
        'total_object_bytes': total_bytes,
        'top_level_counts': dict(sorted(top_counts.items())),
        'compile_records': len(objects) - len(missing_records),
        'missing_records': missing_records,
        'malformed_records': bad_records[:10],
        'sources_outside_xnu_work': sources_outside[:10],
        'compilers': sorted(compilers),
        'startup_record': (obj_root / 'osfmk/DEVELOPMENT/startup.o.json').is_file(),
        'link_filelist_entries': len(link_lines),
        'link_filelist_dedup_entries': len(link_set),
        'link_filelist_missing_objects': sorted(link_set - object_set),
        'objects_not_in_link_filelist': sorted(object_set - link_set),
        'objects_passed_separately': sorted(separate & object_set),
        'unexpected_objects_not_in_link_filelist': sorted((object_set - link_set) - separate),
    }, rows


def scan_log(log_path):
    result = {
        'path': str(log_path), 'present': log_path.is_file(), 'bytes': log_path.stat().st_size if log_path.is_file() else 0,
        'first_undefined_line': None, 'undefined_symbols': {}, 'compiler_errors': [],
        'linker_failed': False, 'restored_headers_line': None,
    }
    if not result['present']:
        return result
    in_undefined = False
    current_symbol = None
    compiler_error_lines = []
    with open(log_path, encoding='utf-8', errors='replace') as stream:
        for number, raw in enumerate(stream, 1):
            line = raw.rstrip('\n')
            if result['first_undefined_line'] is None and 'Undefined symbols for architecture' in line:
                result['first_undefined_line'] = number
                in_undefined = True
                continue
            if result['first_undefined_line'] is not None and not in_undefined:
                pass
            if in_undefined:
                match = re.match(r'^\s+"(_[^"]+)"(?:, referenced from:)?$', line)
                if match:
                    current_symbol = match.group(1)
                    result['undefined_symbols'].setdefault(current_symbol, [])
                    continue
                match = re.match(r'^\s+(_[^ ]*) in ([^\s]+)$', line)
                if match and current_symbol:
                    refs = result['undefined_symbols'][current_symbol]
                    if match.group(2) not in refs:
                        refs.append(match.group(2))
                    continue
                if line.startswith('ld: symbol(s) not found'):
                    in_undefined = False
                continue
            if line.startswith('clang: error: linker command failed'):
                result['linker_failed'] = True
            if re.match(r'^[^:\s]+:\d+:\d+: error:', line) or line.startswith('clang: error:'):
                if 'linker command failed' not in line:
                    compiler_error_lines.append({'line': number, 'text': line[:300]})
            if 'Restored' in line and 'omitted public headers' in line:
                result['restored_headers_line'] = line.strip()
    result['compiler_errors'] = compiler_error_lines[:20]
    result['compiler_error_count'] = len(compiler_error_lines)
    return result


def write_tsv(path, rows):
    fields = ['relative_path', 'bytes', 'sha256', 'format', 'compile_record', 'source', 'compiler']
    lines = ['\t'.join(fields)]
    for row in rows:
        lines.append('\t'.join(str(row.get(field, '')) for field in fields))
    path.write_text('\n'.join(lines) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', required=True, help='实验构建树根目录（含 .cache/ 与 build/）')
    parser.add_argument('--log', required=True, help='XNU_BOOTSTRAP=1 的完整编译日志')
    parser.add_argument('--out', required=True, help='输出目录（必须不存在或为空）')
    parser.add_argument('--build-rc', type=int, default=None, help='可选：构建脚本退出码')
    parser.add_argument('--cat-root', default=None, help='可选：项目根目录（默认取 tree 的上三级）')
    args = parser.parse_args()

    tree = Path(args.tree).resolve()
    log = Path(args.log).resolve()
    out = Path(args.out).resolve()
    cat_root = Path(args.cat_root).resolve() if args.cat_root else tree.parents[2]
    if out.exists() and any(out.iterdir()):
        sys.exit(f'输出目录非空，拒绝覆盖: {out}')
    out.mkdir(parents=True, exist_ok=True)

    objects, rows = scan_objects(tree, cat_root)
    report = {
        'schema': 1,
        'tree': str(tree),
        'cat_root': str(cat_root),
        'build_rc': args.build_rc,
        'xnu_work': check_xnu_work(tree),
        'dependencies': check_dependencies(tree),
        'artifacts': check_artifacts(tree),
        'compile': objects,
        'log': scan_log(log),
    }
    unresolved = sorted(report['log']['undefined_symbols'])
    report['classification'] = {
        'link_stopped_with_undefined_symbols': bool(unresolved),
        'bootstrap_archive_symbols': [s for s in unresolved if s.startswith('_mockfs_')],
        'other_undefined_symbols': [s for s in unresolved if not s.startswith('_mockfs_')],
    }
    checks = {
        'xnu_work_at_pinned_commit': report['xnu_work'].get('head_matches_pin') is True,
        'dependencies_match_pins': all(row.get('head_matches_pin') and row.get('clean')
                                       for row in report['dependencies'].values()),
        'availability_pl': report['artifacts']['availability_pl']['present'],
        'kernel_headers_installed': report['artifacts']['headers_clock'],
        'target_conditionals': report['artifacts']['target_conditionals'],
        'libcc_kext_built': report['artifacts']['libcc_kext']['present'],
        'libfirehose_kernel_built': report['artifacts']['libfirehose_kernel']['present'],
        'objects_are_all_arm64_macho': objects['kernel_objects'] > 0 and
                                       objects['arm64_macho_objects'] == objects['kernel_objects'],
        'every_object_has_compile_record': not objects['missing_records'] and
                                           not objects['malformed_records'],
        'startup_record_present': objects['startup_record'],
        'link_filelist_matches_objects': not objects['link_filelist_missing_objects'] and
                                         not objects['unexpected_objects_not_in_link_filelist'],
        'no_compiler_errors': report['log']['compiler_error_count'] == 0,
    }
    report['checks'] = checks
    report['all_structural_checks_pass'] = all(checks.values())
    summary = [
        f"tree: {tree}",
        f"build_rc: {args.build_rc}",
        f"kernel_objects: {objects['kernel_objects']} ({objects['by_suffix']})",
        f"arm64_macho_objects: {objects['arm64_macho_objects']}",
        f"compile_records: {objects['compile_records']}",
        f"total_object_bytes: {objects['total_object_bytes']}",
        f"link_filelist_entries: {objects['link_filelist_entries']}",
        f"compilers: {', '.join(objects['compilers'])}",
        f"undefined_symbols: {', '.join(unresolved) if unresolved else '(none)'}",
        f"first_undefined_log_line: {report['log']['first_undefined_line']}",
        f"compiler_errors: {report['log']['compiler_error_count']}",
        f"structural_checks_pass: {report['all_structural_checks_pass']}",
    ]
    (out / 'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    (out / 'summary.txt').write_text('\n'.join(summary) + '\n')
    write_tsv(out / 'object-manifest.tsv', rows)
    print('\n'.join(summary))
    if not report['all_structural_checks_pass']:
        failed = [name for name, ok in checks.items() if not ok]
        print('failed checks: ' + ', '.join(failed), file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
