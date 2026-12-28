# 10 LubanCat-4 专用 EDK2 仓库深度研究

研究对象：`https://github.com/LemonFan-maker/edk2-rk3588-lubancat4`
本地缓存：`<REMOTE_ROOT>/third_party/edk2-rk3588-lubancat4`（浅克隆 `--depth=50 --no-recurse-submodules`，HEAD：`189a9d32a2e29d39d939eaa5d3ebc01200ca7453`）

## 1. 仓库真实性、活跃度与分支结构

- 【主机验证】通过 GitHub API 与 `git ls-remote` 核实（2026-12-28）：
  - 非 GitHub fork 对象（`fork: false`，`parent: null`），但源码结构与 `edk2-porting/edk2-rk3588` 高度同源，是独立导入并持续演进的仓库。
  - 创建时间 `2025-12-04T07:23:21Z`，最新推送 `2026-12-20T10:55:59Z`，默认分支 `master`，大小约 `84 MB`，`7` stars、`0` forks、`0` open issues。
  - 许可证：GitHub API `license` 字段为 `null`，`README.md` 声明遵循 `BSD-2-Clause`（源码文件头为 `BSD-2-Clause-Patent`）。
- 【主机验证】存在两个远端分支：
  - `master`（`189a9d32a2e29d39d939eaa5d3ebc01200ca7453`）：常规 UEFI 固件，触发 CI 与 Release。
  - `amp-wifi`（`e0808236bb957c81e3b94138bc01200ca7453` -> 实际为 `e0808236bb957c81e3b94138bc20f074322c717f`）：仅比 `master` 超前 1 个提交（`2026-11-12`：`feat(gpu): bring up Mali-G610 before ExitBootServices`，仅修改 `RockchipPlatformLib.c` `+87/-0`）。`README.md` 明确说明这是面向 HakiOS/XNU 的 Mali-G610 预初始化改动，防止 XNU `g610` 驱动访问掉电区块引发总线挂起。
- 【主机验证】已发布 Release：
  - `v1.0.0-alpha`（`2025-12-04`）：`lbc-4_UEFI_Release_v1.0.0-alpha.img`
  - `v1.0.0`（`2026-12-16`）：`idblock.bin`、`MiniLoaderAll.bin`、`lbc-4_EFI_{Debug,Release}_v1.0.0.itb`、`lbc-4_UEFI_{Debug,Release}_v1.0.0.img`、`SHA256SUMS.txt`
- **评估结论**：【源码确认】仓库真实、维护活跃且有 GitHub Actions CI（`.github/workflows/build.yml` 与 `release.yml`），不是空壳仓库；但 `star`/`fork` 较少，第三方实机反馈有限，仍需自行复现编译与后续严格实机验证。

## 2. 与 `edk2-porting/edk2-rk3588` 的差异

| 对比项 | `edk2-porting/edk2-rk3588`（`2f3f826559`） | `LemonFan-maker/edk2-rk3588-lubancat4`（`189a9d32a2`） |
| --- | --- | --- |
| `edk2-rockchip` 组织 | 独立 gitlink 子模块或目录 | 直接并入仓库目录（`040000 tree`） |
| LubanCat-4 平台 | 无（`configs/` 无 `lbc-4.conf`） | 新增 `configs/lbc-4.conf`、`Platform/EmbedFire/LubanCat4/`、`Platform/EmbedFire/Drivers/LogoDxe/` |
| `edk2` 子模块 commit | `2970e5699ba6267f3384ffab20f96647578aebc8` | `fbe0805b2091393406952e84724188f8c1941837` |
| `edk2-platforms` commit | `2db572db2fead29fbb4b622b0ea954b2f2f93a62` | `b1be341ee6f9ffde833779cf129660e510b8eb61` |
| `edk2-non-osi` commit | `7ac12d81e02b323bffdf1ef3c188ea33c2185c91` | `ea2040c2d4e2200557e87b9f9fbd4f8fb7a2b6e8` |
| `misc/rkbin` commit | `3e288fe814e059dd06833495f845cab04ac20a5c` | `7c35e21a8529b3758d1f051d1a5dc62aae934b2b` |
| `arm-trusted-firmware` | `ARM-software/arm-trusted-firmware` (`51d8794cc2`) | `worproject/arm-trusted-firmware` 分支 `rk3588` (`d5c68fd928`) |
| `devicetree/mainline/upstream` | `kernel.googlesource.com` (`1826bba6fb`) | `git.kernel.org` (`0449e8973a`) |
| 其他特性 | 标准上游驱动 | `ZhFontDxe` / `TerminalDxe`（可选简体中文 UI）、`FanThermal.asl`（TSADC+PWM0 闭环）、可选 `MassStorageMode`、GCC 16 兼容、树外 `-o` 构建、`MiniLoaderAll.bin` 打包 |
| `Rk3588Mem.c` | 基线实现 | 【源码确认】`diff -u` 完全一致（0 行差异） |

