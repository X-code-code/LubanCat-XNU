#!/usr/bin/env python3
"""在独立完整 XNU 工作树上重放 UniXNU 解析出的补丁系列并输出可核查报告。

只在 Linux 主机侧运行；不触碰现有 third_party/xnu-ipados、不联网、不清理已有目录。
输入是锁定版本 XNU 的本地 bundle（或完整 git 仓库）、UniXNU、SoC 与板级仓库。
每个运行使用独立的 --out 目录；脚本拒绝写入非空目录。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUNDLE_DEFAULT = 'incoming/xnu-d8b80295118ef25ac3a784134bcf95cd8e88109f.bundle'
REV_DEFAULT = 'd8b80295118ef25ac3a784134bcf95cd8e88109f'
IGNORE = shutil.ignore_patterns('.git', '__pycache__', 'out', '.env', 'local.toml')


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def env_for_git():
    env = dict(os.environ)
    env.update({
        'LC_ALL': 'C',
        'LANG': 'C',
        'GIT_TERMINAL_PROMPT': '0',
        'GIT_NO_LAZY_FETCH': '1',
        'PYTHONDONTWRITEBYTECODE': '1',
    })
    return env


ENV = env_for_git()


def run(cmd, cwd=None, env=None, timeout=None):
    proc = subprocess.run(cmd, cwd=cwd, env=env or ENV, text=True, capture_output=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


def must(cmd, cwd=None, env=None):
    rc, out, err = run(cmd, cwd=cwd, env=env)
    if rc != 0:
        raise RuntimeError(f'command failed ({rc}): {cmd}\n{out}\n{err}')
    return out


def compute_tree_hash(tree):
    """所有非 .git 文件（含未跟踪的新文件）的路径、模式与内容摘要。"""
    entries = []
    for base, dirs, files in os.walk(tree):
        dirs[:] = sorted(d for d in dirs if d != '.git')
        for name in sorted(files):
            path = Path(base) / name
            rel = path.relative_to(tree).as_posix()
            if path.is_symlink():
                target = os.readlink(path).encode()
                entries.append((rel, '120000', hashlib.sha256(target).hexdigest(), 0))
            else:
                mode = path.stat().st_mode
                kind = '100755' if mode & 0o111 else '100644'
                entries.append((rel, kind, sha256_file(path), path.stat().st_size))
    entries.sort()
    h = hashlib.sha256()
    total = 0
    for rel, kind, digest, size in entries:
        h.update(f'{kind} {digest} {rel}\n'.encode())
        total += size
    return h.hexdigest(), len(entries), total, entries


def verify_content_against_index(tree):
    index = must(['git', '-C', str(tree), 'ls-files', '-s', '-z']).split('\0')
    fmt = must(['git', '-C', str(tree), 'rev-parse', '--show-object-format']).strip()
    algo = hashlib.sha1 if fmt == 'sha1' else hashlib.sha256
    mismatches = []
    total = 0
    bytes_total = 0
    for item in index:
        if not item:
            continue
        meta, path = item.split('\t', 1)
        mode, oid, stage = meta.split()
        total += 1
        full = tree / path
        try:
            if mode == '120000':
                data = os.readlink(full).encode()
            else:
                data = full.read_bytes()
            computed = algo(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
            exists = full.exists()
            readable = os.access(full, os.R_OK) if exists or full.is_symlink() else False
            bytes_total += len(data)
            if computed != oid or not exists or not readable:
                mismatches.append({'path': path, 'expected': oid, 'actual': computed})
        except OSError as exc:
            mismatches.append({'path': path, 'error': str(exc)})
    return {'tracked_entries': total, 'bytes': bytes_total, 'mismatches': mismatches, 'object_format': fmt}


def extract_worktree(bundle, revision, dest):
    if dest.exists():
        raise RuntimeError(f'refusing to reuse existing directory: {dest}')
    dest.mkdir(parents=True)
    must(['git', 'init', '-q'], cwd=dest)
    rc, out, err = run(['git', 'bundle', 'list-heads', str(bundle)])
    if rc != 0:
        raise RuntimeError(f'cannot read bundle: {err}')
    heads = [line.split()[0] for line in out.splitlines() if line.strip()]
    if revision not in heads:
        raise RuntimeError(f'bundle does not contain {revision}: {heads}')
    must(['git', 'bundle', 'unbundle', str(bundle)], cwd=dest)
    parent = run(['git', 'cat-file', '-e', f'{revision}^'], cwd=dest)[0]
    shallow = parent != 0
    if shallow:
        (dest / '.git/shallow').write_text(revision + '\n')
    must(['git', 'update-ref', 'refs/heads/xnu-locked', revision], cwd=dest)
    must(['git', 'symbolic-ref', 'HEAD', 'refs/heads/xnu-locked'], cwd=dest)
    must(['git', 'checkout', '-q', revision], cwd=dest)
    return {
        'bundle': str(bundle),
        'bundle_sha256': sha256_file(bundle),
        'revision': revision,
        'tree': must(['git', '-C', str(dest), 'rev-parse', f'{revision}^{{tree}}']).strip(),
        'shallow_boundary_written': shallow,
    }


def stage_tree(src, dst):
    shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=True, ignore=IGNORE)


def stage_component(deps, main, name):
    kind = 'kits' if name == 'XnuPrelink' else 'drivers'
    source = deps / name
    if not source.is_dir():
        raise RuntimeError(f'component source missing: {source}')
    stage_tree(source, main / kind / name)


def resolve_series(roots, series_path, layer, unixnu_root, modules):
    patches = []
    lines = series_path.read_text().splitlines()
    for number, line in enumerate(lines, 1):
        entry = line.strip()
        if not entry or entry.startswith('#'):
            continue
        if entry.startswith('component:'):
            rest = entry[len('component:'):]
            identifier, sep, relative = rest.partition('/')
            if not sep or identifier not in modules:
                raise RuntimeError(f'{series_path}:{number}: cannot resolve {entry}')
            path = modules[identifier] / relative
        else:
            prefix, sep, relative = entry.partition(':')
            if sep and prefix in roots:
                path = roots[prefix] / relative
            else:
                path = series_path.parent / entry
        path = path.resolve()
        if not path.is_file():
            raise RuntimeError(f'{series_path}:{number}: patch missing: {path}')
        if path.is_relative_to(unixnu_root):
            repo, repo_rel = 'unixnu', path.relative_to(unixnu_root).as_posix()
        elif path.is_relative_to(roots['soc']):
            repo, repo_rel = 'soc', path.relative_to(roots['soc']).as_posix()
        elif path.is_relative_to(roots['device']):
            repo, repo_rel = 'device', path.relative_to(roots['device']).as_posix()
        else:
            repo, repo_rel = 'other', path.name
        patches.append({
            'order': len(patches) + 1,
            'layer': layer,
            'series_ref': f'{layer}:{series_path.relative_to(roots[layer]).as_posix()}'
                          if series_path.is_relative_to(roots[layer]) else str(series_path),
            'series_file': str(series_path),
            'series_line': number,
            'entry': entry,
            'source_repo': repo,
            'source_rel': repo_rel,
            'source_path': str(path),
            'sha256': sha256_file(path),
            'bytes': path.stat().st_size,
            'resolved_path': str(path),
        })
    return patches


def parse_patch_stat(patch, cwd):
    rc, out, err = run(['git', 'apply', '--numstat', str(patch)], cwd=cwd)
    files = []
    additions = deletions = 0
    if rc == 0:
        for line in out.splitlines():
            parts = line.split('\t')
            if len(parts) == 3:
                a, d, p = parts
                ai = int(a) if a.isdigit() else 0
                di = int(d) if d.isdigit() else 0
                additions += ai
                deletions += di
                files.append({'path': p, 'additions': ai, 'deletions': di})
    return files, additions, deletions, (err.strip() if rc != 0 else '')


def parse_apply_notes(text):
    offsets = []
    fuzz = []
    current = None
    for line in text.splitlines():
        m = re.match(r'^Checking patch (.+)\.\.\.$', line)
        if m:
            current = m.group(1)
            continue
        m = re.search(r'Hunk #(\d+) succeeded at (\d+) \(offset (-?\d+) lines?\)', line)
        if m:
            offsets.append({'file': current, 'hunk': int(m.group(1)), 'line': int(m.group(2)),
                            'offset': int(m.group(3))})
        m = re.search(r'Hunk #(\d+) succeeded at (\d+) with fuzz (\d+)(?: \(offset (-?\d+) lines?\))?', line)
        if m:
            fuzz.append({'file': current, 'hunk': int(m.group(1)), 'line': int(m.group(2)),
                         'fuzz': int(m.group(3)), 'offset': int(m.group(4) or 0)})
    return offsets, fuzz


def replay(patches, base_tree, dest, revision):
    if dest.exists():
        raise RuntimeError(f'refusing to reuse existing directory: {dest}')
    must(['git', 'clone', '--quiet', '--no-checkout', '--local', str(base_tree), str(dest)])
    must(['git', '-C', str(dest), 'checkout', '-q', revision])
    records = []
    failed = None
    started = time.perf_counter()
    for meta in patches:
        path = Path(meta['resolved_path'])
        files, additions, deletions, stat_error = parse_patch_stat(path, dest)
        t0 = time.perf_counter()
        check_rc, check_out, check_err = run(['git', 'apply', '--check', '--verbose', str(path)], cwd=dest)
        check_seconds = time.perf_counter() - t0
        rec = dict(meta)
        rec.update({
            'files': files,
            'additions': additions,
            'deletions': deletions,
            'stat_error': stat_error,
            'check_rc': check_rc,
            'check_stdout': check_out,
            'check_stderr': check_err,
            'check_seconds': round(check_seconds, 4),
            'apply_rc': None,
            'apply_stdout': '',
            'apply_stderr': '',
            'apply_seconds': 0.0,
            'offset_hunks': [],
            'fuzz_hunks': [],
        })
        if check_rc != 0:
            offsets, fuzz = parse_apply_notes(check_err)
            rec['offset_hunks'] = offsets
            rec['fuzz_hunks'] = fuzz
            records.append(rec)
            failed = meta['order']
            break
        t1 = time.perf_counter()
        apply_rc, apply_out, apply_err = run(['git', 'apply', '--verbose', str(path)], cwd=dest)
        apply_seconds = time.perf_counter() - t1
        offsets, fuzz = parse_apply_notes(check_err if check_err.strip() else apply_err)
        rec.update({
            'apply_rc': apply_rc,
            'apply_stdout': apply_out,
            'apply_stderr': apply_err,
            'apply_seconds': round(apply_seconds, 4),
            'offset_hunks': offsets,
            'fuzz_hunks': fuzz,
        })
        records.append(rec)
        if apply_rc != 0:
            failed = meta['order']
            break
    elapsed = round(time.perf_counter() - started, 3)
    tree_hash, file_count, bytes_total, entries = compute_tree_hash(dest)
    rc, status_out, _ = run(['git', 'status', '--porcelain'], cwd=dest)
    status_lines = [line for line in status_out.splitlines() if line]
    untracked = [line[3:] for line in status_lines if line.startswith('?? ')]
    modified = [line[3:] for line in status_lines if not line.startswith('?? ')]
    rc, diff_out, _ = run(['git', 'diff', '--binary'], cwd=dest)
    diff_sha = sha256_bytes(diff_out.encode())
    reject_files = []
    for base, dirs, files in os.walk(dest):
        dirs[:] = [d for d in dirs if d != '.git']
        for name in files:
            if name.endswith('.rej') or name.endswith('.orig'):
                reject_files.append(str((Path(base) / name).relative_to(dest)))
    new_files_from_patches = set()
    for meta in patches[:len(records)]:
        text = Path(meta['resolved_path']).read_text(errors='replace')
        old_path = None
        for line in text.splitlines():
            if line.startswith('--- '):
                old_path = line[4:].strip()
            elif line.startswith('+++ '):
                new_path = line[4:].strip()
                if old_path == '/dev/null' and new_path.startswith('b/'):
                    new_files_from_patches.add(new_path[2:])
    unexpected_untracked = sorted(set(untracked) - new_files_from_patches)
    missing_new = sorted(new_files_from_patches - set(untracked))
    succeeded = len([r for r in records if r['apply_rc'] == 0])
    result = {
        'tree': str(dest),
        'total': len(patches),
        'attempted': len(records),
        'succeeded': succeeded,
        'failed_order': failed,
        'not_run': len(patches) - len(records),
        'elapsed_seconds': elapsed,
        'records': records,
        'final': {
            'tree_hash': tree_hash,
            'files': file_count,
            'bytes': bytes_total,
            'status_count': len(status_lines),
            'modified_count': len(modified),
            'untracked': sorted(untracked),
            'modified': sorted(modified),
            'diff_sha256': diff_sha,
            'reject_or_orig': reject_files,
            'new_files_declared': sorted(new_files_from_patches),
            'unexpected_untracked': unexpected_untracked,
            'missing_declared_new': missing_new,
            'git_status_porcelain': status_lines,
        },
    }
    return result


def resolve_board(name, device_src, cat_root, out, board_expected_revision):
    deps = cat_root / 'third_party'
    base = out / 'resolve' / name
    if base.exists():
        raise RuntimeError(f'refusing to reuse existing directory: {base}')
    main = base / 'UniXNU'
    soc = base / 'UniXNU-rk3588-common'
    dev = base / f'UniXNU-{name}'
    stage_tree(deps / 'UniXNU', main)
    stage_tree(deps / 'UniXNU-rk3588-common', soc)
    stage_tree(device_src, dev)
    example = dev / 'local.toml.example'
    if not example.is_file():
        raise RuntimeError(f'missing {example}')
    shutil.copyfile(example, dev / 'local.toml')
    import tomllib
    board = tomllib.loads((dev / 'board.toml').read_text())
    feeds = tomllib.loads((dev / 'feeds.toml').read_text()) if (dev / 'feeds.toml').is_file() else {'source': []}
    soc_head = must(['git', '-C', str(deps / 'UniXNU-rk3588-common'), 'rev-parse', 'HEAD']).strip()
    feed_commit = next((s.get('commit') for s in feeds.get('source', []) if s.get('kind') == 'soc'), None)
    if feed_commit and feed_commit != soc_head:
        raise RuntimeError(f'{name}: feeds.toml soc commit {feed_commit} != local HEAD {soc_head}')
    components = board.get('components', {}).get('include', [])
    for component in components:
        stage_component(deps, main, component)
    defconfig = board['kernel']['defconfig']
    cli = [sys.executable, str(main / 'unixnu')]
    rc, out_def, err_def = run(cli + ['defconfig', defconfig, '-D', str(dev)], cwd=main)
    if rc != 0:
        raise RuntimeError(f'{name}: defconfig failed ({rc})\n{out_def}\n{err_def}')
    rc, status_text, status_err = run(cli + ['status', '--json'], cwd=main)
    if rc != 0:
        raise RuntimeError(f'{name}: status failed ({rc})\n{status_err}')
    state = json.loads(status_text)
    (base / 'status.json').write_text(json.dumps(state, indent=2) + '\n')
    profile = state.get('board', {})
    os_name = profile.get('os', {}).get('name', board['board']['os_profile'])
    arch_name = profile.get('arch', {}).get('name', 'arm64')
    roots = {
        'root': main,
        'arch': main / 'profiles/arch' / arch_name,
        'soc': soc,
        'os': main / 'profiles/os' / os_name,
        'device': dev,
    }
    modules = {}
    for component in components:
        kind = 'kits' if component == 'XnuPrelink' else 'drivers'
        modules[component] = main / kind / component
    patches = []
    for reference in board.get('kernel', {}).get('patch_series', []):
        prefix, sep, relative = reference.partition(':')
        if not sep or prefix not in roots:
            raise RuntimeError(f'{name}: unsupported series reference {reference}')
        series_path = (roots[prefix] / relative).resolve()
        if not series_path.is_file():
            raise RuntimeError(f'{name}: series missing: {series_path}')
        patches.extend(resolve_series(roots, series_path, prefix, main, modules))
    # 每个补丁重新编号，并与真实解析器输出逐一核对。
    for i, meta in enumerate(patches, 1):
        meta['order'] = i
    resolved_order = [str(Path(p).resolve()) for p in state.get('patch_order', [])]
    planned_order = [meta['resolved_path'] for meta in patches]
    if resolved_order != planned_order:
        raise RuntimeError(f'{name}: independent series parser disagrees with unixnu status')
    for meta in patches:
        meta['meta_files'] = meta.get('files')
    layers = {}
    for meta in patches:
        layers[meta['layer']] = layers.get(meta['layer'], 0) + 1
    return {
        'name': name,
        'device_stage': str(dev),
        'unixnu_stage': str(main),
        'defconfig': defconfig,
        'soc_head': soc_head,
        'feeds_soc_commit': feed_commit,
        'xnu_revision': profile.get('os', {}).get('xnu_revision'),
        'arch': profile.get('arch'),
        'os': profile.get('os', {}).get('name'),
        'patch_count': len(patches),
        'layer_counts': layers,
        'patches': patches,
        'status': state,
        'expected_revision': board_expected_revision,
    }


def summarize_replay(result):
    records = result['records']
    offsets = sum(len(r['offset_hunks']) for r in records)
    fuzz = sum(len(r['fuzz_hunks']) for r in records)
    warnings = [r for r in records if (r['check_stderr'] or r['apply_stderr']) and r['apply_rc'] == 0]
    return {
        'total': result['total'],
        'attempted': result['attempted'],
        'succeeded': result['succeeded'],
        'failed_order': result['failed_order'],
        'not_run': result['not_run'],
        'elapsed_seconds': result['elapsed_seconds'],
        'offset_hunks': offsets,
        'fuzz_hunks': fuzz,
        'max_abs_offset': max((abs(o['offset']) for r in records for o in r['offset_hunks']), default=0),
        'patches_with_offsets': [r['order'] for r in records if r['offset_hunks']],
        'final': result['final'],
    }


def compare_resolutions(lbc, ref):
    a = lbc['patches']
    b = ref['patches']
    common = 0
    for x, y in zip(a, b):
        if x['source_rel'] == y['source_rel'] and x['sha256'] == y['sha256'] and x['layer'] == y['layer']:
            common += 1
        else:
            break
    added = b[common:]
    removed = a[common:]
    extra = []
    for meta in added:
        extra.append({
            'order': meta['order'],
            'layer': meta['layer'],
            'source_rel': meta['source_rel'],
            'sha256': meta['sha256'],
            'bytes': meta['bytes'],
            'entry': meta['entry'],
        })
    return {
        'lubancat4_count': len(a),
        'reference_count': len(b),
        'identical_prefix_count': common,
        'identical_prefix_sha256_match': all(
            x['sha256'] == y['sha256'] for x, y in zip(a[:common], b[:common])),
        'added_in_reference': extra,
        'removed_in_reference': [{'order': m['order'], 'source_rel': m['source_rel']} for m in removed],
        'reference_same_names_elsewhere': [m['source_rel'] for m in added if m['source_rel'] in {x['source_rel'] for x in a}],
    }


def write_tsv(path, patches, replay_result=None):
    by_order = {r['order']: r for r in (replay_result['records'] if replay_result else [])}
    fields = ['order', 'layer', 'source_repo', 'source_rel', 'sha256', 'bytes', 'files', 'additions', 'deletions',
              'check_rc', 'apply_rc', 'seconds', 'offset_hunks', 'fuzz_hunks', 'status']
    lines = ['\t'.join(fields)]
    for meta in patches:
        rec = by_order.get(meta['order'])
        if rec is None:
            lines.append('\t'.join([str(meta['order']), meta['layer'], meta['source_repo'], meta['source_rel'],
                                    meta['sha256'], str(meta['bytes']), '', '', '', '', '', '', '', '', 'not_run']))
        else:
            status = 'applied' if rec.get('apply_rc') == 0 else ('check_failed' if rec.get('check_rc') else 'apply_failed')
            lines.append('\t'.join([
                str(meta['order']), meta['layer'], meta['source_repo'], meta['source_rel'], meta['sha256'],
                str(meta['bytes']), str(len(rec['files'])), str(rec['additions']), str(rec['deletions']),
                str(rec['check_rc']), str(rec.get('apply_rc')), str(round(rec['check_seconds'] + rec.get('apply_seconds', 0), 3)),
                str(len(rec['offset_hunks'])), str(len(rec['fuzz_hunks'])), status]))
    path.write_text('\n'.join(lines) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cat-root', default=str(ROOT.parents[0] if (ROOT.parents[0] / 'third_party').is_dir() else Path.cwd()))
    parser.add_argument('--bundle', default=None)
    parser.add_argument('--revision', default=REV_DEFAULT)
    parser.add_argument('--board-dir', default=str(ROOT / 'board/lubancat4'))
    parser.add_argument('--reference-device', default=None)
    parser.add_argument('--out', required=True)
    parser.add_argument('--replay-reference', action='store_true')
    args = parser.parse_args()

    cat_root = Path(args.cat_root).resolve()
    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f'输出目录非空，拒绝复用: {out}')
    out.mkdir(parents=True, exist_ok=True)
    bundle = Path(args.bundle).resolve() if args.bundle else (cat_root / BUNDLE_DEFAULT)
    reference = Path(args.reference_device).resolve() if args.reference_device else (cat_root / 'third_party/UniXNU-orangepi5')
    board_dir = Path(args.board_dir).resolve()

    report = {'schema': 1, 'started_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'host': os.uname().nodename, 'git_version': must(['git', '--version']).strip(),
              'cat_root': str(cat_root), 'board_dir': str(board_dir)}
    base = out / 'xnu-full'
    report['xnu'] = extract_worktree(bundle, args.revision, base)
    status = must(['git', '-C', str(base), 'status', '--porcelain'])
    report['xnu']['clean'] = status.strip() == ''
    report['xnu']['tracked_files'] = len([p for p in must(['git', '-C', str(base), 'ls-files', '-z']).split('\0') if p])
    report['xnu']['content'] = verify_content_against_index(base)
    rc, fsck_out, fsck_err = run(['git', '-C', str(base), 'fsck', '--full', '--strict'])
    report['xnu']['fsck_rc'] = rc
    report['xnu']['fsck_output'] = (fsck_out + fsck_err).strip()
    tree_hash, file_count, bytes_total, entries = compute_tree_hash(base)
    report['xnu']['worktree_files'] = file_count
    report['xnu']['worktree_bytes'] = bytes_total
    report['xnu']['worktree_tree_hash'] = tree_hash
    if not report['xnu']['clean'] or report['xnu']['content']['mismatches'] or rc != 0:
        raise SystemExit('XNU 起始树校验失败，详见报告: ' + json.dumps(report['xnu'], ensure_ascii=False)[:1000])

    lbc = resolve_board('lubancat4', board_dir, cat_root, out, args.revision)
    report['resolutions'] = {'lubancat4': lbc}
    if reference.is_dir():
        ref = resolve_board('orangepi5', reference, cat_root, out, args.revision)
        report['resolutions']['orangepi5'] = ref
        report['comparison'] = compare_resolutions(lbc, ref)

    replays = {}
    rep_a = replay(lbc['patches'], base, out / 'replay-lubancat4-a', args.revision)
    replays['lubancat4-a'] = summarize_replay(rep_a)
    rep_b = replay(lbc['patches'], base, out / 'replay-lubancat4-b', args.revision)
    replays['lubancat4-b'] = summarize_replay(rep_b)
    fa, fb = rep_a['final'], rep_b['final']
    replays['compare'] = {
        'tree_hash_equal': fa['tree_hash'] == fb['tree_hash'],
        'diff_sha256_equal': fa['diff_sha256'] == fb['diff_sha256'],
        'status_equal': fa['git_status_porcelain'] == fb['git_status_porcelain'],
        'tree_hash_a': fa['tree_hash'],
        'tree_hash_b': fb['tree_hash'],
    }
    report['replays'] = replays
    report['replay_lubancat4_a_records'] = rep_a['records']
    report['replay_lubancat4_b_records'] = rep_b['records']

    if args.replay_reference and 'orangepi5' in report['resolutions']:
        ref = report['resolutions']['orangepi5']
        ref_rep = replay(ref['patches'], base, out / 'replay-orangepi5', args.revision)
        report['replay_orangepi5'] = summarize_replay(ref_rep)
        report['replay_orangepi5_records'] = ref_rep['records']

    write_tsv(out / 'patches-lubancat4.tsv', lbc['patches'], rep_a)
    if 'orangepi5' in report['resolutions']:
        write_tsv(out / 'patches-orangepi5.tsv', report['resolutions']['orangepi5']['patches'],
                  {'records': report.get('replay_orangepi5_records', [])})
    (out / 'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')

    lines = []
    x = report['xnu']
    lines.append(f"XNU {x['revision']} tree={x['tree']} files={x['tracked_files']} bytes={x['worktree_bytes']} "
                 f"fsck_rc={x['fsck_rc']} clean={x['clean']} content_mismatches={len(x['content']['mismatches'])}")
    for key in ('lubancat4', 'orangepi5'):
        r = report['resolutions'].get(key)
        if r:
            lines.append(f"{key}: patches={r['patch_count']} layers={r['layer_counts']}")
    ra = replays['lubancat4-a']
    lines.append(f"lubancat4 replay a: succeeded={ra['succeeded']}/{ra['total']} failed={ra['failed_order']} "
                 f"not_run={ra['not_run']} offsets={ra['offset_hunks']} max_offset={ra['max_abs_offset']} "
                 f"fuzz={ra['fuzz_hunks']} elapsed={ra['elapsed_seconds']}s")
    lines.append(f"lubancat4 replay b: succeeded={replays['lubancat4-b']['succeeded']} "
                 f"failed={replays['lubancat4-b']['failed_order']}")
    lines.append(f"replay compare: tree_hash_equal={replays['compare']['tree_hash_equal']} "
                 f"diff_equal={replays['compare']['diff_sha256_equal']} hash={fa['tree_hash']}")
    lines.append(f"a final: files={fa['files']} status={fa['status_count']} modified={fa['modified_count']} "
                 f"untracked={fa['untracked']} reject={fa['reject_or_orig']} unexpected={fa['unexpected_untracked']}")
    if 'comparison' in report:
        c = report['comparison']
        lines.append(f"reference: total={c['reference_count']} identical_prefix={c['identical_prefix_count']} "
                     f"added={[e['source_rel'] for e in c['added_in_reference']]} removed={c['removed_in_reference']}")
    if 'replay_orangepi5' in report:
        rr = report['replay_orangepi5']
        lines.append(f"orangepi5 replay: succeeded={rr['succeeded']}/{rr['total']} failed={rr['failed_order']} "
                     f"not_run={rr['not_run']} offsets={rr['offset_hunks']} max_offset={rr['max_abs_offset']}")
    (out / 'summary.txt').write_text('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    print(f'report: {out / "report.json"}')


if __name__ == '__main__':
    main()
