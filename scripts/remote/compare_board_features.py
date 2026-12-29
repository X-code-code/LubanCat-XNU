#!/usr/bin/env python3
"""离线对比 LubanCat-4 与 RK3588 参考板的显示/GPU/USB/网络差异。

仅读取 board.toml、defconfig、DTS 并用 dtc 编译到临时 DTB、用内置 FDT 解析器分析节点状态；
不连接开发板，不修改 board.toml。同时提取 archive 命令、内核启动参数和配置开关中的功能标记。
"""
import argparse
import json
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATEGORIES = ('display', 'gpu', 'usb', 'network')
ARCHIVE_PATTERNS = {
    'display': re.compile(r'display|vop|gop', re.I),
    'gpu': re.compile(r'mali|gpu', re.I),
    'usb': re.compile(r'usb|xhci', re.I),
    'network': re.compile(r'wifi|wifinet|eth|gmac|net', re.I),
}
ARG_PATTERNS = {
    'display': re.compile(r'vop|offline-legacy|sheng-vsync|evb10-fb-|mobile-display|display', re.I),
    'gpu': re.compile(r'mali|gpu', re.I),
    'usb': re.compile(r'usb|xhci', re.I),
    'network': re.compile(r'eth|wifi|gmac|net', re.I),
}
DTS_NAME_TOKENS = {
    'display': ('vop', 'hdmi', 'dsi', 'edp', 'display', 'framebuffer'),
    'gpu': ('gpu', 'mali', 'panthor'),
    'usb': ('usb', 'xhci', 'dwc3', 'typec', 'ehci', 'ohci'),
    'network': ('gmac', 'ethernet', 'mdio', 'wifi', 'wlan'),
}
DTS_COMPAT_TOKENS = {
    'display': ('rockchip,rk3588-vop', 'dw-hdmi', 'mipi-dsi', 'display'),
    'gpu': ('mali', 'panthor'),
    'usb': ('usb', 'xhci', 'dwc3', 'typec'),
    'network': ('gmac', 'ethernet', 'wifi', 'wlan', 'stmmac', 'dwmac'),
}
DISPLAY_FLAGS = (
    'CONFIG_XNU_NATIVE_LEGACY_DISPLAY', 'CONFIG_XNU_NATIVE_MOBILE_DISPLAY',
)


class FeatureDiffError(ValueError):
    pass


def _u32(data, offset):
    return int.from_bytes(data[offset:offset + 4], 'big')


def _cstring(data, offset, limit):
    end = data.index(b'\0', offset, limit)
    return data[offset:end].decode('utf-8', 'replace'), end + 1


def parse_fdt(data):
    """最小 FDT 二进制解析器，返回根节点（含 path/name/props/children）。"""
    if len(data) < 40 or _u32(data, 0) != 0xD00DFEED:
        raise FeatureDiffError('not a flattened device tree (bad magic)')
    totalsize = _u32(data, 4)
    off_struct, off_strings, _off_rsv, version, last_comp = (
        _u32(data, 8), _u32(data, 12), _u32(data, 16), _u32(data, 20), _u32(data, 24))
    size_strings, size_struct = _u32(data, 32), _u32(data, 36)
    if totalsize > len(data) or version < 16 or last_comp > 17:
        raise FeatureDiffError('unsupported or truncated FDT header')
    if off_struct + size_struct > len(data) or off_strings + size_strings > len(data):
        raise FeatureDiffError('FDT blocks outside totalsize')
    strings = data[off_strings:off_strings + size_strings]
    position = off_struct
    end = off_struct + size_struct

    def token():
        nonlocal position
        if position + 4 > end:
            raise FeatureDiffError('truncated FDT structure')
        value = _u32(data, position)
        position += 4
        return value

    def read_node(path):
        nonlocal position
        raw_name, name_end = _cstring(data, position, end)
        position = (name_end + 3) & ~3
        if raw_name == '':
            node_path = '/'
        elif path == '/':
            node_path = f'/{raw_name}'
        else:
            node_path = f'{path}/{raw_name}'
        node = {'name': raw_name, 'path': node_path, 'props': {}, 'children': []}
        while True:
            current = token()
            if current == 1:  # FDT_BEGIN_NODE
                node['children'].append(read_node(node_path))
            elif current == 3:  # FDT_PROP
                length, nameoff = token(), token()
                if position + length > end or nameoff >= len(strings):
                    raise FeatureDiffError('truncated FDT property')
                prop_name, name_end = _cstring(strings, nameoff, len(strings))
                node['props'][prop_name] = data[position:position + length]
                position = (position + length + 3) & ~3
            elif current == 4:  # FDT_NOP
                continue
            elif current == 2:  # FDT_END_NODE
                return node
            else:
                raise FeatureDiffError(f'unexpected FDT token {current:#x}')
    first = token()
    if first != 1:
        raise FeatureDiffError('FDT missing root node')
    root = read_node('/')
    end_token = token()
    if end_token != 9:
        raise FeatureDiffError('FDT missing FDT_END')
    return root


