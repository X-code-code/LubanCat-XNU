#!/usr/bin/env python3
"""生成并离线校验面向 LubanCat-4 U-Boot 2017.09 的非持久化启动脚本。

设计约束：
  - 不修改原有 boot.scr，不执行 saveenv 或任何写盘/擦写/烧录/网络指令。
  - 不硬编码动态地址（如单次实测的 fdt_blob）。
  - 优先使用人工设置的临时内存变量 cat_fdt_addr，其次检查 fdtcontroladdr；
    均缺失或 `fdt addr` 校验失败时明确提示执行 `bdinfo` 并立即 exit，绝不盲目 booti。
  - 生成 legacy uImage script（CRC32 可校验），支持 --table-end 0（U-Boot 2017.09 标准）或 0xffffffff（bootstd）。
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import zlib

IH_MAGIC = 0x27051956
IH_OS_LINUX = 5
IH_ARCH_ARM64 = 22
IH_TYPE_SCRIPT = 6
IH_COMP_NONE = 0
DEFAULT_LAUNCHER_ADDR = '0x0a000000'
DEFAULT_IMAGE_NAME = 'uefi-launcher.img'

FORBIDDEN_COMMANDS_RE = re.compile(
    r'(^|[;&|\n])\s*(saveenv|fatwrite|save|mmc\s+(?:write|erase)|sf\s+(?:write|erase)|'
    r'nand\s+(?:write|erase)|gpt\s+write|mw|mm|nm|cp(?:\.[bwlq])?|'
    r'tftp(?:boot|bootm|flash|put)?|rockusb|fastboot|ums|download|rbrom|'
    r'bootm|boot_android|boot_fit|bootrkp|env\s+save)\b',
    re.I,
)
# Previously captured single-boot dynamic fdt_blob must never be hardcoded.
FORBIDDEN_DYNAMIC_FDT_RE = re.compile(r'0?x?eb9f9978', re.I)


class ScriptError(ValueError):
    pass


def render_diag_script(launcher_addr: str = DEFAULT_LAUNCHER_ADDR, image_name: str = DEFAULT_IMAGE_NAME) -> str:
    if not re.fullmatch(r'0x[0-9a-fA-F]+', launcher_addr):
        raise ScriptError(f'invalid launcher_addr: {launcher_addr!r}')
    if not re.fullmatch(r'[A-Za-z0-9._-]+', image_name):
        raise ScriptError(f'invalid image_name: {image_name!r}')
    return f'''# Non-persistent Catintosh diagnostic launch script for U-Boot 2017.09.
# No saveenv, no flash/eMMC writes, no hardcoded dynamic fdt_blob.
# Usage (after stopping autoboot with Ctrl+C):
#   bdinfo
#   setenv cat_fdt_addr 0x<fdt_blob_from_bdinfo>
#   fatload mmc 0:1 0x00500000 boot-diag.scr
#   source 0x00500000
echo
echo Catintosh diag launcher (non-persistent)
setenv cat_fdt_use
if env exists cat_fdt_addr; then
    setenv cat_fdt_use "${{cat_fdt_addr}}"
else
    if env exists fdtcontroladdr; then
        setenv cat_fdt_use "${{fdtcontroladdr}}"
    fi
fi
if test -z "${{cat_fdt_use}}"; then
    echo ERROR: no dynamic FDT address provided.
    echo Run bdinfo, read fdt_blob, setenv cat_fdt_addr 0x<fdt_blob>, and re-run.
    echo Do NOT run saveenv. Stopping before booti.
    exit 1
fi
if fdt addr "${{cat_fdt_use}}"; then
    echo FDT header check OK at ${{cat_fdt_use}}
else
    echo ERROR: invalid FDT header at ${{cat_fdt_use}}. Stopping before booti.
    exit 1
fi
setenv launcher_addr {launcher_addr}
setenv cat_part "mmc 0:1"
if test -n "${{devtype}}"; then
    if test -n "${{devnum}}"; then
        if test -n "${{distro_bootpart}}"; then
            setenv cat_part "${{devtype}} ${{devnum}}:${{distro_bootpart}}"
        fi
    fi
fi
echo Loading {image_name} from ${{cat_part}} to ${{launcher_addr}}
if fatload ${{cat_part}} "${{launcher_addr}}" {image_name}; then
    booti "${{launcher_addr}}" - "${{cat_fdt_use}}"
else
    echo ERROR: failed to load {image_name} from ${{cat_part}}
    exit 1
fi
'''


def pack_legacy_script(script_text: str, name: str = 'Catintosh Diag', table_end: int = 0) -> bytes:
    if table_end not in (0, 0xFFFFFFFF):
        raise ScriptError(f'unsupported table_end: {table_end:#x}')
    if not script_text.endswith('\n'):
        script_text += '\n'
    script = script_text.encode('ascii')
    data = struct.pack('>II', len(script), table_end) + script
    name_bytes = name.encode('ascii')[:31].ljust(32, b'\0')
    header = struct.pack(
        '>IIIIIIIBBBB32s',
        IH_MAGIC, 0, 0, len(data), 0, 0,
        zlib.crc32(data) & 0xFFFFFFFF,
        IH_OS_LINUX, IH_ARCH_ARM64, IH_TYPE_SCRIPT, IH_COMP_NONE,
        name_bytes,
    )
    hcrc = zlib.crc32(header) & 0xFFFFFFFF
    header = header[:4] + struct.pack('>I', hcrc) + header[8:]
    return header + data


def verify_script_text(text: str, image_name: str = DEFAULT_IMAGE_NAME) -> dict:
    if FORBIDDEN_DYNAMIC_FDT_RE.search(text):
        raise ScriptError('script must not hardcode historical dynamic fdt_blob address')
    active_lines = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith('#'):
            continue
        active_lines.append(stripped)
        if FORBIDDEN_COMMANDS_RE.search(stripped):
            raise ScriptError(f'line {lineno}: forbidden command: {stripped}')
    joined = '\n'.join(active_lines)
    if 'cat_fdt_addr' not in joined or 'fdtcontroladdr' not in joined:
        raise ScriptError('script must inspect cat_fdt_addr and fdtcontroladdr')
    if 'fdt addr "${cat_fdt_use}"' not in joined:
        raise ScriptError('script must validate FDT header via fdt addr before booti')
    if 'exit 1' not in joined:
        raise ScriptError('script must stop on missing/invalid FDT or failed load')
    if 'booti "${launcher_addr}" - "${cat_fdt_use}"' not in joined:
        raise ScriptError('script missing safe booti handoff line')
    if image_name not in joined:
        raise ScriptError(f'script missing image load target {image_name}')
    return {
        'active_line_count': len(active_lines),
        'no_write_commands': True,
        'no_hardcoded_fdt_blob': True,
        'validates_fdt_header': True,
        'stops_on_missing_fdt': True,
    }


def verify_legacy_script_file(path: Path, expected_table_end: int | None = None) -> dict:
    blob = path.read_bytes()
    if len(blob) < 72:
        raise ScriptError(f'{path.name}: file too short')
    magic, hcrc, stamp, size, load, entry, dcrc, os_, arch, kind, comp, name_raw = struct.unpack(
        '>IIIIIIIBBBB32s', blob[:64]
    )
    if magic != IH_MAGIC:
        raise ScriptError(f'{path.name}: bad magic {magic:#x}')
    if zlib.crc32(blob[:4] + b'\0\0\0\0' + blob[8:64]) & 0xFFFFFFFF != hcrc:
        raise ScriptError(f'{path.name}: header CRC32 mismatch')
    if size != len(blob) - 64:
        raise ScriptError(f'{path.name}: data size mismatch')
    data = blob[64:]
    if zlib.crc32(data) & 0xFFFFFFFF != dcrc:
        raise ScriptError(f'{path.name}: data CRC32 mismatch')
    if (os_, arch, kind, comp) != (IH_OS_LINUX, IH_ARCH_ARM64, IH_TYPE_SCRIPT, IH_COMP_NONE):
        raise ScriptError(f'{path.name}: unexpected image header type tuple')
    script_len, table_end = struct.unpack('>II', data[:8])
    if script_len != len(data) - 8:
        raise ScriptError(f'{path.name}: script length mismatch')
    if table_end not in (0, 0xFFFFFFFF):
        raise ScriptError(f'{path.name}: unexpected table_end {table_end:#x}')
    if expected_table_end is not None and table_end != expected_table_end:
        raise ScriptError(f'{path.name}: table_end {table_end:#x} != {expected_table_end:#x}')
    text = data[8:].decode('ascii')
    static = verify_script_text(text)
    return {
        'path': str(path),
        'bytes': len(blob),
        'sha256': hashlib.sha256(blob).hexdigest(),
        'name': name_raw.rstrip(b'\0').decode('ascii', 'replace'),
        'time': stamp,
        'header_crc32': f'{hcrc:08x}',
        'data_crc32': f'{dcrc:08x}',
        'script_length': script_len,
        'table_end': f'{table_end:#x}',
        'static_checks': static,
        'manual_fallback_commands': [
            'bdinfo',
            f'fatload mmc 0:1 {DEFAULT_LAUNCHER_ADDR} {DEFAULT_IMAGE_NAME}',
            f'booti {DEFAULT_LAUNCHER_ADDR} - 0x<fdt_blob_from_bdinfo>',
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out-dir', type=Path, help='输出 boot-diag.cmd 与 boot-diag.scr 的目录')
    parser.add_argument('--table-end', type=lambda s: int(s, 0), default=0,
                        help='脚本长度终止词：0 为 U-Boot 2017.09 标准，0xffffffff 为 bootstd')
    parser.add_argument('--name', default='Catintosh Diag')
    parser.add_argument('--verify', type=Path, help='仅校验已有 .scr 文件')
    parser.add_argument('--json-out', type=Path)
    args = parser.parse_args()
    try:
        if args.verify:
            report = verify_legacy_script_file(args.verify, args.table_end if args.table_end is not None else None)
        else:
            if not args.out_dir:
                parser.error('--out-dir or --verify is required')
            args.out_dir.mkdir(parents=True, exist_ok=True)
            text = render_diag_script()
            verify_script_text(text)
            cmd_path = args.out_dir / 'boot-diag.cmd'
            scr_path = args.out_dir / 'boot-diag.scr'
            cmd_path.write_text(text, encoding='utf-8', newline='\n')
            scr_path.write_bytes(pack_legacy_script(text, name=args.name, table_end=args.table_end))
            report = verify_legacy_script_file(scr_path, expected_table_end=args.table_end)
            report['cmd_path'] = str(cmd_path)
            report['cmd_sha256'] = hashlib.sha256(cmd_path.read_bytes()).hexdigest()
    except (ScriptError, OSError, UnicodeError) as error:
        print(f'FAIL uboot script: {error}', file=sys.stderr)
        return 1
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(
        f"PASS uboot diag script: bytes={report['bytes']} hcrc={report['header_crc32']} "
        f"dcrc={report['data_crc32']} table_end={report['table_end']}"
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