## 3. 支持型号与硬件修订核查

- 【源码确认】`configs/lbc-4.conf` 仅定义单一平台 `LubanCat4`（`SOC=RK3588`，引入 `RK3588SPlatform.dsc.inc`）。
- 【官方文档记录】`README.md` 声称其测试板为 **16 GB LPDDR4X**；而本项目目标板为 **8 GB LPDDR4X**。
- 【源码确认】`Rk3588Mem.c` 与 `SdramLib.c` 通过读取 RK3588 DDR 控制器寄存器 `SDRAM_OS_REG_BASE`（`0xFD58A208`）动态计算容量，并非写死 16 GB，因此理论上兼容 8 GB——但 **尚未在 8 GB LubanCat-4 上实机验证**。
- 【尚未确认】仓库未单独区分 `LubanCat-4` 与 `LubanCat-4 V1`（`diff` 野火官方 DTS 可知 V1 仅修改 `dsi0_reset` 与 `tp1_irq` GPIO，以及 `compatible`）。若目标板为 V1 且启用 MIPI 屏/触摸，需另行核对。

## 4. `LubanCat4` 平台源码审查结果

### 4.1 构建脚本 `build.sh` 安全性审查

- 【源码确认】脚本无 `sudo`、无修改 `/usr` 或系统配置、无联网下载行为（CI 中仅下载 Microsoft Secure Boot 证书）。
- 【源码确认】默认 `--open-tfa 0`，直接复用 `misc/rkbin` 中的闭源 Rockchip BL31 v1.47 与 OP-TEE BL32 v1.17，以及 `misc/rk3588_spl_v1.12.bin`（因 v1.13 SD 卡支持损坏），无需编译 `arm-trusted-firmware`。
- 【源码确认】支持 `-o /path/to/outdir` 树外构建，所有中间产物写入 `$OUTDIR/workspace`。
- 【源码确认】`_distclean` 会执行 `git clean -xdf`，禁止在项目脚本中调用。
- 【源码确认】`_build_miniloader` 会调用 `misc/rkbin/tools/boot_merger`（x86_64 闭源二进制），仅用于生成 `MiniLoaderAll.bin`；生成 `BL33_AP_UEFI.Fv` 与 `RK3588_NOR_FLASH.img` 只需 `misc/tools/x86_64/mkimage`（ELF 64-bit x86-64）。
- 【源码确认】CI 校验 FIT：`itb_size < 0x6C0000`（防止覆盖 `0x7C0000` NVRAM 区），`/images/edk2 os == "U-Boot"`（兼容 Rockchip v1.12 SPL 移交），`/images/optee os == "op-tee"`。

### 4.2 I2C / PMIC / 外设核对（与野火官方 DTS 交叉校验）

