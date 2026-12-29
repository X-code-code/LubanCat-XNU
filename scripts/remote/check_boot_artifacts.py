#!/usr/bin/env python3
"""离线核对 LubanCat-4 启动链产物：boot.scr、ARM64 launcher、UEFI FV 与 PE32+ 模块。

只读取给定目录，不执行固件、不改写文件、不连接开发板。检查项：
  - U-Boot 脚本 legacy image 头部/数据 CRC32、脚本长度表终止词、加载地址与 booti 交接；
  - 脚本中禁止出现写盘/写环境类命令（saveenv、fatwrite、mmc write 等）；
  - ARM64 Linux Image 头部（magic/text_offset/image_size/flags）与内嵌 FV 逐字节一致；
  - UEFI FV 头部签名、长度、修订、头部校验和与块映射；
  - 必需 PE32+ AArch64 模块存在、子系统类型正确，且不存在 NorFlashDxe.efi；
  - 可选：核对 SHA256SUMS.txt。

失败时抛出 ArtifactError 并由 CLI 返回非零退出码；正常产物打印 PASS 摘要。
"""
import argparse
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

IH_MAGIC = 0x27051956
IH_OS_LINUX = 5
IH_ARCH_ARM64 = 22
IH_TYPE_SCRIPT = 6
IH_COMP_NONE = 0
LAUNCHER_LOAD_ADDR = 0xA000000
FV_OFFSET = 0x2000
REQUIRED_EFI = {
    'DarwinBoot.efi': 11,
    'UniXNU.efi': 10,
    'UniXNUDxe.efi': 11,
    'UniXNUMemMapDxe.efi': 11,
    'UniXNUBootWdtDxe.efi': 11,
}
FORBIDDEN_SCRIPT_COMMANDS = re.compile(
    r'(^|[;&|\n])\s*(saveenv|fatwrite|mmc\s+write|sf\s+write|nand\s+write|cp\.b|tftpboot)\b')
# DarwinBoot BootArgs.h / XNU pexpert/pexpert/arm64/boot.h 共同 ABI（见 docs/20）。
BOOT_ARGS_LAYOUT = {
    'Revision': 0x00, 'Version': 0x02, 'VirtualBase': 0x08, 'PhysicalBase': 0x10,
    'MemorySize': 0x18, 'TopOfKernelData': 0x20, 'Video': 0x28, 'MachineType': 0x58,
    'DeviceTree': 0x60, 'DeviceTreeLength': 0x68, 'CommandLine': 0x6C,
    'BootFlags': 0x470, 'MemorySizeActual': 0x478, 'sizeof': 0x480,
}


class ArtifactError(ValueError):
    pass


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def parse_legacy_image(blob, name='image'):
    if len(blob) < 64 + 8:
        raise ArtifactError(f'{name}: file too short for legacy U-Boot image')
    fields = struct.unpack('>IIIIIIIBBBB32s', blob[:64])
    magic, hcrc, stamp, size, load, entry, dcrc, os_, arch, kind, comp, image_name = fields
    if magic != IH_MAGIC:
        raise ArtifactError(f'{name}: bad legacy image magic {magic:#x}')
    header_zeroed = blob[:4] + b'\0\0\0\0' + blob[8:64]
    if zlib.crc32(header_zeroed) & 0xFFFFFFFF != hcrc:
        raise ArtifactError(f'{name}: header CRC32 mismatch')
    if size != len(blob) - 64:
        raise ArtifactError(f'{name}: data size {size} != payload bytes {len(blob) - 64}')
    data = blob[64:]
    if zlib.crc32(data) & 0xFFFFFFFF != dcrc:
        raise ArtifactError(f'{name}: data CRC32 mismatch')
    if (os_, arch, kind, comp) != (IH_OS_LINUX, IH_ARCH_ARM64, IH_TYPE_SCRIPT, IH_COMP_NONE):
        raise ArtifactError(f'{name}: unexpected type fields os={os_} arch={arch} type={kind} comp={comp}')
    return {
        'magic': magic, 'header_crc32': hcrc, 'data_crc32': dcrc, 'time': stamp,
        'data_size': size, 'load': load, 'entry': entry, 'os': os_, 'arch': arch,
        'type': kind, 'compression': comp, 'name': image_name.rstrip(b'\0').decode('ascii', 'replace'),
        'data': data,
    }


