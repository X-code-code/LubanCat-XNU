#!/usr/bin/env bash
set -euo pipefail
: "${CAT_ROOT:?}" "${OUT:?}"
dtc -I dts -O dtb -i "$CAT_ROOT/third_party/UniXNU-rk3588-common/dts" \
    -o "$OUT/console.dtb" board/lubancat4/console.dts
[[ $(fdtget "$OUT/console.dtb" /soc/serial@feb50000 status) == okay ]]
[[ $(fdtget "$OUT/console.dtb" /soc/mmc@fe2e0000 status) == disabled ]]
[[ $(fdtget "$OUT/console.dtb" /soc/interrupt-controller@fe600000 compatible) == arm,gic-v3 ]]
echo 'PASS console DTB (non-bootable)'
flags=(-std=c11 -ffreestanding -Wall -Wextra -Werror -O2 -fshort-wchar -fno-stack-protector)
aarch64-linux-gnu-gcc "${flags[@]}" -c src/uefi_probe.c -o "$OUT/probe-elf.o"
LC_ALL=C aarch64-linux-gnu-readelf -h "$OUT/probe-elf.o" | grep -E 'Machine:.*AArch64'
echo 'PASS AArch64 ELF object'
clang --target=aarch64-pc-windows-msvc "${flags[@]}" -c src/uefi_probe.c -o "$OUT/probe.obj"
lld-link /machine:arm64 /nodefaultlib /subsystem:efi_application /entry:efi_main /timestamp:0 \
    "/out:$OUT/CatintoshProbe.efi" "$OUT/probe.obj"
# Reuse the freestanding source for an object-format check only. No Apple SDK or libraries.
clang --target=arm64-apple-darwin "${flags[@]}" -c src/uefi_probe.c -o "$OUT/format-test.o"
python3 - "$OUT" <<'PY'
from pathlib import Path
from struct import unpack_from
import sys
out = Path(sys.argv[1])
pe = (out / "CatintoshProbe.efi").read_bytes()
pos, = unpack_from("<I", pe, 0x3c)
if (pe[:2] != b"MZ" or pe[pos:pos+4] != b"PE\0\0"
        or unpack_from("<H", pe, pos+4)[0] != 0xaa64
        or unpack_from("<H", pe, pos+24)[0] != 0x20b
        or unpack_from("<H", pe, pos+24+68)[0] != 10):
    raise SystemExit("bad PE32+ / ARM64 / EFI application")
obj = (out / "format-test.o").read_bytes()
if unpack_from("<II", obj) != (0xfeedfacf, 0x0100000c) or unpack_from("<I", obj, 12)[0] != 1:
    raise SystemExit("bad arm64 Mach-O object")
print("PASS ARM64 UEFI PE32+ and Mach-O object headers (not executed)")
PY
sha256sum "$OUT/CatintoshProbe.efi" "$OUT/console.dtb"