def walk_nodes(node):
    yield node
    for child in node['children']:
        yield from walk_nodes(child)


def prop_strings(node, key):
    raw = node['props'].get(key)
    if raw is None:
        return []
    return [part.decode('utf-8', 'replace') for part in raw.split(b'\0') if part]


def node_status(node):
    values = prop_strings(node, 'status')
    status = values[0] if values else 'okay'
    return status, status not in ('disabled', 'fail')


def classify_node(node):
    name = node['name'].lower()
    compatibles = ' '.join(prop_strings(node, 'compatible')).lower()
    categories = []
    for category in CATEGORIES:
        if any(token in name for token in DTS_NAME_TOKENS[category]) or \
                any(token in compatibles for token in DTS_COMPAT_TOKENS[category]):
            categories.append(category)
    return categories


def summarize_fdt(blob):
    root = parse_fdt(blob)
    features = {category: {'enabled': [], 'disabled': []} for category in CATEGORIES}
    for node in walk_nodes(root):
        categories = classify_node(node)
        if not categories:
            continue
        status, enabled = node_status(node)
        entry = {'path': node['path'], 'name': node['name'],
                 'compatible': prop_strings(node, 'compatible'), 'status': status}
        for category in categories:
            features[category]['enabled' if enabled else 'disabled'].append(entry)
    for category in CATEGORIES:
        features[category]['enabled'].sort(key=lambda item: item['path'])
        features[category]['disabled'].sort(key=lambda item: item['path'])
    return features


