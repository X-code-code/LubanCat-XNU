#!/usr/bin/env bash
# 无 sudo 构建独立候选版：UniXNULubanCat4Dsi0（启用野火 EBF410173V1RQ / H7001B40-V4 1024x600@60Hz DSI0）。
# 特性：
#   - 完全隔离于 $OUT_BASE（默认 build/edk2-unixnu-lubancat4-dsi0），不覆盖已验证 uefi-launcher.img。
#   - 不修改 third_party/ 或原 UniXNULubanCat4/。
#   - RK_NOR_FLASH_ENABLE=FALSE，断言未编入 NorFlashDxe.efi。
#   - 断言编入 DwMipiDsi2Lib.efi 与 AttachEmbedfireDsi0Panel，并校验 5 MiB FV / ARM64 Image / PE32+ 模块。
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
OUT_BASE="${UNIXNU_DSI0_EDK2_OUT:-$CAT_ROOT/build/edk2-unixnu-lubancat4-dsi0}"
RELEASE="DEBUG"
TOOLCHAIN="GCC"
JOBS="${EDK2_JOBS:-4}"
LAUNCHER_WDT="${LAUNCHER_WDT:-1}"

while (( $# )); do
    case "$1" in
        --release) RELEASE="${2^^}"; shift 2 ;;
        --toolchain) TOOLCHAIN="${2^^}"; shift 2 ;;
        --jobs) JOBS="$2"; shift 2 ;;
        --wdt) LAUNCHER_WDT="$2"; shift 2 ;;
        -h|--help)
            echo "用法: build-edk2-unixnu-lubancat4-dsi0.sh [--release DEBUG|RELEASE] [--toolchain GCC] [--jobs 1..8] [--wdt 0|1]"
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

PLATFORM_SRC="$REPO_ROOT/board/lubancat4/uefi/UniXNULubanCat4Dsi0"
for req in \
    "$PLATFORM_SRC/UniXNULubanCat4Dsi0.dsc" \
    "$PLATFORM_SRC/UniXNULubanCat4Dsi0.Modules.fdf.inc" \
    "$PLATFORM_SRC/EmbedfireDsi0Panel.c" \
    "$LBC_DIR/edk2/MdePkg/MdePkg.dec" \
    "$LBC_DIR/edk2-rockchip/Platform/EmbedFire/LubanCat4/Library/RockchipPlatformLib/RockchipPlatformLib.c" \
    "$LBC_DIR/edk2-rockchip/Platform/EmbedFire/LubanCat4/Library/RockchipPlatformLib/RockchipPlatformLib.inf" \
    "$OPI5_DIR/UniXNUOrangePi5/Library/UniXNUPlatformLib/UniXNUPlatformLib.inf" \
    "$OPI5_DIR/UniXNUOrangePi5/BootWdt/UniXNUBootWdtDxe.inf" \
    "$OPI5_DIR/UniXNUOrangePi5/MemMap/UniXNUMemMapDxe.inf" \
    "$OPI5_DIR/patches/lcd-gop-fallback-1080p.patch" \
    "$OPI5_DIR/tools/stub/launcher.S" \
    "$OPI5_DIR/tools/stub/launcher.ld" \
    "$OPI5_DIR/tools/stub/fv-entry.py" \
    "$UNIXNU_DIR/package/UniXNUPkg/UniXNUPkg.dec" \
    "$DARWINBOOT_DIR/DarwinBootPkg/Driver/DarwinBoot.inf"
do
    [[ -f "$req" ]] || { echo "缺少前置文件: $req" >&2; exit 1; }
done

outdir="$OUT_BASE/launcher-${RELEASE}"
ws="$outdir/workspace"
stage="$OUT_BASE/stage"
plat_stage="$stage/UniXNULubanCat4Dsi0"
overlay="$OUT_BASE/overlay"
wrap="$OUT_BASE/bin-wrappers"
rm -rf "$stage" "$overlay"
mkdir -p "$outdir" "$ws/Conf" "$plat_stage/Library/RockchipPlatformLib" "$overlay" "$wrap"

for tool in gcc-ar gcc-nm gcc-ranlib cpp gcov; do
    if [[ ! -x "$LOCAL_TC/usr/bin/aarch64-linux-gnu-${tool}" && -x "$LOCAL_TC/usr/bin/aarch64-linux-gnu-${tool}-13" ]]; then
        ln -sf "$LOCAL_TC/usr/bin/aarch64-linux-gnu-${tool}-13" "$wrap/aarch64-linux-gnu-${tool}"
    fi
