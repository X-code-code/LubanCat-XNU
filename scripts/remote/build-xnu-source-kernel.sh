#!/usr/bin/env bash
# 第 9 轮独立 source 模式 XNU 内核的可复现构建驱动。
# 只操作指定的 tracked 构建树/输出；不联网、不使用 sudo、不修改 third_party/manifests。
set -euo pipefail

usage() {
  cat <<'EOF'
用法: build-xnu-source-kernel.sh --tree PATH [--logs DIR] [--clean] [--jobs N]

  --tree PATH   已准备的独立构建树（含 .cache/xnu-work、refer/*、drivers/*）
  --logs DIR    日志目录（默认 <tree>/../logs/build-source）
  --clean       先删除 <tree>/build、<tree>/.cache/fakeroot 与两个 -*work 克隆后从空 staging 重建
  --jobs N      并发数，默认 6，最大 8
EOF
}

die() { echo "build-xnu-source-kernel.sh: $*" >&2; exit 1; }
log() { printf '[r9-build] %s\n' "$*" >&2; }

TREE=""
LOGS=""
CLEAN=0
JOBS="${JOBS:-6}"
while [ $# -gt 0 ]; do
  case "$1" in
    --tree) [ $# -ge 2 ] || die '--tree requires a path'; TREE=$2; shift 2 ;;
    --logs) [ $# -ge 2 ] || die '--logs requires a path'; LOGS=$2; shift 2 ;;
    --clean) CLEAN=1; shift ;;
    --jobs) [ $# -ge 2 ] || die '--jobs requires a number'; JOBS=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done
[ -n "$TREE" ] || { usage >&2; exit 2; }
case "$JOBS" in ''|*[!0-9]*) die '--jobs must be a positive integer' ;; esac
[ "$JOBS" -ge 1 ] && [ "$JOBS" -le 8 ] || die '--jobs must be between 1 and 8'
[ -d "$TREE" ] || die "tree not found: $TREE"
TREE=$(cd "$TREE" && pwd)
[ -x "$TREE/scripts/build-xnu-4k-baseline.sh" ] || die "missing build script under $TREE"
[ -d "$TREE/.cache/xnu-work/.git" ] || die "missing patched XNU work tree under $TREE"
[ -z "$LOGS" ] && LOGS="$TREE/../logs/build-source"
LOGS=$(mkdir -p "$LOGS" && cd "$LOGS" && pwd)
mkdir -p "$LOGS/archives"

CAT_ROOT=${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}
export CAT_ROOT R9_ROOT TREE
export PATH="$CAT_ROOT/toolchain/local-extra/bin:$CAT_ROOT/toolchain/local-extra/usr/bin:$CAT_ROOT/toolchain/local/usr/bin:$CAT_ROOT/toolchain/unixnu-linux/CommandLineTools/usr/bin:$CAT_ROOT/toolchain/unixnu-linux/bin:$PATH"
export LD_LIBRARY_PATH="$CAT_ROOT/toolchain/local/usr/lib/x86_64-linux-gnu:$CAT_ROOT/toolchain/local-extra/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export LC_ALL=C
export CLT_PREFIX="$CAT_ROOT/toolchain/unixnu-linux/CommandLineTools/usr"
export XCTOOLCHAIN_PREFIX="$CAT_ROOT/toolchain/unixnu-linux/XcodeDefault.xctoolchain/usr"
export XNU_TOOLCHAIN_BIN="$CLT_PREFIX/bin $XCTOOLCHAIN_PREFIX/bin"
export UNIXNU_SDKROOT="$TREE/.cache/fakeroot"
export UNIXNU_SDK_VERSION=17.0
export UNIXNU_PLATFORM_PATH="$TREE/.cache/fakeroot/Platforms/iPhoneOS.platform"
export CROSS_CLANG="$CAT_ROOT/toolchain/unixnu-linux/llvm/bin/clang"
export DARWIN_TRIPLE=arm64-apple-ios17.0
export CROSS_EXTRA_FLAGS='-mllvm -disable-atexit-based-global-dtor-lowering'
export CCC_OVERRIDE_OPTIONS='# +-Wno-missing-designated-field-initializers +-Wno-unused-but-set-global'
export JOBS ZERO_AR_DATE=1

# P0 source-mode configuration (round 9).
export XNU_BUILD_ARCHIVES=1 XNU_SOURCE_CORECRYPTO14=1 XNU_SOURCE_PTHREAD=1
export XNU_ARM_DT_PLATFORM=1 XNU_ARMCPU=1 XNU_NATIVE_AES=0
export XNU_NATIVE_ARCH_TIMER=1 XNU_NATIVE_PAN=1 XNU_TRUST_CACHE_RUNTIME=1
export XNU_SOURCE_MOCKFS=1 XNU_NATIVE_CS_HASH_CACHE=1 XNU_CRYPTO_BOOTSTRAP=source
export XNU_DT_PANIC_REGION=0 XNU_ARM64_16K_PAGES=0 XNU_ARMVIRT_PLATFORM=0
export XNU_NATIVE_UFS=0 XNU_NATIVE_VIRTIO_BLOCK=0 XNU_NATIVE_RAM_BLOCK=0
export XNU_NATIVE_VIRTIO_CONSOLE=0 XNU_NATIVE_ADRENO=0
export XNU_NATIVE_MOBILE_DISPLAY=0 XNU_NATIVE_LEGACY_DISPLAY=0 XNU_BOOT_PROGRESS=0
export XNU_EXTRA_LD_ARCHIVES="-Wl,-force_load,$TREE/build/link-stubs/libLinkStubs.a"
# Fixed version string inputs supported by xnu/config/newvers.pl (builder is still whoami).
export KERNEL_BUILD_DATE='Tue Dec 29 00:00:00 UTC 2026'
export KERNEL_BUILD_OBJROOT='ios-obj/DEVELOPMENT_ARM64_BCM2837'
export UNIXNU_XNU_TAG=xnu-10063.141.1
export UNIXNU_XNU_COMMIT=d8b80295118ef25ac3a784134bcf95cd8e88109f
export UNIXNU_XNU_DARWIN=23.6.0 UNIXNU_XNU_VERSION=10063.141.1
export UNIXNU_LIBPLATFORM_TAG=libplatform-316.100.10
export UNIXNU_LIBDISPATCH_TAG=libdispatch-1477.100.9
export UNIXNU_AVAILABILITYVERSIONS_TAG=AvailabilityVersions-141.1
export UNIXNU_LIBPTHREAD_TAG=libpthread-519.120.4
export UNIXNU_LIBPTHREAD_COMMIT=c0e60fb5ecfc54cf379c261d3f9572cc22ded891
export UNIXNU_DRIVERKIT_TAG=xnu-10063.121.3 UNIXNU_TRUSTCACHE_TAG=xnu-8796.101.5
export UNIXNU_IOS_VERSION=17.0 UNIXNU_XNU_TARGET=ios UNIXNU_XNU_ARCH=arm64
export UNIXNU_PATCH_LIST="$TREE/xnu-patches.list"
export MAKEFLAGS="XCRUN=$CAT_ROOT/toolchain/unixnu-linux/bin/xcrun HOST_CODESIGN=$CAT_ROOT/toolchain/unixnu-linux/bin/codesign HOST_OS_VERSION=23.6.0 PLUTIL=$CAT_ROOT/toolchain/unixnu-linux/bin/plutil"

command -v bash >/dev/null || die 'bash missing'
[ -x "$CAT_ROOT/toolchain/unixnu-linux/llvm/bin/clang-24" ] || die 'custom clang-24 missing'
[ -x "$CAT_ROOT/toolchain/local-extra/bin/tcsh" ] || die 'tcsh missing (doconf shebang adapter)'
[ -x "$CAT_ROOT/toolchain/unixnu-linux/bin/xcrun" ] || die 'xcrun wrapper missing'
CLANG_SHA=$(sha256sum "$CAT_ROOT/toolchain/unixnu-linux/llvm/bin/clang-24" | awk '{print $1}')
[ "$CLANG_SHA" = '2e30548b485b3112f1be37eb1094b4c7b31db9d16e9c4a91e36d4050ff8bf942' ] \
  || die "unexpected clang-24 sha256: $CLANG_SHA"

git_head() { git -C "$1" rev-parse HEAD 2>/dev/null || die "cannot read git HEAD: $1"; }
check_head() {
  local path=$1 expected=$2 actual
  actual=$(git_head "$TREE/$path")
  [ "$actual" = "$expected" ] || die "$path HEAD $actual != expected $expected"
}
check_sha() {
  local path=$1 expected=$2 actual
  [ -f "$TREE/$path" ] || die "missing source file: $TREE/$path"
  actual=$(sha256sum "$TREE/$path" | awk '{print $1}')
  [ "$actual" = "$expected" ] || die "$path sha256 $actual != expected $expected"
}

log "verifying pinned source inputs"
check_head '.cache/xnu-work' d8b80295118ef25ac3a784134bcf95cd8e88109f
check_head 'refer/xnu' d8b80295118ef25ac3a784134bcf95cd8e88109f
check_head 'refer/libplatform' a00a4cc36da2110578bcf3b8eeeeb93dcc7f4e11
check_head 'refer/libdispatch' 30fe6a7d945340ce69cef121132f049e810089a5
check_head 'refer/AvailabilityVersions' 933f9360f1b70dfbda5548386a3d65e0358b4f7d
check_head 'refer/libpthread' c0e60fb5ecfc54cf379c261d3f9572cc22ded891
check_head 'refer/corecrypto-2023' 11fba65b12d8830630e248dfa8344caf8b065f26
[ "$(git -C "$TREE/refer/corecrypto-2023" rev-parse 'HEAD^{tree}')" = 28bd21a8cee656dfe58174fa549a7f522333c7d1 ] \
  || die 'corecrypto-2023 tree hash mismatch'
check_head 'drivers/ArmCpu' 93a5030c5d983d0ef90f0fca93879d6e36ad1ba8
check_head 'drivers/ArmDTPlatform' 8491e9868afb0571385a875a9c1a4cb3f0dadd18
check_head 'drivers/SoftwareAES' f0a748968973a1eb865d431e358cf1be902dbb11
check_sha 'drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp' 9a25c253658195c1dfe2c9fa0aa4481929ec84a0d96c39c7f1dde9f3ac55460a
[ -f "$TREE/xnu-patches.list" ] || die 'missing xnu-patches.list'
for repo in refer/xnu refer/libplatform refer/libdispatch refer/AvailabilityVersions refer/corecrypto-2023 refer/libpthread; do
  [ -z "$(git -C "$TREE/$repo" status --porcelain)" ] || die "reference checkout is dirty: $repo"
done
CACHE_DIR=""
[ -d "$TREE/cache" ] && CACHE_DIR="$TREE/cache"
[ -z "$CACHE_DIR" ] && [ -d "$TREE/../cache" ] && CACHE_DIR="$TREE/../cache"
if [ -n "$CACHE_DIR" ]; then
  check_cache() {
    local name=$1 expected=$2 actual
    [ -f "$CACHE_DIR/$name" ] || die "cached tarball missing: $CACHE_DIR/$name"
    actual=$(sha256sum "$CACHE_DIR/$name" | awk '{print $1}')
    [ "$actual" = "$expected" ] || die "cache/$name sha256 $actual != expected $expected"
  }
  check_cache 'ArmCpu-93a5030c5d983d0ef90f0fca93879d6e36ad1ba8.tar.gz' 67bb4a59a23c1b75701b9566dcebbaf926c075db9ce4e76c1a75f1b5f572d072
  check_cache 'AppleKeyStoreState-8c70daf814aafdf4a3d35e40dde0322655fd0a83.tar.gz' b4cf75089d84f9422f3dc676aba3bc6752f4dc867f36b8daa907f8c96e3e3fdb
  check_cache 'libpthread-c0e60fb5ecfc54cf379c261d3f9572cc22ded891.tar.gz' 9b64cb4abe7ba648112b3448bc1bc71070e07f0a29cdfc7a9148d8a636a02c17
fi

if [ "$CLEAN" = 1 ]; then
  log "cleaning build and generated SDK outputs under $TREE"
  for path in "$TREE/build" "$TREE/.cache/fakeroot" "$TREE/.cache/libpthread-work" "$TREE/.cache/libdispatch-work"; do
    case "$path" in "$TREE"/*) rm -rf -- "$path" ;; *) die "refusing to clean outside tree: $path" ;; esac
  done
fi

{
  echo "tree=$TREE"
  echo "jobs=$JOBS"
  echo "clang24=$CROSS_CLANG sha256=$CLANG_SHA"
  echo "source_mode_flags:"
  env | grep '^XNU_' | sort
  echo "makeflags=$MAKEFLAGS"
  "$CAT_ROOT/toolchain/unixnu-linux/llvm/bin/clang-24" --version | head -2
} > "$LOGS/environment.txt"

log "bootstrap compile (expected to stop at real archive gaps)"
set +e
( cd "$TREE" && XNU_BOOTSTRAP=1 bash scripts/build-xnu-4k-baseline.sh ) > "$LOGS/bootstrap.log" 2>&1
bootstrap_rc=$?
set -e
[ "$bootstrap_rc" -ne 0 ] || die 'bootstrap unexpectedly completed the kernel link'
for needle in '_corecrypto_kext_start' '_source_corecrypto14_bootstrap' 'prng_random.o' \
              '_mockfs_mountroot' '_mockfs_vfsops' '_mockfs_vnodeop_opv_desc' '_native_emmc_root_trusted'; do
  grep -qF -- "$needle" "$LOGS/bootstrap.log" || die "bootstrap log lacks expected gap: $needle"
done
log "bootstrap rc=$bootstrap_rc (expected); source provider entry exposed"

run_archive() {
  local name=$1; shift
  log "archive step: $name"
  ( cd "$TREE" && "$@" ) > "$LOGS/archives/$name.log" 2>&1
}
run_archive build-link-stubs python3 scripts/build-link-stubs.py
run_archive build-mockfs-fixture python3 scripts/build-mockfs-fixture.py
run_archive build-libpthread-kernel python3 scripts/build-libpthread-kernel.py
run_archive build-corecrypto-14 python3 scripts/build-corecrypto-14.py
run_archive build-corecrypto-14-namespace python3 scripts/build-corecrypto-14.py --namespace
grep -qF '529 kernel C sources; 0 failures' "$LOGS/archives/build-corecrypto-14.log"
grep -qF '529 kernel C sources; 0 failures' "$LOGS/archives/build-corecrypto-14-namespace.log"
grep -qF 'Globals shared with kernel: 0' "$LOGS/archives/build-corecrypto-14-namespace.log"
run_archive component-ArmDTPlatform python3 scripts/build-arm-driver.py ArmDTPlatform
run_archive apply-armcpu-patches python3 scripts/apply-armcpu-patches.py
run_archive component-ArmCpu python3 scripts/build-arm-driver.py ArmCpu
run_archive component-AppleKeyStoreState python3 scripts/build-arm-driver.py AppleKeyStoreState
[ "$(sha256sum "$TREE/build/link-stubs/libLinkStubs.a" | awk '{print $1}')" = 4d9698dadae58bcdd8a0343dbed1ab85a00b53550a12261ac1186e2e3fa58dae ] \
  || die 'link-stubs archive hash differs from recorded value'
[ "$(sha256sum "$TREE/build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a" | awk '{print $1}')" = 336fb4af55a91c4a38813b98a648fa686c861989d8ba73c46d88c256c8ef6697 ] \
  || die 'namespaced corecrypto archive hash differs from recorded value'

log "final source-mode link and POST sealing"
( cd "$TREE" && XNU_BOOTSTRAP=0 bash scripts/build-xnu-4k-baseline.sh ) > "$LOGS/link.log" 2>&1
grep -qF 'Source kernel POST integrity field populated' "$LOGS/link.log" \
  || die 'source kernel POST sealing step did not run'

log "verifying sealed source kernel"
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
rm -rf -- "$LOGS/verify"
python3 -B "$SCRIPT_DIR/verify_xnu_source_kernel.py" --tree "$TREE" \
  --bootstrap-log "$LOGS/bootstrap.log" --link-log "$LOGS/link.log" --out "$LOGS/verify"

SEALED="$TREE/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837.unstripped"
log "sealed kernel: $SEALED"
sha256sum "$SEALED" "$SEALED.crypto-hmac.json"
log "done"