| 设备 | 地址 / 总线 | `LubanCat4.dsc.inc` | 野火 `rk3588s-lubancat-4.dts` | 核对结论 |
| --- | --- | --- | --- | --- |
| `RK8602`（CPU big0） | `0x42` / `I2C0` | `Bus 0` | `&i2c0 { rk8602@42 }` | 【源码确认】一致 |
| `RK8603`（CPU big1） | `0x43` / `I2C0` | `Bus 0` | `&i2c0 { rk8603@43 }` | 【源码确认】一致 |
| `HYM8563`（RTC） | `0x51` / `I2C0` | `Bus 0` | `&i2c0 { hym8563@51 }` | 【源码确认】一致 |
| `ES8388`（音频） | `0x11` / `I2C7` | `Bus 7` | `&i2c7 { es8388@11 }` | 【源码确认】一致 |
| `RK8602`（NPU） / `FUSB302` | `0x42` / `0x22` / `I2C1` | `PcdI2cSlaveAddresses` 已移除 `0x22`（注释称防 `BdsWait` 挂起）；`SafeInitNpu()` 仅在 `I2C0`（`GPIO0_PD4/PD5` 写 `0x42` 0.8V）用软件模拟 I2C，**存在总线标签注释疑问** | `&i2c1 { rk8602@42; fusb302@22 }`（`i2c1m2_xfer`） | 【源码确认】`GPIO0_PD4/PD5` 实际对应 `I2C1_M2`；`SafeInitNpu()` 把 `I2C_BANK 0 / PD4 / PD5` 写成 `I2C0`，但物理脚确为 `I2C1_M2` |
| `GMAC1`（RTL8211F） | `0xFE1C0000` | `PcdGmac1TxDelay=0x1b`，Reset `GPIO3_PB2` | `snps,reset-gpio = <&gpio3 RK_PB2>` | 【源码确认】`README` 称百兆稳定、千兆震荡待查 |
| `eMMC`（DW MSHC） | `0xFE2E0000` | `SdhciEmmcIoMux()` **刻意不覆盖 pinconf** | 8-bit HS400 Enhanced Strobe，200 MHz，无 `pinctrl-0` | 【源码确认】注释警示改驱动强度/上下拉会导致 Linux `cqhci_request` SError |
| `SDMMC`（TF 卡） | `0xFE2C0000` | `SdmmcIoMux()` 配置 GPIO4D + DET `GPIO0A` | 4-bit，vendor 200 MHz / mainline 150 MHz | 【源码确认】一致 |
| `USB` Host 供电 | — | `USB3`: `GPIO1_PC4`, `USB2`: `GPIO1_PC6` | `usb30_host_pwr_en`, `usb20_host_pwr_en` | 【源码确认】一致 |
| `PCIe20L2`（Mini-PCIe） | `0xFE190000` | Reset `GPIO3_PD1`, Disable `GPIO3_PC6`, Power `GPIO1_PD5` | `reset-gpios = GPIO3_PD1`, `disable-gpios = GPIO3_PC6` | 【源码确认】一致 |
| 显示 | HDMI0 + DP0 | `PcdDisplayConnectors = {HDMI0, DP0}` | `hdmi0` + `dp0` | 【源码确认】支持 GOP |
| `PWM0` 风扇 | `0xFD8B0000` | `FanThermal.asl`：TSADC0 + PWM0（`GPIO1_PA2`），95 °C 关机 | `&pwm0 { pinctrl-0 = <&pwm0m2_pins>; }` | 【源码确认】ACPI 闭环，DT 模式下无影响 |

### 4.3 内置双 DTB 检查（`fdtget` 实测）

- 【主机验证】`devicetree/vendor/rk3588s-lubancat-4.dtb`：
  - `model = "Embedfire LubanCat-4"`，`compatible = "embedfire,rk3588s-lubancat-4" "rockchip,rk3588"`
  - **`/serial@feb50000` 为 `status=disabled`，无 `/chosen/stdout-path`**（引导 Linux 时必须显式传 `console=ttyS2,1500000n8 earlycon=uart8250,mmio32,0xfeb50000`）
  - `/mmc@fe2e0000`：`status=okay`、`bus-width=8`、`max-frequency=200000000`、`mmc-hs400-enhanced-strobe`
  - `/mmc@fe2c0000`：`status=okay`、`bus-width=4`、`max-frequency=200000000`
  - 无预置 `/memory` 节点（运行期动态填充）
- 【主机验证】`devicetree/mainline/rk3588s-lubancat-4.dtb`：
  - `model = "EmbedFire LubanCat-4"`，`compatible = "embedfire,lubancat-4" "rockchip,rk3588s"`
  - `/chosen/stdout-path = "serial2:1500000n8"`，`/serial@feb50000` 为 `status=okay`
  - `/mmc@fe2e0000`：`status=okay`、`bus-width=8`、`max-frequency=200000000`、`mmc-hs400-enhanced-strobe`
  - `/mmc@fe2c0000`：`status=okay`、`bus-width=4`、`max-frequency=150000000`
  - 额外启用 `/usb@fc000000`、`/usb@fcd00000`（DWC3 USB3）
  - 无预置 `/memory` 节点

