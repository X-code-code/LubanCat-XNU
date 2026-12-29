# 04 macOS 用户空间启动与依赖关系分析

日期：2026-12-29
参考基线：`macOS 14 Sonoma`（`Darwin 23.6.0`）架构与 `UniXNU @ 32f40716dffe` `macos-27.3-26C5035r` 实测补丁清单

## 1. 从当前 XNU 到 macOS 用户空间的完整依赖图

```mermaid
flowchart TD
    UEFI["UEFI + DarwinBoot（已实机验证）"] --> XNU["XNU 10063.141.1 + XNU_TARGET_OS_OSX（须重编）"]
    XNU --> KEXT["macOS 预链接 kext 闭包（含 APFS/AMFI/Sandbox/AppleImage4/IOSurface/IOMFB/IOHID/CoreTrust）"]
    KEXT --> ROOTAUTH["SSV / 根卷认证与角色挂载（OS + Data + VM + Hardware + Preboot + Recovery）"]
    ROOTAUTH --> FIRMLINK["APFS Firmlinks（System 与 Data 双向拼合）"]
    ROOTAUTH --> CRYPTEX["Cryptex1 挂载（SystemOS + AppOS）"]
    CRYPTEX --> DYLD["dyld_shared_cache_arm64e（PAC 硬阻断！）"]
    FIRMLINK --> LAUNCHD["/sbin/launchd（arm64e，PAC 硬阻断！）"]
    DYLD --> LIBSYS["libSystem / libplatform(PFZ) / libobjc / XPC"]
    LAUNCHD --> LIBSYS
    LIBSYS --> SEC["AMFI / Sandbox / Quarantine / AppleSystemPolicy / CSR / Audit / FairPlayIOKit / AppleCredentialManager"]
    LIBSYS --> DK["IOUserServer / DriverKit dexts（serial/UVC/lifs/FSKit）"]
    LIBSYS --> TS["TimeSync 时钟（依赖 en0 以太网或 Wi-Fi MAC）"]
    SEC --> WS["WindowServer / SkyLight / CoreDisplay（依赖 Metal + IOMFB）"]
    TS --> WS
    WS --> GUI["loginwindow -> Dock / Finder"]
```

## 2. 各关键组件与 iPadOS 17.7.11 的差异（【官方文档记录 + 源码确认】）

### 2.1 `launchd` 启动流程差异

- 【实机验证】本板 Run #8–#12 运行的是 `iPadOS 17.7.11` 的恢复环境 `/sbin/launchd`（`libignition-56~62436`），直接拉起 `restored_external`，**无**登录会话、多用户账户、`/Library/LaunchDaemons` 桌面生态或 `loginwindow`。
- 【源码确认】`macOS` 完整启动链路额外依赖：
  - `/System/Volumes/Data` 持久化 Data seed（`UniXNU` `docs/zh/porting/macos.md` 使用 `scripts/make-macos-data-seed.py` 在带 `sudo` 的 Mac 上从系统卷生成，逻辑容量 `210 GiB` 为 `sheng` 示例，`3–1024 GiB` 为脚本接受范围）；
  - `AppleCredentialManager`（`coreauthd`/`coreautha`/系统设置凭据，无 SEP 硬件需 `acm_fastsim=1` 软分发，不提供真实 SEP 密钥）；
  - `FairPlayIOKit`（`adid`/`fairplayd`）、`com.apple.filesystems.lifs`（`fskitd` 缺少则每 10 s 崩溃重启）；
  - `com.apple.security.quarantine`、`com.apple.AppleSystemPolicy`、`com.apple.iokit.EndpointSecurity`、`com.apple.filesystems.smbfs`。

### 2.2 APFS 根卷、SSV、Firmlinks、`SystemOS` 与 `App Cryptex`

- 【官方文档记录】自 macOS 11 起引入 **Signed System Volume (SSV)**（只读 APFS Merkle 树快照）；自 macOS 13 Ventura（含 14 Sonoma、15 Sequoia）起，将系统运行库与共享缓存拆入 **Cryptex**，通过 `firmlinks` 将只读 `System` 与可写 `Data` 双向拼合。
- 【源码确认】`UniXNU/profiles/os/macos-27.3-26C5035r/profile.toml` 要求 3 个 `userdata` 窗口：`OS`、`SystemOS`（`Cryptex1,SystemOS`）、`App`（`Cryptex1,AppOS`），并在补丁清单中显式携带：
  - `macos-owner-data-firmlinks.patch`
  - `macos-vm-volume.patch`
  - `macos-hardware-volume.patch`
  - `macos-app-cryptex.patch`
  - `macos-apfs-boot-shim.patch`（配合 `apfs_boot_util`）
