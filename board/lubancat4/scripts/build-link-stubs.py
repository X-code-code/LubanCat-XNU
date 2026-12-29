#!/usr/bin/env python3
"""编译本板无驱动弱定义归档 build/link-stubs/libLinkStubs.a。

LinkStubs.c 只包含“没有 eMMC 驱动时拒绝 root-trust”的弱定义，不提供假成功或占位功能。
脚本可在设备仓库直接运行（package/LinkStubs.c），也可在 UniXNU 组装树运行
（tree.py 将设备 package 映射为 kits/lubancat4/LinkStubs.c）。
"""
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = (
    ROOT / 'package/LinkStubs.c',        # 设备仓库直接运行
    ROOT / 'kits/lubancat4/LinkStubs.c', # UniXNU 组装树
)
OUT = ROOT / 'build/link-stubs'


def main():
    source = next((path for path in CANDIDATES if path.is_file()), None)
    if source is None:
        raise SystemExit('LinkStubs.c is missing; looked in:\n  ' + '\n  '.join(map(str, CANDIDATES)))
    OUT.mkdir(parents=True, exist_ok=True)
    obj, archive = OUT / 'LinkStubs.o', OUT / 'libLinkStubs.a'
    sdk = None
    try:
        sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'],
                                      text=True).strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        sdk = None
    command = ['clang', '-target', 'arm64-apple-ios17.0', '-mkernel', '-miphoneos-version-min=17.0',
               '-ffreestanding', '-fno-builtin', '-fno-stack-check', '-std=gnu11',
               '-Os', '-Wall', '-Werror']
    if sdk:
        command += ['-isysroot', sdk]
    command += ['-c', str(source), '-o', str(obj)]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (OUT / 'LinkStubs.log').write_text(result.stdout)
    if result.returncode:
        sys.stderr.write(result.stdout[-4000:])
        raise SystemExit('LinkStubs.c did not compile')
    archive.unlink(missing_ok=True)
    subprocess.run(['xcrun', 'ar', 'rcs', str(archive), str(obj)], check=True)
    print(archive)


if __name__ == '__main__':
    main()