## 5. 功能支持矩阵与启动/集成评估

| 评估问题 | 结论 | 依据 |
| --- | --- | --- |
| UART2（1500000 8N1） | 【源码确认】支持（`RK3588Base.dsc.inc`） | `Dw8250SerialPortLib`，`PcdUartDefaultBaudRate=1500000`，`PcdUartClkInHz=24000000` |
| HDMI GOP | 【源码确认】支持 | `PcdDisplayConnectors` 含 `VOP_OUTPUT_IF_HDMI0` 与 `DP0` |
| eMMC / TF 卡 | 【源码确认】支持（未在本板验证） | `DwMmcHcDxe` + `SdhciEmmcIoMux()` / `SdmmcIoMux()`；`README` 声明实测正常 |
| USB Host | 【源码确认】支持 | `UsbPortPowerEnable()` 使能 `GPIO1_PC4`/`PC6`；`PcdDwc3BaseAddresses` 正确 |
| U-Boot 链式启动 | 【源码确认】仓库本身**未**提供 launcher，但可复用 `uefi-orangepi5` 模式 | `RK3588.fdf` 将 `BL33_AP_UEFI` 放在 `0x00200000`（5 MiB），与 `uefi-orangepi5/tools/stub/launcher.S` 完全一致 |
| 真实启动日志 | 【官方文档记录】仅在作者 README 与外链博客提及，仓库内无原始 `evidence/*.txt` 串口归档 | 不同于 `UniXNU-orangepi5` 附带完整串口记录 |
| 内存映射问题 | 【源码确认】`Rk3588Mem.c` 与上游一致，但 **XNU `DarwinBoot` 连续内存窗口尚未在 LubanCat-4 实测** | `0x0~0x200000`（TF-A）、`0x200000~0x700000`（FV）、`0x7C0000~0x7F0000`（Vars）、`0x08400000~0x09400000`（OP-TEE）、`0xF0000000~0x100000000`（MMIO） |
| 刷机状态锁定风险 | 【官方文档记录】**高风险**：刷入此 UEFI 后，`rkdeveloptool rd 3` 无法进入 Loader 模式，只能按键进 MaskROM | 绝不可在无备份与恢复方案前刷入板载 eMMC |

## 6. 集成 DarwinBoot 与复用 `uefi-orangepi5` 方案

- 【源码确认】**可行性高**，推荐两步走，而非直接改写 `edk2-rk3588-lubancat4`：
  1. 首先以原版 `edk2-rk3588-lubancat4` 验证 `LubanCat4` 基础固件编译（`lbc-4` -> `BL33_AP_UEFI.Fv` 与 `RK3588_NOR_FLASH.img`），见 [11-edk2-build.md](11-edk2-build.md)。
  2. 后续创建独立 `UniXNULubanCat4` overlay/DSC（复用 `uefi-orangepi5` 的结构），挂载 `PACKAGES_PATH` 引入 `UniXNUPkg`、`DarwinBootPkg`、`UniXNUPlatformLib`（EL2->EL1 降级）、`UniXNUBootWdtDxe`、`UniXNUMemMapDxe`，并参考 `amp-wifi` 分支评估是否需要 GPU 预初始化。
  3. 对初次上板实验，强烈建议复用 `uefi-orangepi5` 的 `-L` 启动器模式（关闭 `RK_NOR_FLASH_ENABLE=FALSE`），从外部 TF 卡由现有 U-Boot 引导 `uefi-launcher.img`，完全不动板载 eMMC 与原引导程序。
- 【源码确认】注意 `edk2-rk3588-lubancat4` 使用的 `edk2` 与 `edk2-rockchip` 版本旧于/不同于 `edk2-porting/edk2-rk3588`，`uefi-orangepi5/patches/lcd-gop-fallback-1080p.patch` 的行号与上下文在合入前需重新核对（当前未打补丁验证）。
- 【主机验证】`edk2-rk3588-lubancat4` 所需的锁定快照与最小 `rkbin` 已完成拉取，并已无 `sudo` 交叉编译通过基础 `DEBUG` 固件及 `339/339` PE32+ AArch64 模块校验；详见 [11-edk2-build.md](11-edk2-build.md)。
