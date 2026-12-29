# 03 XNU 内核目标差异分析（`XNU_TARGET_OS_IOS` vs `XNU_TARGET_OS_OSX`）

日期：2026-12-29
实测源码树：`apple-oss-distributions/xnu @ d8b80295118ef25ac3a784134bcf95cd8e88109f`（`xnu-10063.141.1`，工作站 `experiments/r13b-display/tree-lubancat4/.cache/xnu-work`）
对照补丁：`UniXNU @ 32f40716dffe7b051b6412dc8330e80bb00a63ca` `profiles/os/macos-27.3-26C5035r/`（72 项补丁）

## 1. `XNU_TARGET_OS_OSX` 宏分布定量统计（【源码确认】）

对 `xnu-10063.141.1` 核心子系统扫描得到精确计数（与 `tools/macos_research/xnu_config_diff.py` 逻辑一致）：

| 子系统 | `XNU_TARGET_OS_OSX`（文件 / 命中） | `XNU_TARGET_OS_IOS`（文件 / 命中） | `CONFIG_EMBEDDED` / `XNU_TARGET_OS_EMBEDDED`（文件） |
| --- | --- | --- | --- |
| `osfmk` | `54` / `346` | `3` / `4` | `1` |
| `bsd` | `73` / `391` | `6` / `9` | `1` |
| `iokit` | `9` / `85` | `2` / `2` | `0` |
| `libkern` | `4` / `18` | `0` / `0` | `1` |
| `pexpert` | `3` / `4` | `0` / `0` | `0` |
| `security` | `2` / `6` | `0` / `0` | `0` |
| `EXTERNAL_HEADERS` | `1` / `1` | `0` / `0` | `0` |
| **合计** | **`146` 文件 / `851` 命中** | **`11` 文件 / `15` 命中** | **`4` 文件 / `6` 命中** |

额外统计（【源码确认】）：

- `ptrauth_calls`：`60` 个文件 / `303` 处命中；
- `IOUserServer`（DriverKit 核心）：`13` 个文件 / `170` 处命中；`iokit/DriverKit/` 共 `37` 个文件；
- `iokit/Kernel/` 中 `XNU_TARGET_OS_OSX` 集中于 `IOPMrootDomain.cpp`（36）、`IOService.cpp`（18）、`IOUserClient.cpp`（9）、`IOServicePM.cpp`（7）、`IONVRAM.cpp`（4）、`IOPlatformExpert.cpp`（2）。

## 2. 编译目标与 `config/MASTER.*` 选项差异（【源码确认】）

- `makedefs/MakeInc.def:72`：`macosx` 目标传递 `-mmacosx-version-min=$(SDKVERSION) -DXNU_TARGET_OS_OSX`。
- `makedefs/MakeInc.def:75`：`driverkit` 目标传递 `-target apple-driverkit$(SDKVERSION) -DXNU_TARGET_OS_OSX`。
- `makedefs/MakeInc.def:89`：`iphoneos` 目标传递 `-miphoneos-version-min=$(SDKVERSION) -DXNU_TARGET_OS_IOS`。
- `UniXNU` 的 `macos-27.3-26C5035r/profile.toml` 证实：**即便在 `UniXNU` 里，macOS 仍构建在相同的 `BCM2837` iOS 平台内存布局与链接地址之上，但必须开启 `XNU_TARGET_OS_OSX`（提供 macOS kext 期望的填充虚表与对齐容器）**，并通过 `macos-machine-config.patch` 补齐 `config/MASTER.arm64.bcm2837` 缺失的桌面特性：

| `MASTER` 配置组 | 相对 iPadOS `BCM2837` 新增的 macOS 必备选项 | 影响 |
| --- | --- | --- |
| `BSD_BASE` | `sysv_sem`、`sysv_msg`、`sysv_shm` | System V IPC（桌面 Daemon/X11/数据库/部分系统工具依赖） |
| `FILESYS_BASE` | `quota`、`config_volfs`、`config_mnt_suid`、`config_ext_resolver`、`config_searchfs`、`config_firmlinks`、`config_file_leases`、`config_rosv_startup`、`config_mount_vm`、`config_mount_prebootrecovery`、`config_appledouble`、`nullfs` | `/.vol` 路径、HFS/APFS 配额、setuid、firmlinks、SSV/Data/VM/Preboot/Recovery 角色挂载、AppleDouble |
| `NETWORKING` | `sendfile` | 零拷贝文件发送 |
| `MACH_BASE` | `config_arm_pfz` | commpage 无抢占区（macOS `libplatform` 的 `OSAtomicFifo` 强依赖） |
| `SECURITY_BASE` | `config_audit`、`config_csr`、`config_csr_from_dt`、`config_supplemental_signatures`、`second_static_trust_cache` | BSM 审计、SIP/CSR（从设备树读取）、附加签名与第二静态信任缓存 |

## 3. BSD 系统调用与进程启动差异（【源码确认】）

