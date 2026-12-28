# 04 RK3588 / RK3588S 公共支持分析

本文基于远端缓存的 `Ken-u/UniXNU-rk3588-common`（`10df4ce8b58a32c80ff08017ea5cca56c83abf90`）与野火官方设备树 `research/lubancat-dts/rk3588s-lubancat-4.dts`（commit `d841bee35630aca69cdc4d71089c82761bfeb023`），整理共享 SoC 层的寄存器、补丁与约束。

## 1. 上游版本碎片提示

- 【源码确认】三个参考设备仓库锁定的 `UniXNU-rk3588-common` 提交并不相同：
  - `UniXNU-orangepi5`：`10df4ce8b58a32c80ff08017ea5cca56c83abf90`（与本项目 `manifests/upstream.tsv` 一致）
  - `UniXNU-evb10`：`d0f4b8b500062178a4a48bf5a342f40a8719e69d`
  - `UniXNU-opi5plus`：`b5f5d949e9573b5e2232c2547abf2e3c8f7a05fe`
- 结论：后续将 LubanCat-4 接入 `UniXNU-rk3588-common` 时，不能假设不同设备仓库里的补丁/脚本（如 `Rk3588VopDirect` 参数或 `rk3588.config`）跨 commit 完全兼容。

## 2. 关键硬件地址对照

| 模块 | 基址 / 大小 | `rk3588.dtsi`（参考） | 野火 `lubancat-4.dts` / EDK2 DTB | 状态 |
| --- | --- | --- | --- | --- |
| GIC-600 Distributor | `0xFE600000` / `0x10000` | `arm,gic-v3`，`unixnu,adt-name = "intc"` | `arm,gic-v3`（SoC 固有） | 【源码确认】未实测 |
| GIC-600 Redistributor | `0xFE680000` / `0x100000` | `redistributor-stride = <0 0x20000>`（每核 128 KiB） | 同上 | 【源码确认】未实测 |
| UART2（调试串口） | `0xFEB50000` / `0x100` | `snps,dw-apb-uart`，`reg-shift=2`，`reg-io-width=4`，`unixnu,adt-name="uart16550"` | 1500000 8N1；注意 EDK2 vendor DTB 中 `status=disabled`，mainline DTB 为 `okay` | 【源码确认】未实测 |
| eMMC（DW MSHC） | `0xFE2E0000` / `0x10000` | `rockchip,rk3588-dwcmshc`，`unixnu,adt-name="emmc"` | `status=okay`，8-bit，200 MHz，HS400 Enhanced Strobe | 【源码确认】未实测 |
| SDMMC（TF 卡） | `0xFE2C0000` | 未在 `rk3588.dtsi` 导出 | `status=okay`，4-bit；vendor 200 MHz / mainline 150 MHz | 【源码确认】未实测 |
| Mali-G610（Valhall CSF） | `0xFB000000` / `0x200000` | `disabled`（驱动用固定物理地址访问） | `status=okay` | 【源码确认】未实测 |
| DW Watchdog（WDT0） | `0xFEAF0000` | `launcher.S` 与 `UniXNUBootWdtDxe` 使用 | `lubancat-4.dts` 中 `&wdt { status = "okay"; }` | 【源码确认】未实测 |
| VOP2 | `0xFDD90000` | 由 `Rk3588VopDirect` 使用 | `status=okay`；HDMI0 绑定 VP0（`rk3588s-lubancat-4-hdmi0-vp0.dtsi`） | 【源码确认】未实测 |
| HDMI0 TX | `0xFDE80000` | 同上 | `status=okay`，`enable-gpios = <&gpio4 RK_PB6 GPIO_ACTIVE_HIGH>` | 【源码确认】未实测 |

## 3. CPU 拓扑与调度设计

- 【源码确认】`UniXNU-rk3588-common/dts/rk3588.dtsi` 的 `/cpus` 故意将 4 颗 Cortex-A76 大核排在最前：
  `cpu@400`、`cpu@500`、`cpu@600`、`cpu@700`（逻辑 CPU 0–3），其后才是 4 颗 Cortex-A55 小核：
  `cpu@0`、`cpu@100`、`cpu@200`、`cpu@300`（逻辑 CPU 4–7）。
