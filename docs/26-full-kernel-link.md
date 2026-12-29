# 26 · 独立 XNU 树完整内核链接（Bootstrap=0）执行记录

日期：2026-12-29  
范围：纯主机侧；不连接开发板、不下载 Apple IPSW、不修改 `board/lubancat4` 的草稿占位不变量（`example=true`、`dram_size=0x0`、无 `[userdata]`）。

## 1. 本轮目标与输入补齐

第 2 轮已完成 `XNU_BOOTSTRAP=1` 的 1,010 个真实对象编译，但链接停在 4 个未定义符号。本轮在独立实验树 `experiments/r2/tree-lubancat4/` 补齐真实 archive 输入并执行 `XNU_BOOTSTRAP=0` 完整链接：

- 【主机验证】为无 eMMC 驱动的本板补上 `_native_emmc_root_trusted` 的 **weak“无驱动拒绝”定义**（`board/lubancat4/package/LinkStubs.c` + `scripts/build-link-stubs.py`，由 `CONFIG_XNU_EXTRA_LD_ARCHIVES` force-load）：
  - 返回 `0`，即 `bsd_init` 保持 `require_rootauth = TRUE`（未密封 root 仍被拒绝）；不伪造“已验证 root”；
  - 将来接入真实 `libRk3588Emmc.a` 时由强符号覆盖；
  - 与参考板 `UniXNU-opi5plus/package/LinkStubs.c` 同一语义，不是忽略未解析符号。
- 【主机验证】补齐 `build-mockfs-fixture.py` 归档步骤（`CONFIG_XNU_SOURCE_MOCKFS=y` 必需；参考板 opi5plus 同样把它列入 `[kernel].archives`，此前本板列表遗漏）。
- 【主机验证】获取并重建锁定源码：
  - `libpthread-519.120.4`（`apple-oss-distributions/libpthread @ c0e60fb5ecfc54cf379c261d3f9572cc22ded891`）：从 codeload 精确提交归档（SHA-256 `9b64cb4a...a02c17`）重建完整树，Git 树哈希与 GitHub API 一致（`b019b83f...`），提交对象哈希与原提交一致，`git status` 干净；
  - `corecrypto-2023`（`ONLYA/corecrypto-2023 @ 11fba65b12d8830630e248dfa8344caf8b065f26`）：见后续链接输入结果；
  - 组件使用本机已有源码/按兼容 revision 放入实验树（见下节）。

## 2. 发现并绕过的组件版本不一致（需后续上游/清单修复）

【主机验证 / 源码确认】实现完整链接时发现本机 `third_party/` 清单、UniXNU `components.toml` 与 SoC 补丁要求并不一致：

| 组件 | `manifests/upstream.tsv` / `third_party` | UniXNU `components.toml` | 实际结果 |
| --- | --- | --- | --- |
| `ArmCpu` | `3c8744fc103254033712706f8c45d31d4e386a72`（2026-12-24） | `42c850d574d20ad2f4e0eda483b2238875b57111`（2026-12-17） | 两者都不兼容 SoC `10df4ce8` 的 `ArmCpu-rk3588-*.patch`（`mmio-sgi` 等上下文在 `signalCPU` 处对不上）；使用 SoC README 指明的 `93a5030c5d983d0ef90f0fca93879d6e36ad1ba8`（2026-10-31）后 4 个补丁全部 `git apply` 成功，`build-arm-driver.py ArmCpu` 通过 `-Werror` 与 arm64/iOS17 审计 |
| `AppleKeyStoreState` | `2051df32d057e101848fee7ed94020df1ddce129`（2026-12-23） | `f08daaacce161c5eb462c5fc29fc3aded248e1a9`（2026-12-21） | 两者都引用 `VNODE_LOOKUP_NOFOLLOW_ANY`，而 XNU 10063 `bsd/sys/vnode.h` 只有 `VNODE_LOOKUP_NOFOLLOW/NOCROSSMOUNT/CROSSMOUNTNOWAIT`，编译失败；使用参考板 2026-11-06 更新记录中的 `8c70daf814aafdf4a3d35e40dde0322655fd0a83`（仅 `NativeKeyStoreEvents.cpp`）后编译与审计通过 |
| `ArmDTPlatform` | `8491e9868afb0571385a875a9c1a4cb3f0dadd18` | `e8bd8d5de395c6cbc00d762c1bef57dbd15a448d` | 现有 `third_party/ArmDTPlatform` 源码编译与 arm64/iOS17 审计通过（未改动 `third_party/`） |
| `SoftwareAES` | `f0a748968973a1eb865d431e358cf1be902dbb11` | 同左 | 一致，编译与绑定通过 |
| `XnuPrelink` | `0ac4483f0ae82dda136c6fb831e43ddeb7924c30` | `dde468a0dc0b9b876c60a4697f8a761c9fd59ddf` | 实验树 `kits/XnuPrelink` 链接到 `third_party/XnuPrelink`（`native_prelink.py` 等可用） |

