# 05 参考开发板与 LubanCat-4 对比分析

本表严格区分各参考设备与本项目目标板（野火 LubanCat-4 / V1）的证据来源。**禁止**将其他开发板的实机结果直接视作 LubanCat-4 已支持。

## 1. 硬件与软件基线对照表

| 维度 | Orange Pi 5（参考） | Orange Pi 5 Plus（参考） | Rockchip EVB10 V10（参考） | LubanCat-4 / V1（本项目目标板） |
| --- | --- | --- | --- | --- |
| 参考仓库 / commit | `Ken-u/UniXNU-orangepi5` (`729ba25f4d`) | `Hange777/UniXNU-opi5plus` (`ecd0df26eb`) | `Ken-u/UniXNU-evb10` (`8ae5c74f52`) | `LubanCat/kernel` DTS (`d841bee356`) / `edk2-rk3588-lubancat4` (`189a9d32a2`) |
| 锁定 `UniXNU-rk3588-common` | `10df4ce8b5` | `b5f5d949e9` | `d0f4b8b500` | 待定（当前 `manifests/upstream.tsv` 锁定 `10df4ce8b5`） |
| SoC | RK3588S | RK3588 | RK3588 | RK3588S |
| 内存 | 8 GiB（参考板实测） | 8 GiB（参考板文档） | 未在此文档复测 | 标称 8 GB LPDDR4X（【尚未确认】实机待测） |
| DTS / ADT `memory` 声明 | `0x100000000` 起 `0xF8000000`（3.875 GiB） | `0x100000000` 起 `0x100000000`（4 GiB） | `0x100000000` 起 `0x100000000`（4 GiB） | 【尚未确认】禁止套用，待实机 `MEMMAP:` 确认 |
| `owned_memory_size` | 见 `orangepi5.dts`（预留 128 MiB） | 未见单独缩减说明 | `0x80000000`（2 GiB，受 32-bit eMMC DMA 限制） | 【尚未确认】若用 `Rk3588Emmc`，需注意 **< 4 GiB 32-bit DMA 约束** |
| 主要根存储 | PCIe M.2 NVMe（`pcie2x1l2` @ `0xFE190000`） | TF 卡（SD @ `0xFE2C0000`） | 板载 eMMC（`dwcmshc` @ `0xFE2E0000`） | 64 GB 标称 eMMC（`0xFE2E0000`，HS400 ES，8-bit）+ TF 卡槽（`0xFE2C0000`） |
| 驱动方案 | `Rk3588Nvme` | `NativeSd` | `Rk3588Emmc`（`f871660b68`） | 优先评估 `Rk3588Emmc`（+ 外部 TF 卡只读/启动器研究） |
| `userdata` LBA（512 B） | `526336..134744063`（64 GiB） | `32768..62914559`（32 GiB 占位） | `8459264..122142655`（约 54.2 GiB） | 【尚未确认】必须先采集真实 eMMC 扇区总数 |
| 64,000,000,000 B 可用性 | 不足（最低 `68,988,977,664` B，差 `4,988,977,664` B） | 占位布局不作判断 | 临界通过（最低 `62,537,056,768` B，余 `1,462,943,232` B） | 【当前受阻】严禁套用任何参考表 |
| UART 调试口 | UART2 `0xFEB50000` 1.5 Mbaud | UART2 `0xFEB50000` 1.5 Mbaud | UART2 `0xFEB50000` 1.5 Mbaud | UART2 `0xFEB50000` 1.5 Mbaud 8N1（【源码确认】未实测） |
| 显示路径 | HDMI0（VP0）+ DP0（`Vop2Dxe` + `Rk3588VopDirect`） | HDMI（`opi5plus` 配置 `Esmart2/VP2`） | DSI 面板（1080×1920）+ `evb10-vop=2` | HDMI0（VP0）+ DP0（【源码确认】未实测） |
| UEFI 引导方式 | `uefi-orangepi5`（SPI NOR 或 U-Boot `boot.scr` -> `uefi-launcher.img`） | U-Boot `load mmc` | `uefi-evb10`（SPI NOR） / `fastboot boot` | 研究 `edk2-rk3588-lubancat4` + `uefi-orangepi5` `-L` 启动器模式 |
| 证据等级 | 【官方文档记录】参考板 `evidence/device-first-boot-20261103.txt` 记载 `launchd` 运行 | 【官方文档记录】参考板 `board.toml` 记录 `sd=4` 推进到用户空间 | 【官方文档记录】参考板 `porting.toml` 记录 eMMC/GPU/触控/Wi-Fi 实测 | 【尚未确认】**本项目零实机验证** |

## 2. LubanCat-4 与 LubanCat-4 V1 硬件修订差异

- 【源码确认】通过对比 `research/lubancat-dts/rk3588s-lubancat-4.dts` 与 `rk3588s-lubancat-4-v1.dts`（commit `d841bee35630aca69cdc4d71089c82761bfeb023`）：
  - `model`：`"Embedfire LubanCat-4"` vs `"Embedfire LubanCat-4 V1"`
  - `compatible`：`"embedfire,rk3588s-lubancat-4"` vs `"embedfire,rk3588s-lubancat-4-v1"`
  - `dsi0_reset` 引脚：`GPIO0 RK_PD7` vs `GPIO1 RK_PA1`
  - `tp1_irq` 引脚：`GPIO3 RK_PC4` vs `GPIO4 RK_PA1`
- 结论：对于最小启动链（UART2、GICv3、定时器、eMMC、SDMMC、USB Host、HDMI0），两修订版本在厂商 DTS 中完全一致；但在实机采集前仍须确认手里开发板的具体版本。

## 3. 复用策略

1. **SoC 能力复用 `Orange Pi 5`**：同样基于 RK3588S（缺少 RK3588 的 PCIe 3.0 x4 控制器与第二组 PCIe 通道），因此 `RK3588SPlatform.dsc.inc`、`uefi-orangepi5` 的 `-L` 启动器架构及部分 USB/HDMI 思路优先参考 `Orange Pi 5`。
2. **存储路径复用 `EVB10`**：Orange Pi 5 使用 NVMe，而 LubanCat-4 使用板载 eMMC；因此存储驱动与 32-bit DMA 约束必须参考 `EVB10` 的 `Rk3588Emmc` 与 `owned_memory_size` 选型（必须落在 4 GiB 以下连续物理内存！）。
3. **板级外设以野火 DTS 为准**：PMIC 电压轨、I2C 总线映射、HDMI 使能脚（`GPIO4_PB6`）、GMAC1 `tx_delay`（`0x1b`）与复位脚（`GPIO3_PB2`）、USB 供电脚（`GPIO1_PC4`/`PC6`）均以 LubanCat-4 实际电路与实机采集为准。
