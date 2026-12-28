#!/usr/bin/env bash
# 无 sudo 在项目隔离目录内检查/拉取/构建 LemonFan-maker/edk2-rk3588-lubancat4。
# 严格限定并发 -j6、禁用 CUDA、所有依赖与输出均留在 $CAT_ROOT 下。
# 绝不调用 _distclean (git clean -xdf)，绝不写盘或操作开发板。
set -euo pipefail
umask 077

CAT_ROOT="${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}"
LBC_DIR="${LBC_EDK2_DIR:-$CAT_ROOT/third_party/edk2-rk3588-lubancat4}"
LOCAL_TC="$CAT_ROOT/toolchain/local"
EXTRA_TC="$CAT_ROOT/toolchain/local-extra"
OUT_BASE="${EDK2_OUT:-$CAT_ROOT/build/edk2-lubancat4}"
RELEASE="DEBUG"
TOOLCHAIN="GCC"
JOBS="${EDK2_JOBS:-6}"
MODE="--check"

# 与 edk2-rk3588-lubancat4 @ 189a9d32a2e29d39d939eaa5d3ebc01200ca7453 锁定的 gitlink 对齐
LBC_EXPECTED_HEAD="189a9d32a2e29d39d939eaa5d3ebc01200ca7453"
EDK2_SHA="fbe0805b2091393406952e84724188f8c1941837"
EDK2_PLATFORMS_SHA="b1be341ee6f9ffde833779cf129660e510b8eb61"
EDK2_NON_OSI_SHA="ea2040c2d4e2200557e87b9f9fbd4f8fb7a2b6e8"
RKBIN_SHA="7c35e21a8529b3758d1f051d1a5dc62aae934b2b"

while (( $# )); do
    case "$1" in
        --check|--fetch-tarballs|--fetch-rkbin|--build) MODE="$1"; shift ;;
        --release) RELEASE="${2^^}"; shift 2 ;;
        --toolchain) TOOLCHAIN="${2^^}"; shift 2 ;;
        --jobs) JOBS="$2"; shift 2 ;;
        -h|--help)
            cat <<'EOF'
用法: build-edk2-lubancat4.sh [--check|--fetch-rkbin|--fetch-tarballs|--build] [--release DEBUG|RELEASE] [--toolchain GCC] [--jobs N]
说明:
  --check           离线核查仓库提交、子模块完整性、工具链与项目内依赖（默认）
  --fetch-rkbin     仅按锁定提交下载 RK3588 启动所需的最小 rkbin 文件（ini + ddr/bl31/bl32）
  --fetch-tarballs  从 codeload.github.com 下载 edk2 / edk2-platforms / edk2-non-osi 锁定快照
  --build           无 sudo 编译 BaseTools、LubanCat4.dsc 并打包/校验 FIT 与 8MB 固件镜像
EOF
            exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 2 ;;
    esac
done

if [[ "$RELEASE" != "DEBUG" && "$RELEASE" != "RELEASE" ]]; then
    echo "非法 --release 值: $RELEASE" >&2; exit 2
fi
if ! [[ "$JOBS" =~ ^[1-8]$ ]]; then
    echo "并发数须在 1..8 范围内（当前约定默认 6，最大 8）: $JOBS" >&2; exit 2
fi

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

check_host() {
    echo "=== 宿主与项目内依赖检查 ==="
    [[ -d "$LBC_DIR/.git" ]] || { echo "缺少仓库: $LBC_DIR" >&2; return 1; }
    local head
    head=$(git -C "$LBC_DIR" rev-parse HEAD)
    echo "LBC4_HEAD=$head"
    [[ "$head" == "$LBC_EXPECTED_HEAD" ]] || echo "WARN: HEAD 与基线 $LBC_EXPECTED_HEAD 不同"
    for tool in gcc g++ make python3 git curl tar dtc fdtget iasl nasm aarch64-linux-gnu-gcc aarch64-linux-gnu-ld; do
        if command -v "$tool" >/dev/null 2>&1; then
            printf "  OK tool %-24s %s\n" "$tool" "$(command -v "$tool")"
        else
            printf "  MISSING tool %-24s\n" "$tool"
            return 1
        fi
    done
    if [[ -f "$EXTRA_TC/usr/include/uuid/uuid.h" && ( -e "$EXTRA_TC/usr/lib/x86_64-linux-gnu/libuuid.so" || ( -L "$EXTRA_TC/usr/lib/x86_64-linux-gnu/libuuid.so" && -e "/usr/lib/x86_64-linux-gnu/libuuid.so.1" ) ) ]]; then
        echo "  OK header/lib uuid-dev ($EXTRA_TC + /usr/lib/x86_64-linux-gnu/libuuid.so.1)"
    else
        echo "  MISSING uuid-dev under $EXTRA_TC" >&2
        return 1
    fi
    python3 -c "import elftools; print('  OK python elftools', elftools.__version__)" || return 1
    local bytes
    bytes=$(du -sb "$CAT_ROOT" | cut -f1)
    echo "  project bytes (apparent): $bytes"
    (( bytes < 100000000000 )) || { echo "超出 100 GB 项目预算" >&2; return 1; }
}