说明：本轮不直接改 `manifests/upstream.tsv`、`third_party/` 缓存或 UniXNU 源码，以免破坏现有 `check-profile.py`（其校验 UniXNU gitlink 与 `third_party` HEAD 一致）；实验树采用上述兼容 revision，并在 `docs/26` 记录供后续统一更新依赖清单。归档校验和（实验产物）：

| 归档 | 字节 | SHA-256 |
| --- | ---: | --- |
| `build/link-stubs/libLinkStubs.a` | 608 | `4d9698da...3fa58dae` |
| `build/mockfs-fixture/libmockfs_fixture.a` | 204,760 | `fa8398c4...494a786f` |
| `build/armdt-platform/libArmDTPlatform.a` | 206,568 | `c5ef3db0...69cf0c6` |
| `build/armcpu/libArmCpu.a` | 263,080 | `2ffa6ae3...d6393427` |
| `build/apple-key-store-state/libAppleKeyStoreState.a` | 277,888 | `511120cb...56de021f` |
| `build/software-aes/libSoftwareAES.a` | 237,640 | `d6265a37...f60342` |
| `build/libpthread-kernel/libpthread_kernel.a` | 55,912 | `bc72f4cb...5f4042` |

## 3. 归档构建结果

- 【主机验证】`link-stubs`：`xcrun nm -m` 确认 `_native_emmc_root_trusted` 为 `weak external`，归档 608 B，SHA-256 `4d9698da...3fa58dae`。
- 【主机验证】`mockfs-fixture`：3 个 XNU mockfs 源（`mockfs_fsnode`、`mockfs_vfsops`、`mockfs_vnops`）编译通过，归档 204,760 B，SHA-256 `fa8398c4...494a786f`。
- 【主机验证】`ArmDTPlatform`：`-Werror` 与 arm64/iOS17 对象审计通过，归档 206,568 B，SHA-256 `c5ef3db0...69cf0c6`。
- 【主机验证】`ArmCpu`：在兼容 revision `93a5030` 上依次应用 `boot-cpu-slot`、`mmio-sgi`、`sep-asm`、`startcpu-clean` 四个 SoC 补丁全部成功，`-Werror` 与对象审计通过，归档 263,080 B，SHA-256 `2ffa6ae3...d6393427`。
- 【主机验证】`AppleKeyStoreState`：兼容 revision `8c70daf` 编译与对象审计通过，归档 277,888 B，SHA-256 `511120cb...56de021f`（当前 board 无显示/KeyStore 探针归档，未在此最小内核 link 的额外 archive 列表中传入；保留 archive 供后续统一）。
- 【主机验证】`SoftwareAES` + bindings：`NativeAES.cpp` 通过 `-Werror`/对象审计；`build-software-aes-bindings.py` 输出 `PASS: native AES bound with the recorded original-kernelcache addresses`，归档 237,640 B，SHA-256 `d6265a37...f60342`。
- 【主机验证】`libpthread_kernel.a`：3 个真实 C 源（`kern_init.c`、`kern_support.c`、`kern_synch.c`）+ `source_pthread_bootstrap.o` 全部编译通过；报告 `missing_kernel_names=[]`，冲突符号 `_current_uthread`/`_pthread_kern` 已隔离；归档 55,912 B，SHA-256 `bc72f4cb...5f4042`。
- 【主机验证】`corecrypto-2023`（`ONLYA/corecrypto-2023 @ 11fba65b12d8830630e248dfa8344caf8b065f26`）：
  - 完整 codeload tar 下载多次超时/中断（15 分钟仅收到 35 MB 后部分覆盖），最终改为按 GitHub API 递归 tree 精确清单逐文件从 jsDelivr 获取非测试源码（1,346 个文件）+ 目标所需的 2 个 `ccrng` test 源（`ccrng_rsafips_test.c`、`ccrng_ecfips_test.c`）+ 3 个 `ccrng/corecrypto/*test.h` + 2 个 `cc_fips/test_vectors/*.kat`；每个文件均以 Git blob SHA-1 与 GitHub API 清单逐字节校验；
  - 本地重建完整树对象并验证根 tree SHA 与 API 一致（`28bd21a8cee656dfe58174fa549a7f522333c7d1`）；重建带 PGP `gpgsig` 的原始提交对象，SHA 精确等于锁定提交 `11fba65b...`；未下载的 484 个大测试数据/测试代码 blobs 通过 `git update-index --skip-worktree` 保持索引对齐，`git status --porcelain` 为 0；
  - 编译 `corecrypto_kext` target 的 **529 个 C 源**（`CC_USE_ASM=0`）：
    - 普通归档 `libcorecrypto_kernel_noasm.a`：924,784 B，SHA-256 `7a4a29cbd045a3850f9c3437c16979b7a0e8a4e4e6bc61d07b2e630134363c29`，0 失败，`missing_kernel_names=[]`，与内核重复符号 63 个；
    - 命名空间归档 `libcorecrypto_kernel_noasm-namespaced.a`：927,664 B，SHA-256 `336fb4af55a91c4a38813b98a648fa686c861989d8ba73c46d88c256c8ef6697`，0 失败，`missing_kernel_names=[]`，与内核重复符号 **0** 个；
  - 两归档均通过 `kernel_target.check_object` 的 arm64/iOS17 审计。

