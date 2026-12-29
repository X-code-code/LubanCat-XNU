# 07 eMMC 存储驱动与容量布局可行性分析

本文基于 `Ken-u/Rk3588Emmc`（`f871660b68ce0f9ae92b5d2e82db958f468522aa`）、`UniXNU-evb10`（`8ae5c74f52aff52adab778561c7e6dac9d31dc78`）、`UniXNU-rk3588-common`（`10df4ce8b58a32c80ff08017ea5cca56c83abf90`）及野火 `rk3588s-lubancat-4.dts` 源码分析。

## 1. 控制器硬件特征对照

- 【源码确认】野火官方 `rk3588s-lubancat-4.dts` `&sdhci` 节点配置：
  - `bus-width = <8>`，`non-removable`，`no-sdio`，`no-sd`
  - `max-frequency = <200000000>`（200 MHz）
  - `mmc-hs400-enhanced-strobe`
  - 基址 `0xFE2E0000`，大小 `0x10000`（Synopsys DesignWare MSHC / SDHCI）
  - 【源码确认】`edk2-rk3588-lubancat4` 内置的 vendor 与 mainline 两颗 DTB 均保持以上参数不变，且 `RockchipPlatformLib.c` 的 `SdhciEmmcIoMux()` 刻意不改写 `emmc_cmd` 与 `emmc_data_strobe` 的 pinconf，以防破坏 HS400 Enhanced Strobe 时序。
- 【源码确认】这与 `Rk3588Emmc` 的目标硬件假定高度吻合。

## 2. `Rk3588Emmc` 驱动核心约束（交接状态与 DMA）

来源：`third_party/Rk3588Emmc/EmmcHost.h`、`README.md`。

1. **强依赖固件初始化状态**：
   - 【源码确认】驱动**不会**自行执行 eMMC 卡识别、位宽切换、时钟配置或 HS400 tuning。它假设进入 XNU 前（U-Boot/EDK2）已经完成初始化，直接以 `CMD13` 查询卡状态（支持从 `tran=4`、`stby=3` 发 `CMD7`、从 `data=5`/`rcv=6` 发 `CMD12`、等待 `prg=7` 结束）。
   - 若卡处于未初始化状态（如 `ident=2`），驱动拒绝接管。
   - **禁止发 `CMD0`**：实测在已选中卡上发 `CMD0` 会永不完成。
   - **禁止随便写 `INT_ENABLE`（`0x34`）清零**：清零会屏蔽状态位导致超时；轮询模式应清 `SIGNAL_ENABLE`（`0x38`）。
   - **`TIMEOUT_CONTROL`（`0x2E`）**：必须以 8-bit 写入 `0x0E`，绝不能 32-bit 写入误覆盖 `POWER_CONTROL` 和 `INT_STATUS`。
2. **32-bit DMA 地址硬约束（关键！）**：
   - 【源码确认】`CAPABILITIES` bit 28 清零，ADMA2 描述符仅支持 **32-bit 物理地址（前 4 GiB）**。
   - 对比 `Orange Pi 5` 将内核连续内存窗口放在 `0x100000000`（4 GiB 以上），若 LubanCat-4 使用 `Rk3588Emmc` 读写，**必须**参照 `EVB10` 将内核的 `owned_memory_size`（或至少 bounce buffer）落在 `< 4 GiB` 可达区间（例如 `EVB10` 选择低端 `2 GiB`，`0x80000000`），否则 ADMA2 无法直接寻址！
   - 读操作默认支持 PIO 起步，验证双向一致后再切 ADMA2；写操作**仅**走 ADMA2（CMD25 + Auto CMD12），并且每次写完必须轮询 `CMD13` 等待 DAT0 释放与 `READY_FOR_DATA`。
3. **写保护窗口机制**：
   - 【源码确认】`EmmcHost::setWriteRange()` 在核心层强制限制写操作只能落在 Data 卷尾部窗口，未设置范围或未启用 DMA 时拒绝一切写入（返回 `kProtocol`）。这为将来保护系统根卷提供了安全网。
