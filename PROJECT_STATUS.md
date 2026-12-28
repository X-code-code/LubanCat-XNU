# 项目状态

2026-12-28（北京时间），完成纯软件接管与 Phases A–F 大部分交付：**无 `sudo` 成功编译通过 LubanCat-4 `DEBUG` UEFI 固件（`339/339` PE32+ AArch64 模块校验通过）**、**无 `sudo` 编译安装并验证除定制 Clang 外的全部 UniXNU Linux 工具链**、**建立并通过 `board/lubancat4/` 配置与 DTS 拓扑检查**、**补齐 `docs/01`–`13` 全部中文技术研究文档**。本阶段全程未连接、未操作、未烧录任何开发板，未下载大型 Apple IPSW。

## 已验证（主机验证 / 源码确认）

- 【主机验证】Windows 主工作区 `<LOCAL_ROOT>`（`main`）与远端 `<REMOTE_HOST>`（`<REMOTE_USER>`, UID `<UID>`, GID `<GID>`）免密 SSH 联通，cgroup v2 限制全部核验一致（CPU `24-31`, `cpu.max=800000 100000`, `memory.high=12 GiB`, `memory.max=16 GiB`, `memory.swap.max=2 GiB`, `io.weight=50`）。远端项目总占用 **`2,899,409,962` B（约 2.70 GiB / 预算 100 GB）**。
- 【主机验证】`manifests/upstream.tsv` 18 个 Git 仓库、`manifests/lubancat-dts.tsv` 4 个野火 DTS、`manifests/ubuntu-noble.sha256` 12 个基础工具包全部校验通过；新增 `manifests/ubuntu-noble-extra.sha256` 锁定 14 个免 `sudo` 补充包（含 `uuid-dev`, `libbsd-dev`, `libmd-dev`, `libffi-dev`, `python3-pyelftools`, `tcsh`, `unifdef`, `mtools`, `gperf`, `libtool`, `libtool-bin`, `llvm-18`, `llvm-18-dev`, `libclang-18-dev`）。
- 【主机验证】`third_party/xnu-ipados` 完整保留、干净无锁（HEAD `d8b80295118ef25ac3a784134bcf95cd8e88109f`），未做重置或删除。
- 【源码确认】完成 `LemonFan-maker/edk2-rk3588-lubancat4`（HEAD `189a9d32a2e29d39d939eaa5d3ebc01200ca7453`，含 `amp-wifi` Mali-G610 预初始化分支调研）深度分析，核对 I2C/PMIC/eMMC/SD/USB/HDMI 与野火 DTS 一致性及双 DTB 差异（注意 vendor DTB 中 `uart2` 为 `disabled`，且刷入该固件后 `rkdeveloptool rd 3` 会失效），详见 `docs/10-lubancat-edk2-research.md`。
- 【主机验证】`scripts/remote/build-edk2-lubancat4.sh --build --release DEBUG --toolchain GCC --jobs 6` 退出码 `0`（耗时 32 秒），产出 `RK3588_NOR_FLASH.img`（`8,323,072` B / `0x7F0000`，SHA-256 `d43376d4...`）、`lbc-4_EFI.itb`（`5,985,792` B `< 0x6C0000`）、`idblock.bin`、`BL33_AP_UEFI.Fv`（`5 MiB`, 33% Full）、`NOR_FLASH_IMAGE.fd`；`VolInfo`、`fdtget` 与 `339/339` PE32+ AArch64 EFI 模块校验全部通过。详情与 `dt-bindings` 来源差异见 `docs/11-edk2-build.md`。
- 【主机验证】在无 `sudo` 前缀 `toolchain/unixnu-linux/` 下成功编译并冒烟验证：`lzfse`、`iig-port`（`DriverKit-440`）、`swift-corelibs-libdispatch`、`cctools-port 1030.6.3-ld64-956.6`（`ld64` 已成功静态链接最小 `arm64-apple-ios17.0` Mach-O 并经 `lipo`/`nm` 校验）、`bootstrap_cmds-138`（`mig`/`migcom`）、`xnu-host-cc` 及 `xcrun`/`plutil`/`codesign` 垫片（均未触碰 `/usr/bin`）。脚本与详情见 `scripts/remote/build-xnu-linux-tools.sh`、`check-xnu-linux-toolchain.sh` 与 `docs/12-xnu-linux-toolchain.md`。
- 【主机验证】建立 `board/lubancat4/`（`UniXNU` schema v2，`example = true`，未知内存 `memory@0` 与 `dram_size` 保持 `0x0`，未伪造 `[userdata]` LBA，保留原 `console.dts`），通过 `board/lubancat4/scripts/check-board.py` 的 TOML 不变量、DTS 拓扑编译检查与 `UniXNU` 离线解析（`arm64` / `4096` / `ipados-17.7.11-21H461` / 71 项公共补丁）。详见 `docs/13-lubancat-board-port.md`。
- 【主机验证】补齐 `docs/01` 至 `docs/13` 全部中文技术文档并更新 `README.md`、`ROADMAP.md`、`CHANGELOG.md`。
- 【主机验证】完成 GitHub 推送前脱敏与配置参数化（`scripts/local/connection.ps1` 支持 `connection.local.ps1` / 环境变量，`scripts/remote/check-resources.sh` 支持 `CAT_EXPECTED_*` / `CAT_CGROUP_*` 环境变量），本地与远端 Git 提交身份均已统一为 `X-code-code <2462791291@qq.com>`；参数化后的 `check-resources.sh` 已在远端核验通过，远端身份核验结果一致。