## 4. 完整链接（`XNU_BOOTSTRAP=0`）

- 【主机验证】执行 `source /tmp/opencode/xnu-env.sh && bash scripts/build-xnu-4k-baseline.sh`（`XNU_BOOTSTRAP=0`，`XNU_EXTRA_LD_ARCHIVES` 含 `-Wl,-force_load,<tree>/build/link-stubs/libLinkStubs.a`），退出码 **0**，耗时约 `1.8s`（增量链接，仅重建 `KernelConfigTables.cpo` 与链接/后处理），日志 `experiments/r2/logs/full-link-attempt1.log` 共 `559` 行，0 个编译器/链接器错误、0 个未定义符号。
- 【主机验证】实际传入内核链接的额外归档（来自 `mach.development.bcm2837.link/mach.development.bcm2837.linkarchives`）：
  - `libfirehose_kernel.a`
  - `build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a`
  - `-force_load build/armdt-platform/libArmDTPlatform.a`
  - `-force_load build/armcpu/libArmCpu.a`
  - `-force_load build/software-aes/libSoftwareAES.a`
  - `-force_load build/libpthread-kernel/libpthread_kernel.a`
  - `-force_load build/mockfs-fixture/libmockfs_fixture.a`
  - `-force_load build/link-stubs/libLinkStubs.a`
- 【主机验证】生成的本地内核 Mach-O：

| 产物 | 字节 | SHA-256 | 格式 |
| --- | ---: | --- | --- |
| `mach.development.bcm2837`（strip 后） | 14,390,864 | `17cbdaee8e652521aee6b95f0afb50769adb05d7ed734cd280fb74fdb73d0310` | Mach-O 64-bit arm64 executable，flags `NOUNDEFS\|PIE` |
| `mach.development.bcm2837.unstripped.noctf` | 18,165,728 | `b49c423302cb30d1f0f3d7ec770d1b138fc22ebc1797b8ac4a8e1cac5f5ce576` | 同上，含符号/调试信息 |
| `mach.development.bcm2837.unstripped` | 18,165,728 | `b49c423302cb30d1f0f3d7ec770d1b138fc22ebc1797b8ac4a8e1cac5f5ce576` | 与 `.noctf` 同内容 |

- 【主机验证】Mach-O 结构核对：`file` 识别为 `Mach-O 64-bit arm64 executable, flags:<NOUNDEFS|PIE>`；`ncmds=25`、`sizeofcmds=5,696`、flags `0x200001`；`__TEXT` 段 `vmaddr=0xfffffff007004000`，与构建参数 `ARM64_LINK_ADDR` 一致；全局定义符号 `22,599` 个；`xcrun nm -m` 确认 `_mockfs_mountroot` 已由 mockfs 归档提供（`__TEXT_EXEC,__text external`），`_native_emmc_root_trusted` 为 `weak external`（无 eMMC 驱动拒绝语义）。
- 【主机验证】新增 `scripts/remote/verify-xnu-kernel-link.py` 核查上述产物：`kernel exists`/`arm64 MH_EXECUTE`/8 个归档全部存在/无未定义符号/无编译器与链接器错误全部 `true`，报告位于 `experiments/r2/analysis-link/report.json`。链接器仅保留两条无害警告（`-L.../usr/local/lib/kernel/platform` 目录不存在、`-F/System/Library/Frameworks/` 不存在），与 bootstrap 阶段一致。

