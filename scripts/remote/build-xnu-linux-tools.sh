#!/usr/bin/env bash
# 在无 sudo 项目前缀下复现除定制 Clang/LLVM 之外的 UniXNU Linux 工具链构建与验证。
# 前提: $CAT_ROOT/toolchain/local 与 $CAT_ROOT/toolchain/local-extra 已按 manifests/ubuntu-noble*.sha256 就绪。
set -euo pipefail
umask 077

CAT_ROOT="${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}"
PREFIX="${UNIXNU_TOOLCHAIN:-$CAT_ROOT/toolchain/unixnu-linux}"
CACHE="$CAT_ROOT/incoming/xnu-tools"
WORK="$CAT_ROOT/build/xnu-tools"
CLT="$PREFIX/CommandLineTools/usr"
XCT="$PREFIX/XcodeDefault.xctoolchain/usr"
INCLUDE="$PREFIX/CommandLineTools/SDKs/MacOSX.sdk/usr/include"
EXTRA="$CAT_ROOT/toolchain/local-extra"
LOCAL_TC="$CAT_ROOT/toolchain/local"
UNIXNU_LINUX="$CAT_ROOT/third_party/UniXNU/scripts/linux"
DISPATCH_PREFIX="$CLT/libdispatch"
SYS_CLANG="$LOCAL_TC/usr/lib/llvm-18/bin/clang"
SYS_CXX="$LOCAL_TC/usr/lib/llvm-18/bin/clang++"
JOBS=6

export CUDA_VISIBLE_DEVICES=""
export MAKEFLAGS="-j${JOBS}"
export CMAKE_BUILD_PARALLEL_LEVEL="${JOBS}"
export OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 MKL_NUM_THREADS=4
export PATH="$PREFIX/bin:$CLT/bin:$XCT/bin:$LOCAL_TC/usr/lib/llvm-18/bin:$LOCAL_TC/usr/bin:$EXTRA/usr/bin:$EXTRA/bin:$HOME/.local/bin:$PATH"
export LD_LIBRARY_PATH="$LOCAL_TC/usr/lib/x86_64-linux-gnu:$EXTRA/usr/lib/x86_64-linux-gnu:$DISPATCH_PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export CPATH="$EXTRA/usr/include:$EXTRA/usr/include/x86_64-linux-gnu${CPATH:+:$CPATH}"
export LIBRARY_PATH="$EXTRA/usr/lib/x86_64-linux-gnu${LIBRARY_PATH:+:$LIBRARY_PATH}"

LZFSE_SHA="e634ca58b4821d9f3d560cdc6df5dec02ffc93fd"
IIG_SHA="ea6d147d668ca15d490da638012243fcd705f30d"
DISPATCH_REF="swift-6.4.0-RELEASE"
CCTOOLS_REF="1030.6.3-ld64-956.6"
BOOTSTRAP_TAG="bootstrap_cmds-138"

mkdir -p "$CACHE" "$WORK" "$PREFIX/bin" "$CLT/bin" "$CLT/libexec" "$CLT/lib" "$XCT/bin" "$INCLUDE"

ensure_tarball() {
    local dst="$1" url="$2"
    if [[ ! -s "$dst" ]]; then
        curl -fL --retry 3 --retry-delay 2 "$url" -o "$dst"
    fi
}

# 1. lzfse
if [[ ! -x "$PREFIX/bin/lzfse" ]]; then
    ensure_tarball "$CAT_ROOT/incoming/lzfse.tar.gz" "https://codeload.github.com/lzfse/lzfse/tar.gz/${LZFSE_SHA}"
    rm -rf "$WORK/lzfse" && mkdir -p "$WORK/lzfse"
    tar -xzf "$CAT_ROOT/incoming/lzfse.tar.gz" -C "$WORK/lzfse" --strip-components=1
    make -C "$WORK/lzfse" -j"$JOBS" install INSTALL_PREFIX="$PREFIX" CC=cc
fi