check_submodules() {
    echo "=== 子模块就绪检查 ==="
    local ok=0
    for item in \
        "edk2/MdePkg/MdePkg.dec" \
        "edk2/MdePkg/Library/BaseFdtLib/libfdt/libfdt/fdt.c" \
        "edk2-platforms/Readme.md" \
        "edk2-non-osi/Readme.md" \
        "misc/rkbin/RKBOOT/RK3588MINIALL.ini" \
        "misc/rkbin/RKTRUST/RK3588TRUST.ini"
    do
        if [[ -f "$LBC_DIR/$item" ]]; then
            echo "  OK $item"
        else
            echo "  MISSING $item"
            ok=1
        fi
    done
    return "$ok"
}

fetch_rkbin() {
    local base="https://raw.githubusercontent.com/rockchip-linux/rkbin/${RKBIN_SHA}"
    mkdir -p "$LBC_DIR/misc/rkbin/RKBOOT" "$LBC_DIR/misc/rkbin/RKTRUST"
    for ini in RKBOOT/RK3588MINIALL.ini RKTRUST/RK3588TRUST.ini; do
        curl -fsSL --retry 3 --retry-delay 2 "$base/$ini" -o "$LBC_DIR/misc/rkbin/$ini"
    done
    local rel
    while read -r rel; do
        [[ -n "$rel" ]] || continue
        mkdir -p "$LBC_DIR/misc/rkbin/$(dirname "$rel")"
        if [[ ! -s "$LBC_DIR/misc/rkbin/$rel" ]]; then
            echo "下载 rkbin/$rel"
            curl -fsSL --retry 3 --retry-delay 2 "$base/$rel" -o "$LBC_DIR/misc/rkbin/$rel"
        fi
    done < <(
        {
            grep -E '^(FlashData|FlashBoot)=' "$LBC_DIR/misc/rkbin/RKBOOT/RK3588MINIALL.ini" | cut -d= -f2-
            grep -E '^PATH=.*_bl3[12]_' "$LBC_DIR/misc/rkbin/RKTRUST/RK3588TRUST.ini" | cut -d= -f2-
        } | tr -d '\r' | sort -u
    )
    echo "PASS fetch_rkbin ($RKBIN_SHA)"
}

fetch_tarball_into() {
    local name="$1" repo="$2" sha="$3" dest="$4"
    local cache="$CAT_ROOT/incoming/edk2-tarballs"
    mkdir -p "$cache"
    local tgz="$cache/${name}-${sha}.tar.gz"
    if [[ -f "$dest/.catintosh-sha" && "$(cat "$dest/.catintosh-sha")" == "$sha" ]]; then
        echo "  already staged: $name @ $sha"
        return 0
    fi
    echo "下载 ${name} (${repo} @ ${sha}) ..."
    curl -fL --retry 5 --retry-delay 3 -C - "https://codeload.github.com/${repo}/tar.gz/${sha}" -o "$tgz"
    local tmp
    tmp=$(mktemp -d "$cache/.extract-XXXXXXXX")
    tar -xzf "$tgz" -C "$tmp" --strip-components=1
    printf '%s\n' "$sha" > "$tmp/.catintosh-sha"
    if [[ -d "$dest" && ! -f "$dest/.catintosh-sha" ]]; then
        mv "$dest" "$cache/${name}.prev-$(date +%Y%m%d%H%M%S)"
    elif [[ -d "$dest" ]]; then
        rm -rf "$dest"
    fi
    mkdir -p "$(dirname "$dest")"
    mv -Tn "$tmp" "$dest"
    sha256sum "$tgz"
}

fetch_tarballs() {
    fetch_tarball_into "edk2"           "tianocore/edk2"           "$EDK2_SHA"           "$LBC_DIR/edk2"
    fetch_tarball_into "edk2-platforms" "tianocore/edk2-platforms" "$EDK2_PLATFORMS_SHA" "$LBC_DIR/edk2-platforms"
    fetch_tarball_into "edk2-non-osi"   "tianocore/edk2-non-osi"   "$EDK2_NON_OSI_SHA"   "$LBC_DIR/edk2-non-osi"
    echo "提示: edk2 内层子模块（如 libfdt/openssl/brotli/softfloat/oniguruma）需视实际编译需求单独拉取。"
}

