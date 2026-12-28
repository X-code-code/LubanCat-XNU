#!/usr/bin/env bash
# 无 sudo 构建带 UniXNU / DarwinBoot 的 LubanCat-4 UEFI 启动器版（-L 模式）。
# 特性：
#   - 默认开启 RK_NOR_FLASH_ENABLE=FALSE，不编入 NorFlashDxe，不会写入板载 SPI NOR / eMMC。
#   - 将 uefi-orangepi5 的 UniXNUPlatformLib (EL2->EL1)、BootWdt、MemMap 与 lcd-gop-fallback-1080p.patch
#     暂存到 $OUT_BASE/stage/ 与 $OUT_BASE/overlay/，不修改 third_party/ 下任何文件。
#   - 生成供外部 TF 卡 U-Boot `booti` 链式拉起的 uefi-launcher.img（以及 boot.scr）。
#   - 严禁调用烧录工具或访问任何物理磁盘。
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CAT_ROOT="${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}"
LBC_DIR="${LBC_EDK2_DIR:-$CAT_ROOT/third_party/edk2-rk3588-lubancat4}"
OPI5_DIR="${OPI5_UEFI_DIR:-$CAT_ROOT/third_party/uefi-orangepi5}"
UNIXNU_DIR="${UNIXNU_DIR:-$CAT_ROOT/third_party/UniXNU}"
DARWINBOOT_DIR="${DARWINBOOT_DIR:-$CAT_ROOT/third_party/DarwinBoot}"
LOCAL_TC="$CAT_ROOT/toolchain/local"
EXTRA_TC="$CAT_ROOT/toolchain/local-extra"
OUT_BASE="${UNIXNU_EDK2_OUT:-$CAT_ROOT/build/edk2-unixnu-lubancat4}"
RELEASE="DEBUG"
TOOLCHAIN="GCC"
JOBS="${EDK2_JOBS:-6}"
LAUNCHER_WDT="${LAUNCHER_WDT:-1}"
MODE="launcher"

while (( $# )); do
    case "$1" in
        --launcher) MODE="launcher"; shift ;;
        --nor) MODE="nor"; shift ;;
        --release) RELEASE="${2^^}"; shift 2 ;;
        --toolchain) TOOLCHAIN="${2^^}"; shift 2 ;;
        --jobs) JOBS="$2"; shift 2 ;;
        --wdt) LAUNCHER_WDT="$2"; shift 2 ;;
        -h|--help)
            echo "用法: build-edk2-unixnu-lubancat4.sh [--launcher|--nor] [--release DEBUG|RELEASE] [--toolchain GCC] [--jobs 1..8] [--wdt 0|1]"
            exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 2 ;;
    esac
done

[[ "$RELEASE" == "DEBUG" || "$RELEASE" == "RELEASE" ]] || { echo "非法 --release: $RELEASE" >&2; exit 2; }
[[ "$JOBS" =~ ^[1-8]$ ]] || { echo "并发须在 1..8: $JOBS" >&2; exit 2; }
[[ "$LAUNCHER_WDT" == "0" || "$LAUNCHER_WDT" == "1" ]] || { echo "非法 --wdt: $LAUNCHER_WDT" >&2; exit 2; }

export CUDA_VISIBLE_DEVICES=""
export MAKEFLAGS="-j${JOBS}"
export CMAKE_BUILD_PARALLEL_LEVEL="${JOBS}"
export OMP_NUM_THREADS=4
export OPENBLAS_NUM_THREADS=4
export MKL_NUM_THREADS=4
export WORKSPACE="$HOME/workspace"
export PATH="$LOCAL_TC/usr/lib/llvm-18/bin:$LOCAL_TC/usr/bin:$HOME/.local/bin:$PATH"
export LD_LIBRARY_PATH="$LOCAL_TC/usr/lib/x86_64-linux-gnu:$EXTRA_TC/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export CPATH="$EXTRA_TC/usr/include${CPATH:+:$CPATH}"
export LIBRARY_PATH="$EXTRA_TC/usr/lib/x86_64-linux-gnu${LIBRARY_PATH:+:$LIBRARY_PATH}"
export PYTHONPATH="$EXTRA_TC/usr/lib/python3/dist-packages${PYTHONPATH:+:$PYTHONPATH}"
export CROSS_COMPILE="aarch64-linux-gnu-"