done
export PATH="$wrap:$PATH"

# 1. 暂存 UniXNULubanCat4Dsi0 平台与增强 RockchipPlatformLib（不改动 third_party/）
cp "$PLATFORM_SRC/UniXNULubanCat4Dsi0.dsc" "$plat_stage/"
cp "$PLATFORM_SRC/UniXNULubanCat4Dsi0.Modules.fdf.inc" "$plat_stage/"
cp -rL "$OPI5_DIR/UniXNUOrangePi5/Library/UniXNUPlatformLib" "$plat_stage/Library/"
cp -rL "$OPI5_DIR/UniXNUOrangePi5/BootWdt" "$plat_stage/"
cp -rL "$OPI5_DIR/UniXNUOrangePi5/MemMap" "$plat_stage/"
cp "$LBC_DIR/edk2-rockchip/Platform/EmbedFire/LubanCat4/Library/RockchipPlatformLib/RockchipPlatformLib.c" "$plat_stage/Library/RockchipPlatformLib/"
cp "$LBC_DIR/edk2-rockchip/Platform/EmbedFire/LubanCat4/Library/RockchipPlatformLib/RockchipPlatformLib.inf" "$plat_stage/Library/RockchipPlatformLib/"
cp "$PLATFORM_SRC/EmbedfireDsi0Panel.c" "$plat_stage/Library/RockchipPlatformLib/"
ln -sfn "$LBC_DIR" "$stage/upstream"

# 在暂存 RockchipPlatformLib 中注入 EmbedfireDsi0Panel 注册（在 PwmFanIoSetup 之后）
python3 - "$plat_stage/Library/RockchipPlatformLib/RockchipPlatformLib.inf" "$plat_stage/Library/RockchipPlatformLib/RockchipPlatformLib.c" <<'PY'
from pathlib import Path
import sys

inf = Path(sys.argv[1])
itxt = inf.read_text()
assert "RockchipPlatformLib.c" in itxt
if "EmbedfireDsi0Panel.c" not in itxt:
    itxt = itxt.replace(
        "  RockchipPlatformLib.c",
        "  RockchipPlatformLib.c\n  EmbedfireDsi0Panel.c",
        1,
    )
if "gRockchipDsiPanelProtocolGuid" not in itxt:
    itxt = itxt.rstrip() + "\n\n[Protocols]\n  gRockchipDsiPanelProtocolGuid\n"
inf.write_text(itxt)

cfile = Path(sys.argv[2])
ctxt = cfile.read_text()
anchor = '  DEBUG ((DEBUG_INFO, "[PLATFORM] PlatformEarlyInit done\\n"));'
assert anchor in ctxt, "PlatformEarlyInit done anchor not found"
decl = "EFI_STATUS\nEFIAPI\nAttachEmbedfireDsi0Panel (\n  VOID\n  );\n\n"
if "AttachEmbedfireDsi0Panel" not in ctxt:
    ctxt = ctxt.replace(
        "VOID\nEFIAPI\nPlatformEarlyInit (",
        decl + "VOID\nEFIAPI\nPlatformEarlyInit (",
        1,
    )
    ctxt = ctxt.replace(
        anchor,
        "  AttachEmbedfireDsi0Panel ();\n\n" + anchor,
        1,
    )
cfile.write_text(ctxt)
PY

# 2. 应用 lcd-gop-fallback-1080p.patch 到树外 overlay（仅当无首选模式时才回落 1080p，不影响 DSI0 1024x600）
patch_file="$OPI5_DIR/patches/lcd-gop-fallback-1080p.patch"
sed -n 's#^+++ b/\(.*\)/[^/]*$#\1#p' "$patch_file" | sort -u | while read -r dir; do
    mkdir -p "$overlay/$dir"
    cp -rL "$LBC_DIR/edk2-rockchip/$dir/." "$overlay/$dir/"
done
patch -p1 --binary --no-backup-if-mismatch -d "$overlay" < "$patch_file"

