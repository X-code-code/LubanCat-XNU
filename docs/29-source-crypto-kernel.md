# 29 · 第 9 轮：LubanCat-4 独立 source 模式 XNU 内核构建与验证

日期：2026-12-29  
范围：纯主机侧。在 `experiments/r9/tree-lubancat4/` 从空 `build/` 与空 `.cache/fakeroot` 重建 source 模式 arm64 XNU 内核；不连接开发板、不使用 `sudo`、不下载 Apple 固件、不修改 `third_party/` / `manifests/upstream.tsv` / `check-profile.py`。`experiments/r2/tree-lubancat4/` 与 r2 内核产物保持原样。

## 1. 结论

- 【主机验证】P0 source 配置完成：`XNU_CRYPTO_BOOTSTRAP=source`、`XNU_SOURCE_CORECRYPTO14=1`、`XNU_NATIVE_AES=0`，保留 `XNU_ARMCPU=1`、`XNU_ARM_DT_PLATFORM=1`、`XNU_SOURCE_PTHREAD=1`、`XNU_SOURCE_MOCKFS=1`、`XNU_NATIVE_ARCH_TIMER=1`、`XNU_NATIVE_PAN=1`、`XNU_TRUST_CACHE_RUNTIME=1`、`XNU_NATIVE_CS_HASH_CACHE=1`。1,010 个真实编译对象全部来自 r9 树，最终 `XNU_BOOTSTRAP=0` 链接与 source POST 封装退出码 0，0 未定义符号。
- 【主机验证】最终可交付内核为 **`mach.development.bcm2837.unstripped`（已执行 `seal-source-crypto-kernel.py`）**：
  - 18,468,296 B，SHA-256 `7be9db507f78bc188437ebf96b5aff05cc8468659d7bc9d70ab810ce303a88f0`；
  - arm64 `MH_EXECUTE`，flags `0x200001`（`NOUNDEFS|PIE`），`__TEXT` vmaddr `0xfffffff007004000`，入口 `__start = 0xfffffff0074285b8`（`LC_UNIXTHREAD` PC 相同）；
  - `_source_corecrypto14_bootstrap = 0xfffffff0073fc8a4`、`_corecrypto_kext_start = 0xfffffff007a011fc`、`_fipspost_post = 0xfffffff0079d9c30`、`_fipspost_precalc_hmac = 0xfffffff00716bc38`、`_trust_cache_runtime_init = 0xfffffff0077682f4` 等符号齐全；
  - POST HMAC 字段重算匹配：对 `__TEXT_EXEC,__text`（文件偏移 `0x248000`，8,208,560 B）以单字节零密钥做 HMAC-SHA256 得 `fbee36bc0d72d4ef4c603d5ac2938e5a3a00689035b31360f9c4e50411703a5a`，与 `__TEXT,__fips_hmacs`（`0x167c38`，32 B）逐字节一致。
- 【主机验证】`prng_random.o` 以 source 提供者重新编译（含 `-DXNU_SOURCE_CORECRYPTO14=1`，无 `-UXNU_SOURCE_CORECRYPTO14`）；其对象定义 `_source_corecrypto14_bootstrap`、引用真实 `corecrypto_kext_start`。bootstrap 阶段链接恰好停在 5 个真实缺口：`_corecrypto_kext_start`、`_mockfs_mountroot`、`_mockfs_vfsops`、`_mockfs_vnodeop_opv_desc`、`_native_emmc_root_trusted`，其中 `_source_corecrypto14_bootstrap in prng_random.o` 是首个明确证据。
- 【主机验证】`libcorecrypto_kernel_noasm-namespaced.a`（529 个真实 C 源，0 失败，0 重复内核名，0 缺失内核名）中的 `corecrypto_kext.o` 被拉入内核；`XNU_NATIVE_AES=0` 时链接清单不含 `libSoftwareAES.a`，`KernelConfigTables.cpo` 无 `XNU_NATIVE_AES` 定义，内核二进制不含 `NativeAES` 字符串。
- 【主机验证】交付脚本从空 `build/` 与空 `.cache/fakeroot` 连续两次干净构建（A/B）得到完全相同的内核、`.noctf`、strip 版与 `.crypto-hmac.json` 哈希；详见第 5 节。
- 【尚未确认 / 当前受阻】链接与封装成功**不等于可启动**；POST、PRNG 注册、内核初始化均未在硬件或模拟器执行。源码审计的第一个已知确定性阻断在 TrustCache 初始化：`img4if == NULL` 预期 panic `image4 interface not available`（见 [30](30-image4-amfi-trustcache-audit.md)）；更早静默故障点与串口参数见 [31](31-early-serial-and-first-fault.md)。

## 2. 独立工作区与固定输入