for req in \
    "$REPO_ROOT/board/lubancat4/uefi/UniXNULubanCat4/UniXNULubanCat4.dsc" \
    "$REPO_ROOT/board/lubancat4/uefi/UniXNULubanCat4/UniXNULubanCat4.Modules.fdf.inc" \
    "$LBC_DIR/edk2/MdePkg/MdePkg.dec" \
    "$LBC_DIR/edk2-rockchip/Platform/EmbedFire/LubanCat4/LubanCat4.dsc.inc" \
    "$OPI5_DIR/UniXNUOrangePi5/Library/UniXNUPlatformLib/UniXNUPlatformLib.inf" \
    "$OPI5_DIR/UniXNUOrangePi5/BootWdt/UniXNUBootWdtDxe.inf" \
    "$OPI5_DIR/UniXNUOrangePi5/MemMap/UniXNUMemMapDxe.inf" \
    "$OPI5_DIR/patches/lcd-gop-fallback-1080p.patch" \
    "$OPI5_DIR/tools/stub/launcher.S" \
    "$OPI5_DIR/tools/stub/launcher.ld" \
    "$OPI5_DIR/tools/stub/fv-entry.py" \
    "$OPI5_DIR/tools/board/boot.cmd" \
    "$OPI5_DIR/tools/board/make-bootscr.py" \
    "$UNIXNU_DIR/package/UniXNUPkg/UniXNUPkg.dec" \
    "$DARWINBOOT_DIR/DarwinBootPkg/Driver/DarwinBoot.inf"
do
    [[ -f "$req" ]] || { echo "缺少前置文件: $req" >&2; exit 1; }
done

outdir="$OUT_BASE/${MODE}-${RELEASE}"
ws="$outdir/workspace"
stage="$OUT_BASE/stage"
plat_stage="$stage/UniXNULubanCat4"
overlay="$OUT_BASE/overlay"
wrap="$OUT_BASE/bin-wrappers"
rm -rf "$stage" "$overlay"
mkdir -p "$outdir" "$ws/Conf" "$plat_stage/Library" "$overlay" "$wrap"

for tool in gcc-ar gcc-nm gcc-ranlib cpp gcov; do
    if [[ ! -x "$LOCAL_TC/usr/bin/aarch64-linux-gnu-${tool}" && -x "$LOCAL_TC/usr/bin/aarch64-linux-gnu-${tool}-13" ]]; then
        ln -sf "$LOCAL_TC/usr/bin/aarch64-linux-gnu-${tool}-13" "$wrap/aarch64-linux-gnu-${tool}"
    fi
done
export PATH="$wrap:$PATH"

# 1. 暂存 UniXNULubanCat4 平台目录（不改动 third_party/）
cp "$REPO_ROOT/board/lubancat4/uefi/UniXNULubanCat4/UniXNULubanCat4.dsc" "$plat_stage/"
cp "$REPO_ROOT/board/lubancat4/uefi/UniXNULubanCat4/UniXNULubanCat4.Modules.fdf.inc" "$plat_stage/"
cp -rL "$OPI5_DIR/UniXNUOrangePi5/Library/UniXNUPlatformLib" "$plat_stage/Library/"
cp -rL "$OPI5_DIR/UniXNUOrangePi5/BootWdt" "$plat_stage/"
cp -rL "$OPI5_DIR/UniXNUOrangePi5/MemMap" "$plat_stage/"
# UniXNUPlatformLib.inf 通过 ../../../upstream/... 引用 edk2-rockchip 的 Rk3588.c 与 Rk3588Mem.c
ln -sfn "$LBC_DIR" "$stage/upstream"

# 2. 应用 lcd-gop-fallback-1080p.patch 到树外 overlay（防止 EDID 异常回落 640x480）
patch_file="$OPI5_DIR/patches/lcd-gop-fallback-1080p.patch"
sed -n 's#^+++ b/\(.*\)/[^/]*$#\1#p' "$patch_file" | sort -u | while read -r dir; do
    mkdir -p "$overlay/$dir"
    cp -rL "$LBC_DIR/edk2-rockchip/$dir/." "$overlay/$dir/"
done
patch -p1 --binary --no-backup-if-mismatch -d "$overlay" < "$patch_file"