def parse_defconfig(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        match = re.match(r'^CONFIG_(\w+)=(.*)$', line)
        if not match:
            continue
        name, raw = match.groups()
        if raw == 'y':
            values[name] = True
        elif raw == 'n':
            values[name] = False
        elif raw.startswith('"') and raw.endswith('"'):
            values[name] = raw[1:-1]
        else:
            values[name] = raw
    return values


def _lib_names(raw):
    if not isinstance(raw, str):
        return []
    return re.findall(r'lib[A-Za-z0-9_]+\.a', raw)


def summarize_board_config(board_dir):
    board_dir = Path(board_dir)
    board_text = (board_dir / 'board.toml').read_text()
    board = tomllib.loads(board_text)
    kernel = board.get('kernel', {})
    defconfig_name = kernel.get('defconfig')
    configs = {}
    for path in sorted((board_dir / 'configs').glob('*_defconfig')):
        parsed = parse_defconfig(path.read_text())
        configs[path.name] = {
            'flags': {flag: parsed.get(flag[7:]) for flag in DISPLAY_FLAGS
                      if flag[7:] in parsed},
            'extra_archive_libs': _lib_names(parsed.get('XNU_EXTRA_LD_ARCHIVES')),
            'legacy_display': parsed.get('XNU_NATIVE_LEGACY_DISPLAY'),
            'mobile_display': parsed.get('XNU_NATIVE_MOBILE_DISPLAY'),
        }
    default_config = configs.get(defconfig_name, {})
    archives = kernel.get('archives', [])
    archive_text = '\n'.join(archives)
    args = board.get('payload', {}).get('kernel_args', [])
    archive_features = {category: [entry for entry in archives if ARCHIVE_PATTERNS[category].search(entry)]
                        for category in CATEGORIES}
    arg_features = {category: [entry for entry in args if ARG_PATTERNS[category].search(entry)]
                    for category in CATEGORIES}
    display_enabled_configs = [name for name, data in configs.items()
                               if data['legacy_display'] or data['mobile_display']]
    return {
        'name': board.get('board', {}).get('name'),
        'example': board.get('board', {}).get('example', False),
        'components': board.get('components', {}).get('include', []),
        'archives': archives,
        'archive_features': archive_features,
        'kernel_args': args,
        'arg_features': arg_features,
        'default_defconfig': defconfig_name,
        'defconfigs': configs,
        'default_config': default_config,
        'display_enabled_in_any_defconfig': bool(display_enabled_configs),
        'display_enabled_configs': display_enabled_configs,
        'has_userdata': 'userdata' in board,
        'dram_size': board.get('payload', {}).get('dram_size'),
    }


def compile_dtb(dts_path, include_dirs, dtc='dtc'):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'board.dtb'
        command = [dtc, '-I', 'dts', '-O', 'dtb']
        for directory in include_dirs:
            command.extend(['-i', str(directory)])
        command.extend(['-o', str(out), str(dts_path)])
        result = subprocess.run(command, text=True, capture_output=True)
        if result.returncode != 0:
            raise FeatureDiffError(f'dtc failed for {dts_path}: {result.stderr.strip()[:500]}')
        return out.read_bytes()


def find_dts(board_dir, name):
    board_dir = Path(board_dir)
    direct = board_dir / 'dts' / f'{name}.dts'
    if direct.is_file():
        return direct
    candidates = sorted((board_dir / 'dts').glob('*.dts'))
    if len(candidates) == 1:
        return candidates[0]
    return None


def summarize_board(name, board_dir, soc_dts_dir=None, dtc='dtc'):
    board_dir = Path(board_dir)
    report = {'name': name, 'board_dir': str(board_dir)}
    report['config'] = summarize_board_config(board_dir)
    dts = find_dts(board_dir, name)
    if dts is None:
        report['dts'] = {'path': None, 'error': 'no board DTS found'}
        return report
    includes = []
    if soc_dts_dir:
        includes.append(soc_dts_dir)
    includes.append(dts.parent)
    try:
        blob = compile_dtb(dts, includes, dtc)
        features = summarize_fdt(blob)
        report['dts'] = {'path': str(dts), 'features': features,
                         'counts': {category: {
                             'enabled': len(features[category]['enabled']),
                             'disabled': len(features[category]['disabled'])}
                             for category in CATEGORIES}}
    except (OSError, FeatureDiffError) as error:
        report['dts'] = {'path': str(dts), 'error': str(error)}
    return report


def detect_cat_root():
    for candidate in (ROOT, *ROOT.parents):
        if (candidate / 'third_party').is_dir() and (candidate / 'toolchain').is_dir():
            return candidate
    return Path.home() / 'workspace/LubanCat-XNU'


def default_boards(cat_root):
    boards = {}
    luban = ROOT / 'board/lubancat4'
    if luban.is_dir():
        boards['lubancat4'] = luban
    for name in ('orangepi5', 'opi5plus', 'evb10'):
        path = Path(cat_root) / 'third_party' / f'UniXNU-{name}'
        if path.is_dir():
            boards[name] = path
    return boards


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cat-root', default=str(detect_cat_root()))
    parser.add_argument('--board', action='append', default=[], metavar='NAME=DIR')
    parser.add_argument('--json-out')
    args = parser.parse_args()
    cat_root = Path(args.cat_root)
    boards = {}
    if args.board:
        for item in args.board:
            name, sep, directory = item.partition('=')
            if not sep or not name or not Path(directory).is_dir():
                parser.error(f'bad --board {item!r}; use NAME=DIR')
            boards[name] = Path(directory)
    else:
        boards = default_boards(cat_root)
    if not boards:
        parser.error('no board directories found; pass --board NAME=DIR')
    soc_dts = cat_root / 'third_party/UniXNU-rk3588-common/dts'
    reports = {}
    for name, directory in sorted(boards.items()):
        reports[name] = summarize_board(name, directory, soc_dts if soc_dts.is_dir() else None)
    output = {'cat_root': str(cat_root), 'boards': reports}
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(output, indent=2, ensure_ascii=False) + '\n')
    print('board feature matrix (DTS enabled/disabled; archive markers; kernel-arg markers):')
    for name, report in reports.items():
        dts = report['dts']
        if 'error' in dts:
            print(f"  {name}: DTS error: {dts['error']}")
            continue
        counts = dts['counts']
        print(f"  {name}: " + ', '.join(
            f"{category}=DTS({counts[category]['enabled']}on/{counts[category]['disabled']}off) "
            f"arch({len(report['config']['archive_features'][category])}) "
            f"args({len(report['config']['arg_features'][category])})"
            for category in CATEGORIES))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