# 2. iig-port (DriverKit-440)
if [[ ! -x "$XCT/bin/iig" ]]; then
    ensure_tarball "$CAT_ROOT/incoming/iig-port.tar.gz" "https://codeload.github.com/Nyktis/iig-port/tar.gz/${IIG_SHA}"
    rm -rf "$WORK/iig-port" && mkdir -p "$WORK/iig-port"
    tar -xzf "$CAT_ROOT/incoming/iig-port.tar.gz" -C "$WORK/iig-port" --strip-components=1
    patch -d "$WORK/iig-port" -p1 --batch --forward -i "$UNIXNU_LINUX/iig-port-darwin-target.patch"
    RES_DIR=$("$SYS_CXX" -print-resource-dir)
    "$SYS_CXX" -I"$EXTRA/usr/lib/llvm-18/include" -L"$EXTRA/usr/lib/llvm-18/lib" -L/usr/lib/x86_64-linux-gnu \
        -std=c++17 -O2 -fno-rtti -fno-exceptions \
        -DUNIXNU_CLANG_RESOURCE_DIR="\"$RES_DIR\"" \
        "$WORK/iig-port/iig.cpp" \
        -Wl,-rpath,/usr/lib/x86_64-linux-gnu -l:libclang-18.so.18 -ldl -o "$XCT/bin/iig"
fi

# 3. swift-corelibs-libdispatch
if [[ ! -f "$DISPATCH_PREFIX/lib/libdispatch.so" ]]; then
    ensure_tarball "$CACHE/libdispatch.tar.gz" "https://codeload.github.com/swiftlang/swift-corelibs-libdispatch/tar.gz/refs/tags/${DISPATCH_REF}"
    rm -rf "$WORK/libdispatch" && mkdir -p "$WORK/libdispatch"
    tar -xzf "$CACHE/libdispatch.tar.gz" -C "$WORK/libdispatch" --strip-components=1
    CC="$SYS_CLANG" CXX="$SYS_CXX" cmake -G Ninja -S "$WORK/libdispatch" -B "$WORK/libdispatch/build" \
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS="-Wno-error=unused-but-set-global" \
        -DCMAKE_INSTALL_PREFIX="$DISPATCH_PREFIX" -DCMAKE_INSTALL_LIBDIR=lib
    ninja -C "$WORK/libdispatch/build" -j"$JOBS"
    ninja -C "$WORK/libdispatch/build" install
fi

# 4. cctools-port (ld64-956.6)
if [[ ! -x "$CLT/bin/ld" || ! -f "$CLT/lib/libmacho.a" || ! -f "$CLT/lib/libstuff.a" ]]; then
    ensure_tarball "$CACHE/cctools-port.tar.gz" "https://codeload.github.com/tpoechtrager/cctools-port/tar.gz/${CCTOOLS_REF}"
    rm -rf "$WORK/cctools-port" && mkdir -p "$WORK/cctools-port"
    tar -xzf "$CACHE/cctools-port.tar.gz" -C "$WORK/cctools-port" --strip-components=1
    (
        cd "$WORK/cctools-port/cctools"
        CC="$SYS_CLANG" CXX="$SYS_CXX" \
        CFLAGS="-O2 -I$EXTRA/usr/include -I$EXTRA/usr/include/x86_64-linux-gnu" \
        CXXFLAGS="-O2 -I$EXTRA/usr/include -I$EXTRA/usr/include/x86_64-linux-gnu" \
        LDFLAGS="-L$EXTRA/usr/lib/x86_64-linux-gnu -Wl,-rpath,$DISPATCH_PREFIX/lib -Wl,-rpath-link,/usr/lib/x86_64-linux-gnu" \
        ./configure --prefix="$CLT" --target=arm64-apple-darwin --program-prefix= \
            --disable-lto-support --with-libdispatch="$DISPATCH_PREFIX" --with-libblocksruntime="$DISPATCH_PREFIX"
        make -j"$JOBS" PROGRAM_PREFIX=
        make install PROGRAM_PREFIX=
        cp -a include/. "$INCLUDE/"
        cp -a libmacho/.libs/libmacho.a libstuff/.libs/libstuff.a "$CLT/lib/"
    )
fi