# 2b. 适配 edk2 @ fbe0805b20（仅树外 overlay）
if ! grep -q 'gFdtTableGuid' "$LBC_DIR/edk2/MdePkg/MdePkg.dec" || ! grep -q 'FdtOverlayApply' "$LBC_DIR/edk2/MdePkg/Include/Library/FdtLib.h"; then
    mkdir -p "$overlay/UniXNUPkg/Library/UniXNULib"
    cp -rL "$UNIXNU_DIR/package/UniXNUPkg/Library/UniXNULib/." "$overlay/UniXNUPkg/Library/UniXNULib/"
    python3 - "$overlay/UniXNUPkg/Library/UniXNULib/UniXNULib.inf" "$overlay/UniXNUPkg/Library/UniXNULib/Inject.c" <<'PY'
from pathlib import Path
import sys

inf = Path(sys.argv[1])
txt = inf.read_text()
needle = "  MdePkg/MdePkg.dec\n"
assert needle in txt
if "EmbeddedPkg/EmbeddedPkg.dec" not in txt:
    inf.write_text(txt.replace(needle, needle + "  EmbeddedPkg/EmbeddedPkg.dec\n", 1))

inj = Path(sys.argv[2])
itxt = inj.read_text()
inc = "#include <Library/FdtLib.h>\n"
assert inc in itxt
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
assert inc in txt
shim = """#include <Library/FdtLib.h>
/* Compat shim for edk2 @ fbe0805b20 (libfdt symbol already linked in BaseFdtLib). */
extern const void *fdt_getprop (const void *fdt, int nodeoffset, const char *name, int *lenp);
static inline const void *FdtGetProp (const void *Fdt, int NodeOffset, const char *Name, int *Length) { return fdt_getprop (Fdt, NodeOffset, Name, Length); }
"""
if "/* Compat shim for edk2" not in txt:
    p.write_text(txt.replace(inc, shim, 1))
PY
fi

export WORKSPACE="$ws"
export GCC_AARCH64_PREFIX="$CROSS_COMPILE"
export CLANG38_AARCH64_PREFIX="$CROSS_COMPILE"
export PACKAGES_PATH="$overlay:$stage:$UNIXNU_DIR/package:$DARWINBOOT_DIR:$LBC_DIR/edk2:$LBC_DIR/edk2-rockchip:$LBC_DIR/devicetree:$LBC_DIR/edk2-non-osi:$LBC_DIR/edk2-platforms:$LBC_DIR"

if [[ ! -x "$LBC_DIR/edk2/BaseTools/Source/C/bin/GenFw" ]]; then
    echo "缺少已编译的 BaseTools GenFw，请先运行 build-edk2-unixnu-lubancat4.sh" >&2
    exit 1
fi

set +u
# shellcheck disable=SC1091
source "$LBC_DIR/edk2/edksetup.sh"
set -u

git_ver="$(git -C "$LBC_DIR" describe --tags --always 2>/dev/null || git -C "$LBC_DIR" rev-parse --short HEAD)"
echo "=== 编译 UniXNULubanCat4Dsi0.dsc [launcher / $RELEASE / $TOOLCHAIN / -n $JOBS] ==="
unset MAKEFLAGS
build \
    -s \
    -n "$JOBS" \
    -a AARCH64 \
    -t "$TOOLCHAIN" \
    -p "$plat_stage/UniXNULubanCat4Dsi0.dsc" \
    -b "$RELEASE" \
    -D FIRMWARE_VER="${git_ver}-unixnu-dsi0" \
    -D RK_NOR_FLASH_ENABLE=FALSE \
    --pcd gRockchipTokenSpaceGuid.PcdFitImageFlashAddress=0x100000

fv_dir="$ws/Build/UniXNULubanCat4Dsi0/${RELEASE}_${TOOLCHAIN}/FV"
[[ -f "$fv_dir/BL33_AP_UEFI.Fv" ]] || { echo "缺少 BL33_AP_UEFI.Fv: $fv_dir" >&2; exit 1; }
fv_size=$(stat -c%s "$fv_dir/BL33_AP_UEFI.Fv")
(( fv_size == 5 * 1024 * 1024 )) || { echo "FV 大小非 5 MiB: $fv_size" >&2; exit 1; }

cp "$fv_dir/BL33_AP_UEFI.Fv" "$outdir/BL33_AP_UEFI-lubancat4-launcher-dsi0.Fv"
build_dir="$ws/Build/UniXNULubanCat4Dsi0/${RELEASE}_${TOOLCHAIN}"
for m in UniXNU UniXNUDxe DarwinBoot UniXNUBootWdtDxe UniXNUMemMapDxe DwMipiDsi2Lib RK3588Dxe LcdGraphicsOutputDxe Vop2Dxe; do
    found=$(find "$build_dir" -name "${m}.efi" | head -n 1 || true)
    [[ -n "$found" ]] || { echo "缺少关键 EFI 模块: ${m}.efi" >&2; exit 1; }
    cp "$found" "$outdir/${m}.efi"
