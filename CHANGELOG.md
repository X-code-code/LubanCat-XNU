# 变更记录

## 2026-12-29

- 完成第 9 轮独立 source 模式 XNU 内核构建与审计（`experiments/r9/`）：在隔离树以 `XNU_CRYPTO_BOOTSTRAP=source`、`XNU_SOURCE_CORECRYPTO14=1`、`XNU_NATIVE_AES=0` 从空 `build/`、空 fakeroot 重建 1,010 对象并完成链接/封装；最终 sealed 内核 18,468,296 B，SHA-256 `7be9db50…3a88f0`，POST HMAC 重算匹配，0 未定义符号；两次干净构建产物哈希一致，r2 树/内核保持不变。完成 Image4/AMFI/TrustCache 初始化审计（默认实现三条 guard，`img4if`/`amfi` 初始 NULL，对象/归档/源码无注册调用者，预期首个确定性阻断 `image4 interface not available`，未伪造/跳过任何检查）、早期串口与 `__start`→首个故障点审计、看门狗 89.48 秒交接模型与独立受限方案主机验证、组件版本治理审计；新增 `build-xnu-source-kernel.sh`、`verify_xnu_source_kernel.py`、`audit_image4_amfi_trustcache.py`、`audit_early_boot.py`、`watchdog_model.py`、`audit_version_governance.py`、`manifests/r9-source-build.tsv`、12 项测试及 [docs/29](docs/29-source-crypto-kernel.md)–[docs/33](docs/33-reproducible-source-build-and-version-governance.md)。本轮未操作开发板、未下载 Apple 固件、未改 `third_party`/上游 manifest/`check-profile.py`、未推送 GitHub；source 内核尚未上板，TrustCache 提供者仍为当前受阻项。默认主机检查 `make check` 通过 73 项 Python 测试和全部脚本/模型检查。
- 回放 4 份原始串口日志的 15 个内存图，补齐 Shell 阶段 2,769 MiB 低地址连续段。修复 DarwinBoot 窗口选址和跨 4 GiB DMA 判定，新增裸内核及临时 ADT 主机检查。新版只读探针增加 `CLIDR_EL1`，尚未上板。见 [docs/28](docs/28-native-handoff-review.md)。
- 完成 LubanCat-4 V1 首次 `COM7` 串口开机日志、U-Boot 2017.09 只读探测、引导区备份校验、`/boot/firmware` 仅新增 2 个启动文件、首次 `UniXNULubanCat4` UEFI 与 `UniXNU 0.1.0` 实机点亮、真实 `MEMMAP:` 采集（`< 4 GiB` 最大连续空闲 `2,774–2,791 MiB`）及 UEFI Shell `CatintoshProbe.efi` EL1 18 项硬件寄存器直读；新增 [docs/27](docs/27-first-real-uefi-and-probe.md)。
- 完成独立 XNU 树完整链接（`XNU_BOOTSTRAP=0`）：补齐 `LinkStubs.c` 无 eMMC 弱拒绝定义、`build-mockfs-fixture.py`、`libpthread`/`corecrypto-2023` 及组件归档，生成 arm64 `MH_EXECUTE` 原生内核 `mach.development.bcm2837.unstripped.noctf`（18,165,728 B，SHA-256 `b49c4233...f5ce576`）与 strip 版（14,390,864 B，`17cbdaee...73d0310`），0 未定义符号/0 编译链接错误；新增 `scripts/remote/verify-xnu-kernel-link.py` 与 [docs/26](docs/26-full-kernel-link.md)，并记录 `ArmCpu`/`AppleKeyStoreState` 等组件版本 pin 不一致待统一修复。
- 完成第 3–8 轮主机侧验证并新增 [docs/20](docs/20-boot-chain-audit.md)–[docs/25](docs/25-display-gpu-usb-net-diff.md)：DarwinBoot→XNU 启动链核对与离线 boot.scr/FV/PE 检查器（`check_boot_artifacts.py`）；MEMMAP 解析与 DarwinBoot 内存窗口/DMA 模型（`memmap_model.py`）；只读 GPT/SHNGROOT 模型（`emmc_gpt_model.py`，无写盘命令）；默认 `make check` 自包含化/资源与错误传播加固/LLVM 清理守卫；UEFI 只读探针审计、主机模拟与串口日志解析器（`audit_uefi_probe.py`、`parse_serial_log.py`）；显示/GPU/USB/网络配置与 DTS 差异对比（`compare_board_features.py`）。全量 `make check` 50 项测试通过，仍保持 `example=true`、`dram_size=0x0`、无 `[userdata]`。
- 新增 [scripts/remote/verify-xnu-bootstrap.py](scripts/remote/verify-xnu-bootstrap.py)、[docs/19](docs/19-xnu-bootstrap-compile.md) 与 [manifests/xnu-bootstrap-objects.tsv](manifests/xnu-bootstrap-objects.tsv)：在独立 XNU 树上完成 `XNU_BOOTSTRAP=1` 真实编译（1,010 个 arm64 Mach-O 对象、1,010 份编译记录、0 个编译器错误，停于 4 个未定义符号），并记录 `native_emmc_root_trusted` 的板级配置/补丁不一致及 `libpthread`/`corecrypto-2023` 等后续完整链接缺口。
- 新增 `scripts/remote/verify-xnu-patches.py` 与 [docs/18](docs/18-xnu-patch-verification.md)：从锁定 bundle 恢复完整 XNU 跟踪树，经 UniXNU 真实解析器复算并逐项重放 71 项 LubanCat-4 补丁（71/71 成功，0 fuzz，两次重放内容一致），同时核对 Orange Pi 5 78 项参考系列差异；新增 [manifests/xnu-patches-lubancat4.tsv](manifests/xnu-patches-lubancat4.tsv) 与参考板清单。
- 完成 RK3588S（LubanCat-4 V1）ARM64 CPU 特性、Linux 6.1 EL0 `MRS` 过滤机制、MMU 4K/16K/64K 页粒度及 `arm64e` 硬件可行性深度审计，新增 [docs/15](docs/15-arm64-cpu-feature-audit.md)、[docs/16](docs/16-mmu-granule-analysis.md)、[docs/17](docs/17-arm64e-hardware-feasibility.md)；扩充只读特权级 UEFI 探针 [src/uefi_probe.c](src/uefi_probe.c) 并通过远端 AArch64 ELF / PE32+ / Mach-O 交叉编译校验。
- 完成 [V1 首次只读勘测](docs/14-board-baseline.md)，记录存储重叠、启动脚本、CPU、内存和外设证据。补全采集脚本对运行树中非标准内存节点、Panthor、FIQ 调试串口和 DSI 的识别及回归测试。