- 【主机验证】`experiments/r9/tree-lubancat4/` 由 r2 实验树复制而来，之后删除 r9 的 `build/`、`.cache/fakeroot`、`.cache/libpthread-work`、`.cache/libdispatch-work`；未写入 r2 目录。两次构建后核对 r2 三个内核文件 SHA-256 仍为 `17cbdaee…73d0310` / `b49c4233…f5ce576` / `b49c4233…f5ce576`（r2 未变）。
- 【主机验证】输入 pin 固定并由构建脚本复核：
  - `xnu-work` / `refer/xnu` = `d8b80295118ef25ac3a784134bcf95cd8e88109f`（`xnu-10063.141.1`，71 项 LubanCat-4 补丁与 Linux 主机适配已在树内）；
  - `refer/libplatform` = `a00a4cc36da2110578bcf3b8eeeeb93dcc7f4e11`；`refer/libdispatch` = `30fe6a7d945340ce69cef121132f049e810089a5`；`refer/AvailabilityVersions` = `933f9360f1b70dfbda5548386a3d65e0358b4f7d`；
  - `refer/corecrypto-2023` = `11fba65b12d8830630e248dfa8344caf8b065f26`，tree `28bd21a8cee656dfe58174fa549a7f522333c7d1`；
  - `refer/libpthread` = `c0e60fb5ecfc54cf379c261d3f9572cc22ded891`；
  - 兼容组件：`drivers/ArmCpu` = `93a5030c5d983d0ef90f0fca93879d6e36ad1ba8` + 4 个 SoC 补丁；`drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp` SHA-256 `9a25c253…f3ac55460a`（对应 `8c70daf`）；`drivers/ArmDTPlatform` = `8491e9868afb0571385a875a9c1a4cb3f0dadd18`。
  - `cache/` 三个组件 tar 包（ArmCpu、AppleKeyStoreState、libpthread）大小与 SHA-256 均与记录一致；构建脚本在存在 `cache/` 时强制校验。
- 【主机验证】环境固定：`toolchain/unixnu-linux/llvm/bin/clang-24`（SHA-256 `2e30548b485b3112f1be37eb1094b4c7b31db9d16e9c4a91e36d4050ff8bf942`，clang 24.0.0git）、`tcsh` 与 `doconf` shebang 适配、`MAKEFLAGS` 覆盖 `XCRUN/HOST_CODESIGN/HOST_OS_VERSION=23.6.0/PLUTIL`、`CROSS_CLANG`、`JOBS=6`、`ZERO_AR_DATE=1`；无 `sudo`、离线、不使用 GPU。完整环境记录在 `experiments/r9/logs/repro-b/environment.txt`。
- 【主机验证】`scripts/remote/build-xnu-source-kernel.sh` 固化上述步骤：校验 pin/工具/缓存 →（可选 `--clean`）清空 r9 树内生成目录 → `XNU_BOOTSTRAP=1` 编译并验证 5 个预期缺口 → 依次重建 link-stubs、mockfs-fixture、libpthread、corecrypto（plain 与 namespace）、ArmDTPlatform、ArmCpu（4 补丁）、AppleKeyStoreState → `XNU_BOOTSTRAP=0` 链接与封装 → 调用验证脚本。不构建/不链接 SoftwareAES。

## 3. 真实密码学提供者与 POST 路径

- 【源码确认】`osfmk/prng/prng_random.c:425–453` 的 source 提供者 `source_corecrypto14_bootstrap()` 注册为 `STARTUP(EARLY_BOOT, STARTUP_RANK_FIRST, ...)`：
  1. 若 boot-arg `fips_mode` 存在且非 0，立即 `panic("source corecrypto verification requires complete default POST")`，禁止用强制失败/禁用/NOINTEG 等模式绕过默认完整 POST；
  2. 设置 `kmod_info_t.info.address = &_mh_execute_header` 并调用 `corecrypto_kext_start(&info, NULL)`；
  3. 返回值非 `KERN_SUCCESS` 则 `panic("source corecrypto initialization failed: %d")`。
