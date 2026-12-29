# 34 · 可复现 source 构建与组件版本治理审计

日期：2026-12-29  
范围：纯主机侧；记录第 9 轮独立构建环境、从空 staging 的两次干净构建、归档哈希、组件 manifest/catalog/实际版本差异与后续修复建议。未修改 `manifests/upstream.tsv`、`third_party/` 或 `scripts/remote/check-profile.py`。

## 1. 固定构建环境与从空 staging 复现

- 【主机验证】`scripts/remote/build-xnu-source-kernel.sh` 是第 9 轮的可复现构建入口（`bash -n` 与契约测试通过）：
  - 工具链固定：`CROSS_CLANG=$CAT_ROOT/toolchain/unixnu-linux/llvm/bin/clang`（实际编译器 `.../llvm/bin/clang-24`，SHA-256 `2e30548b485b3112f1be37eb1094b4c7b31db9d16e9c4a91e36d4050ff8bf942`，`clang version 24.0.0git`）；`tcsh`（`local-extra/bin`）配合实验树内 `SETUP/config/doconf` 的 `#!/usr/bin/env -S tcsh -f` 适配；`unifdef`、`XCRUN/HOST_CODESIGN/PLUTIL` 指向项目内无 `sudo` 包装；
  - Make 变量覆盖：`MAKEFLAGS="XCRUN=... HOST_CODESIGN=... HOST_OS_VERSION=23.6.0 PLUTIL=..."`，`ZERO_AR_DATE=1`，`JOBS=6`（脚本强制 1–8）；无 CUDA/GPU、无 `sudo`、无联网命令；
  - P0 开关：`XNU_CRYPTO_BOOTSTRAP=source`、`XNU_SOURCE_CORECRYPTO14=1`、`XNU_NATIVE_AES=0`、`XNU_ARMCPU=1`、`XNU_ARM_DT_PLATFORM=1`、`XNU_SOURCE_PTHREAD=1`、`XNU_SOURCE_MOCKFS=1`、`XNU_NATIVE_ARCH_TIMER=1`、`XNU_NATIVE_PAN=1`、`XNU_TRUST_CACHE_RUNTIME=1`、`XNU_NATIVE_CS_HASH_CACHE=1`、`XNU_BOOT_PROGRESS=0`；
  - 依赖与源码 pin 校验：出错的 `xnu-work`/`refer/*` Git HEAD、corecrypto tree、`drivers/ArmCpu`（`93a5030`）、`drivers/ArmDTPlatform`（`8491e986`）、`drivers/SoftwareAES`（`f0a7489`）、`AppleKeyStoreState` 源文件 SHA-256、`cache/` 三个 tar 包 SHA-256 不匹配即中止；
  - 归档构建顺序固定：link-stubs → mockfs-fixture → libpthread → corecrypto plain → corecrypto namespace → ArmDTPlatform → apply-armcpu-patches → ArmCpu → AppleKeyStoreState（不构建 SoftwareAES）；
  - 最终链接后调用 `seal-source-crypto-kernel.py` 并运行 `verify_xnu_source_kernel.py`；任何一项失败非 0 退出。
- 【主机验证】`--clean` 会删除且仅删除 `$TREE/build`、`$TREE/.cache/fakeroot`、`$TREE/.cache/libpthread-work`、`$TREE/.cache/libdispatch-work`；保留 `.cache/xnu-work`、`refer/*`、`drivers/*` 源输入。一次空 staging 构建约 1 分 45 秒（4 可见核上 `JOBS=6`），脚本自动重建 `availability.pl`、重新安装 fakeroot 头文件、重新生成 `libcc_kext.a` 与 `libfirehose_kernel.a`、编译 1,010 个 XNU 对象并链接封装。
- 【主机验证】两次连续 `--clean` 构建（`experiments/r9/logs/repro-a/` 与 `repro-b/`）：
  - 两者最终 sealed/noctf/strip/`.crypto-hmac.json` SHA-256 逐项一致（见 [30](30-source-crypto-kernel.md) 表与第 5 节）；
  - 两者全部归档哈希一致，证明当前树路径/账号下对象编译、归档、链接与封装可重复；
  - 关键修复：XNU `config/newvers.pl:162–163` 支持 `KERNEL_BUILD_DATE` 与 `KERNEL_BUILD_OBJROOT` 覆盖，脚本将其固定为 `Tue Dec 29 00:00:00 UTC 2026` 与 `ios-obj/DEVELOPMENT_ARM64_BCM2837`。未固定时链接时间会进入 `version.c` 的 `__TEXT,__const`，同时 ld64 内容派生 `LC_UUID` 随之变化；固定后两次构建连 `LC_UUID` 也一致。
  - 【尚未确认】`newvers.pl` 的 `KERNEL_BUILDER` 仍取自 `whoami`（当前项目账号）。换账号的比特级复现尚未测试，需要固定 builder 或上游扩展；可复现结论仅针对同一账号、同一树路径、固定日期。构建日志位于 `experiments/r9/logs/repro-{a,b}/`（含 `environment.txt`、`bootstrap.log`、`link.log`、`archives/`、`verify/`），不进入 Git。
