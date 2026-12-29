# 36 · 第 10 轮离线预链接验证（21H461 / r2 prelinked 配置）

日期：2026-12-29。范围：独立 `experiments/r10/` 主机离线验证；未操作开发板、未下载 Apple 固件、未使用 `sudo`、未修改 `third_party/`、r2/r9 或主线快照。

## 结论摘要

- **【当前受阻 / 主机验证】首个可复现失败点是缺失锁定原版 kernelcache**：`iPad7,1` / `j120ap` / `21H461` 解压 arm64 kernelcache，期望 SHA-256 `f18b4df865405f2a287b84977d7aca745e056d656d9fc9df1662970ce2969de7`，本地候选路径均不存在。因此**尚未执行真实预链接**，也未读取原版 `__PRELINK_INFO`。
- **【主机验证】本地输入预检工具**（`scripts/remote/prelink_inputs.py`）在缺文件、格式错误、版本不符、哈希不符、profile 锁定不符时均拒绝进入预链接路径；所有脚本均为纯本地只读代码，不导入 UniXNU、`urllib`、`socket` 或 `subprocess`，不会触发 IPSW 抓取。
- **【主机验证 / 源码确认】r2 `prelinked` 配置离线审计 10/10 通过**：4 KiB 页、NativeAES 性格、SoftwareAES 归档与 22 项 recorded-address 绑定、corecrypto 命名空间归档边界、31 个根组件与已知本机导出均与 r2 产物一致；缺少原版 kernelcache 无法确认的依赖闭包、组件布局和实际注册行为在报告中逐项标注。
- **【主机验证】显式 `--kernelcache` 分析工具与 22 项离线回归测试**（全量 `make check` 111 项）通过：先校验 Mach-O 格式、`LC_SOURCE_VERSION`/版本字符串/平台与锁定 SHA-256，之后才解析 `__PRELINK_INFO`；对依赖闭包、未解析符号、重定位、AMFI 早期初始化、候选元数据与静态启动顺序均有正向和拒绝测试。测试使用 XnuPrelink 合成 fixture，不是原版固件。
- **【源码确认】实际注册顺序只做到静态可达**：`OSKext.cpp` 的早期初始化入口位于 `startfunc` 之后、`flags.starting=0` 之前；启动顺序是 `PE_init_iokit()` → `mac_policy_initmach()`（加载 `AppleSecurityExtension`，此时 `mac_late=0`）→ `OSKext::start()` 调用 `_NativePrelinkEarlySecurityInit` → 之后的 `trust_cache_runtime_init()`。未实机执行，未观察到接口注册或 TrustCache 初始化。

## 锁定输入与哈希

| 角色 | 路径（工作区相对） | 大小 | SHA-256 |
| --- | --- | ---: | --- |
| OS profile | `third_party/UniXNU/profiles/os/ipados-17.7.11-21H461/profile.toml` | 4,647 | `6206f05d6e8e983adf84e4dd9f9cc26e1be5158c1510bfcacfeb0c530685ebdd` |
| arm64 arch profile | `third_party/UniXNU/profiles/arch/arm64/profile.toml` | 561 | `9c3c54fbbb2ffd732fd270a3b79e569cd48ec5dc087f764889e29e88981a115c` |
| 板级草稿 | `snapshots/ee8c094.../board/lubancat4/board.toml` | 2,765 | `1ddcbdf66b6db625ed1a6782e7ca976e77a8e0c575bc1ec1a4bd625cddf78643` |
| r2 原生内核（nocf = unstripped） | `experiments/r2/.../mach.development.bcm2837.unstripped.noctf` | 18,165,728 | `b49c423302cb30d1f0f3d7ec770d1b138fc22ebc1797b8ac4a8e1cac5f5ce576` |
| r2 strip 内核 | `experiments/r2/.../mach.development.bcm2837` | 14,390,864 | `17cbdaee8e652521aee6b95f0afb50769adb05d7ed734cd280fb74fdb73d0310` |
| SoftwareAES 归档 | `experiments/r2/tree-lubancat4/build/software-aes/libSoftwareAES.a` | 237,640 | `d6265a371c1e974cfbe8f0fa66c526c10fd4440afe3bf7c1a238e73d03f60342` |
| corecrypto 命名空间归档 | `experiments/r2/tree-lubancat4/build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a` | 927,664 | `336fb4af55a91c4a38813b98a648fa686c861989d8ba73c46d88c256c8ef6697` |
| r2 prng_random.o | `experiments/r2/.../osfmk/DEVELOPMENT/prng_random.o` | 36,912 | `fa620e89b5b66218589f1cd9c3d2305b14aa37e1a648a5fbbb18ecac350d156c` |
| NativeAES 绑定表 | `experiments/r2/tree-lubancat4/scripts/data/native-aes-original-bindings.S` | 3,016 | `69576361ea9a462cfed936e36e5c08458bb8b710ed1ee523e96f7ec7cf0a960a` |
| r9 sealed 对照内核 | `experiments/r9/artifacts/mach.development.bcm2837.unstripped` | 18,468,296 | `7be9db507f78bc188437ebf96b5aff05cc8468659d7bc9d70ab810ce303a88f0` |
| r9 nocf 中间产物 | `experiments/r9/.../mach.development.bcm2837.unstripped.noctf` | 18,468,296 | `973fb85b3750fdce495391e1150947a00a49b1d41be4360d5b923b34cfd9550a` |
| **缺失的原版 kernelcache** | 见下方候选路径 | — | 期望 `f18b4df865405f2a287b84977d7aca745e056d656d9fc9df1662970ce2969de7` |