# 5. bootstrap_cmds (mig/migcom)
if [[ ! -x "$CLT/libexec/migcom" ]]; then
    ensure_tarball "$CACHE/bootstrap_cmds-138.tar.gz" "https://codeload.github.com/apple-oss-distributions/bootstrap_cmds/tar.gz/refs/tags/${BOOTSTRAP_TAG}"
    rm -rf "$WORK/bootstrap_cmds" && mkdir -p "$WORK/bootstrap_cmds"
    tar -xzf "$CACHE/bootstrap_cmds-138.tar.gz" -C "$WORK/bootstrap_cmds" --strip-components=1
    (
        cd "$WORK/bootstrap_cmds/migcom.tproj"
        bison -y -d parser.y
        flex -o lexxer.c lexxer.l
        "$SYS_CLANG" -Ulinux -DMIG_VERSION="\"${BOOTSTRAP_TAG}\"" -idirafter "$INCLUDE/foreign" \
            -o "$CLT/libexec/migcom" \
            error.c global.c header.c lexxer.c y.tab.c routine.c server.c statement.c string.c type.c user.c utils.c mig.c
        cp mig.sh "$CLT/bin/mig" && chmod 755 "$CLT/bin/mig"
    )
fi

# 6. UniXNU shims & xnu-host-cc（完全落在用户前缀下，不触碰 /usr/bin）
for n in clang clang++ cc install gm4; do
    cp "$UNIXNU_LINUX/$n" "$CLT/bin/$n" && chmod 755 "$CLT/bin/$n"
done
for n in xcrun plutil codesign; do
    cp "$UNIXNU_LINUX/$n" "$PREFIX/bin/$n" && chmod 755 "$PREFIX/bin/$n"
done
cat > "$INCLUDE/unixnu-host-prefix.h" <<'EOF'
#ifndef _UNIXNU_HOST_PREFIX_H_
#define _UNIXNU_HOST_PREFIX_H_
#include <bsd/unistd.h>
static inline const char *getprogname(void) {
    extern char *program_invocation_short_name;
    return program_invocation_short_name;
}
#endif
EOF
cat > "$INCLUDE/copyfile.h" <<'EOF'
#ifndef _UNIXNU_COPYFILE_H_
#define _UNIXNU_COPYFILE_H_
#include <unistd.h>
#include <errno.h>
#include <sys/types.h>
typedef void *copyfile_state_t;
#define COPYFILE_DATA (1 << 3)
#define COPYFILE_ALL COPYFILE_DATA
static inline int fcopyfile(int from_fd, int to_fd, copyfile_state_t state, unsigned int flags) {
    char buf[65536]; ssize_t n; (void)state; (void)flags;
    if (lseek(from_fd, 0, SEEK_SET) == (off_t)-1 && errno != ESPIPE) return -1;
    while ((n = read(from_fd, buf, sizeof(buf))) > 0) {
        ssize_t off = 0;
        while (off < n) { ssize_t w = write(to_fd, buf + off, (size_t)(n - off));
            if (w < 0) { if (errno == EINTR) continue; return -1; } off += w; }
    }
    return n < 0 ? -1 : 0;
}
#endif
EOF
cat > "$CLT/bin/xnu-host-cc" <<EOF
#!/bin/sh
link=1
for a in "\$@"; do case "\$a" in -c|-S|-E|-M|-MM) link=0 ;; esac; done
if [ "\$link" = 1 ]; then
    set -- "\$@" -L"$CLT/lib" -L"$EXTRA/usr/lib/x86_64-linux-gnu" -lmacho -lstuff -luuid -lbsd
fi
exec "$SYS_CLANG" --ld-path=/usr/bin/ld \\
    -I"$EXTRA/usr/include" -I"$EXTRA/usr/include/x86_64-linux-gnu" \\
    -include "$INCLUDE/unixnu-host-prefix.h" \\
    -idirafter "$INCLUDE" -idirafter "$INCLUDE/foreign" "\$@"
EOF
chmod 755 "$CLT/bin/xnu-host-cc"

echo "PASS non-LLVM UniXNU Linux tools ready under $PREFIX"
echo "NOTE: 定制 Clang (__builtin_xnu_type_*) 仍需单独编译 llvm-project @ 58c46bae21181fb4240cf964461bea738d96d50e。"