done

if find "$build_dir" -name 'NorFlashDxe.efi' | grep -q .; then
    echo "错误: launcher-dsi0 模式不应编入 NorFlashDxe.efi" >&2
    exit 1
fi
echo "PASS launcher-dsi0 已剔除 NorFlashDxe.efi 且编入 DwMipiDsi2Lib.efi"

# 核实 EmbedfireDsi0Panel 标记与精确 43 B panel-init-sequence 已编入 RK3588Dxe.efi
python3 - "$outdir/RK3588Dxe.efi" <<'PY'
from pathlib import Path
import sys

blob = Path(sys.argv[1]).read_bytes()
seq = bytes.fromhex('15000280ac15000281b815000282091500028378150002847f15000285bb150002867005c8011105c80129')
assert b'EBF410173V1RQ' in blob, "RK3588Dxe.efi missing EBF410173V1RQ marker"
assert seq in blob, "RK3588Dxe.efi missing exact 43 B panel-init-sequence"
print("PASS RK3588Dxe.efi contains EBF410173V1RQ marker and exact 43 B panel-init-sequence")
PY

echo "=== 封装 ARM64 Linux Image 启动器 uefi-launcher-dsi0.img (WDT=${LAUNCHER_WDT}) ==="
entry="$(python3 "$OPI5_DIR/tools/stub/fv-entry.py" "$outdir/BL33_AP_UEFI-lubancat4-launcher-dsi0.Fv" --verbose)"
stub_work="$(mktemp -d "$outdir/stub-XXXXXX")"
trap 'rm -rf "$stub_work"' EXIT
cp "$outdir/BL33_AP_UEFI-lubancat4-launcher-dsi0.Fv" "$stub_work/fv.bin"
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
    aarch64-linux-gnu-objcopy -O binary launcher.elf "$outdir/uefi-launcher-dsi0.img"
)

echo "=== 校验 uefi-launcher-dsi0.img 头部、FV 与 PE32+ ==="
VolInfo "$outdir/BL33_AP_UEFI-lubancat4-launcher-dsi0.Fv" > "$outdir/volinfo.txt" 2>&1 || true
grep -q 'Signature:.*_FVH' "$outdir/volinfo.txt" || { echo "VolInfo 未检测到 _FVH 签名" >&2; exit 1; }
grep -q 'Total Volume Size:.*0x00500000' "$outdir/volinfo.txt" || { echo "VolInfo 卷大小异常" >&2; exit 1; }

python3 - "$outdir" "$build_dir" <<'PY'
from pathlib import Path
from struct import unpack_from
import sys

outdir = Path(sys.argv[1])
build_dir = Path(sys.argv[2])
img = (outdir / "uefi-launcher-dsi0.img").read_bytes()
magic = img[0x38:0x3c]
text_offset, image_size, flags = unpack_from("<QQQ", img, 0x08)
assert magic == b"ARM\x64", f"bad Image magic: {magic!r}"
assert text_offset == 0x0a000000, f"unexpected text_offset: {hex(text_offset)}"
assert len(img) >= 0x502000 + 64, f"image too small: {len(img)}"
assert img[0x2000 + 0x28:0x2000 + 0x2c] == b"_FVH", "embedded FV missing _FVH"
print(f"PASS uefi-launcher-dsi0.img bytes={len(img)} text_offset={hex(text_offset)} image_size={hex(image_size)} flags={hex(flags)}")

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
    sha256sum BL33_AP_UEFI-lubancat4-launcher-dsi0.Fv uefi-launcher-dsi0.img \
        UniXNU.efi UniXNUDxe.efi DarwinBoot.efi UniXNUBootWdtDxe.efi UniXNUMemMapDxe.efi \
        DwMipiDsi2Lib.efi RK3588Dxe.efi LcdGraphicsOutputDxe.efi Vop2Dxe.efi > SHA256SUMS.txt
    cat SHA256SUMS.txt
)
echo "PASS UniXNULubanCat4Dsi0 launcher ($RELEASE / $TOOLCHAIN / WDT=$LAUNCHER_WDT)"