# 2b. 适配 edk2 @ fbe0805b20：
#     - gFdtTableGuid 仍位于 EmbeddedPkg/EmbeddedPkg.dec；
#     - BaseFdtLib 已编入 libfdt（含 fdt_overlay.c），但尚未导出 FdtGetProp / FdtSetProp / FdtDelNode / FdtOverlayApply 封装。
#     仅在树外 overlay 副本中注入最小兼容垫片，不修改 third_party/。
if ! grep -q 'gFdtTableGuid' "$LBC_DIR/edk2/MdePkg/MdePkg.dec" || ! grep -q 'FdtOverlayApply' "$LBC_DIR/edk2/MdePkg/Include/Library/FdtLib.h"; then
    mkdir -p "$overlay/UniXNUPkg/Library/UniXNULib"
    cp -rL "$UNIXNU_DIR/package/UniXNUPkg/Library/UniXNULib/." "$overlay/UniXNUPkg/Library/UniXNULib/"
    python3 - "$overlay/UniXNUPkg/Library/UniXNULib/UniXNULib.inf" "$overlay/UniXNUPkg/Library/UniXNULib/Inject.c" <<'PY'
from pathlib import Path
import sys

inf = Path(sys.argv[1])
txt = inf.read_text()
needle = "  MdePkg/MdePkg.dec\n"
assert needle in txt, "unexpected UniXNULib.inf [Packages]"
if "EmbeddedPkg/EmbeddedPkg.dec" not in txt:
    inf.write_text(txt.replace(needle, needle + "  EmbeddedPkg/EmbeddedPkg.dec\n", 1))

inj = Path(sys.argv[2])
itxt = inj.read_text()
inc = "#include <Library/FdtLib.h>\n"
assert inc in itxt, "unexpected Inject.c includes"
shim = """#include <Library/FdtLib.h>
/* Compat shim for edk2 @ fbe0805b20 (libfdt symbols already linked in BaseFdtLib). */
extern const void *fdt_getprop (const void *fdt, int nodeoffset, const char *name, int *lenp);
extern int fdt_del_node (void *fdt, int nodeoffset);
extern int fdt_overlay_apply (void *fdt, void *fdto);
static inline const void *FdtGetProp (const void *Fdt, int NodeOffset, const char *Name, int *Length) { return fdt_getprop (Fdt, NodeOffset, Name, Length); }
static inline int FdtSetProp (void *Fdt, int NodeOffset, const char *Name, const void *Value, UINT32 Length) { return FdtSetProperty (Fdt, NodeOffset, Name, Value, Length); }
static inline int FdtDelNode (void *Fdt, int NodeOffset) { return fdt_del_node (Fdt, NodeOffset); }
static inline int FdtOverlayApply (void *Fdt, void *Overlay) { return fdt_overlay_apply (Fdt, Overlay); }
"""
if "/* Compat shim for edk2" not in itxt:
    inj.write_text(itxt.replace(inc, shim, 1))
PY
    python3 - "$plat_stage/BootWdt/UniXNUBootWdtDxe.c" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
txt = p.read_text()
inc = "#include <Library/FdtLib.h>\n"
assert inc in txt, "unexpected UniXNUBootWdtDxe.c includes"
shim = """#include <Library/FdtLib.h>
/* Compat shim for edk2 @ fbe0805b20 (libfdt symbol already linked in BaseFdtLib). */
extern const void *fdt_getprop (const void *fdt, int nodeoffset, const char *name, int *lenp);
static inline const void *FdtGetProp (const void *Fdt, int NodeOffset, const char *Name, int *Length) { return fdt_getprop (Fdt, NodeOffset, Name, Length); }
"""
if "/* Compat shim for edk2" not in txt:
    p.write_text(txt.replace(inc, shim, 1))
PY
fi

# 3. 确保 BaseTools 可用（复用已编好的产物）
export WORKSPACE="$ws"
export GCC_AARCH64_PREFIX="$CROSS_COMPILE"
export CLANG38_AARCH64_PREFIX="$CROSS_COMPILE"
export PACKAGES_PATH="$overlay:$stage:$UNIXNU_DIR/package:$DARWINBOOT_DIR:$LBC_DIR/edk2:$LBC_DIR/edk2-rockchip:$LBC_DIR/devicetree:$LBC_DIR/edk2-non-osi:$LBC_DIR/edk2-platforms:$LBC_DIR"