完整输入清单（含 UniXNU/XnuPrelink 脚本、归档、报告、参考板审计 JSON 和缺失项）见 [manifests/r10-prelink-inputs.tsv](../manifests/r10-prelink-inputs.tsv) 与 `experiments/r10/artifacts/prelink-input-check.json` 的 `input_hashes`。

【主机验证】本地预检依次检查以下候选路径，全部不存在：

1. `experiments/r2/tree-lubancat4/.cache/firmware/kernelcache.macho/kernelcache.release.ipad7.decompressed`
2. `experiments/r2/tree-lubancat4/out/ipsw/21H461/kernelcache.decompressed`
3. `experiments/r9/tree-lubancat4/.cache/firmware/kernelcache.macho/kernelcache.release.ipad7.decompressed`
4. `experiments/r9/tree-lubancat4/out/ipsw/21H461/kernelcache.decompressed`

**首个可复现失败点**：`prelink_inputs.py` 返回状态 `blocked_missing_kernelcache`、`first_failure.code=missing_kernelcache`、退出码 1；`unixnu_prelink_invoked=false`、`network_or_ipsw_fetch_attempted=false`、`real_prelink_executed=false`。`analyze_prelink.py` 未显式收到 `--kernelcache` 时同样返回 `blocked_missing_kernelcache`，不会搜索默认路径或调用 `unixnu.kernel.prelink()` / `ipsw.kernelcache()`。

## 工具与离线测试

| 文件 | 作用 |
| --- | --- |
| `scripts/remote/prelink_common.py` | 只读共享辅助：锁定 profile 解析/身份校验、严格 Mach-O 解析、符号表、版本解码、ar 归档解析、编译参数宏生效顺序 |
| `scripts/remote/prelink_inputs.py` | 本地输入预检 CLI；缺文件/错误版本/哈希不符/格式错误均结构化拒绝；支持输入哈希清单 |
| `scripts/remote/analyze_prelink.py` | 显式 `--kernelcache` 分析 CLI；校验通过后才导入 XnuPrelink 并读取 `__PRELINK_INFO`，实现依赖闭包、未解析符号、重定位、AMFI 早期初始化、内存候选生成与静态启动顺序检查 |
| `scripts/remote/audit_r2_prelinked.py` | r2 `prelinked` 配置离线审计，输出 10 项检查 JSON |
| `tests/test_r10_prelink.py` | 22 项回归测试：合成 fixture 正反例、CLI 缺输入行为、AST 离线导入约束、合成 r2 树审计正反例 |

【主机验证】`python3 -B -m unittest tests.test_r10_prelink -v`：**22/22 通过**；`env -u CAT_ROOT -u OUT -u LD_LIBRARY_PATH -u MAKEFLAGS make check`：**111 项通过**（原有 89 项 + 新增 22 项），最终 `PASS Catintosh host checks`。

关键反例均已实际触发：