## 5. 复现与环境说明

- 实验环境变量：
  - 工具链：`CROSS_CLANG=$CAT_ROOT/toolchain/unixnu-linux/llvm/bin/clang`、`CLT_PREFIX`、`XCTOOLCHAIN_PREFIX`、`XNU_TOOLCHAIN_BIN`、`PATH`/`LD_LIBRARY_PATH` 包含项目 `toolchain/local*` 与 `toolchain/unixnu-linux`；
  - 内核配置：`XNU_SOURCE_CORECRYPTO14=1`、`XNU_SOURCE_PTHREAD=1`、`XNU_ARM_DT_PLATFORM=1`、`XNU_ARMCPU=1`、`XNU_NATIVE_AES=1`、`XNU_SOURCE_MOCKFS=1`、`XNU_NATIVE_ARCH_TIMER=1`、`XNU_NATIVE_PAN=1`、`XNU_TRUST_CACHE_RUNTIME=1`、`XNU_NATIVE_CS_HASH_CACHE=1`、`XNU_CRYPTO_BOOTSTRAP=prelinked`、`XNU_EXTRA_LD_ARCHIVES="-Wl,-force_load,$TREE/build/link-stubs/libLinkStubs.a"`；
  - 运行时适配：`MAKEFLAGS` 覆盖 `XCRUN/HOST_CODESIGN/HOST_OS_VERSION/PLUTIL`、实验树 `doconf` shebang 改为 `#!/usr/bin/env -S tcsh -f`（同 `docs/19`）；
  - 非完整 codeload 场景的 corecrypto 源：按 GitHub API tree 逐文件校验 blob SHA 后重建精确 commit 树/提交对象（`git rev-parse HEAD` 与 `git status` 均符合 `build-corecrypto-14.py` 要求）。
- 复现命令（在已准备实验树与归档后）：

```bash
source /tmp/opencode/xnu-env.sh
cd "$TREE"
XNU_BOOTSTRAP=0 bash scripts/build-xnu-4k-baseline.sh
python3 -B "$CAT_ROOT/experiments/r2/deliverable-repo/scripts/remote/verify-xnu-kernel-link.py" \
  --tree "$TREE" --log "$CAT_ROOT/experiments/r2/logs/full-link-attempt1.log" \
  --out "$CAT_ROOT/experiments/r2/analysis-link"
```

- 产物与日志主要位于 `experiments/r2/logs/archives/`、`experiments/r2/logs/full-link-attempt1.log`、`experiments/r2/analysis-link/report.json`（均未进入 Git）。

## 6. 边界与下一步

- 【主机验证】本轮完成了从“1,010 个编译对象”到 **原生 arm64 MH_EXECUTE 内核文件** 的跨越；这是完整内核链接成功，不是可启动镜像：尚未进行 `XnuPrelink`、IPSW kernelcache 绑定、ADT/DTB/trustcache/payload 打包，也未经 QEMU 或实机启动验证。
- 【尚未确认】`docs/26` 发现的组件版本 pin 不一致（`ArmCpu`：manifest/catalog 均与 SoC 补丁不兼容；`AppleKeyStoreState`：新 revision 使用 XNU 10063 不存在的 `VNODE_LOOKUP_NOFOLLOW_ANY`；`ArmDTPlatform` 使用现有 revision 可编译但 catalog/manifest 不同）需要后续统一修订 `manifests/upstream.tsv`、`third_party` 缓存、`UniXNU/components.toml` 或补丁系列，不能把实验树的临时兼容 revision 当作长期锁定版本。
- 【尚未确认】`_native_emmc_root_trusted` 当前为 weak 拒绝定义（返回 0），完整链接虽成功但任何未密封 root 仍按 XNU 原有 `require_rootauth` 被拒绝；只有后续接入经过审计的 `Rk3588Emmc` 或为驱动创建正式条件/配置开关，才可改变 root 信任行为。
- 【下一步】按路线图：在独立外部 TF 卡上只读启动 `uefi-launcher.img`，串口采集真实 `MEMMAP:` 与 `CatintoshProbe` 寄存器；在此之前继续保留 `board/lubancat4` 的 `example=true`、`dram_size=0x0`、无 `[userdata]`，不下载 Apple IPSW/不做 prelink、不写盘。