def check_boot_script(path, expected_table_end, expected_addr=LAUNCHER_LOAD_ADDR,
                      expected_image='uefi-launcher.img'):
    blob = path.read_bytes()
    image = parse_legacy_image(blob, path.name)
    data = image['data']
    script_length, table_end = struct.unpack('>II', data[:8])
    if script_length != len(data) - 8:
        raise ArtifactError(f'{path.name}: script length {script_length} != text bytes {len(data) - 8}')
    if expected_table_end is not None and table_end != expected_table_end:
        raise ArtifactError(f'{path.name}: table terminator {table_end:#x} != expected {expected_table_end:#x}')
    text = data[8:].decode('ascii')
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith('#') and FORBIDDEN_SCRIPT_COMMANDS.search(stripped):
            raise ArtifactError(f'{path.name}: forbidden write/network command in boot script: {stripped}')
    if not re.search(rf'^\s*setenv\s+launcher_addr\s+0x{expected_addr:x}\s*$', text, re.M):
        raise ArtifactError(f'{path.name}: missing launcher_addr=0x{expected_addr:x}')
    if not re.search(rf'^\s*(?:if\s+)?load\s+\$\{{devtype\}}\s+\$\{{devnum\}}:\$\{{distro_bootpart\}}\s+\$\{{launcher_addr\}}\s+{re.escape(expected_image)}(?:\s*;.*)?\s*$', text, re.M):
        raise ArtifactError(f'{path.name}: missing load of {expected_image} at ${{launcher_addr}}')
    if not re.search(r'^\s*booti\s+\$\{launcher_addr\}\s+-\s+\$\{fdtcontroladdr\}\s*$', text, re.M):
        raise ArtifactError(f'{path.name}: missing booti ${{launcher_addr}} - ${{fdtcontroladdr}}')
    return {
        'name': image['name'], 'bytes': len(blob), 'sha256': sha256_bytes(blob),
        'data_size': image['data_size'], 'header_crc32': f'{image["header_crc32"]:08x}',
        'data_crc32': f'{image["data_crc32"]:08x}', 'script_length': script_length,
        'table_end': f'{table_end:#x}', 'launcher_addr': f'{expected_addr:#x}',
        'load_image': expected_image, 'write_commands': 0,
    }


def parse_arm64_image(path, expected_load_addr=LAUNCHER_LOAD_ADDR):
    blob = path.read_bytes()
    if len(blob) < 64:
        raise ArtifactError(f'{path.name}: too short for ARM64 Image header')
    if blob[56:60] != b'ARM\x64':
        raise ArtifactError(f'{path.name}: bad ARM64 Image magic')
    text_offset, image_size, flags = struct.unpack_from('<QQQ', blob, 8)
    if text_offset != expected_load_addr:
        raise ArtifactError(f'{path.name}: text_offset {text_offset:#x} != {expected_load_addr:#x}')
    if image_size != len(blob):
        raise ArtifactError(f'{path.name}: image_size {image_size:#x} != file bytes {len(blob):#x}')
    if flags & 1:
        raise ArtifactError(f'{path.name}: big-endian ARM64 Image not supported')
    if (flags >> 1) & 3 != 1:
        raise ArtifactError(f'{path.name}: expected 4 KiB page flag, flags={flags:#x}')
    if len(blob) < FV_OFFSET:
        raise ArtifactError(f'{path.name}: image shorter than embedded FV offset')
    return {'bytes': len(blob), 'sha256': sha256_bytes(blob), 'text_offset': text_offset,
            'image_size': image_size, 'flags': flags, 'fv_offset': FV_OFFSET, 'blob': blob}


