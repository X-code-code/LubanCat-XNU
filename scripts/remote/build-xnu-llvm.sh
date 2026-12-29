#!/usr/bin/env bash
# 无 sudo 在项目隔离前缀内构建 UniXNU 所需的定制 Clang（llvm-project + llvm-xnu-builtin-type.patch）。
# 严格遵循 cgroup v2 资源约束：-DLLVM_TARGETS_TO_BUILD=AArch64、默认 -j6、-DLLVM_PARALLEL_LINK_JOBS=1、禁用 CUDA。
# 仅读取预先校验好的源码 tarball（避免远端直连 GitHub 慢速），完成后默认删除中间构建树以节约预算。
set -euo pipefail
umask 077

CAT_ROOT="${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}"
PREFIX="${UNIXNU_TOOLCHAIN:-$CAT_ROOT/toolchain/unixnu-linux}"
LOCAL_TC="$CAT_ROOT/toolchain/local"
EXTRA_TC="$CAT_ROOT/toolchain/local-extra"
TARBALL="${LLVM_TARBALL:-$CAT_ROOT/incoming/llvm-project-58c46bae21181fb4240cf964461bea738d96d50e.tar.gz}"
EXPECTED_SHA256="${LLVM_TARBALL_SHA256:-}"
PATCH_FILE="${LLVM_PATCH:-$CAT_ROOT/third_party/UniXNU/scripts/linux/llvm-xnu-builtin-type.patch}"
WORK="${LLVM_WORK:-$CAT_ROOT/build/llvm-work}"
JOBS="${LLVM_JOBS:-6}"
KEEP_WORK=0
build_real=$(realpath -m "$CAT_ROOT/build")
work_real=$(realpath -m "$WORK")
if [[ "$work_real" != "$build_real/"* || "$work_real" == "$build_real" || -L "$WORK" ]]; then
    echo "LLVM_WORK must be a non-symlink path under $build_real: $WORK" >&2
    exit 2
fi
WORK="$work_real"

while (( $# )); do
    case "$1" in
        --tarball) TARBALL="$2"; shift 2 ;;
        --sha256) EXPECTED_SHA256="$2"; shift 2 ;;
        --jobs) JOBS="$2"; shift 2 ;;
        --keep-work) KEEP_WORK=1; shift ;;
        -h|--help)
            echo "用法: build-xnu-llvm.sh [--tarball FILE] [--sha256 HEX] [--jobs 1..8] [--keep-work]"
            exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 2 ;;
    esac
done

[[ "$JOBS" =~ ^[1-8]$ ]] || { echo "并发须在 1..8: $JOBS" >&2; exit 2; }
[[ -f "$TARBALL" ]] || { echo "缺少 LLVM 源码包: $TARBALL" >&2; exit 1; }
[[ -f "$PATCH_FILE" ]] || { echo "缺少补丁文件: $PATCH_FILE" >&2; exit 1; }

export CUDA_VISIBLE_DEVICES=""
export MAKEFLAGS="-j${JOBS}"
export CMAKE_BUILD_PARALLEL_LEVEL="${JOBS}"
export OMP_NUM_THREADS=4
export OPENBLAS_NUM_THREADS=4
export MKL_NUM_THREADS=4
export PATH="$LOCAL_TC/usr/lib/llvm-18/bin:$LOCAL_TC/usr/bin:$EXTRA_TC/usr/lib/llvm-18/bin:$EXTRA_TC/usr/bin:$HOME/.local/bin:$PATH"
export LD_LIBRARY_PATH="$LOCAL_TC/usr/lib/x86_64-linux-gnu:$EXTRA_TC/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

actual_sha=$(sha256sum "$TARBALL" | cut -d' ' -f1)
echo "LLVM tarball SHA-256: $actual_sha"
if [[ -n "$EXPECTED_SHA256" && "$actual_sha" != "$EXPECTED_SHA256" ]]; then
    echo "SHA-256 不匹配: expected $EXPECTED_SHA256" >&2
    exit 1
fi

HOST_CC="$(command -v clang)"
HOST_CXX="$(command -v clang++)"
echo "Host compiler: $HOST_CC / $HOST_CXX"
"$HOST_CC" --version | head -n 1

rm -rf "$WORK"
mkdir -p "$WORK/src" "$PREFIX/llvm"

echo "=== 解压 llvm-project ==="
tar -xzf "$TARBALL" -C "$WORK/src" --strip-components=1

echo "=== 应用 llvm-xnu-builtin-type.patch ==="
patch -p1 --binary --no-backup-if-mismatch -d "$WORK/src" < "$PATCH_FILE"

echo "=== 配置 CMake (Ninja, AArch64 only, Release+Assertions, PARALLEL_LINK_JOBS=1) ==="
cmake -G Ninja -S "$WORK/src/llvm" -B "$WORK/build" \
    -DLLVM_ENABLE_PROJECTS=clang \
    -DLLVM_TARGETS_TO_BUILD=AArch64 \
    -DCMAKE_BUILD_TYPE=Release \
    -DLLVM_ENABLE_ASSERTIONS=ON \
    -DLLVM_INCLUDE_TESTS=OFF \
    -DLLVM_INCLUDE_EXAMPLES=OFF \
    -DLLVM_INCLUDE_BENCHMARKS=OFF \
    -DCLANG_ENABLE_STATIC_ANALYZER=OFF \
    -DCLANG_ENABLE_ARCMT=OFF \
    -DLLVM_ENABLE_LLD=ON \
    -DLLVM_PARALLEL_LINK_JOBS=1 \
    -DCMAKE_C_COMPILER="$HOST_CC" \
    -DCMAKE_CXX_COMPILER="$HOST_CXX" \
    -DCMAKE_INSTALL_PREFIX="$PREFIX/llvm"

echo "=== 编译与安装 clang / clang-resource-headers (-j${JOBS}) ==="
ninja -C "$WORK/build" -j"$JOBS" install-clang install-clang-resource-headers

echo "=== 校验 __builtin_xnu_type_summary ==="
out=$("$PREFIX/llvm/bin/clang" -target arm64e-apple-macos26.0 -E - <<<'#if __has_builtin(__builtin_xnu_type_summary)
ok
#endif')
echo "$out" | grep -qx 'ok' || { echo "校验失败: 缺少 __builtin_xnu_type_summary" >&2; exit 1; }
"$PREFIX/llvm/bin/clang" --version | head -n 2
du -sh "$PREFIX/llvm"

if [[ "$KEEP_WORK" -eq 0 ]]; then
    echo "=== 清理临时构建树 $WORK ==="
    rm -rf "$WORK"
fi
echo "PASS custom clang installed to $PREFIX/llvm"