## 2026-12-28

- 新增 `scripts/remote/build-xnu-llvm.sh`；完成带 `llvm-xnu-builtin-type.patch` 的定制 `clang-24`（`AArch64`，`165 MB`）无 `sudo` 编译与 `arm64-apple-ios17.0` + `ld64-956.6` 联调验证（见 `docs/12-xnu-linux-toolchain.md`）。
- 新增 `board/lubancat4/uefi/UniXNULubanCat4/` 与 `scripts/remote/build-edk2-unixnu-lubancat4.sh`；成功交叉编译无 `NorFlashDxe` 的 `-L` 链式启动器版 UEFI（`uefi-launcher.img`、`boot.scr`、`boot-std.scr`、`346/346` PE32+ AArch64 模块通过校验，见 `docs/11-edk2-build.md`）。
- 修正 `scripts/remote/check-xnu-linux-toolchain.sh` 的 `local-extra/usr/lib/llvm-18/` 探测路径；完成两份 `dt-bindings` 头文件与 `devicetree-rebasing @ 0449e8973a` 的核对（`cru.h` 逐字节一致，`power.h` 仅 SPDX 大小写差异）。
- 完成 GitHub 推送前脱敏与配置参数化（提交 `6eebb9e`）。
- 完成纯软件接管与远端环境、cgroup v2 隔离及 18 个上游仓库 / 4 个野火 DTS 核验。
- 新增 `LemonFan-maker/edk2-rk3588-lubancat4` 深度研究文档（`docs/10-lubancat-edk2-research.md`）。
- 新增无 `sudo` 补充包清单 `manifests/ubuntu-noble-extra.sha256`（14 个 `.deb`）与 EDK2 构建脚本 `scripts/remote/build-edk2-lubancat4.sh`；完成 `LubanCat4` `DEBUG` UEFI 固件交叉编译及 FV/FIT/339 个 PE32+ AArch64 模块结构校验（`docs/11-edk2-build.md`）。
- 新增 `scripts/remote/check-xnu-linux-toolchain.sh` 与 `scripts/remote/build-xnu-linux-tools.sh`；无 `sudo` 编译并冒烟验证除定制 Clang 外的全部 UniXNU Linux 工具链（`lzfse`、`iig-port`、`libdispatch`、`cctools-port/ld64-956.6`、`mig`、`xnu-host-cc` 及垫片），记录 `docs/12-xnu-linux-toolchain.md`。
- 建立符合 `UniXNU` schema v2 的 `board/lubancat4/` 草稿板级目录（保留 `console.dts`），通过 TOML 不变量、DTS 拓扑编译及 `UniXNU` 离线解析（71 项补丁），记录 `docs/13-lubancat-board-port.md`。
- 补齐 `docs/01`–`docs/09` 中文技术研究文档并更新 `README.md`、`ROADMAP.md`、`PROJECT_STATUS.md`。
- 初始化 Catintosh 主工作区、安全约定和阶段路线。