- **底层原理**：XNU 的 `ml_parse_cpu_topology` 按设备树排列顺序分配逻辑核编号，且非 Apple 异构配置下调度器把所有核视为同一簇，优先挑选编号最小的空闲核。把 A76 放前面可以让渲染和交互线程优先落在大核上。
- 因为固件从 A55 启动（`cpu@0`），需同时配合：
  1. `patches/xnu/rk3588-boot-cpu-mpidr.patch`：按实际 `MPIDR_EL1` 选择启动核，而非假设节点 0 是启动核；
  2. `scripts/data/ArmCpu-rk3588-boot-cpu-slot.patch`：让 `ArmCpu` 将逻辑核 0（大核）作为从核启动；
  3. `patches/xnu/rk3588-slow-cores.patch`：通过 `sched-slowcpus=<mask>`（如 `240 = 0b11110000` 覆盖逻辑核 4–7）限制高 QoS 线程在有大核可用时避免落到小核。

## 4. `rk3588.config` 与补丁序列清单

- 【源码确认】`configs/rk3588.config` 启用：
  `CONFIG_XNU_ARM_DT_PLATFORM=y`、`CONFIG_XNU_ARMCPU=y`、`CONFIG_XNU_NATIVE_ARCH_TIMER=y`、`CONFIG_XNU_NATIVE_PAN=y`、`CONFIG_XNU_NATIVE_AES=y`；
  关闭所有 Apple 私有和 QEMU/高通专属驱动（`ARMVIRT`、`UFS`、`VIRTIO_*`、`RAM_BLOCK`、`ADRENO`、`MOBILE_DISPLAY`、`LEGACY_DISPLAY`）。
- 【源码确认】`patches/xnu/series` 按以下顺序应用（位于 `arch` 之后、`os` 与 `device` 之前）：
  1. `arch:../../../patches/xnu/native-smp-secondary.patch`（`MAX_CPUS=8` 及 Affinity1 编号）
  2. `arch:../../../patches/xnu/sheng-platform-power.patch`（上下文依赖，`CONFIG_XNU_SHENG_PMGR` 关闭）
  3. `rk3588-pe-serial-16550.patch`（`uart16550` 轮询串口，**不改动 LCR/DLL/DLH 波特率**，仅屏蔽 UART 中断防伪 SPI）
  4. `rk3588-psci-restart.patch`（`IOPlatformExpert::haltRestart` 经 PSCI `SYSTEM_RESET`；halt 也转为 reset 以免无远程开机能力的板子变死机）
  5. `rk3588-smp-el2.patch`（从核入口 EL2->EL1 降级及 `rk3588_smp_trace` 无 MMU 物理追踪）
  6. `rk3588-boot-cpu-mpidr.patch`（按 MPIDR 识别启动核）
  7. `rk3588-slow-cores.patch`（`sched-slowcpus` 大小核 QoS 偏好）
  8. `rk3588-sctlr-uct.patch`（允许 EL0 读 `CTR_EL0`，供 Mesa 缓存维护计算）
  9. `rk3588-emmc-personality.patch`（向 `iokit/KernelConfigTables.cpp` 插入 `NativeEmmc` 匹配规则 `rockchip,rk3588-dwcmshc`）
  10. `rk3588-root-trust.patch`（`emmc-root-trust=1` 根卷信任挂钩）
  11. `rk3588-cpu-idle.patch`（向 DVFS 暴露 CPU 空闲统计）
  12. `rk3588-wc-batch-flush.patch`（批量改为 write-combined 的 `IOSurface` 页清出 D-cache，防脏行覆盖视频解码环缓冲）

- 【源码确认】`scripts/apply-armcpu-patches.py` 会向 `drivers/ArmCpu` 应用 4 个补丁：`boot-cpu-slot`、`mmio-sgi`、`sep-asm`、`startcpu-clean`。

## 5. 共享外设驱动脚本

`UniXNU-rk3588-common/scripts/data/` 包含 6 个可复用驱动模块：`Rk3588Dvfs`、`Rk3588VopDirect`、`Rk3588Xhci`、`Rk3588Vdec`、`Rk3588Rga`、`Rk3588Venc`。这些均需板级提供对应的供电表、DMA 窗口或控制器表 C++ 文件；在 LubanCat-4 上尚未核实供电电压曲线与 DMA 窗口，暂不应盲目接入。

## 6. 特别提示

- 【技术推测】野火 LubanCat-4 与 Orange Pi 5 同用 RK3588S（无 PCIe 3.0 x4，仅有 DWC3 x2 和 ComboPHY0/2），可优先复用 `RK3588S` 公共配置；但供电轨、GPIO 复位脚、HDMI 使能脚及 eMMC/PCIe 布线必须以野火 DTS 与实机采集为准。
- 【尚未确认】`rk3588-pe-serial-16550.patch` 假设固件已把 UART2 配为 1.5 Mbaud 8N1。若未来使用 `edk2-rk3588-lubancat4` 启动，需确认 BL31/UEFI 在 ExitBootServices 交接时保留了 UART2 时钟与分频状态。