- 【源码确认】`corecrypto-2023/corecrypto_kext/corecrypto_kext.c:325–493` 中 `corecrypto_kext_start` 是真实实现：解析 `fips_mode`（默认 0）→ `fipspost_post(fips_mode, ki->address)` → 非 `CCERR_OK` 时 `panic("FIPS Kernel POST Failed (%d)!")` → 设置 AES-SIV 模式、注册 digest/cipher/RSA/random KPI、注册 sysctl、`register_and_init_prng()`、`cc_kext_random_init()` 后才返回 `KERN_SUCCESS`。
- 【源码确认】`cc_fips/src/fipspost_post.c:80–196`：`fips_mode=0` 不满足 `FIPS_MODE_IS_DISABLE`（0x4）与 `FIPS_MODE_IS_NOINTEG`（0x40），因此先运行 `fipspost_post_hmac`，再运行 `fipspost_post_integrity`（调用 `fipspost_get_hmac` 比对 `fipspost_precalc_hmac`），随后运行 ECB/CBC/RSA/ECDSA/ECDH/CCM/CMAC/HKDF/PBKDF/DRBG/KDF/GCM/XTS/TDES 等 POST。HMAC 不匹配返回 `CCPOST_INTEGRITY_ERROR`，由 `corecrypto_kext_start` panic。
- 【源码确认】`seal-source-crypto-kernel.py` 只填充 source 提供者的正常 POST HMAC 字段（HMAC-SHA256，一字节零密钥，覆盖首个 `__TEXT(_EXEC)/__text` 节），不跳过任何自检；若 `static_if_tests_setup` 存在会预改写静态分支点，本次构建中未出现该测试初始化符号，故报告 `static_if_sites_prepatched=0`。生成记录 `runtime_selftests_executed=false`，明确表示未执行。
- 【主机验证】最终内核实际包含 `_corecrypto_kext_start`、`_fipspost_post`、`_fipspost_get_hmac`、`_fipspost_post_integrity`、`_fipspost_precalc_hmac` 等符号；`__fips_hmacs` 与重算 HMAC 一致（见第 1 节）。归档 `build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a` 927,664 B，SHA-256 `336fb4af55a91c4a38813b98a648fa686c861989d8ba73c46d88c256c8ef6697`（与 r2 相同，可路径无关复现）；plain 归档 924,784 B，SHA-256 `7a4a29cbd045a3850f9c3437c16979b7a0e8a4e4e6bc61d07b2e630134363c29`，仅作命名空间输入，不直接链接。
- 【主机验证 / 尚未确认】`XNU_NATIVE_AES=0` 已由 `KernelConfigTables.cpo` 编译记录无 `XNU_NATIVE_AES` 定义、链接清单无 `libSoftwareAES.a`、内核无 `NativeAES` 字符串共同确认。POST 在真实内核地址空间中的运行结果、耗时、PRNG/密码学 KPI 实际可用性尚未执行，均标记为未确认。

## 4. 链接归档与 Mach-O 结构

- 【主机验证】实际链接归档清单（`mach.development.bcm2837.linkarchives`）：
  - `libfirehose_kernel.a`（`-lfirehose_kernel`，41,320 B，`24532841…ce7b9c918`）
  - `libcorecrypto_kernel_noasm-namespaced.a`（927,664 B，`336fb4af…c8ef6697`）
  - `-force_load libArmDTPlatform.a`（206,568 B，`d7a5a0ea…d5d91292ec`）
  - `-force_load libArmCpu.a`（263,080 B，`d99c0bc6…0c907889`）
  - `-force_load libpthread_kernel.a`（55,912 B，`8ee7b43d…a0cd4323`）
  - `-force_load libmockfs_fixture.a`（204,760 B，`ff76d3d2…ef783980`）
  - `-force_load libLinkStubs.a`（608 B，`4d9698da…3fa58dae`）
  - 不包含 `libSoftwareAES.a`、plain corecrypto 或 `libAppleKeyStoreState.a`。
- 【主机验证】`_native_emmc_root_trusted` 仍为 weak external（`n_desc=0x80`，返回 0 的无驱动拒绝语义），`_mockfs_mountroot` 由 mockfs 归档提供；没有把链接成功等同于根卷认证成功。
- 【主机验证】段结构：`__TEXT` vmaddr `0xfffffff007004000`（`0x168000`，fileoff 0）、`__DATA_CONST` `0xfffffff00716c000`（`0xe0000`）、`__TEXT_EXEC` `0xfffffff00724c000`（`0x7d8000`，fileoff `0x248000`）、`__KLD`、`__LASTDATA_CONST`、`__KLDDATA`、`__DATA`、`__BOOTDATA`、`__LINKINFO`、`__LINKEDIT`；非空段 vmaddr 与 fileoff 均按 4 KiB 对齐，`__TEXT_EXEC,__text` align=`2^12`。`LC_UNIXTHREAD` ARM_THREAD_STATE64 PC 为 `__start`；`LC_UUID=16fc56d1e6583f1080308aa6b0b7e95e`（ld64 内容派生 UUID）。
- 【主机验证】产物（同一树路径、同一 `KERNEL_BUILD_DATE`）：

| 文件 | 字节 | SHA-256 | 说明 |
| --- | ---: | --- | --- |
| `build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837.unstripped` | 18,468,296 | `7be9db507f78bc188437ebf96b5aff05cc8468659d7bc9d70ab810ce303a88f0` | **最终交付**：已封装 POST HMAC |
| `build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837`（strip 版） | 14,698,480 | `6d6fbcc92df303da7b0cb20f574d1973b0a64d787cd2acad4fc5f164c2297bb3` | 构建中间产物，封装前生成，不可直接当作已封装内核 |
| `...mach.development.bcm2837.unstripped.noctf` | 18,468,296 | `973fb85b3750fdce495391e1150947a00a49b1d41be4360d5b923b34cfd9550a` | 原始链接产物（封装前），同上 |
| `...mach.development.bcm2837.unstripped.crypto-hmac.json` | 342 | `d69cb147a3817d6f273cfff59d2b4c336e012da23646f6597143caf168828cf9` | 封装记录（`runtime_selftests_executed=false`） |