- `bsd/kern/syscalls.master:653` 仅保留 1 处 `#if CONFIG_EMBEDDED` 分支，说明主干 BSD 系统调用编号在 `Darwin 23.6.0` 上高度统一；**差异主要体现在实现行为与 `config/MASTER` 裁剪项**（如 `sysv_*`、`sendfile`、`searchfs`、`audit`）。
- `bsd/kern/bsd_init.c:406–410, 1221–1226`：`mountroot_post_hook` / `unmountroot_pre_hook` 仅在 `XNU_TARGET_OS_OSX` 下定义与调用。
- `bsd/kern/bsd_init.c:1056–1078`：非 `XNU_TARGET_OS_OSX` 分支允许板级 `native_emmc_root_trusted()` 钩子放行开发板只读根盘；而 `XNU_TARGET_OS_OSX && __arm64__` 分支走 `require_rootauth = !imageboot_desired()`（要求 SSV/根认证或独立适配）。
- `bsd/kern/kern_exec.c` 存在大量 `XNU_TARGET_OS_OSX` 差异：
  - `1452–1499` 与 `6357`：`#if __has_feature(ptrauth_calls) && defined(XNU_TARGET_OS_OSX)`（macOS `arm64e` 专属指针认证与进程执行策略）；
  - `6103–6105` 与 `6392–6404`：`_POSIX_SPAWN_FORCE_4K_PAGES && PMAP_CREATE_FORCE_4K_PAGES`（仅桌面支持按进程强制 4 KiB 页）；
  - `1137–1166`、`1746–1765`、`4575–4580`、`5360–5364`、`7925–7964`：涉及 `exec` 约束、平台策略与环境变量处理。

## 4. Mach 接口与共享区域差异（【源码确认】）

- `osfmk/vm/vm_shared_region.c:158–165`：`shared_region_completed_slide` 仅在 `XNU_TARGET_OS_OSX` 定义（注释说明桌面同时存在多份共享缓存，仅允许首份缓存执行滑移）；`4014–4034` 的 `post_sys_powersource` 亦仅在桌面生效。
- `config_arm_pfz`（`MACH_BASE`）：macOS `libplatform` 相比 iOS 多依赖 commpage 内的无抢占执行区（PFZ）。
- 在 `osfmk/kern/startup.c:439, 530` 存在桌面专属启动项与调试开关。

## 5. IOKit ABI、KPI 与 DriverKit 依赖（【源码确认】）

- `iokit/Kernel/IOUserClient.cpp:188–192`：`PORT_HASH_SIZE` 在 macOS 为 **`4096`**，在 iOS/iPadOS 为 **`256`**；`4306–4328` 的 `getAuthorizationID`/`setAuthorizationID` 在非 `XNU_TARGET_OS_OSX` 直接返回 `kIOReturnUnsupported`。
- `iokit/Kernel/IOPlatformExpert.cpp:69–73`：`APPLE_VENDOR_VARIABLE_GUID`（NVRAM 桌面 GUID）仅在 `XNU_TARGET_OS_OSX` 下启用。
- `IOService.cpp`（18 处）与 `IOPMrootDomain.cpp`（36 处）、`IOServicePM.cpp`（7 处）：桌面电源管理、睡眠/唤醒与服务匹配存在明显分支。
- **KPI / 虚表兼容风险**：`UniXNU` 的 `macos-27.3` 配置特别指出 `XNU_TARGET_OS_OSX` 会改变 macOS kext 所期望的虚表填充与容器对齐，因此**不能**直接把当前 `iOS` 平台编译的 `r13b` 内核（未定义 `XNU_TARGET_OS_OSX`）与 macOS 原版 kext 或 `kernelcache` 混用。
- **DriverKit（`IOUserServer`）**：`xnu-10063.141.1` 内置 `iokit/DriverKit/`（37 文件）与 `IOUserServer`（13 文件 / 170 命中）；【官方文档记录】macOS 与 iPadOS 均支持 `IOUserServer` 托管用户态驱动扩展（`.dext`），但 `UniXNU` `macos-27.3` 记录显示必须预链接相应内核半部（如 `com.apple.driver.driverkit.serial`、`com.apple.UVCService`），否则 `IOUserResources` 匹配挂起、`IOKit` 永不静默。

## 6. 当前成果复用与重编边界

| 当前已验证成果（`r13b` / Run #12） | 面向 `XNU_TARGET_OS_OSX`（`10063.141.1`）可复用性 | 原因 / 改动点 |
| --- | --- | --- |
| `uefi-launcher-dsi0.img` + `DarwinBoot` 交接 | **可直接复用** | 与 XNU `OSX`/`IOS` 宏无关（已验证 `0xEE480000` `1024×600`） |
| `ArmCpu` 8 核 SMP（PSCI/GICv3/`EL2->EL1`） | **基本可复用，须按 OSX 目标重编** | 硬件驱动逻辑不变，须按新内核 ABI/虚表重新编译链接 |
| `CatWdtKeeper.c`（`0xFEAF0000`） | **可直接复用（重编）** | 纯物理 MMIO + `ml_io_map` + `kernel_thread_start` |
| `Rk3588Emmc` / `GT911` / `Rk3588Xhci` | **核心逻辑可复用，须重编** | `IOBlockStorageDevice` 等基类布局须对齐目标 `kernelcache` |
| `r13b` 预链接 `kernel.macho`（`iOS` 目标） | **不可直接混用** | 缺少 `-DXNU_TARGET_OS_OSX` 与 `macos-machine-config`（`sysv`/`firmlinks`/`pfz`/`audit`/`csr`），且 kext 虚表布局不同 |
| `21H461` `RestoreTrustCache` / `RestoreRamDisk` | **不可用于 macOS** | 属 `iPadOS 17.7.11` 签名资产 |
| `libNativeLegacyDisplay.late.a`（绑定 `21H461` 地址） | **须重写绑定与补齐桌面属性** | 需对齐 macOS `IOMobileFramebufferLegacy` 符号及 `block 65`/`legacy-hw-color`/`progressmeterenable`（见 [05](05-macos-graphics-bringup.md)） |

## 7. 参考链接

- Apple OSS `xnu`（`rel/xnu-10063`）：<https://github.com/apple-oss-distributions/xnu/tree/rel/xnu-10063>
- Apple DriverKit `IOUserServer` 文档：<https://developer.apple.com/documentation/driverkit/iouserserver>
- UniXNU macOS 配置：<https://unixnu.com/zh/porting/macos>