if [[ ! -x "$LBC_DIR/edk2/BaseTools/Source/C/bin/GenFw" ]]; then
    echo "=== 编译 EDK2 BaseTools (-j${JOBS}) ==="
    export PYTHON_COMMAND="${PYTHON_COMMAND:-python3}"
    optflags="-std=gnu17 -Wno-error=unused-but-set-variable -I$EXTRA_TC/usr/include"
    ldflags="-L$EXTRA_TC/usr/lib/x86_64-linux-gnu -Wl,-rpath-link,$EXTRA_TC/usr/lib/x86_64-linux-gnu"
    make -C "$LBC_DIR/edk2/BaseTools/Source/C" -j"$JOBS" EXTRA_OPTFLAGS="$optflags" EXTRA_LDFLAGS="$ldflags" LFLAGS="$ldflags"
    make -C "$LBC_DIR/edk2/BaseTools/Source/Python" -j"$JOBS"
fi

set +u
# shellcheck disable=SC1091
source "$LBC_DIR/edk2/edksetup.sh"
set -u

extra_defs=()
if [[ "$MODE" == "launcher" ]]; then
    extra_defs+=(-D RK_NOR_FLASH_ENABLE=FALSE)
fi

git_ver="$(git -C "$LBC_DIR" describe --tags --always 2>/dev/null || git -C "$LBC_DIR" rev-parse --short HEAD)"
echo "=== 编译 UniXNULubanCat4.dsc [$MODE / $RELEASE / $TOOLCHAIN / -n $JOBS] ==="
unset MAKEFLAGS
build \
    -s \
    -n "$JOBS" \
    -a AARCH64 \
    -t "$TOOLCHAIN" \
    -p "$plat_stage/UniXNULubanCat4.dsc" \
    -b "$RELEASE" \
    -D FIRMWARE_VER="${git_ver}-unixnu" \
    "${extra_defs[@]}" \
    --pcd gRockchipTokenSpaceGuid.PcdFitImageFlashAddress=0x100000

fv_dir="$ws/Build/UniXNULubanCat4/${RELEASE}_${TOOLCHAIN}/FV"
[[ -f "$fv_dir/BL33_AP_UEFI.Fv" ]] || { echo "缺少 BL33_AP_UEFI.Fv: $fv_dir" >&2; exit 1; }
fv_size=$(stat -c%s "$fv_dir/BL33_AP_UEFI.Fv")
echo "BL33_AP_UEFI.Fv bytes: $fv_size"
(( fv_size == 5 * 1024 * 1024 )) || { echo "FV 大小非 5 MiB: $fv_size" >&2; exit 1; }

cp "$fv_dir/BL33_AP_UEFI.Fv" "$outdir/BL33_AP_UEFI-lubancat4-${MODE}.Fv"
for m in UniXNU UniXNUDxe DarwinBoot UniXNUBootWdtDxe UniXNUMemMapDxe; do
    found=$(find "$ws/Build/UniXNULubanCat4/${RELEASE}_${TOOLCHAIN}" -name "${m}.efi" | head -n 1 || true)
    [[ -n "$found" ]] || { echo "缺少关键 EFI 模块: ${m}.efi" >&2; exit 1; }
    cp "$found" "$outdir/${m}.efi"
done