def parse_fv_header(blob, name='FV'):
    if len(blob) < 0x38:
        raise ArtifactError(f'{name}: too short')
    if blob[0x28:0x2C] != b'_FVH':
        raise ArtifactError(f'{name}: missing _FVH signature')
    fv_length = struct.unpack_from('<Q', blob, 0x20)[0]
    attributes = struct.unpack_from('<I', blob, 0x2C)[0]
    header_length = struct.unpack_from('<H', blob, 0x30)[0]
    checksum = struct.unpack_from('<H', blob, 0x32)[0]
    ext_offset = struct.unpack_from('<H', blob, 0x34)[0]
    revision = blob[0x37]
    if fv_length != len(blob):
        raise ArtifactError(f'{name}: FvLength {fv_length:#x} != file bytes {len(blob):#x}')
    if revision != 2:
        raise ArtifactError(f'{name}: unsupported FV revision {revision}')
    if header_length < 0x38 or header_length > len(blob) or header_length % 2:
        raise ArtifactError(f'{name}: invalid header length {header_length:#x}')
    header = bytearray(blob[:header_length])
    header[0x32:0x34] = b'\0\0'
    words = struct.unpack(f'<{header_length // 2}H', header)
    if ((sum(words) + checksum) & 0xFFFF) != 0:
        raise ArtifactError(f'{name}: header checksum mismatch')
    blocks = []
    pos = 0x38
    while pos + 8 <= header_length:
        count, length = struct.unpack_from('<II', blob, pos)
        pos += 8
        if count == 0 and length == 0:
            break
        if count == 0 or length == 0:
            raise ArtifactError(f'{name}: invalid block map entry at {pos - 8:#x}')
        blocks.append((count, length))
    if not blocks:
        raise ArtifactError(f'{name}: empty block map')
    if sum(c * l for c, l in blocks) != fv_length:
        raise ArtifactError(f'{name}: block map total {sum(c * l for c, l in blocks):#x} != FvLength {fv_length:#x}')
    return {'signature': '_FVH', 'fv_length': fv_length, 'revision': revision,
            'header_length': header_length, 'checksum': checksum, 'attributes': attributes,
            'ext_header_offset': ext_offset, 'blocks': blocks}


def parse_pe32plus(path):
    blob = path.read_bytes()
    if len(blob) < 0x40 or blob[:2] != b'MZ':
        raise ArtifactError(f'{path.name}: missing MZ header')
    pe = struct.unpack_from('<I', blob, 0x3C)[0]
    if pe + 24 + 70 > len(blob) or blob[pe:pe + 4] != b'PE\0\0':
        raise ArtifactError(f'{path.name}: missing PE signature')
    machine = struct.unpack_from('<H', blob, pe + 4)[0]
    if machine != 0xAA64:
        raise ArtifactError(f'{path.name}: machine {machine:#x} is not AArch64 (0xaa64)')
    opt_magic = struct.unpack_from('<H', blob, pe + 24)[0]
    if opt_magic != 0x20B:
        raise ArtifactError(f'{path.name}: optional header magic {opt_magic:#x} is not PE32+')
    subsystem = struct.unpack_from('<H', blob, pe + 24 + 68)[0]
    if subsystem not in (10, 11, 12):
        raise ArtifactError(f'{path.name}: unexpected PE subsystem {subsystem}')
    return {'bytes': len(blob), 'sha256': sha256_bytes(blob), 'machine': '0xaa64',
            'optional_magic': '0x20b', 'subsystem': subsystem}


def check_sha256sums(directory, filename='SHA256SUMS.txt'):
    path = directory / filename
    if not path.is_file():
        return {'present': False, 'verified': 0}
    verified = 0
    for number, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            raise ArtifactError(f'{filename}:{number}: malformed line')
        digest, relative = parts
        target = directory / relative.lstrip('*')
        if not target.is_file():
            raise ArtifactError(f'{filename}:{number}: missing file {relative}')
        if sha256_file(target) != digest.lower():
            raise ArtifactError(f'{filename}:{number}: checksum mismatch for {relative}')
        verified += 1
    return {'present': True, 'verified': verified}


