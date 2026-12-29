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
- 【实机验证】【官方文档记录】本板 Linux 未提供 PACA/PACG，Cortex-A76 和 Cortex-A55 缺少本配置要求的原生指针认证，详见 [docs/17](17-arm64e-hardware-feasibility.md)。Run #12 仅验证了 `arm64` 恢复环境。
- 【源码确认】锁定的 UniXNU `32f40716dffe` 只提供一个 macOS 配置 `macos-27.3-26C5035r`。该配置选用 `arm64e`，XNU 源码基线为 `12377.121.6`，构建目标为 `macosx`。当前 `21H461` 的内核与根镜像不能直接充当这套系统。其余 macOS 版本未逐版验证。

### 2.2 构建宿主约束

- 【官方文档记录】`UniXNU/docs/zh/porting/macos.md` 指出 `macos-27.3-26C5035r` 需要：
  - 装有 Xcode 和 macOS SDK 的 Mac 主机；
  - `sudo` 权限制作 Data 卷 seed 与只读枚举 Metal 库；
  - `chip_id = 6050`（`Mac17,11`）身份模拟及 `boot_shims`。
- 【主机验证】工作站可编译主机侧模型和 ARM64 交叉构建产物。上游 macOS 制作流程依赖 Mac 上的 Xcode、SDK、`hdiutil` 和 `diskutil`，当前 Ubuntu 工作站不具备该环境。

### 2.3 Data 卷交接限制

【源码确认】`docs/zh/porting/macos.md` 的 `data_gib = 210` 是 sheng 示例中的逻辑卷容量。`scripts/make-macos-data-seed.py` 和 `scripts/seed-data-grow.py` 接受 3–1024 GiB，输出仅保存非零页的 `DBRDISK1`。逻辑容量、文件大小、交给内核的内存大小须分别核算。该参数范围不能证明最小值足以运行桌面。

| 交接方式 | DarwinBoot `e27fa7b07080` | Rk3588Emmc `f871660` |
| --- | --- | --- |
| `RAMDisk` | 按展开长度分配，见 `DarwinBoot.c:1162,1251–1253` | `NativeEmmc.cpp:dataDiskRange` 拒绝大于 2 GiB 的输入，低于上游生成工具的 3 GiB 下限 |
| `PackedRAMDisk` | 保留打包数据，见 `DarwinBoot.c:338–343` | `dataDiskRange` 只取 `RAMDisk`，`persistentData` 还要求直接可读的 APFS `NXSB` |

【源码确认】`NativeEmmc.cpp:991,1126` 的 8 GiB 是持久化 APFS 容器上限，和上述 2 GiB 输入限制分别生效。按现有路径直接传递上游 macOS seed，两种方式都存在障碍。下一步可用合成稀疏页测试交接，独立于 CPU 指令集问题。

### 2.4 无板存储联测

【主机验证】在 Linux 项目工作站设置项目根目录 `CAT_ROOT` 和隔离输出目录 `OUT`，执行 `python3 -B scripts/remote/check-macos-storage.py`。需要 Python 3.11+、g++、OpenSSL 开发头文件和锁定的上游源码。测试仅替换 IPSW 来源和磁盘解码，调用真实 `userdata.build`，再由 Python 模型检查布局和数据摘要，由驱动 `RootManifest.h` 决定发布顺序。用例只生成临时文件，无设备访问。

- 完整合成输入发布顺序为 `SystemOS → App → OS`。省略可选 `App` 或 `SystemOS` 时，分别得到 `SystemOS → OS` 和 `App → OS`。
- 缺少必需 `OS` 时打包失败。有效样例分别缩减声明容量 512 B 或破坏头部摘要，均被驱动拒绝。
- 【尚未确认】可选项只表示打包器允许缺省。没有验证真实 macOS 组件、系统卷挂载、App cryptex、Data、WindowServer 或登录桌面。

## 3. GPU 与图形栈可行性简评

- 【源码确认】`Ken-u/Mali`（`7167b67ccb`）与 `Ken-u/MaliMetal`（`ed4d549635`）面向 RK3588 Mali-G610（Valhall CSF），采用 PanVK（Mesa Vulkan 补丁集）+ Rust 桥接层（`NativeMetalBridge.rs`）+ `NativeMaliMetalPlugin.mm` 将 Metal 调用转译到 Mali-G610。
- 【源码确认】`MaliMetal` 额外依赖特定 `mali_csffw.bin` 固件（需核实 LubanCat-4 BSP 版本）、Rust `1.98.0` + `rust-src` 及 Mesa/LLVM 编译链。
- 【源码确认】`edk2-rk3588-lubancat4` 的 `amp-wifi` 分支提示：XNU 下访问尚未上电/释放复位的 Mali-G610 寄存器会导致总线挂起。
- **优先级结论**：图形加速应排在 UEFI、UART、XNU 最小启动、SMP、存储和基础 GOP 显示稳定之后。