- 缺文件 → `blocked_missing_kernelcache`；错误 `LC_SOURCE_VERSION`、错误 Darwin 版本字符串、非 iOS 平台 → `blocked_wrong_version`；SHA-256 不符 → `blocked_hash_mismatch`；非 Mach-O → `blocked_invalid_format`；profile 身份不符 → `blocked_profile_identity_mismatch`。
- 在 `__PRELINK_INFO` 已被故意破坏的样本上，哈希不符与版本不符会在 XML 解析之前被拒绝（证明严格顺序）。
- 分析路径拒绝缺失依赖、未解析内核符号（0 个 native 地址候选）、重复重定位指针；拒绝越界/未对齐/非安全扩展/输入元数据预置 `_NativePrelinkEarlySecurityInit` 的早期初始化；拒绝覆盖已有候选文件；静态源码顺序被破坏时拒绝。
- 合成 fixture（XnuPrelink `test_emit_prelink.images()` + 合成版本命令）可走通完整分析：slide `0x4000`、原始地址 `0x3000` 的早期初始化在候选元数据中变为 `0x7000`，原始可执行字节哈希保持不变，稀疏索引头与候选 SHA-256 一致；报告始终 `runtime_executed=false`、`real_prelink_executed=false`。

合成 fixture 的完整报告保存在 `experiments/r10/artifacts/synthetic-prelink-analysis.json`，**明确标注不是原版 kernelcache，不是实机结果**。

## r2 `prelinked` 配置离线审计结果（10/10 通过）

报告：`experiments/r10/artifacts/r2-prelinked-audit.json`。所有数字均为【主机验证】读取 r2 产物/源码得到的静态结果。