4. **原版 `IOStorageFamily` 绑定要求**：
   - 【源码确认】`UniXNU-evb10/scripts/bind-emmc-storage.py` 将 `NativeEmmcBlock` 绑定至 iPadOS 17.7.11 kernelcache 中原版 `IOBlockStorageDevice` 的 190 槽 vtable 绝对地址（通过 `evb10-storage-interface-audit.json` 校验）。
   - `UniXNU-rk3588-common/patches/xnu/rk3588-emmc-personality.patch` 向 `KernelConfigTables.cpp` 插入 `IONameMatch = "rockchip,rk3588-dwcmshc"`。
   - 链接阶段需要 `--verify-kernel` 确认目标内核包含相同地址的原版 `IOStorageFamily`。
5. **逻辑扇区假设**：
   - 【源码确认】`EmmcHost.h` 写死 `kBlockBytes = 512`。如果目标板 eMMC 对外暴露 4096 字节逻辑扇区，`tools/check_layout.py` 与驱动都会拒绝/不兼容（需实机用 `lsblk -b` 和 `collect-board-info.sh` 核实 `LOG-SEC`）。

## 3. 主机模型验证现状

- 【主机验证】`check.log`（`3b3f90f2df2040778f21b07d2337e14c`）已通过全部 2 项 `Rk3588Emmc` 主机测试：
  - `test-emmc-host`：覆盖状态恢复（state 3/4/5/6/7）、RCA 2、无卡、拒绝未初始化、PIO/多块/ADMA2 读恢复、32-bit 长度与 64-bit 寻址拒绝、写范围越界拒绝、`CMD13` 编程等待、错误重试、`FLUSH_CACHE`、GPT 解析。
  - `test-root-manifest`：通过。
- 注意：主机模型测试仅验证驱动状态机逻辑，**不等于**实机 eMMC 控制器电气与时序验证。

## 4. 64 GB eMMC 容量与分区规划警示

【实机验证】2026-12-29 读到本板用户区为 62,545,461,248 字节，512 字节扇区。以下标称容量算例只供对比。按照实测总容量复算，EVB10 方案的末端余量仅 8,404,480 字节，且覆盖现有根分区。参见[勘测结果与分区边界](14-board-baseline.md)。

- 【主机验证】通过 `tools/check_layout.py`（512 字节逻辑扇区 + 尾部 33 扇区备份 GPT）测算：
  - `Orange Pi 5` 布局最低需要 **`68,988,977,664` 字节**（约 64.25 GiB），**超出** 64 GB 十进制容量 `4,988,977,664` 字节，绝不可套用。
  - `EVB10` 布局（`first_lba=8459264, last_lba=122142655`）最低需要 **`62,537,056,768` 字节**（约 58.24 GiB），相对于假设的 64,000,000,000 B 有 `1,462,943,232` B 余量；但实际标称“64 GB”的 eMMC 颗粒（例如 58.2 GiB ≈ 62.5 GB）可能**小于** `62,537,056,768` B！
- **结论**：【当前受阻】已知总容量和现有分区边界，尚无 GPT 及分区内容备份。现阶段不得写盘。

## 5. LubanCat-4 适配步骤建议

1. 已完成首次只读采集，确认实际容量、逻辑和物理扇区大小及 Linux 下 HS400 Enhanced Strobe 状态。
2. 固件交接阶段：确认 `edk2-rk3588-lubancat4`（或未来 `uefi-lubancat4`）在 `ExitBootServices` 时将 `0xFE2E0000` 保持在可用已初始化状态、不重置控制器、且保留时钟。
3. 内核阶段：优先设计内存根盘验证内核与串口，再单独验证 `Rk3588Emmc` **只读**挂载与读校验（不开放写窗口），最后才评估 Data 持久化写入与独立分区布局。
