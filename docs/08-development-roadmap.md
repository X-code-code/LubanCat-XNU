# 08 分阶段开发路线图（纯软件与后续实机）

本文细化 [ROADMAP.md](../ROADMAP.md) 的工程里程碑、前置条件与退出判据。当前项目处于 **阶段 0–1（纯软件与主机验证）**，严禁提前进入实机写盘步骤。

## 阶段总览

| 阶段 | 目标 | 当前状态 | 关键退出判据 |
| --- | --- | --- | --- |
| 0. 工程基线 | 主从工作区、SSH 公钥、cgroup 隔离、单向同步、上游锁定 | 【主机验证】已完成 | `make check` 通过、SHA-256 归档 |
| 1. 固件研究与构建 | 审计 `edk2-rk3588-lubancat4`，复现无 sudo EDK2 交叉编译，规划 `DarwinBoot` 集成 | 【主机验证】基础 `DEBUG` 固件已编通并校验 339/339 PE32+；待集成 `UniXNU`/`DarwinBoot` 与 `-L` 启动器 | 生成可解析的 `BL33_AP_UEFI.Fv` 与 `RK3588_NOR_FLASH.img` 并记录 SHA-256（已完成基础版） |
| 2. XNU Linux 工具链 | 无 sudo 构建前缀下搭建/评估 `llvm`（XNU 补丁）、`cctools-port`、`mig`、`iig`、`lzfse` | 【当前受阻】除定制 Clang 外全部工具已构建验证；定制 Clang 待独立窗口拉取 LLVM | `xcrun clang` 支持 `__builtin_xnu_type_summary`，能编译 XNU 开源核心对象 |
| 3. 板级适配雏形 | 建立符合 `UniXNU` schema v2 的 `board/lubancat4/` 与配置/DTS 校验测试 | 【主机验证】草稿已完成并通过解析与 DTS 拓扑检查（见 [13-lubancat-board-port.md](13-lubancat-board-port.md)） | `defconfig`、`status --json`、DTS 编译校验通过 |
| 4. 实机只读采集（未来） | 保留板上 Ubuntu，运行只读采集脚本与 UART 监控 | 未开始（禁止上板） | 取得真实硬件修订、CPU 寄存器、eMMC 字节容量、扇区大小与运行 DTB 摘要 |
| 5. 外部介质最小启动（未来） | 用 TF 卡 + U-Boot 启动器（不动 eMMC）跑 `CatintoshProbe.efi` 与 `MemMap` | 未开始 | 取得串口 `MIDR_EL1`/`ID_AA64ISAR1_EL1`/`CNTFRQ_EL0`/`MEMMAP:` |
| 6. 最小 XNU 与 SMP（未来） | UART2 输出、定时器、GICv3、EL2->EL1、8 核 SMP、内存根盘 | 未开始 | 无 panic 进入内核控制台并完成从核唤醒 |
| 7. eMMC 与 iPadOS 实验（未来） | 验证 `Rk3588Emmc` 只读挂载、再决定持久化与独立备份方案；评估 iPadOS 17.7.11 用户空间 | 未开始 | 独立备份 + 确认方案 + 只读挂载通过 |
| 8. 显示、输入、网络、GPU（未来） | HDMI GOP -> VOP2、USB HID、USB/GMAC 网卡、Mali-G610 / Metal | 未开始 | 各外设独立里程碑验证 |
| 9. macOS 可行性闭环（未来） | 基于实测 `ID_AA64ISAR1/2_EL1` 正式裁定 `arm64e` / macOS 路线 | 未开始 | 出具实机硬件证据结论 |

## 阶段执行纪律

- 每一阶段均需在 `PROJECT_STATUS.md` 中更新进展、证据等级、阻碍与下一步。
- 在具备完整备份、独立恢复方案（MaskRom 验证）与用户明确指令前，不触碰板上 eMMC、SPI 与分区表。
- 在完成阶段 6（最小 XNU）之前，不下载大型 Apple IPSW 或投入 MaliMetal Rust 工具链。