| 检查 | 结果与依据 |
| --- | --- |
| profile 与 31 根组件 | 锁定身份完全匹配；31 个 roots 无重复；关键组件（AppleImage4、AMFI、corecrypto、IOStorageFamily、apfs、sandbox）存在；`early_security_init="com.apple.driver.AppleMobileFileIntegrity=0xfffffff005ab4ae0"` 4 字节对齐；`slide=-0x1000000`；两个 TrustCache pin 已记录（未验证文件内容） |
| 4 KiB 页 | arch profile `arm64/page_size=4096`；`.page-size-mode=0`；构建脚本默认 `XNU_ARM64_16K_PAGES=0`；`prng_random.o.json` 无 `-DXNU_ARM64_16K_PAGES=1`；r2 内核 `__TEXT_EXEC,__text` 对齐 `2^12`（4 KiB） |
| prelinked 模式 | `osfmk/DEVELOPMENT/.crypto-bootstrap-mode=prelinked`；`.trust-cache-mode=1`；构建脚本为 `prng_random.o` 追加 `-UXNU_SOURCE_CORECRYPTO14` |
| source corecrypto 关闭 | `prng_random.o.json` 中 `XNU_SOURCE_CORECRYPTO14` 最终有效为 undefined；`prng_random.o` 无 `_source_corecrypto14_*` 定义、无 `_corecrypto_kext_start` 未定义引用；r2 内核无 `_corecrypto_kext_start`、无 `_source_corecrypto14_*`。与 r9 `source` 树（`prng_random.o` 含 `_corecrypto_kext_start` 引用）形成对照 |
| NativeAES 性格 | `KernelConfigTables.cpo.json` 最终有效 `-DXNU_NATIVE_AES=1`；`KernelConfigTables.cpp` 的 `#if defined(XNU_NATIVE_AES) && XNU_NATIVE_AES` 性格门存在；编译产物含 `NativeAES`/`IOResources`；r2 内核定义 39 个 NativeAES 符号（含 `__ZN9NativeAES10gMetaClassE`、`__ZTV9NativeAES`、`__ZN9NativeAES5startEP9IOService`） |
| SoftwareAES 绑定 | 归档成员 `NativeAES.o`、`original-bindings.o`；SHA-256 与 `.native-aes-link-input` 首项 `1:<sha>` 一致，`linkarchives` 含 `-Wl,-force_load,.../libSoftwareAES.a`；构建日志记录 “PASS: native AES bound with the recorded original-kernelcache addresses”；`build/image4-ignition/aes-interface-audit.json` 与 `build/software-aes/bindings.json` 均不存在，确认走 recorded fallback；`native-aes-original-bindings.S` 22 条 `.globl/.set` 与归档 `original-bindings.o` 绝对符号逐项一致；`NativeAES.o` 的 11 个 IOAESAccelerator 未定义引用全部被这 22 条覆盖；r2 内核含 22 个对应绝对符号且地址一致，均落在原版内核地址区间。**未确认**：这些绝对地址与原版 kernelcache 组件布局匹配、运行期 `IOAESAccelerator` 服务等待 |
| corecrypto 提供者边界 | 命名空间归档 SHA-256 与 build report 一致；529 个源 0 失败；`namespace_isolated=true`、`kernel_provider_registered=false`、`crypto_selftests_passed=false`；link survey `missing_kernel_names=[]`、`duplicate_kernel_names=[]`、`provider_registered=false`、`abi_compatibility_proven=false`，41 个外部未解析名全部由 r2 内核定义；归档被链接但未 force_load；内核定义 `_register_crypto_functions`、`_register_and_init_prng`、`_corecrypto_available`，无 `_corecrypto_kext_start`、无 `_cc14_*`。**未确认**：原版 `com.apple.kec.corecrypto` 的注册、初始化和 FIPS POST 实机行为 |
| 本机内核契约 | nocf/unstripped SHA-256 `b49c4233...5ce576`，strip `17cbdaee...73d0310`；arm64 `MH_EXECUTE` flags `0x200001`（`NOUNDEFS|PIE`）；`LC_SOURCE_VERSION=10063.141.1`；`LC_BUILD_VERSION` platform 2 / minos 17.0.0 / sdk 17.0.0；UUID `8064089A-D747-39AD-8AE5-9F633A266F25`；Darwin 23.6.0 字符串存在；`_kalloc_sparse_prelink_index_version@0xfffffff0070080d8=1` 与 `_native_prelink_security_init_version@0xfffffff007026ca8=1`；未定义外部符号 0 |
| 31 根组件所需本机导出 | 3 份参考板存储接口审计（均锁定同一原版 hash）去重 163 个 `kernel_names`，在 r2 内核中全部存在；`all-kpi.exp` 字面条目 5,786（去重 5,785，重复项 `__ZN9IOService18getResourceServiceEv`），其中 5,748 个已定义，37 个缺失全部属于当前配置未构建的 `IOUnifiedAddressTranslator`、`pmap_iommu_*`、`_pmap_cs_configuration`、`_pmap_has_iofilter_protected_write`、`_nvme_ppl_get_desc`、`*dart*`、`_sart_get_desc`、`_uat_get_desc` 允许清单；安全/密码学关键导出（`_register_crypto_functions`、`_register_and_init_prng`、`_amfi_interface_register`、`_img4_interface_register`、`_mac_policy_register`、锁/内存/字符串等）存在；`all-alias.exp` 去重 170 个 token 全部已定义。**未确认**：31 个根组件逐项的完整导入符号表和依赖闭包（必须读取原版 `__PRELINK_INFO`） |
| 原版输入状态 | 本地候选路径均不存在；`real_prelink_executed=false`；未运行内核 |

## 显式 `--kernelcache` 分析与静态注册顺序

`scripts/remote/analyze_prelink.py` 只有显式提供 `--kernelcache` 才进入分析，流程严格为：

1. 文件存在/常规/非空 → Mach-O 魔数、arm64、`MH_EXECUTE`、存在非空 `__PRELINK_INFO` 段 → `LC_SOURCE_VERSION` 等于 profile `10063.141.1`、`LC_BUILD_VERSION` platform 2、非预链接段包含 `Darwin Kernel Version 23.6.0` → SHA-256 等于公开锁定的 `f18b4d...`。**此前不读取 `__PRELINK_INFO` 内容**。
2. 仅校验通过后才导入 `third_party/XnuPrelink`，解析原版 `__PRELINK_INFO` 并调用只读 `plan()` / 内存 `emit()`：
   - 依赖：根组件 `OSBundleLibraries` 递归闭包、缺失/循环依赖、kernel interface（`OSKernelResource`）识别；
   - 未解析符号：`MH_NOUNDEFS`、native 未定义外部符号、组件符号表（若有）、内核指针绑定的唯一 native 导出解析；
   - 重定位：`_PrelinkLinkKASLROffsets` 指针表长度/重复、选中组件的指针绑定数量与目标；
   - AMFI 早期初始化：目标 bundle 在 roots、`AppleSecurityExtension=true`、输入元数据未预置 `_NativePrelinkEarlySecurityInit`、地址 4 字节对齐且在原始组件不可写可执行 `__TEXT_EXEC` 段内、`address+slide` 不溢出；候选生成后核对元数据写入 `address+slide` 且仅该组件持有；
   - 候选生成：XnuPrelink `emit()` 统计候选 SHA-256、组件/接口、指针计数、稀疏索引头、原始组件可执行字节 SHA-256 不变；`--emit-candidate` 仅在全部校验后写盘且拒绝覆盖。