def check_artifacts(directory, require_std_script=True, check_efi_tree=True):
    directory = Path(directory)
    required = [
        'BL33_AP_UEFI-lubancat4-launcher.Fv', 'uefi-launcher.img', 'boot.scr',
        'DarwinBoot.efi', 'UniXNU.efi', 'UniXNUDxe.efi', 'UniXNUMemMapDxe.efi', 'UniXNUBootWdtDxe.efi',
    ]
    if require_std_script:
        required.append('boot-std.scr')
    missing = [name for name in required if not (directory / name).is_file()]
    if missing:
        raise ArtifactError('missing artifact(s): ' + ', '.join(missing))
    if (directory / 'NorFlashDxe.efi').exists():
        raise ArtifactError('NorFlashDxe.efi must not be present in the launcher build')
    report = {'directory': str(directory), 'boot_scripts': {}, 'efi_modules': {}, 'checks': {}}
    report['boot_scripts']['boot.scr'] = check_boot_script(directory / 'boot.scr', 0xFFFFFFFF)
    if require_std_script:
        report['boot_scripts']['boot-std.scr'] = check_boot_script(directory / 'boot-std.scr', 0)
    image = parse_arm64_image(directory / 'uefi-launcher.img')
    fv_blob = (directory / 'BL33_AP_UEFI-lubancat4-launcher.Fv').read_bytes()
    fv_header = parse_fv_header(fv_blob, 'BL33_AP_UEFI-lubancat4-launcher.Fv')
    embedded = image['blob'][FV_OFFSET:FV_OFFSET + len(fv_blob)]
    if embedded != fv_blob:
        raise ArtifactError('uefi-launcher.img embedded FV differs from BL33 FV file')
    report['launcher_image'] = {k: v for k, v in image.items() if k != 'blob'}
    report['launcher_image']['sha256'] = sha256_file(directory / 'uefi-launcher.img')
    report['fv'] = fv_header
    for name, expected_subsystem in REQUIRED_EFI.items():
        info = parse_pe32plus(directory / name)
        if info['subsystem'] != expected_subsystem:
            raise ArtifactError(f'{name}: subsystem {info["subsystem"]} != expected {expected_subsystem}')
        report['efi_modules'][name] = info
    workspace = directory / 'workspace'
    if check_efi_tree and workspace.is_dir():
        efi_files = sorted(workspace.rglob('*.efi'))
        bad = [str(p.relative_to(workspace)) for p in efi_files if p.name == 'NorFlashDxe.efi']
        if bad:
            raise ArtifactError('NorFlashDxe.efi found in workspace: ' + ', '.join(bad))
        count = 0
        for path in efi_files:
            parse_pe32plus(path)
            count += 1
        report['efi_modules_tree'] = {'count': count, 'norflash_absent': True}
    report['sha256sums'] = check_sha256sums(directory)
    report['boot_args_layout'] = BOOT_ARGS_LAYOUT
    report['checks'] = {
        'boot_scripts_crc_and_address': True,
        'no_write_commands_in_boot_scripts': True,
        'launcher_arm64_header': True,
        'embedded_fv_matches': True,
        'fv_header_valid': True,
        'required_pe32plus_aarch64_modules': True,
        'norflash_absent': True,
    }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dir', required=True, help='launcher 产物目录（含 boot.scr/uefi-launcher.img/EFI）')
    parser.add_argument('--json-out', help='可选 JSON 报告输出路径')
    parser.add_argument('--no-std-script', action='store_true', help='不要求 boot-std.scr')
    parser.add_argument('--no-efi-tree', action='store_true', help='不扫描 workspace 下的全部 .efi')
    args = parser.parse_args()
    try:
        report = check_artifacts(args.dir, require_std_script=not args.no_std_script,
                                 check_efi_tree=not args.no_efi_tree)
    except ArtifactError as error:
        print(f'FAIL boot artifacts: {error}', file=sys.stderr)
        return 1
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(f"PASS boot artifacts: {report['directory']}")
    print(f"  boot.scr CRC32 header={report['boot_scripts']['boot.scr']['header_crc32']} "
          f"data={report['boot_scripts']['boot.scr']['data_crc32']} "
          f"addr={report['boot_scripts']['boot.scr']['launcher_addr']} "
          f"table_end={report['boot_scripts']['boot.scr']['table_end']}")
    print(f"  launcher image bytes={report['launcher_image']['bytes']} "
          f"text_offset={report['launcher_image']['text_offset']:#x} "
          f"fv_length={report['fv']['fv_length']:#x}")
    print(f"  required EFI modules: {len(report['efi_modules'])}")
    if 'efi_modules_tree' in report:
        print(f"  workspace .efi files checked: {report['efi_modules_tree']['count']}")
    if report['sha256sums']['present']:
        print(f"  SHA256SUMS.txt verified: {report['sha256sums']['verified']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
