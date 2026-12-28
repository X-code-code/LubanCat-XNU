# 03 UniXNU 架构与启动链解析

本文基于远端缓存的 `UniXNU`（`32f40716dffe7b051b6412dc8330e80bb00a63ca`）及组件仓库源码，梳理从固件到用户空间的完整启动与构建机制。

## 1. 启动链路（从 BootROM 到图形用户空间）

在 RK3588S 平台上，目标启动链分层如下：

```text
RK3588S BootROM（片内只读）
  ↓ 加载 idblock（DDR init blob + SPL v1.12）
TF-A BL31（EL3，提供 PSCI SMC 服务） + OP-TEE BL32（0x08400000）
  ↓ 以 EL2 启动 BL33（或在 U-Boot 链式启动模式下由 launcher.S 将 FV 搬运至 0x200000）
EDK2 UEFI（BL33_AP_UEFI.Fv）
  ├─ UniXNUPlatformLib：ArmPlatformPeiBootAction 将 EL2 降级到 EL1
  ├─ UniXNUBootWdtDxe：喂看门狗（0xFEAF0000，约 89.5 秒窗口）
  ├─ UniXNUMemMapDxe：向串口输出 UEFI 内存映射（MEMMAP:）
  ├─ UniXNUDxe / UniXNU.efi：读取 ESP 上的 unixnu.toml、kernel、trust cache、ADT
  └─ DarwinBoot.efi：分配连续内核内存窗口，构建 boot_args，ExitBootServices，EL1 跳入内核
  ↓
XNU 10063.141.1（arm64，4 KiB 页表）
  ├─ ArmDTPlatform / ArmCpu（SMP、GICv3、24 MHz Arch Timer、PSCI CPU_ON/RESET）
  ├─ SoftwareAES（满足 AppleImage4 等待 IOAESAccelerator 的前置条件）
  ├─ 存储驱动（NVMe / eMMC / SD，继承并绑定原版 IOBlockStorageDevice）
  ├─ AppleKeyStoreState（无 SEP 的软件替身，避免 liveactivitiesd 崩溃）
  └─ APFS 根卷挂载 → /sbin/launchd →（后续阶段）GopFramebuffer / VOP2 / Mali-G610 / HID
```

- 【源码确认】`DarwinBoot` 的 `DarwinEnter` 仅接受 EL1 输入（来源：`uefi-orangepi5/UniXNUOrangePi5/Library/UniXNUPlatformLib/UniXNUPlatformLib.inf`）。因此必须在进入 UEFI 早期通过 `ArmPlatformPeiBootAction` 从 EL2 降至 EL1。
- 【源码确认】TF-A 通过 PSCI `CPU_ON` 拉起从核时，从核仍落在 EL2，需要 SoC 补丁 `UniXNU-rk3588-common/patches/xnu/rk3588-smp-el2.patch` 在 `osfmk/arm64/start.s` 复位向量中降到 EL1 并记录 `rk3588_smp_trace` 调试面包屑。

## 2. 配置分层与源码组织

`UniXNU` 采用 `schema_version = 2` 四层配置模型（来源：`third_party/UniXNU/scripts/unixnu/config.py`、`docs/zh/porting/device-repository.md`）：

1. **架构层（`arch:`）**：`profiles/arch/arm64/`（4 KiB 页表、arm64 通用补丁系列、无 PAC 约束）。
2. **SoC 层（`soc:`）**：由设备 `feeds.toml` 指定，如 `Ken-u/UniXNU-rk3588-common`，提供 `configs/rk3588.config`、`dts/rk3588.dtsi`、`patches/xnu/series` 与共享驱动脚本（DVFS、xHCI、VOP2 direct、rkvdec2、RGA3、RKVENC0）。
3. **OS 层（`os:`）**：`profiles/os/ipados-17.7.11-21H461/`，锁定 XNU `10063.141.1`（`d8b80295118ef25ac3a784134bcf95cd8e88109f`）、Darwin `23.6.0`、IPSW 校验和、`prelink.roots` 与 OS 补丁。
4. **设备层（`device:`）**：如 `UniXNU-orangepi5`、`UniXNU-evb10` 或本项目未来的 `UniXNU-lubancat4`，包含 `board.toml`、`feeds.toml`、`configs/<dev>_defconfig`、`dts/<dev>.dts`、`patches/xnu/series`、`package/` 与 `porting.toml`。