### 注册顺序：静态可达不是实机执行

【源码确认】r2 树中相关源码锚点（实际行号）：

| 文件 | 锚点 | 行号 |
| --- | --- | ---: |
| `libkern/c++/OSKext.cpp` | `OSKext::start(bool startDependenciesFlag)` 定义 | 8364 |
| 同 | 依赖递归 `dependency->start(startDependenciesFlag)` | 8417 |
| 同 | `flags.starting = 1;` | 8447 |
| 同 | `OSRuntimeInitializeCPP(this)` | 8451 |
| 同 | `startfunc(kmod_info, kmodStartData)` | 8453 |
| 同 | `_NativePrelinkEarlySecurityInit` 读取 | 8461 |
| 同 | guard（`isPrelinked()`、`mac_late`、`AppleSecurityExtension`、`vm_kernel_slide`、`target & 3`） | 8467–8472 |
| 同 | 不可写可执行段检查与 panic | 8474–8485 |
| 同 | `((void (*)(void))target)();` | 8486 |
| 同 | `flags.starting = 0;` / `flags.started = 1;` | 8493 / 8499 |
| `libkern/libkern/c++/OSKext.h` | `start(bool startDependenciesFlag = true)` 默认启动依赖 | 582 |
| `security/mac_base.c` | `load_security_extensions_function();` → `mac_late = 1;` | 375 / 377 |
| `libsa/bootstrap.cpp` | 以 `kAppleSecurityExtensionKey` 判断并 `loadKextWithIdentifier(..., /* allowDefer */ false)` | 546–552 |
| `osfmk/kern/startup.c` | `PE_init_iokit();` | 700 |
| 同 | `mac_policy_initmach();` | 730 |
| 同 | `trust_cache_runtime_init();` | 762 |
| 同 | `load_static_trust_cache();` | 765 |
| 同 | `OSKextRemoveKextBootstrap();` | 777 |
| 同 | `machine_lockdown();` | 788 |

因此静态调用顺序为：`PE_init_iokit()` 初始化 IOKit/OSKext；`mac_policy_initmach()` 在置 `mac_late=1` 之前调用 `load_security_extensions_function()`，对 `AppleSecurityExtension=true` 的预链接 kext 调 `OSKext::loadKextWithIdentifier(allowDefer=false)`，`load()` 以默认 `startOpt=ExcludeNone` 调用 `start()`；`OSKext::start()` 先启动依赖、`OSRuntimeInitializeCPP()`、`startfunc()`，随后在 `result==KERN_SUCCESS` 且存在 `_NativePrelinkEarlySecurityInit` 时执行早期初始化（此时 `mac_late` 仍为 0、处于预链接、目标在模块不可写可执行段）；之后才回到 `startup.c` 执行 `trust_cache_runtime_init()` 和 `load_static_trust_cache()`。

**边界**：以上只证明该路径在源码中**静态可达**。没有原版 kernelcache，尚未确认 AMFI/Image4 的真实 `startfunc`/早期初始化是否实际调用 `_amfi_interface_register`、`_img4_interface_register`，也未观察真实 `trust_cache_runtime_init()` 是否越过 `kern_trustcache.c:472`。工具报告固定写 `runtime_executed=false`、`registration_observed=false`、`real_prelink_executed=false`。r9 实机停在 `image4 interface not available` 仍是当前板上已知事实（`docs/31`、`docs/35`），本轮未上板。

## 离线测试与复现命令