- 【主机验证】`check_native_handoff.py --physical-base 0x41004000` 对最终 strip 版与 sealed 版均通过 DarwinBoot `ParseKernel`、段边界、入口、29 个 ADT 拒绝用例与临时 ADT 窗口检查：strip 版非空段跨度 `0xedc000`、sealed 版 `0x1274000`，候选窗口仍为 `[0x41004000, 0xc1004000)`（`args=0x42278000`，`tree=0x4227c000`，`used=0x127c000`）；仅主机解析，不证明真实 `AllocatePages`/EBS/启动。
- 【源码确认 / 尚未确认】构建脚本只在最终 `XNU_BOOTSTRAP=0` 成功后对 `.unstripped` 执行封装；后续打包若修改指令（入口探针等）需再运行同一 `seal-source-crypto-kernel.py`（`payload.py` 的既有流程）。本轮未生成 payload/ADT 包，未上板。

## 5. 可复现构建与 r2 保留

- 【主机验证】`experiments/r9/deliverable-repo/scripts/remote/build-xnu-source-kernel.sh` 以 `--clean` 从空 `build/`、空 `.cache/fakeroot` 重新生成 availability 工具、fakeroot 头文件、libcc_kext、libfirehose、1,010 个对象、全部归档并完成最终链接/封装。两次连续干净构建（`experiments/r9/logs/repro-a/`、`repro-b/`）耗时量级约 1 分 45 秒（4 可见核、`JOBS=6`），日志与脚本输出完整保留。
- 【主机验证】两次构建的四个产物哈希逐项相同（`diff` 无差异）：sealed `7be9db50…3a88f0`、noctf `973fb85b…d9550a`、strip `6d6fbcc9…297bb3`、hmac json `d69cb147…8828cf9`；归档哈希也全部一致。关键可复现修复：`newvers.pl` 支持 `KERNEL_BUILD_DATE` 与 `KERNEL_BUILD_OBJROOT`，构建脚本将日期固定为 `Tue Dec 29 00:00:00 UTC 2026`（若不固定，链接时间会进入 `version.c`/`__TEXT,__const`，导致二进制和派生 UUID 变化；POST 覆盖的 `__text` 与 HMAC 不变）。【尚未确认】`newvers.pl` 的 `KERNEL_BUILDER` 来自 `whoami`，跨账号比特级复现需固定 builder 或上游支持；本轮两次构建均为同一项目账号。
- 【主机验证】构建脚本禁止网络命令与 `sudo`，`--clean` 只允许删除 `$TREE/build`、`$TREE/.cache/fakeroot`、两个 `*-work` 目录；保留 `.cache/xnu-work`、`refer/*`、`drivers/*` 源输入；不触碰 `third_party/` 与 `manifests/upstream.tsv`。
- 【主机验证】第 2 轮 r2 内核文件在全部操作后 SHA-256 与操作前完全一致；r2 树保持 `prelinked` 模式，仅作为对照保留。组件版本差异与治理见 [33](33-reproducible-source-build-and-version-governance.md)。

## 6. 复现与验证命令

```bash
cd "${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}"
source experiments/r9/env-r9.sh

# 完整干净重建（会删 r9 树内 build/.cache/fakeroot 与两个 work 克隆）
bash experiments/r9/deliverable-repo/scripts/remote/build-xnu-source-kernel.sh \
  --tree experiments/r9/tree-lubancat4 --logs experiments/r9/logs/repro-c --clean

# 只读复核最终 source 内核
python3 -B experiments/r9/deliverable-repo/scripts/remote/verify_xnu_source_kernel.py \
  --tree experiments/r9/tree-lubancat4 \
  --bootstrap-log experiments/r9/logs/repro-b/bootstrap.log \
  --link-log experiments/r9/logs/repro-b/link.log \
  --out experiments/r9/analysis-source
```

- 【主机验证】最终只读复核报告 `experiments/r9/artifacts/source-kernel.json` 中 28 项检查全部 `PASS`（配置/对象来源/归档/符号/POST HMAC/Mach-O/入口/页对齐/接口初始 NULL/无 NativeAES/日志无未定义符号等）；交付产物副本在 `experiments/r9/artifacts/`（含 `SHA256SUMS`）。所有“通过”仅指主机编译、链接、封装与结构审计，不代表内核已执行或可启动。
