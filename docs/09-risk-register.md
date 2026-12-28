# 09 风险登记册

持续跟踪影响 Catintosh 项目安全性、可复现性与可行性的已知风险。

| ID | 类别 | 风险描述 | 可能性 | 影响 | 证据 | 缓解措施 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 硬件/安全 | 刷入第三方 `edk2-rk3588-lubancat4` 后，`rkdeveloptool rd 3` 失效，回退 MaskROM 必须物理按键 | 高 | 高 | 【官方文档记录】该仓库 README 警告 | 优先采用 U-Boot 链式启动器（TF 卡），关闭 `RK_NOR_FLASH_ENABLE`；绝不在无恢复方案前写 eMMC |
| R2 | 存储 | 64 GB eMMC 真实字节容量可能低于 `EVB10` 最低需求（`62,537,056,768` B），或逻辑扇区为 4096 B | 中 | 高 | 【主机验证】`check_layout.py` | 实机先采集真实字节数和 `LOG-SEC`；绝不套用参考板分区表 |
| R3 | 硬件差异 | `edk2-rk3588-lubancat4` 基于 16 GB LPDDR4X 开发板测试，本项目为 8 GB，且未区分 LubanCat-4 与 V1 | 中 | 中 | 【官方文档记录】README + 【源码确认】DTS diff | 已确认 `SdramLib` 动态读寄存器探测容量；实机需首先跑 `MemMap` 确认可用段并核对修订版 |
| R4 | 内存/DMA | `Rk3588Emmc` ADMA2 仅支持 32-bit 物理地址（前 4 GiB），若将内核内存窗口放在 `>= 4 GiB`（如 Orange Pi 5）则 DMA 失效 | 高 | 高 | 【源码确认】`EmmcHost.h` | 设计 LubanCat-4 时参考 `EVB10`，将内核窗口或 bounce buffer 严格限制在 4 GiB 以下 |
| R5 | 硬件/eMMC | 在 UEFI 中重写 eMMC pinconf（驱动强度/上下拉）会触发 HS400 ES 下 `SError` 崩溃 | 中 | 高 | 【源码确认】`edk2-rk3588-lubancat4` `RockchipPlatformLib.c` 注释 | 保持 `SdhciEmmcIoMux()` 不修改 pinconf，实机对比 vendor DTB 状态 |
| R6 | 架构 | RK3588S（ARMv8.2）大概率缺失 `FEAT_PAuth`（PAC），无法运行 `arm64e` 的 macOS 27 / iPadOS 27 | 高 | 中 | 【官方文档记录】`arm64e.md` + 【技术推测】 | 主线锁定 `ipados-17.7.11-21H461`（`arm64` 4 KiB），待实机探针确认 `ID_AA64ISAR1/2_EL1` |
| R7 | 构建/网络 | 远端 `<REMOTE_HOST>` 直连 GitHub 下载速率约 `~83 KB/s`，拉取 `edk2`、`llvm-project` 完整源码与子模块极慢 | 高 | 中 | 【主机验证】`curl` 实测 `codeload.github.com` | 仅按需浅拉/下载 tarball 或精准单文件（如 `rkbin`）；对大型源码（LLVM）评估离线预取或定时窗口 |
| R8 | 构建/权限 | `UniXNU/scripts/linux/setup-toolchain.py` 硬编码要求 root 并写入 `/usr/bin`，无 sudo 服务器无法直接运行 | 高 | 高 | 【源码确认】`setup-toolchain.py` | 重写/封装为用户目录前缀方案，用 `apt-get download` + `dpkg-deb -x` 补齐开发头文件，垫片置于 `$PREFIX/bin` |
| R9 | 构建/环境 | 共享主机仅限 12 GiB high / 16 GiB max 与 100 GB 磁盘，LLVM 源码构建与 `macOS 27` 210 GiB seed 易超限 | 中 | 高 | 【主机验证】cgroup 实测 + `macos.md` | LLVM 构建强制 `LLVM_TARGETS_TO_BUILD=AArch64`、`-j6`、`LLVM_PARALLEL_LINK_JOBS=1`，编完即删中间 tree；拒绝构建 210 GiB seed |
| R10 | 工具链 | Windows 本机仅装 PowerShell 5.1，现有 `scripts/local/*.ps1` 声明 `#requires -Version 7.0` | 高 | 低 | 【主机验证】环境探测 | 使用原生 OpenSSH/Git 调用或后续安装 PowerShell 7；明确记录于 `02-remote-development.md` |
| R11 | 硬件/GPU | `Mali-G610` 若未在 ExitBootServices 前上电并释放复位，XNU 驱动读寄存器会挂起总线 | 中 | 中 | 【官方文档记录】`edk2-rk3588-lubancat4` `amp-wifi` 分支说明 | 后期接入 GPU 时先审阅 `amp-wifi` 补丁，或由内核端正确走电源域上电时序 |
| R12 | 上游一致性 | 三个 RK3588 参考板锁定的 `UniXNU-rk3588-common` commit 各不相同，直接混合文件易导致补丁上下文失配 | 中 | 中 | 【源码确认】三份 `feeds.toml` | 明确锁定单一 commit 并在补丁应用测试时逐一校验 |