# 确认启动器版确实没有编入 NorFlashDxe
if [[ "$MODE" == "launcher" ]]; then
    if find "$ws/Build/UniXNULubanCat4/${RELEASE}_${TOOLCHAIN}" -name 'NorFlashDxe.efi' | grep -q .; then
        echo "错误: launcher 模式不应编入 NorFlashDxe.efi" >&2
        exit 1
    fi
    echo "PASS launcher 模式已剔除 NorFlashDxe.efi（不会访问板载 SPI NOR）"

    echo "=== 封装 ARM64 Linux Image 启动器 uefi-launcher.img (WDT=${LAUNCHER_WDT}) ==="
    entry="$(python3 "$OPI5_DIR/tools/stub/fv-entry.py" "$outdir/BL33_AP_UEFI-lubancat4-launcher.Fv" --verbose)"
    stub_work="$(mktemp -d "$outdir/stub-XXXXXX")"
    trap 'rm -rf "$stub_work"' EXIT
    cp "$outdir/BL33_AP_UEFI-lubancat4-launcher.Fv" "$stub_work/fv.bin"
    (
        cd "$stub_work"
        clang --target=aarch64-none-elf \
            -O2 -ffreestanding -nostdlib -fno-pic -fno-stack-protector \
            -mgeneral-regs-only -mstrict-align -Wall -Wextra \
            -DLAUNCHER_WDT="$LAUNCHER_WDT" -DFV_ENTRY_OFFSET="$entry" \
            -c "$OPI5_DIR/tools/stub/launcher.S" -o launcher.o
        clang --target=aarch64-none-elf -nostdlib -fuse-ld=lld \
            -T "$OPI5_DIR/tools/stub/launcher.ld" -Wl,--build-id=none -Wl,-N \
            -o launcher.elf launcher.o
        aarch64-linux-gnu-objcopy -O binary launcher.elf "$outdir/uefi-launcher.img"
    )
    python3 "$OPI5_DIR/tools/board/make-bootscr.py" "$OPI5_DIR/tools/board/boot.cmd" "$outdir/boot.scr" --name "Catintosh LBC4" --table-end 0xffffffff
    python3 "$OPI5_DIR/tools/board/make-bootscr.py" "$OPI5_DIR/tools/board/boot.cmd" "$outdir/boot-std.scr" --name "Catintosh LBC4" --table-end 0

    echo "=== 校验 uefi-launcher.img 头部与 FV 结构 ==="
    VolInfo "$outdir/BL33_AP_UEFI-lubancat4-launcher.Fv" > "$outdir/volinfo.txt" 2>&1 || true
    grep -q 'Signature:.*_FVH' "$outdir/volinfo.txt" || { echo "VolInfo 未检测到 _FVH 签名" >&2; exit 1; }
    grep -q 'Total Volume Size:.*0x00500000' "$outdir/volinfo.txt" || { echo "VolInfo 卷大小异常" >&2; exit 1; }
    python3 - "$outdir" "$ws/Build/UniXNULubanCat4/${RELEASE}_${TOOLCHAIN}" <<'PY'
from pathlib import Path
from struct import unpack_from
import sys

outdir = Path(sys.argv[1])
build_dir = Path(sys.argv[2])
img = (outdir / "uefi-launcher.img").read_bytes()
magic = img[0x38:0x3c]
text_offset, image_size, flags = unpack_from("<QQQ", img, 0x08)
assert magic == b"ARM\x64", f"bad Image magic: {magic!r}"
assert text_offset == 0x0a000000, f"unexpected text_offset: {hex(text_offset)}"
assert len(img) >= 0x502000 + 64, f"image too small: {len(img)}"
assert img[0x2000 + 0x28:0x2000 + 0x2c] == b"_FVH", "embedded FV missing _FVH"
print(f"PASS uefi-launcher.img bytes={len(img)} text_offset={hex(text_offset)} image_size={hex(image_size)} flags={hex(flags)}")

efis = sorted(build_dir.rglob("*.efi"))
bad = 0
for p in efis:
    b = p.read_bytes()
    if len(b) < 0x80 or b[:2] != b"MZ":
        bad += 1; continue
    off, = unpack_from("<I", b, 0x3c)
    if b[off:off+4] != b"PE\0\0" or unpack_from("<H", b, off+4)[0] != 0xaa64 or unpack_from("<H", b, off+24)[0] != 0x20b:
        bad += 1
assert efis and bad == 0, f"EFI check failed: {bad}/{len(efis)}"
print(f"PASS PE32+ AArch64 EFI modules: {len(efis)}/{len(efis)}")
PY

    (
        cd "$outdir"
        sha256sum BL33_AP_UEFI-lubancat4-launcher.Fv uefi-launcher.img boot.scr boot-std.scr \
            UniXNU.efi UniXNUDxe.efi DarwinBoot.efi UniXNUBootWdtDxe.efi UniXNUMemMapDxe.efi > SHA256SUMS.txt
        cat SHA256SUMS.txt
    )
    echo "PASS UniXNULubanCat4 launcher ($RELEASE / $TOOLCHAIN / WDT=$LAUNCHER_WDT)"
fi