```bash
cd "<REMOTE_ROOT>"
export CAT_ROOT=$PWD
# 1) 本地输入预检（当前预期失败并输出结构化缺失记录）
python3 experiments/r10/deliverable-repo/scripts/remote/prelink_inputs.py \
  --native-kernel experiments/r2/tree-lubancat4/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837.unstripped.noctf \
  --output experiments/r10/artifacts/prelink-input-check.json
# 2) r2 prelinked 配置离线审计
python3 experiments/r10/deliverable-repo/scripts/remote/audit_r2_prelinked.py \
  --output experiments/r10/artifacts/r2-prelinked-audit.json
# 3) 显式 --kernelcache 分析（未提供时拒绝；绝不自动抓取 IPSW）
python3 experiments/r10/deliverable-repo/scripts/remote/analyze_prelink.py \
  --output experiments/r10/artifacts/prelink-analysis-missing-kernelcache.json
# 4) 新增回归测试及全量主机检查
cd experiments/r10/deliverable-repo
CAT_ROOT="<REMOTE_ROOT>" python3 -B -m unittest tests.test_r10_prelink -v
env -u CAT_ROOT -u OUT -u LD_LIBRARY_PATH -u MAKEFLAGS make check
```

获得获准且哈希匹配的原版 kernelcache 后，才执行：

```bash
python3 scripts/remote/prelink_inputs.py --kernelcache /path/to/kernelcache.decompressed --output ...
python3 scripts/remote/analyze_prelink.py --kernelcache /path/to/kernelcache.decompressed --output ...
```

在真实原件到位前，不得删除或绕过预检、版本/哈希校验、`--page-size`/`early_security_init` 检查，也不得用桩替代 Image4/AMFI/corecrypto 接口。

## 当前边界与后续

- 【当前受阻】原版 kernelcache 缺失：真实预链接、31 根组件完整依赖/导出闭包、未解析符号/重定位/AMFI 注册实际顺序均未执行。
- 【尚未确认】SoftwareAES 绝对地址是否匹配原版组件布局，运行期 `IOAESAccelerator` 服务等待；原版 `com.apple.kec.corecrypto` 是否注册接口并提供 `_register_crypto_functions` 回调；TrustCache 静态/运行时加载、BSD、根盘、用户态、定时器中断与 SMP 均未验证。
- 【主机验证】本轮未下载 Apple 固件、未改 `third_party/`/r2/r9/主线快照、未上板、未推送 GitHub；`board/lubancat4/board.toml` 仍为草稿（`example=true`、`dram_size=0x0`、无 `[userdata]`）。

## 2026-12-29 补充：获准分段读取 21H461 原件后的真实预链接与 DarwinBoot 主机验收

- 【主机验证】经用户单独批准后，仅从 Apple 官方地址通过 HTTP Range 分段读取 ZIP 索引、`BuildManifest` 与 `kernelcache.release.ipad7`（总计 `16,264,775` B，IM4P `16,238,580` B，未下载 6.8 GB 整包）。解压后 arm64 `kernelcache.decompressed` 为 `46,415,872` B，SHA-256 `f18b4df865405f2a287b84977d7aca745e056d656d9fc9df1662970ce2969de7`，与 OS profile 锁定值一致。
- 【主机验证】修正离线工具与真原件之间的两处差异（不放松哈希/格式校验）：
  1. [prelink_common.py](../scripts/remote/prelink_common.py) 与 [prelink_inputs.py](../scripts/remote/prelink_inputs.py) 分离锁定 `EXPECTED_XNU_VERSION = "10063.141.1"`（自编开放源码基线）与 `EXPECTED_KERNELCACHE_VERSION = "10063.142.1.703.8"`（原版 `21H461` 交付 `LC_SOURCE_VERSION`），同步更新 [test_r10_prelink.py](../tests/test_r10_prelink.py) 3 处旧硬编码。
  2. `parse_macho(..., parent_segments=...)` 对合并 `MH_KEXT_BUNDLE` 段按父映像虚拟地址唯一映射，避免把父映像绝对偏移误判为越界，并拒绝对非空内嵌符号表做隐式猜测。