- 【源码确认】现有 `Rk3588Emmc`（`NativeEmmc.cpp:dataDiskRange`）拒绝 `> 2 GiB` 的 `RAMDisk` 输入且不解析 `PackedRAMDisk`，与 `make-macos-data-seed.py` 的 `3 GiB` 下限存在直接冲突（详见 [docs/06](../06-macos-feasibility.md) §2.3）。

### 2.3 `dyld` 共享缓存加载要求

- 【官方文档记录】`macOS 11` 位于 `/System/Library/dyld/`；`macOS 12` 拆分多片 subcaches；`macOS 13/14/15` 位于 `/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/`。
- 【官方文档记录】Apple Silicon 上全系为 `dyld_shared_cache_arm64e`（PAC），需要内核与 `dyld` 支持 `arm64e` 指针签名与 `reslide_shared_cache` / `shared_region_completed_slide`。
- 【源码确认】`UniXNU` 在 4 KiB 页内核上还专门引入 `macos-dyld-16k-image-alignment.patch` 与 `switch-dyld-shared-region-lazy-cow.patch`，解决 16 KiB 对齐镜像在 4 KiB 页内核上的映射问题。

### 2.4 `libSystem`、XPC、`Sandbox`、`AMFI` 与 `CSR`

- 【源码确认】macOS `libplatform` 依赖 `config_arm_pfz`（commpage 无抢占区）；缺少该配置会导致 `OSAtomicFifo` 路径崩溃（见 `macos-machine-config.patch`）。
- 【源码确认】`AMFI` 在完整桌面环境需要 `ApplePMGRNub`（`NativeEmmc.cpp:756–810`，缺失 30 s 后 panic `"AMFI: No PMGR?"`）、`AppleImage4`、`CoreTrust`、`StaticTrustCache` + `Cryptex1,SystemTrustCache` + `Cryptex1,AppTrustCache`（`second_static_trust_cache`）；`Sandbox` 与 `EndpointSecurity`、`Quarantine`、`AppleSystemPolicy`、`config_audit`、`config_csr_from_dt` 共同组成桌面安全策略链。
- 【源码确认】`WindowServer` 还会等待来自以太网/802.11 MAC 地址派生的 `TimeSync` 时钟（`UniXNU/docs/zh/porting/macos.md:264`）。

### 2.5 DriverKit 与用户态驱动框架

- 【官方文档记录】`DriverKit`（`IOUserServer`）在 macOS 与 iPadOS 均受支持，负责在隔离用户态进程内运行驱动扩展（`.dext`）。
- 【源码确认】`xnu-10063.141.1` 包含 `iokit/DriverKit/`（37 文件），但若缺少内核半部 kext（如 `driverkit.serial`、`UVCService`）或 `lifs`（FSKit），`IOKit` 匹配或 `fskitd` 启动会卡死或循环重启。

## 3. 本板容量与主机环境约束（【实机验证 + 源码确认】）

- **板载 eMMC**：仅 `62,545,461,248` B（约 `58.25 GiB`），且已被 Ubuntu `p1`/`p2` 占满；完整 macOS 根卷（`OS` + `SystemOS` + `AppOS` + `Data`）体积远超 `iPadOS`（参考 `OS 5,796 MiB` + `SystemOS 3,150 MiB`）。
- **构建宿主**：制作 macOS Data seed 与编译 macOS SDK 目标需带 `sudo` 与 Xcode 的 Mac 主机；当前 Ubuntu 工作站仅支持 Linux 工具链交叉构建 `iOS` 目标内核与主机模型。

## 4. 参考链接

- Apple 平台安全：Signed System Volume：<https://support.apple.com/guide/security/signed-system-volume-security-secd698747c9/web>
- Eclectic Light（SSV / firmlinks / Cryptex）：<https://eclecticlight.co/>
- UniXNU macOS 移植文档：<https://unixnu.com/zh/porting/macos>