## 当前受阻与未完成项

- 【当前受阻】**定制 Clang（含 `__builtin_xnu_type_*` 补丁）尚未编译**：`<REMOTE_HOST>` 直连 `codeload.github.com` 实测仅 `~30–83 KB/s`，下载完整 `llvm-project` 快照耗时较长（30–90 分钟），暂未启动；需在独立时间窗口用 `-DLLVM_TARGETS_TO_BUILD=AArch64 -j6 -DLLVM_PARALLEL_LINK_JOBS=1` 执行。
- 【尚未确认】`edk2-rk3588-lubancat4` 当前编出的是基础 UEFI，尚未集成 `UniXNUPkg` / `DarwinBootPkg` / `UniXNUPlatformLib`（EL2→EL1）/ `UniXNUBootWdtDxe` / `UniXNUMemMapDxe` 及 `-L` U-Boot 链式启动器。
- 【尚未确认】Windows 本机仅装 PowerShell 5.1，`scripts/local/*.ps1` 要求 PowerShell 7；当前同步与校验通过原生 `ssh`/`scp`/`git bundle` 等价执行。
- 【尚未确认】**零实机验证**：LubanCat-4 与 V1 修订版、真实 eMMC 字节容量与逻辑扇区大小、8 GB LPDDR4X 实测 `MEMMAP:`、`ID_AA64ISAR1/2_EL1`（PAC 支持）均待后续硬件阶段只读采集确认。
- 【尚未确认】`dt-bindings` 两份头文件暂来自 `torvalds/linux v6.12` 与 `LubanCat/kernel d841bee356`，后续需与 `devicetree-rebasing @ 0449e8973a` 做字节级比对。

## 下一步建议（纯软件优先）

1. 在已编通的 `edk2-rk3588-lubancat4` 基础上，参照 `uefi-orangepi5` 设计独立 `UniXNULubanCat4` overlay 与 `-L` 启动器版（关闭 `RK_NOR_FLASH_ENABLE`），并在主机完成编译校验。
2. 安排独立窗口拉取 `llvm-project @ 58c46bae2118` 并编译带 `llvm-xnu-builtin-type.patch` 的定制 `clang` 至 `toolchain/unixnu-linux/llvm/`。
3. 待用户明确允许进入硬件阶段后，优先在板上 Ubuntu 运行只读采集脚本，确认硬件修订版、eMMC 真实字节容量/扇区大小及 CPU 特性寄存器，再评估 TF 卡外部启动器实验。