- 【主机验证】r2 保留：全流程结束后 `experiments/r2/tree-lubancat4/` 的 `mach.development.bcm2837` / `.unstripped` / `.unstripped.noctf` SHA-256 仍为 `17cbdaee…73d0310` / `b49c4233…f5ce576` / `b49c4233…f5ce576`，r2 的 `.crypto-bootstrap-mode=prelinked` 未改。

## 2. 组件版本清单与已发现的锁不一致

【主机验证 / 源码确认】`manifests/upstream.tsv`、`third_party/UniXNU/components.toml`（catalog）与独立实验树实际使用的版本由 `scripts/remote/audit_version_governance.py` 只读比对：

| 组件 | manifest pin | catalog pin | r9 实际使用 | 链接入内核 | 处置/备注 |
| --- | --- | --- | --- | --- | --- |
| `xnu-ipados` | `d8b80295…88109f` | —（OS profile 管理） | `d8b80295…88109f` | 是 | 71 项 LubanCat-4 补丁；工作树 78 个修改 + 24 个未跟踪（Linux 适配/恢复头文件/补丁新增）；`xnu-patches.list` SHA-256 `d36749395f20b2f4fb125b18be5982950f88f7a803a8346179fcaa9a68c986af`（71 行）；`git diff --binary` SHA-256 `461514e6590485e278d6fe6c72586d289a9d54b49d74cab7823774dad7253adf` |
| `ArmCpu` | `3c8744fc…4e386a72` | `42c850d5…b57111` | **`93a5030c…36ad1ba8`** + 4 个 SoC 补丁 | 是 | manifest/catalog 均不兼容 SoC `10df4ce8` 的 `ArmCpu-rk3588-*.patch`；采用 SoC README 指定 revision；补丁后 diff SHA-256 `6a7e7eae…a3df3e0`；源 tar SHA-256 `67bb4a59a23c1b75701b9566dcebbaf926c075db9ce4e76c1a75f1b5f572d072` |
| `AppleKeyStoreState` | `2051df32…1ddce129` | `f08daaac…d248e1a9` | **`8c70daf8…2655fd0a83`** | 否 | 两锁版本均引用 XNU 10063 不存在的 `VNODE_LOOKUP_NOFOLLOW_ANY`；采用参考板记录兼容 revision；源 tar SHA-256 `b4cf75089d84f9422f3dc676aba3bc6752f4dc867f36b8daa907f8c96e3e3fdb`；源文件 SHA-256 `9a25c253…ac55460a`；归档已编译但本最小内核未链接 |
| `ArmDTPlatform` | `8491e986…f0dadd18` | `e8bd8d5d…d15a448d` | `8491e986…f0dadd18` | 是 | 使用 manifest/现有 `third_party` 版本；编译/审计通过；源文件 SHA-256 `9a87dab1…cec66ac` |
| `SoftwareAES` | `f0a74896…2dbb11` | `f0a74896…2dbb11` | 未构建/未链接 | 否 | `XNU_NATIVE_AES=0`，source 模式不启用 NativeAES 绑定；源文件 SHA-256 `7bf55cb0…8755479` |
| `XnuPrelink` | `0ac4483f…beb7924c30` | `dde468a0…fd59ddf` | 未使用 | 否 | source 模式无 IPSW/prelink；manifest 与 catalog 不一致，留待统一 |
| `DarwinBoot` | `e27fa7b0…96b51c` | `980cb3c6…acbd07` | 未作为内核输入（仅主机交接检查） | 否 | manifest 与 catalog 不一致；主机 `check_native_handoff.py` 用现有 `third_party/DarwinBoot` 测试通过 |
| `GopFramebuffer` | `526b52c1…f4d24b` | `46de7847…bb9811a` | 未使用 | 否 | manifest 与 catalog 不一致；本板最小无显示内核 |
| `Rk3588Emmc` | `f871660b…8522aa` | — | 未链接 | 否 | 无 eMMC 持久化驱动，也无独立 WDT keeper，见 [33](33-watchdog-handoff.md) |

- 【主机验证】manifest 与 catalog 共同列出的 7 个组件中 **6 个不一致**：`AppleKeyStoreState`、`ArmCpu`、`ArmDTPlatform`、`DarwinBoot`、`GopFramebuffer`、`XnuPrelink`；只有 `SoftwareAES` 一致。本审计预期并记录此集合（`manifest_catalog_mismatches_as_recorded=true`），没有通过改清单来“消除”差异。
- 【主机验证】`components.toml` 在独立树内仍是到 `third_party/UniXNU/components.toml` 的只读符号链接；`manifests/upstream.tsv` 与 `third_party/` 未被修改；交付仓库 `scripts/remote/check-profile.py` 保持原文件（SHA-256 `9b0e198c4eb3f94eb81d5bfe6994f59dab6d76fcdbe8f5c93fd50b0491ca2166`），未放宽任何校验。
- 【源码确认】本轮没有把实验用兼容版本写回 `manifests/upstream.tsv` 或 `third_party/` 缓存；它们只存在于隔离的 `experiments/r9/tree-lubancat4/`。主线统一修复必须另行审查：至少更新 `ArmCpu` 与 `AppleKeyStoreState` 的 SoC/板级兼容 revision 与对应补丁上下文，核对 `ArmDTPlatform`/`XnuPrelink`/`DarwinBoot`/`GopFramebuffer` 的 catalog 与 manifest 差异，并保留 `check-profile.py` 对 gitlink/完整性的严格校验。

