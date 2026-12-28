#!/usr/bin/env bash
# 只读审计 UniXNU Linux XNU 构建工具链前置条件（无 sudo，不修改系统环境）。
set -euo pipefail

CAT_ROOT="${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}"
PREFIX="${UNIXNU_TOOLCHAIN:-$CAT_ROOT/toolchain/unixnu-linux}"
LOCAL_TC="$CAT_ROOT/toolchain/local"
EXTRA_TC="$CAT_ROOT/toolchain/local-extra"
export PATH="$PREFIX/bin:$PREFIX/CommandLineTools/usr/bin:$PREFIX/XcodeDefault.xctoolchain/usr/bin:$LOCAL_TC/usr/lib/llvm-18/bin:$LOCAL_TC/usr/bin:$EXTRA_TC/usr/lib/llvm-18/bin:$EXTRA_TC/usr/bin:$EXTRA_TC/bin:$HOME/.local/bin:$PATH"
export LD_LIBRARY_PATH="$LOCAL_TC/usr/lib/x86_64-linux-gnu:$EXTRA_TC/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

echo "=== UniXNU Linux 工具链前缀: $PREFIX ==="
echo "--- 1. 宿主基础工具 ---"
for t in git patch flex bison bzip2 cpio rsync curl wget tcsh unifdef cmake make ld ar mformat mcopy dtc fdtget fdtput pkg-config ninja python3 clang clang++ llvm-config rustc cargo; do
    if command -v "$t" >/dev/null 2>&1; then
        printf "  OK      %-14s %s\n" "$t" "$(command -v "$t")"
    else
        printf "  MISSING %-14s\n" "$t"
    fi
done

echo "--- 2. 开发头文件（系统 + 项目内 local-extra） ---"
for pair in \
    "uuid/uuid.h" \
    "bsd/unistd.h" \
    "openssl/ssl.h" \
    "zlib.h" \
    "clang-c/Index.h" \
    "llvm-c/Core.h"
do
    if [[ -f "/usr/include/$pair" || -f "/usr/include/x86_64-linux-gnu/$pair" || -f "$EXTRA_TC/usr/include/$pair" || -f "$EXTRA_TC/usr/include/x86_64-linux-gnu/$pair" || -f "$EXTRA_TC/usr/lib/llvm-18/include/$pair" ]]; then
        echo "  OK      $pair"
    else
        echo "  MISSING $pair"
    fi
done

echo "--- 3. UniXNU 目标工具（\$PREFIX） ---"
for rel in \
    "llvm/bin/clang" \
    "CommandLineTools/usr/bin/ld" \
    "CommandLineTools/usr/bin/libtool" \
    "CommandLineTools/usr/bin/lipo" \
    "CommandLineTools/usr/bin/mig" \
    "CommandLineTools/usr/libexec/migcom" \
    "CommandLineTools/usr/bin/xnu-host-cc" \
    "CommandLineTools/usr/lib/libmacho.a" \
    "CommandLineTools/usr/lib/libstuff.a" \
    "CommandLineTools/usr/libdispatch/lib/libdispatch.so" \
    "XcodeDefault.xctoolchain/usr/bin/iig" \
    "bin/lzfse" \
    "bin/xcrun" \
    "bin/plutil" \
    "bin/codesign"
do
    if [[ -e "$PREFIX/$rel" ]]; then
        echo "  OK      $rel"
    else
        echo "  MISSING $rel"
    fi
done

echo "--- 4. 定制 Clang 内建函数探测 ---"
if [[ -x "$PREFIX/llvm/bin/clang" ]]; then
    out=$("$PREFIX/llvm/bin/clang" -target arm64e-apple-macos26.0 -E - <<<'#if __has_builtin(__builtin_xnu_type_summary)
ok
#endif' 2>&1 || true)
    if grep -qx 'ok' <<< "$out"; then
        echo "  OK      __builtin_xnu_type_summary"
    else
        echo "  MISSING __builtin_xnu_type_summary"
    fi
else
    echo "  SKIP    custom clang not built"
fi

echo "--- 5. 资源余量 ---"
bytes=$(du -sb "$CAT_ROOT" | cut -f1)
printf "  project apparent bytes: %d / 100000000000\n" "$bytes"
df -h "$CAT_ROOT" | tail -n 1
