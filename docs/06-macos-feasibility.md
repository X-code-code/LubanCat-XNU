# 06 iPadOS 与现代 macOS 移植可行性评估

本文依据 `UniXNU` 官方中文文档（`docs/zh/porting/arm64e.md` 与 `docs/zh/porting/macos.md`）及已知 RK3588S 硬件架构，客观评估 Apple 操作系统目标版本的可行性。

## 1. 当前首选路线：iPadOS 17.7.11（`arm64`）

- 【源码确认】`UniXNU/profiles/os/ipados-17.7.11-21H461/profile.toml` 锁定：
  - 架构：`arm64`（无 PAC 依赖）
  - 页大小：`4096` 字节（4 KiB）
  - 内核：XNU `10063.141.1`（Darwin `23.6.0`，commit `d8b80295118ef25ac3a784134bcf95cd8e88109f`）
  - 对应参考固件产品：`iPad7,1`（`j120ap`），`build 21H461`
- 【官方文档记录】`UniXNU/docs/zh/porting/arm64e.md` 明确指出：没有 PAC 的设备继续使用 `arm64`；iOS 与 iPadOS 18 是最后支持 `arm64` 的版本，iOS 与 iPadOS 27 仅提供 `arm64e`。
- 【官方文档记录】Orange Pi 5（同为 RK3588S）与 EVB10（RK3588）已在社区参考仓库中记录使用 `ipados-17.7.11-21H461` 进入 `launchd` / 图形用户空间。
- **阶段边界**：本阶段不下载 IPSW 固件，因此上述结论仅代表技术路线可行性成立，不代表 LubanCat-4 已验证运行。

## 2. 现代 macOS（`macos-27.3-26C5035r` / `arm64e`）阻碍评估

### 2.1 硬件架构硬约束：`FEAT_PAuth`（PAC）

- 【官方文档记录】`UniXNU/docs/zh/porting/arm64e.md` 列出的 `arm64e` 必要条件：
  1. 每个启用的 CPU 实现 `FEAT_PAuth`（地址密钥与通用密钥：`ID_AA64ISAR1_EL1` 的 `APA`/`API` 与 `GPA`/`GPI` 非零，或 `ID_AA64ISAR2_EL1` 的 `APA3` 与 `GPA3` 非零）；
  2. EL1 下可写五组密钥寄存器（`APIAKey`/`APIBKey`/`APDAKey`/`APDBKey`/`APGAKey`）且不陷入；
  3. EL1/EL0 执行 `PACIA`/`AUTIA` 正常且不陷入（无 `HCR_EL2.APK`/`API` 拦截）；
  4. 原生 4 KiB 一级翻译与已有 SoC 支持。
- 【技术推测】RK3588S 采用 4×Cortex-A76 + 4×Cortex-A55（ARMv8.2-A），而 `FEAT_PAuth` 是 ARMv8.3-A 特性，预计**不具备原生 PAC 硬件**；因此极可能**无法运行**要求 `arm64e` 的 `macos-27.3-26C5035r` 或 iPadOS 27。
- 【尚未确认】必须在后续硬件阶段使用 `src/uefi_probe.c`（读取 `ID_AA64ISAR1_EL1` 等寄存器）或 `collect-board-info.sh` 在目标 LubanCat-4 实机上核实所有 8 个核心的真实寄存器值后，才能将此判断升级为实机定论。

### 2.2 构建宿主约束

- 【官方文档记录】`UniXNU/docs/zh/porting/macos.md` 指出 `macos-27.3-26C5035r` 需要：
  - 装有 Xcode 和 macOS SDK 的 Mac 主机；
  - `sudo` 权限制作 210 GiB Data 卷 seed 与只读枚举 Metal 库；
  - `chip_id = 6050`（`Mac17,11`）身份模拟及 `boot_shims`。
- 【主机验证】本项目远程 Ubuntu 工作站无 Xcode、无 macOS SDK、无 `sudo`，磁盘项目预算仅 100 GB（连 210 GiB Data seed 均无法容纳）。

### 2.3 替代研究思路（低优先级）

- 【技术推测】若未来确实要探索桌面 Apple 环境，更现实的研究方向是评估仍支持非 PAC 或旧式 `x86_64`/特定 `arm64` 兼容路径的可行性，或先停留在 `iPadOS 17.7.11`（`arm64`）与原生 XNU 命令行/图形能力验证上，待确认硬件寄存器与社区生态进展后再行决策。

## 3. GPU 与图形栈可行性简评

- 【源码确认】`Ken-u/Mali`（`7167b67ccb`）与 `Ken-u/MaliMetal`（`ed4d549635`）面向 RK3588 Mali-G610（Valhall CSF），采用 PanVK（Mesa Vulkan 补丁集）+ Rust 桥接层（`NativeMetalBridge.rs`）+ `NativeMaliMetalPlugin.mm` 将 Metal 调用转译到 Mali-G610。
- 【源码确认】`MaliMetal` 额外依赖特定 `mali_csffw.bin` 固件（需核实 LubanCat-4 BSP 版本）、Rust `1.98.0` + `rust-src` 及 Mesa/LLVM 编译链。
- 【源码确认】`edk2-rk3588-lubancat4` 的 `amp-wifi` 分支提示：XNU 下访问尚未上电/释放复位的 Mali-G610 寄存器会导致总线挂起。
- **优先级结论**：图形加速应排在 UEFI、UART、XNU 最小启动、SMP、存储和基础 GOP 显示稳定之后。