- 【源码确认】`board.toml` 的 `[kernel] archives`、`[components] include` 和 `[payload] kernel_args` 为**整体替换**而非增量合并语义。
- 【主机验证】以 Orange Pi 5 为例，`scripts/remote/check-profile.py` 离线解析得到 `arch=arm64`、`page_size=4096`、`os=ipados-17.7.11-21H461`、78 项补丁顺序（未验证完整应用到 XNU 源码树）。

## 3. 核心组件分工

| 组件 | 锁定提交（`manifests/upstream.tsv`） | 阶段 | 作用 |
| --- | --- | --- | --- |
| `ArmDTPlatform` | `8491e9868afb0571385a875a9c1a4cb3f0dadd18` | `kernel` | 基于 Apple Device Tree（ADT）的平台专家 |
| `ArmCpu` | `3c8744fc103254033712706f8c45d31d4e386a72` | `kernel` | SMP 启动、GICv3 IPI、CPU 拓扑绑定（需 RK3588 4 个补丁） |
| `AppleKeyStoreState` | `2051df32d057e101848fee7ed94020df1ddce129` | `kernel` | 最小 KeyStore 服务替身（无 SEP、无真实加密密钥袋） |
| `SoftwareAES` | `f0a748968973a1eb865d431e358cf1be902dbb11` | `kernel` | 软件 AES-CBC `IOAESAccelerator`，解除 AppleImage4 阻塞 |
| `GopFramebuffer` | `526b52c107b3ed530683c0ae14dde0e400f4d24b` | `embedded` | 基于 UEFI GOP 帧缓冲的显示后端（搭配 `NativeLegacyDisplay`） |
| `DarwinBoot` | `e27fa7b0708023282b7bc9850e2b913efe96b51c` | `firmware` | UEFI 端 XNU 加载器，读取内存窗口并移交 `boot_args` |
| `XnuPrelink` | `0ac4483f0ae82dda136c6fb831e43ddeb7924c30` | `prelink` | 将新编 XNU 与原版 IPSW kernelcache 的 kext 集合（`fileset`）预链接 |

- 【源码确认】`XnuPrelink` 与存储/显示绑定脚本（如 `bind-emmc-storage.py`）的核心机制是：保持原版 Apple 闭源 kext（如 `IOStorageFamily`、`APFS`、`IOMobileGraphicsFamily`、`IOGPUFamily`）二进制不修改、不重定位，通过审计记录（JSON）将新编 C++ 子类的基类符号（vtable 槽位、构造/析构）解析为原版 kernelcache 中的绝对虚拟地址，并在链接后反向校验 `--verify-kernel`。

## 4. 设备树（FDT -> ADT）转换规则

来源：`third_party/UniXNU/scripts/unixnu/devicetree.py` 与 `UniXNU-rk3588-common/AGENTS.md`。

- 【源码确认】只有包含 `unixnu,adt-name` 且 `status` 不为 `disabled` 的节点才会被导出至 Apple Device Tree（ADT）。
- 【源码确认】`/arm-io` 窗口地址范围覆盖所有导出节点的 `reg`，因此不得导出位于 `> 4 GiB` 的高地址节点（如 PCIe DBI/cfg0，否则会把 `arm-io` 窗口拉伸至 40 GiB）。驱动可通过固定物理地址访问这些区域。
- 【源码确认】`devicetree.py` 要求 `memory@*` 节点有且仅有一个连续 DRAM 范围，且 `payload.dram_size` 必须与其字节数完全一致。`owned_memory_size` 需在 256 MiB 至 16 GiB 之间且按 2 MiB 对齐。
- 【源码确认】`kernel_args` 总长度受 DarwinBoot 1024 字节缓冲区限制，`payload.py` 会按 1000 字节上限校验。
- 【源码确认】目标文件格式为 Mach-O，内联汇编需经过 Darwin 汇编语法检查（`;` 为注释，指令间用 `"\n\t"` 分隔）。

## 5. 与目标板当前的差距

- 【尚未确认】本项目尚未获取 IPSW（本阶段禁止下载大型 Apple 固件），也未验证 `XnuPrelink`、78 项补丁应用及 `kernel.macho` 链接。
- 【尚未确认】目标板实机内存图（UEFI `MEMMAP:`）、CPU 修订与特性寄存器（`MIDR_EL1`、`ID_AA64ISAR1_EL1`、`CNTFRQ_EL0`）均未实测。