- 【主机验证】在独立目录使用更新后工具复跑真原件：
  - `prelink_inputs.py`：`status=input_ready`，`all_checks_pass=true`，`__PRELINK_INFO_read=false`。
  - `audit_r2_prelinked.py --kernelcache ...`：`status=local_audit_pass`，`10/10` 通过。
  - `analyze_prelink.py --kernelcache ...`：`status=analyzed`，`all_checks_pass=true`，`real_prelink_executed=true`，`9/9` 通过；内存重算候选内核 SHA-256 为 `01e51df229c89255035bd863b3df7f655e75c54dd244d7d3c4a587975f0c36ab`（`51,007,488` B），与 `experiments/r10-review/upstream/kernel/kernel.macho` 完全一致；`30` 个可执行组件 + `1` 个无代码组件（`com.apple.iokit.IOHIDEventDriver`）+ `7` 个内核接口；`69,294` 条指针绑定（`kernel=42,532`、`component=26,762`）逐条回读核对通过；`368,724` 个偏移唯一；`native_undef=0`、`unresolved_kernel_bindings=0`、`unresolved_component_symbols=0`（30 个合并组件符号表均为空 `(0,0,0,0)`）；`early_security_init` 校验通过（`com.apple.driver.AppleMobileFileIntegrity` `0xfffffff005ab4ae0 -> 0xfffffff004ab4ae0`）。
- 【主机验证】关键注册/加密内核绑定核对（均存在且指向唯一原生导出）：
  - `com.apple.kec.corecrypto` → `_register_and_init_prng`（`0xfffffff005ce9f68 -> 0xfffffff0073e8300`）、`_register_crypto_functions`（`0xfffffff005ce9f70 -> 0xfffffff0078cb178`）。
  - `com.apple.security.AppleImage4` → `_img4_interface_register`（`0xfffffff005cefd80 -> 0xfffffff0078ccebc`）。
  - `com.apple.driver.AppleMobileFileIntegrity` → `_amfi_interface_register`（`0xfffffff005cfae38 -> 0xfffffff0078ccf4c`）。
- 【主机验证】`SoftwareAES` 22 项 recorded 绑定核对：为**已应用 `slide=-0x1000000` 后**的地址，22/22 全部落入 `com.apple.iokit.IOCryptoAcceleratorFamily`（21 项在 `__TEXT_EXEC` `[0xfffffff004a80000, 0xfffffff004a82b28)`，1 项 `gMetaClass` 在 `__DATA` `[0xfffffff006ae5180, 0xfffffff006ae5380)`；原版未滑移对应区间为 `[0xfffffff005a80000, 0xfffffff005a82b28)` 与 `[0xfffffff007ae5180, 0xfffffff007ae5380)`）；`0xfffffff004a80038` 处为标准 ARM64 函数序言（`fd7bbfa9 fd030091 ...`）。运行期 `IOAESAccelerator` 注册与等待仍【尚未确认】。
- 【主机验证】候选诊断载荷打包与 DarwinBoot C 主机验收（Git 忽略目录 `output/diag-payload-r10-20261229/`，保持 `cpus=1 sheng-smp=0 startup_debug=1 kt_fixed_zones=120`、无 `.trustcache` 附件且无占位、`timeout=-1`、`default="exit"`）：
  - `kernel.macho`：`51,007,488` B，SHA-256 `01e51df229c89255035bd863b3df7f655e75c54dd244d7d3c4a587975f0c36ab`，VA `0xfffffff00427c000..0xfffffff00829e000`（跨度 `0x4022000`），入口 VA `0xfffffff0074145b8`，32 MiB 偏移 `0x27c000`。
  - `kernel.macho.adt`：`12,844` B，SHA-256 `2f91e7aab0b6560f66c44ae19be7650edf49b96152885e024d50235bdd631734`；`unixnu.toml`：`834` B，SHA-256 `7dc46cf7e6e2f321b11fe9903ddba402bf03546f0fe5c3c11b27b57568f9e752`；`trustcache=absent files=3`。
  - 上游 DarwinBoot C `ParseKernel`、`AdtNode`（29 项拒绝用例）、`PlaceImage` 与 4 份实机日志 15/15 `MEMMAP` 块全部通过（Windows 本地亦对原始未改日志复核 15/15）：唯一候选窗口 **`[0x4027c000, 0xc027c000)`**（整窗 `< 4 GiB`），`candidate_kernel_entry_pa=0x434145b8`、`boot_args_pa=0x442a0000`、`device_tree_pa=0x442a4000`、`top_of_kernel_data_pa=0x442a8000`（`used=0x402c000`）。
- 【尚未确认】`XnuPrelink` 输出仍标注 `runtime_qualified=false`、`loadable=false`；尚未部署上板，未实机验证 `AppleImage4`/`AMFI`/`corecrypto` 注册、静态 `TrustCache`、BSD、`ArmCpu` 定时器中断或根盘。`r9` 封装版内核（`7be9db50...88f0`）保留作回退。