do_build() {
    check_host
    check_submodules || { echo "子模块不完整，停止编译。" >&2; exit 3; }

    local outdir="$OUT_BASE/${RELEASE}"
    local ws="$outdir/workspace"
    local wrap="$OUT_BASE/bin-wrappers"
    mkdir -p "$outdir" "$ws/Conf" "$wrap"
    for tool in gcc-ar gcc-nm gcc-ranlib cpp gcov; do
        if [[ ! -x "$LOCAL_TC/usr/bin/aarch64-linux-gnu-${tool}" && -x "$LOCAL_TC/usr/bin/aarch64-linux-gnu-${tool}-13" ]]; then
            ln -sf "$LOCAL_TC/usr/bin/aarch64-linux-gnu-${tool}-13" "$wrap/aarch64-linux-gnu-${tool}"
        fi
    done
    export PATH="$wrap:$PATH"

    export WORKSPACE="$ws"
    export GCC_AARCH64_PREFIX="$CROSS_COMPILE"
    export CLANG38_AARCH64_PREFIX="$CROSS_COMPILE"
    export PACKAGES_PATH="$LBC_DIR/edk2:$LBC_DIR/edk2-rockchip:$LBC_DIR/devicetree:$LBC_DIR/edk2-non-osi:$LBC_DIR/edk2-platforms:$LBC_DIR"

    echo "=== 编译 EDK2 BaseTools (-j${JOBS}, 无 sudo) ==="
    if [[ -L "$EXTRA_TC/usr/lib/x86_64-linux-gnu/libuuid.so" && ! -e "$EXTRA_TC/usr/lib/x86_64-linux-gnu/libuuid.so" && -e "/usr/lib/x86_64-linux-gnu/libuuid.so.1.3.0" ]]; then
        ln -sf /usr/lib/x86_64-linux-gnu/libuuid.so.1.3.0 "$EXTRA_TC/usr/lib/x86_64-linux-gnu/libuuid.so"
    fi
    export PYTHON_COMMAND="${PYTHON_COMMAND:-python3}"
    local optflags="-std=gnu17 -Wno-error=unused-but-set-variable -I$EXTRA_TC/usr/include"
    local ldflags="-L$EXTRA_TC/usr/lib/x86_64-linux-gnu -Wl,-rpath-link,$EXTRA_TC/usr/lib/x86_64-linux-gnu"
    make -C "$LBC_DIR/edk2/BaseTools/Source/C" -j"$JOBS" \
        EXTRA_OPTFLAGS="$optflags" \
        EXTRA_LDFLAGS="$ldflags" \
        LFLAGS="$ldflags"
    make -C "$LBC_DIR/edk2/BaseTools/Source/Python" -j"$JOBS"

    # edksetup.sh 使用非严格变量引用，暂时关闭 -u
    set +u
    # shellcheck disable=SC1091
    source "$LBC_DIR/edk2/edksetup.sh"
    set -u

    # 检测 tools_def.template 是否定义 GCC（新）或 GCC5（旧）
    local tc="$TOOLCHAIN"
    if [[ "$tc" == "GCC" ]] && ! grep -q '^DEFINE GCC_AARCH64_BIN' "$LBC_DIR/edk2/BaseTools/Conf/tools_def.template" 2>/dev/null; then
        if grep -q '^\*_GCC5_' "$LBC_DIR/edk2/BaseTools/Conf/tools_def.template" 2>/dev/null && ! grep -q '^\*_GCC_' "$LBC_DIR/edk2/BaseTools/Conf/tools_def.template" 2>/dev/null; then
            tc="GCC5"
            export GCC5_AARCH64_PREFIX="$CROSS_COMPILE"
        fi
    fi

    local git_ver
    git_ver="$(git -C "$LBC_DIR" describe --tags --always 2>/dev/null || git -C "$LBC_DIR" rev-parse --short HEAD)"
    echo "=== 编译 LubanCat4.dsc [$RELEASE / $tc / -n $JOBS] ==="
    # 清除 MAKEFLAGS，避免 -jN 渗入单模块 tbuild GNUmakefile 引发 .efi/.offset 并发竞争
    unset MAKEFLAGS
    build \
        -s \
        -n "$JOBS" \
        -a AARCH64 \
        -t "$tc" \
        -p "$LBC_DIR/edk2-rockchip/Platform/EmbedFire/LubanCat4/LubanCat4.dsc" \
        -b "$RELEASE" \
        -D FIRMWARE_VER="$git_ver" \
        -D NETWORK_ALLOW_HTTP_CONNECTIONS=TRUE \
        -D NETWORK_ISCSI_ENABLE=TRUE \
        -D INCLUDE_TFTP_COMMAND=TRUE \
        --pcd gRockchipTokenSpaceGuid.PcdFitImageFlashAddress=0x100000

    local fv_dir="$ws/Build/LubanCat4/${RELEASE}_${tc}/FV"
    [[ -f "$fv_dir/BL33_AP_UEFI.Fv" && -f "$fv_dir/NOR_FLASH_IMAGE.fd" ]] || {
        echo "缺少 FV/FD 产物: $fv_dir" >&2; exit 1;
    }

    echo "=== 打包 idblock.bin / FIT / 8MB NOR 镜像 ==="
    local mkimage="$LBC_DIR/misc/tools/x86_64/mkimage"
    local ddr_rel bl31_rel bl32_rel
    ddr_rel=$(grep '^FlashData=' "$LBC_DIR/misc/rkbin/RKBOOT/RK3588MINIALL.ini" | cut -d= -f2- | tr -d '\r')
    bl31_rel=$(grep '^PATH=.*_bl31_' "$LBC_DIR/misc/rkbin/RKTRUST/RK3588TRUST.ini" | cut -d= -f2- | tr -d '\r')
    bl32_rel=$(grep '^PATH=.*_bl32_' "$LBC_DIR/misc/rkbin/RKTRUST/RK3588TRUST.ini" | cut -d= -f2- | tr -d '\r')

    local pack="$outdir/pack"
    rm -rf "$pack"
    mkdir -p "$pack"
    "$mkimage" -n rk3588 -T rksd \
        -d "$LBC_DIR/misc/rkbin/$ddr_rel:$LBC_DIR/misc/rk3588_spl_v1.12.bin" \
        "$pack/idblock.bin"
    (
        cd "$pack"
        python3 "$LBC_DIR/misc/extractbl31.py" "$LBC_DIR/misc/rkbin/$bl31_rel"
        [[ -f bl31_0x000f0000.bin ]] || touch bl31_0x000f0000.bin
        cp "$LBC_DIR/misc/rkbin/$bl32_rel" bl32.bin
        cp "$LBC_DIR/misc/rk3588_spl.dtb" lbc-4.dtb
        cp "$fv_dir/BL33_AP_UEFI.Fv" BL33_AP_UEFI.Fv
        sed "s,@DEVICE@,lbc-4,g" "$LBC_DIR/misc/uefi_rk3588.its" > rk3588_lbc-4_EFI.its
        "$mkimage" -f rk3588_lbc-4_EFI.its -E lbc-4_EFI.itb
    )

    local itb_size
    itb_size=$(stat -c%s "$pack/lbc-4_EFI.itb")
    (( itb_size < 0x6C0000 )) || { echo "FIT 过大 ($itb_size >= 0x6C0000)，会侵占 NVRAM" >&2; exit 1; }
    [[ "$(fdtget "$pack/lbc-4_EFI.itb" /images/edk2 os)" == "U-Boot" ]]
    [[ "$(fdtget "$pack/lbc-4_EFI.itb" /images/optee os)" == "op-tee" ]]

    cp "$fv_dir/NOR_FLASH_IMAGE.fd" "$outdir/RK3588_NOR_FLASH.img"
    dd if="$LBC_DIR/misc/rk3588_spi_nor_gpt.img" of="$outdir/RK3588_NOR_FLASH.img" conv=notrunc status=none
    dd if="$pack/idblock.bin" of="$outdir/RK3588_NOR_FLASH.img" bs=1K seek=32 conv=notrunc status=none
    dd if="$pack/lbc-4_EFI.itb" of="$outdir/RK3588_NOR_FLASH.img" bs=1K seek=1024 conv=notrunc status=none
    cp "$fv_dir/BL33_AP_UEFI.Fv" "$outdir/BL33_AP_UEFI.Fv"
    cp "$fv_dir/NOR_FLASH_IMAGE.fd" "$outdir/NOR_FLASH_IMAGE.fd"
    cp "$pack/idblock.bin" "$outdir/idblock.bin"
    cp "$pack/lbc-4_EFI.itb" "$outdir/lbc-4_EFI.itb"

    (
        cd "$outdir"
        sha256sum RK3588_NOR_FLASH.img lbc-4_EFI.itb idblock.bin BL33_AP_UEFI.Fv NOR_FLASH_IMAGE.fd > SHA256SUMS.txt
        cat SHA256SUMS.txt
    )
    echo "PASS EDK2 LubanCat4 ($RELEASE / $tc)"
}

case "$MODE" in
    --check)
        check_host
        check_submodules || echo "提示: 子模块尚未齐备，可执行 --fetch-rkbin / --fetch-tarballs。"
        ;;
    --fetch-rkbin)
        fetch_rkbin
        ;;
    --fetch-tarballs)
        fetch_tarballs
        ;;
    --build)
        do_build
        ;;
esac