## 3. r9 归档与缓存哈希（同一树路径/账号下两次干净构建一致）

| 产物 | 链接 | 字节 | SHA-256 | 路径无关稳定 |
| --- | --- | ---: | --- | --- |
| `build/link-stubs/libLinkStubs.a` | 是 | 608 | `4d9698dadae58bcdd8a0343dbed1ab85a00b53550a12261ac1186e2e3fa58dae` | 是（与 r2 相同） |
| `build/mockfs-fixture/libmockfs_fixture.a` | 是 | 204,760 | `ff76d3d20bad1905fc81b04022041b93e45e60b3bf38b4b36b08f7aaef783980` | 否（含调试路径） |
| `build/libpthread-kernel/libpthread_kernel.a` | 是 | 55,912 | `8ee7b43de0deca071a384c475e5a6e1afa02d3e144ab9ac2b73da251a0cd4323` | 否（调试路径） |
| `build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a` | 是 | 927,664 | `336fb4af55a91c4a38813b98a648fa686c861989d8ba73c46d88c256c8ef6697` | 是（与 r2 相同） |
| `build/corecrypto-2023/libcorecrypto_kernel_noasm.a` | 否（namespace 输入） | 924,784 | `7a4a29cbd045a3850f9c3437c16979b7a0e8a4e4e6bc61d07b2e630134363c29` | 是（与 r2 相同） |
| `build/armdt-platform/libArmDTPlatform.a` | 是 | 206,568 | `d7a5a0ea32d314e9ea442a777c6c6645b9e76cd555e9b3bae9a0d7f5d91292ec` | 否（调试路径） |
| `build/armcpu/libArmCpu.a` | 是 | 263,080 | `d99c0bc630f94158e929fb2a006df1451b50101fe08f2aff270d16a70c907889` | 否（调试路径） |
| `build/apple-key-store-state/libAppleKeyStoreState.a` | 否 | 277,888 | `7207ae31bd4ab350b13fa20ebdf0c2f251a2a815ff6f9600f67f48b823a5067f` | 否（调试路径） |
| `.cache/fakeroot/usr/local/lib/kernel/libfirehose_kernel.a` | 是 | 41,320 | `24532841fa482ffbc293055266faec458ad2ffc656c6073e055f9d8ce7b9c918` | 否（调试路径） |

- 【主机验证】缓存 tar 包：`ArmCpu-93a5030….tar.gz` 14,598 B `67bb4a59…572d072`；`AppleKeyStoreState-8c70daf….tar.gz` 11,681 B `b4cf7508…e3e3fdb`；`libpthread-c0e60fb….tar.gz` 230,874 B `9b64cb4a…636a02c17`；均匹配 `audit_version_governance.py` 记录。
- 【主机验证 / 技术推测】与 [docs/26](26-full-kernel-link.md) 的 r2 归档哈希相比，link-stubs 与 corecrypto（编译命令无 `-g`）逐字节相同；mockfs/ArmDTPlatform/ArmCpu/AppleKeyStoreState/libpthread/firehose 的编译命令含 `-g` 且绝对源码路径从 `experiments/r2/…` 变为 `experiments/r9/…`，DWARF 路径变化导致归档哈希不同（大小相同）。因此这些哈希绑定规范构建树路径，跨路径重建需重新记录；不应把它们混入路径无关的版本摘要。
- 【主机验证】机器可读摘要见 `manifests/r9-source-build.tsv`（组件/归档）与 `experiments/r9/artifacts/version-governance.json`；`audit_version_governance.py` 的全部 9 项检查通过。

## 4. 复现治理审计

```bash
cd "${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}"
source experiments/r9/env-r9.sh
python3 -B experiments/r9/deliverable-repo/scripts/remote/audit_version_governance.py \
  --manifest experiments/r9/deliverable-repo/manifests/upstream.tsv \
  --components "$CAT_ROOT/third_party/UniXNU/components.toml" \
  --tree experiments/r9/tree-lubancat4 \
  --out experiments/r9/analysis-governance \
  --tsv experiments/r9/deliverable-repo/manifests/r9-source-build.tsv
```

- 【交叉引用】组件版本问题与 [docs/26](26-full-kernel-link.md) 一致但更完整；source 模式关闭 NativeAES 后 `SoftwareAES` 不再进入链接闭包，source provider 的真实实现与 POST 证据见 [docs/30](30-source-crypto-kernel.md)；TrustCache 阻断、早期串口与看门狗分别在 [31](31-image4-amfi-trustcache-audit.md)、[32](32-early-serial-and-first-fault.md)、[33](33-watchdog-handoff.md)。
