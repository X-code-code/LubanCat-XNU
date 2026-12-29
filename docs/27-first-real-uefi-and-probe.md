# 27 · LubanCat-4 V1 首次串口、UEFI 启动与特权级探针实测

日期：2026-12-29  
范围：LubanCat-4 V1 实机只读串口采集、引导区备份校验、`/boot/firmware` 仅新增 2 个独立启动文件（不修改 `boot.scr`、引导区、GPT 或根分区）、首次链式启动 `uefi-launcher.img` 及在 UEFI Shell 执行 `CatintoshProbe.efi`。所有原始串口日志与备份均保存在 Git 忽略目录（`logs/`、`D:\Catintosh-Backup\`），本文不含 MAC 地址、序列号、IP、账户或凭据。

---

## 1. 首次 `COM7` 串口开机日志（UART2 M0，`1500000 8N1`）

- 【实机验证】`EBF_USB TO UART`（`J2`=`VCC-3V3`，仅接 `GND-GND`/`RXD-TX`/`TXD-RX`）以 `1500000 8N1` 完整捕获从 DDR 第一行到 `Ubuntu 24.04.4 LTS lubancat ttyFIQ0` / `lubancat login:` 共 `21,843` B（390 行），仅 15 个上电毛刺/退格控制字节。
- 【实机验证】**DDR 与内存 bank**：`DDR 9fa84341ce fwver: v1.18`，4 通道 LPDDR4X、`1848MHz`（F0–F3 为 `1848/528/1068/1560 MHz`），每通道 `2048 MB`（总 `8 GiB`）。U-Boot 报告 3 段 bank，与 Linux `/memory/reg` 完全一致：
  - `0x00200000 - 0xf0000000`（`0xefe00000`，3,838 MiB）
  - `0x100000000 - 0x200000000`（`0x100000000`，4,096 MiB）
  - `0x2f0000000 - 0x300000000`（`0x10000000`，256 MiB）
- 【实机验证】**引导链与版本**：
  - `U-Boot SPL 2017.09 (Jan 19 2026 - 01:00:08)`：先扫 `MMC2`（TF 卡 `mmc@fe2c0000` = `mmc 1`，非 GPT/FIT），再扫 `MMC1`（eMMC `mmc@fe2e0000` = `mmc 0`），从 **`0x4000` 扇区** 加载 FIT（`atf-1` `0x00040000`、`uboot` `0x00200000`、`fdt` `0x0033fca8`、`atf-2` `0xff100000`、`atf-3` `0x000f0000`）。
  - `BL31 v2.3-831-g92b1674a5 fwver: v1.47`：`GICv3 without legacy support detected`，`valid_cpu_msk=0xff`，从 `cpu-hwid-0` 启动，无 OP-TEE，退出 EL3 至 `0x200000`（`SPSR = 0x3c9`，EL2h）。
  - `U-Boot 2017.09 (Jan 19 2026 - 01:00:08 +0000)`：`Model: lubancat-4`，`Using default environment`，`Hotkey: ctrl+c`（2 秒倒计时），`Net: No ethernet found.`；U-Boot 阶段 eMMC 为 **`MMC0: HS200, 200Mhz`**。
- 【实机验证】**U-Boot 控制台只读探测（`version`/`mmc info`/`bdinfo`/`printenv`/`help`/`bidram_dump`/`sysmem_dump`）**：
  - **无串口传输命令**：`help` 无 `loady`/`loadb`/`loadx`/`loads`。
  - **支持 USB 启动与 OTG**：`boot_targets=mmc1 mmc0 mtd2 mtd1 mtd0 usb0 pxe dhcp`，已编译 `usb`/`fatload`/`fatls`/`ext4load`/`booti`/`ums`/`rockusb`/`fastboot`。
  - **实测 `boot-std.scr` 兼容缺陷**：本板 U-Boot **`fdtcontroladdr` 环境变量为空**，实际重定位 FDT 位于 `bdinfo` 的 **`fdt_blob = 0xeb9f9978`**；自动执行未改动的 `boot-std.scr` 会导致 `booti` 缺第三个 DTB 参数。
  - **U-Boot 低 4 GiB 内存图**：`0x00000000..0x00100000` ATF 保留、`0x00100000..0x00200000` SHM 保留（含 `ramoops@110000`）、`0x00200000..0xeb7f9960` 空闲（约 3,766 MiB）、`0xeb7f9960..0xeb9f9960` STACK、`0xeb9f9960..0xf0000000` UBOOT（`relocaddr=0xedc1e000`、`TLB=0xefff0000`）。
  - **eMMC 颗粒（`mmc info`）**：`TWSC`，`MID=0xc4`，`OEM=0x10b`，MMC 5.1，8-bit，逻辑块 `512 B`，`User Capacity: 58.3 GiB WRREL`，`Boot Capacity: 4 MiB ENH`，`RPMB Capacity: 4 MiB ENH`。

## 2. 备份与 `/boot/firmware` 新增启动文件

- 【实机验证】曾试启 U-Boot `ums 0 mmc 0`（Windows 识别 `Linux UMS disk 0`，`62,545,461,248 B`，GPT，未分配盘符），但吞吐仅 **`0.81 MB/s`**（预估 > 20 小时），立即中止并退出 `ums` 重启回 Ubuntu。
- 【实机验证 / 主机验证】在 Ubuntu 下完成必要备份并校验至 `D:\Catintosh-Backup\`：
  - `boot-firmware-20261229.tar.zst`：`43,933,711 B`（SHA-256 `ffbd3036450f6b8fe8c971ddc0474b3f32d0b4b2091d216bb43a658997dc5866`）+ 242 文件清单 `boot-firmware-20261229.remote.sha256`；
  - `mmcblk0-head32M.img`：`33,554,432 B`（SHA-256 `32ce34044d9ea69d735c596847814aa8bb985ae6f0452327a12648edbb3fd95d`）；
  - `mmcblk0boot0.img` / `mmcblk0boot1.img`：各 `4,194,304 B`（SHA-256 均为 `bb9f8df61474d25e71fa00722318cd387396ca1736605e1248821cc0de3d3af8`）。
- 【实机验证】仅向 `/boot/firmware`（`mmcblk0p1`，FAT，511 MiB，剩余 445 MiB → 440 MiB）通过 `cp -n` 新增 2 个独立文件并复核原有 `242/242` 文件零变更：
  - `uefi-launcher.img`：`5,251,560 B`，SHA-256 `d612c2436d41e3fca5b6d0a70abb5ac187d895ade3d8745ef1fff8dc2183974f`；
  - `CatintoshProbe.efi`：`3,584 B`，SHA-256 `bd6dbfa240299934f9b85ac1bfd4fcdcebfd0db2cdbd61e88375b8f0347b6625`。
- 【实机验证】查明槽内 TF 卡（`mmcblk1p1`，30 GiB）已用 `22 GiB`（76%，`ext4` 挂载在 `/media/cat/tf`）；已由用户先安全关机后物理拔出隔离。

## 3. 首次实机启动 `UniXNULubanCat4` UEFI

在 U-Boot `=> ` 执行 `fatload mmc 0:1 0x0a000000 uefi-launcher.img`（`5251560 bytes read in 37 ms`，`135.4 MiB/s`）与 `booti 0x0a000000 - 0xeb9f9978`，捕获 `151,096 B`（2,355 行）完整 UEFI 启动日志：

- 【实机验证】**启动器与固件**：
  - `LAUNCHER: EL=02 copying the firmware volume to 0x200000`
  - `LAUNCHER: DW WDT 0xfeaf0000 armed (TORR 0xf), UniXNUBootWdtDxe takes over feeding`
  - `UEFI firmware (version 189a9d3-unixnu built at 18:01:51 on Dec 28 2026)`
  - `SdramGetMemorySize(): Detected 8192 MB RAM`（4×2048 MB）
  - `UniXNUBootWdt`: `already armed, CR 0x9 TORR 0xF, counter about 24000700 Hz => window about 89 s, kicked every 5 s until ExitBootServices`
- 【实机验证】**eMMC、USB、网络与显示**：
  - `EmmcSetBusMode: Switch to HS400 Success`（8-bit，200 MHz，timing 11；探测期出现过一次 `SDHCI Interrupt status = 8101` 后 `TransactionStatus: Success` 并正常读出 CSD/ExtCSD `Device type 0x57`）；
  - `RealtekPhyInit: Found Realtek RTL8211F GbE PHY`；
  - `XHCI`（`0xFC000000`、`0xFCD00000`）与两个 `EHCI` 控制器全部启动；
  - `DetectDisplays: HDMI0/DP0 status: Not Found`（未接 HDMI），按补丁逻辑回落为 `1920x1080` GOP；
  - 查明此前 Linux 中 `dev sda` 掉线来源：`UEFI aicsemi Aic MSC 20200203`（USB 无线网卡附带的虚拟大容量存储设备，在 UEFI Shell 映射为 `FS2:`）；
  - `FvbFindBootDiskDevice: WARNING: Variable store changes will NOT persist!`（链式启动器剔除 `NorFlashDxe` 的预期行为，零写盘）；
  - `Ip4Dxe`/`Ip6Dxe`/`Udp4Dxe`/`TcpDxe` 因缺少 RNG 算法触发 `ASSERT` 未启用（不影响本地启动与 Shell）。
- 【实机验证】**UniXNU 启动菜单与 UEFI Shell**：
  - `UNIXNU: UniXNU 0.1.0 starting as firmware boot option, firmware EDK II rev 0x10000`
  - `UNIXNU: ui: graphics 1920x1080, scale 2, landscape layout, default theme`
  - `UNIXNU: menu: shown 4 entries, default 0 'exit', timeout 10000 ms, input yes, rotate 2000 ms`
  - 成功进入 `Boot Manager` → `UEFI Shell`，`map -r` 枚举出 `FS0:`（eMMC p1 FAT）、`FS1:`（eMMC p2）、`FS2:`（`aicsemi` USB MSC）、`BLK0:`（eMMC User Data）、`BLK3:`/`BLK4:`（Boot 1/2）。

## 4. 实机 UEFI `MEMMAP:` 分析结果

- 【实机验证】UEFI 报告的物理内存图（进菜单前 113 描述符，`7,866 MiB` conventional；进 UniXNU 后 123 描述符，`7,850 MiB`；进 Shell 后 133 描述符，`7,847 MiB`）：
  - `0x200000 - 0x700000`（5 MiB）：reserved（UEFI FV）
  - `0x7C0000 - 0x7F0000`：runtime data（Variable Store）
  - `0x7F0000 - 0x8400000`（124 MiB）：free
  - `0x8400000 - 0x9400000`（16 MiB）：reserved（OP-TEE 预留槽）
  - `0x9400000 - 0x3EBA6000`（855 MiB）：free
  - `0x3EBA6000 - 0x40000000`（~20 MiB）：boot services code/data（DxeCore 等）
  - **`0x40000000 - 0xED62D000`（`2,774 MiB`；进菜单前到 `0xEE716000` 为 `2,791 MiB`）**：**最大连续 `< 4 GiB` 空闲区**
  - `0xED62D000 - 0xF0000000`：UEFI 驱动、runtime code/data、ACPI reclaim、GOP 帧缓冲（`0xEDEF0000`）
  - **`0x100000000 - 0x200000000`（`4,096 MiB`）**：**最大连续 `>= 4 GiB` 空闲区**
  - （注：Linux `/memory/reg` 中存在的 `0x2F0000000 - 0x300000000` 256 MiB 未出现在 EDK2 映射表中，因当前固件硬编码 `RAM: 0x00000000 (Size 0x200000000)`。）
- 【主机验证】使用 `scripts/remote/memmap_model.py` 解析提取的 113 描述符真实 `MEMMAP:`（退出码 `0`）：
  - `free_mib = 7866`，`largest_free_run_below_limit = 0x40000000`（`2,926,571,520 B` ≈ `2.73 GiB`），**完全可容纳 EVB10 同级的 `2 GiB`（`0x80000000`）低地址窗口，满足 `Rk3588Emmc` ADMA2 32-bit `< 4 GiB` DMA 无 bounce 要求**。
  - 同时发现一个真实工具小缺陷：含 ANSI 转义前缀（如 `<ESC>[25;:0HMEMMAP:`）的原始日志直接喂给 `memmap_model.py` 或 `parse_serial_log.py` 会因未能识别 header 而报 `descriptor line without header`，后续应先剥离 ANSI 再匹配 `MEMMAP:`。

## 5. `CatintoshProbe.efi` 特权级（EL1）实机寄存器读数

【特权级验证】在 UEFI Shell 执行 `fs0:\CatintoshProbe.efi`（物理核 0 Cortex-A55 `r2p0`，无异常退出），`parse_serial_log.py` 解析出全部 **18 项**寄存器（0 重复、0 畸形、0 panic、0 error）：

| 寄存器 | 实机 EL1 原值 | 关键字段解码与结论 |
| --- | --- | --- |
| `CurrentEL` | `0x0000000000000004` | **EL1**（`UniXNULubanCat4` 已完成 EL2→EL1 降级，故未触发 EL2 寄存器读取） |
| `MPIDR_EL1` | `0x0000000081000000` | `Aff1 = 0`（物理核 0） |
| `MIDR_EL1` | `0x00000000412fd050` | **Cortex-A55 `r2p0`** |
| `REVIDR_EL1` | `0x0000000000000000` | 无修订补充位 |
| `ID_AA64PFR0_EL1` | `0x0000000011112222` | `EL0..EL3=2`、`GIC=1`（系统寄存器接口）、`FP/AdvSIMD=1`、`RAS=1`、**`SVE=0`** |
| `ID_AA64PFR1_EL1` | `0x0000000000000010` | **`BT=0`（无 BTI）**、`SSBS=1`、**`MTE=0`（无 MTE）** |
| `ID_AA64ISAR0_EL1` | `0x0000100010211120` | `AES=2`、`SHA1=1`、`SHA2=1`、`CRC32=1`、**`Atomic=2`（LSE）**、`RDM=1`、`DP=1` |
| `ID_AA64ISAR1_EL1` | `0x0000000000100001` | `DPB=1`、**`APA=0, API=0, GPA=0, GPI=0`（无 PAC）**、`LRCPC=1` |
| `ID_AA64ISAR2_EL1` | `0x0000000000000000` | **`APA3=0, GPA3=0`（无 PAC3）** |
| `ID_AA64MMFR0_EL1` | `0x0000000000101122` | **`PARange=2`（40-bit）**、`ASIDBits=2`（16-bit）、**`TGran16=1, TGran64=0, TGran4=0, TGran*_2=0`**（Stage 1 & 2 均原生支持 4K/16K/64K） |
| `ID_AA64MMFR1_EL1` | `0x0000000010212122` | `HAFDBS=2`、`VMIDBits=2`（16-bit）、**`VH=1`（VHE）**、`HPDS=2`、`LO=1`、**`PAN=2`**、`SpecSEI=1` |
| `ID_AA64MMFR2_EL1` | `0x0000000000001011` | **`CnP=1`**、**`UAO=1`**、**`VARange=0`（48-bit）**、`IESB=1` |
| `ID_AA64DFR0_EL1` | `0x0000000010305408` | 调试/PMU 寄存器规格 |
| `CTR_EL0` | **`0x0000000084448004`** | `DIC=0`、**`IDC=0`（与 Linux EL0 `0x94448004` 存在 bit 28 差异，待核查！）**、`CWG/ERG/DminLine/IminLine=4`（64 B）、`L1Ip=2`（VIPT） |
| `DCZID_EL0` | `0x0000000000000004` | `DC ZVA` 块大小 **64 B** |
| `CNTFRQ_EL0` | `0x00000000016e3600` | **24,000,000 Hz（24 MHz）** |
| `SCTLR_EL1` | `0x0000000030d0180d` | UEFI 当前控制位 |
| `TCR_EL1` | `0x0000000280803518` | UEFI 当前转换控制位 |

- **重要新发现**：【特权级验证 vs 用户态验证】`CatintoshProbe.efi` 在 EL1 读到的 `CTR_EL0 = 0x84448004`（bit 28 `IDC=0`），而此前 Linux EL0 读到 `0x94448004`（bit 28 `IDC=1`）。在确认该差异原因前，XNU 侧代码维护不应假设 `IDC=1`，应继续确保 `DC CVAU` 与 `IC IVAU` 成对执行。
- 本次 `CatintoshProbe.efi` 仅读取引导核（物理核 0 Cortex-A55 `r2p0`），Cortex-A76 大核（`CPU4–7`）的原始 EL1/EL2 寄存器尚未在 UEFI 多核下直读；结合 [docs/15](file:///e:/workspace/LubanCat-XNU/docs/15-arm64-cpu-feature-audit.md) 的 `TAINT_CPU_OUT_OF_SPEC=0` 与官方 TRM，`arm64e` 物理不可行、`iPadOS 17.7.11`（`arm64`，4 KiB 页）无 CPU/MMU 阻碍的结论正式得到本板特权级实测印证。

## 6. 下一步

1. 核查 `CTR_EL0` `0x84448004`（UEFI EL1）vs `0x94448004`（Linux EL0）bit 28 差异原因，并确认是否影响 XNU / Mesa 缓存维护。
2. 修复 `scripts/remote/memmap_model.py` 与 `parse_serial_log.py` 在含 ANSI 前缀 `MEMMAP:` 行上的解析容错，并加入回归测试。
3. 修复 `boot-std.scr` 对本板 U-Boot `fdtcontroladdr` 为空的回落逻辑；同时继续纯软件任务：统一组件版本 pin、固化无 `sudo` 完整 XNU 链接脚本，并评估**基于实测 `MEMMAP:`（`< 4 GiB` `0x40000000..0xED62D000`）的最小 native XNU（`XNU_CRYPTO_BOOTSTRAP=source`、`mockfs`）启动打包方案**。
4. 若结束本次上板测试，在 UEFI Shell 执行 `reset` 即可安全回到原 Ubuntu。
