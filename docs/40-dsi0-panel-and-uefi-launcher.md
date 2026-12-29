# 40 · LubanCat-4 V1 MIPI DSI0 屏幕参数勘测与独立 `uefi-launcher-dsi0.img` 构建

2026-12-29。记录开发板配套野火 7 寸 MIPI DSI0 屏模组（`EBF410173V1RQ` / FPC `H7001B40-V4`）的只读实机参数采集，以及不覆盖原版启动器的独立候选 UEFI 固件 `uefi-launcher-dsi0.img` 构建与主机校验。

## 1. 实机只读采集基线【实机验证】

- 采集来源：开发板 Ubuntu 运行态 `/proc/device-tree`、`/sys/class/backlight`、`/sys/class/drm`、`/sys/class/graphics/fb0` 与 `dmesg`（纯只读，无写入、无重启），原始 JSON 保存在 Git 忽略目录 `output/dsi0-baseline-20261229/dsi0-dt-dump.json`（`106,652` B）。
- 核对来源：与工作站缓存的野火官方 `rk3588s-lubancat-4-v1.dts`、`rk3588s-lubancat-4-dsi0-vp2-1024x600-7inch-ebf410173.dtsi` 与 `rk3588s.dtsi` 交叉比对。

| 项目 | 实测 / 核实值 | 备注与 V1 差异 |
| --- | --- | --- |
| 板型 | `rockchip,rk3588s-lubancat-4-v1` / `Embedfire LubanCat-4 V1` | DSI1 (`fde30000`) `disabled` |
| 屏模组丝印 | `EBF410173V1RQ`（批次 `20250111`），FPC `H7001B40-V4` | 30-pin `J1`、40-pin `J2`、6-pin `J3` |
| 控制器 / PHY | `dsi@fde20000`（`rockchip,rk3588-mipi-dsi2`）+ `phy@feda0000`（`rockchip,rk3588-mipi-dcphy`） | `card2-DSI-1` `connected / enabled`，`fb0=1024,600 32bpp` |
| 时序 `timing0` | `1024x600 @ 60.0000 Hz`，`clock-frequency=51668640 Hz`，`hfp=160 hsync=10 hbp=160`，`vfp=12 vsync=1 vbp=23` | `hsync/vsync/de/pixelclk-active` 均为 `0`；Linux 实测 `vp2 dclk: 51668000`、`344453 x 4 Kbps` |
| DSI 参数 | `simple-panel-dsi`，`dsi,lanes=4`，`dsi,format=0`（RGB888），`dsi,flags=0xA03` | `0xA03 = VIDEO(1) \| BURST(2) \| BIT(9)(no-EoT) \| LPM(0x800)` |
| 延时 | `prepare=6 ms`、`reset=0 ms`、`init=20 ms`、`enable=35 ms`、`disable=20 ms`、`unprepare=0 ms` | UEFI 复位脉冲取 `10 ms` 确保可靠沿 |
| 初始化序列（43 B） | `15 00 02 80 AC`、`81 B8`、`82 09`、`83 78`、`84 7F`、`85 BB`、`86 70`；`05 C8 01 11`；`05 C8 01 29` | 退出序列（8 B）：`05 78 01 28`、`05 00 01 10` |
| 面板供电 | `mipi-dsi0-power-regulator` → `GPIO1_PD2`（`fec20000` pin 26），高有效 | `regulator-always-on` / `regulator-boot-on` |
| 面板复位 | `GPIO1_PA1`（`fec20000` pin 1），低有效 | 【关键差异】非 V1 参考 dtsi 为 `GPIO0_PB7` |
| 背光 | `backlight-dsi0` → `pwm@fd8b0020`（`PWM_CONTROLLER0` ch `2`），`period=25000 ns`（40 kHz），`polarity=0`，256 级 `[0,20,20,...,255]`，默认 `200`（当前 `78/255`） | `rk3588s-lubancat-4.dts` 使用 `pwm2m0_pins` = `<0 RK_PC4 3 &pcfg_pull_none>` |
| 触摸（仅记录） | `i2c@fead0000/gt911@5d`（`goodix,gt911`），`reset=GPIO1_PA0`，`irq=GPIO0_PC5`，XY 反向 | 非 V1 dtsi 复位为 `GPIO0_PC0`；本轮 UEFI 未启用触摸 |

## 2. 路线对比（原生 EDK2 vs 继承 U-Boot 帧缓冲）

- **路线 B（U-Boot `route-dsi0` 帧缓冲继承）【实机验证】不具备直接依据**：本板 Linux `dmesg` 明确打印 `failed to reserve memory for node 'drm-logo@0': base 0x0, size 0 MiB` 与 `failed to parse loader memory`，表明当前 U-Boot 2017.09 启动链未向操作系统保留可继承的 `drm-logo` 帧缓冲内存区。
- **路线 A（EDK2 原生 DSI2/DCPHY/VOP2 驱动）【源码确认】**：`edk2-rk3588-lubancat4` 已内置 `DwMipiDsi2Lib.inf`（含 `samsung_mipi_dcphy.c`，timing 表覆盖 `80..6500 Mbps`）、`PWMLib`、`Vop2Dxe` 与 `LcdGraphicsOutputDxe`，仅缺少板级 `gRockchipDsiPanelProtocolGuid` 提供者与 `PcdDisplayConnectors` 的 `VOP_OUTPUT_IF_MIPI0` 配置。

## 3. 隔离实现与构建校验【主机验证】

新增完全隔离的平台与脚本（不修改 `UniXNULubanCat4/`、`third_party/` 或既有已验证 `uefi-launcher.img`）：

- [UniXNULubanCat4Dsi0.dsc](../board/lubancat4/uefi/UniXNULubanCat4Dsi0/UniXNULubanCat4Dsi0.dsc)（`PcdDisplayConnectors = { VOP_OUTPUT_IF_MIPI0 (0x20), HDMI0 (0x800), DP0 (0x200) }`，`PcdDisplayRotationDefault = 0`）
- [UniXNULubanCat4Dsi0.Modules.fdf.inc](../board/lubancat4/uefi/UniXNULubanCat4Dsi0/UniXNULubanCat4Dsi0.Modules.fdf.inc)
- [EmbedfireDsi0Panel.c](../board/lubancat4/uefi/UniXNULubanCat4Dsi0/EmbedfireDsi0Panel.c)（`OscFreq=51669`、`DsiLaneRate=0` 自动推导 `344460 Kbps x 4`，与 Linux 实测 `344453 x 4 Kbps` 偏差 `0.002%`；`DsiFlags=0xA03`；`DscEnable=FALSE`；`STATIC_ASSERT` 锁定 43 B `init-seq`；`GPIO1_PD2`/`GPIO1_PA1`/`PWM2 GPIO0_PC4 func 3 40 kHz 200/255`；复用 `PwmFanIoSetup()` 已切至 `xin24m` 并解门控的 `CLK_PMU1PWM`/`PCLK_PMU1PWM`）
- [build-edk2-unixnu-lubancat4-dsi0.sh](../scripts/remote/build-edk2-unixnu-lubancat4-dsi0.sh)

关键源码核对：
- 【源码确认】`DwMipiDsi2Lib.inf` 声明 `[Depex] gRockchipPlatformConfigAppliedProtocolGuid`，晚于 `RK3588Dxe` 的 `SetupDisplayVariables()`（设置 `PcdDisplayConnectorsMask`），因此在 `PlatformEarlyInit()` 末尾调用 `AttachEmbedfireDsi0Panel()` 无竞态。
- 【源码确认】`edk2-rockchip` 中 `BIT(9)` 命名为 `MIPI_DSI_MODE_EOT_PACKET`，但在 `DwMipiDsi2Lib.c:1232` 执行 `val &= ~EOTP_TX_EN`，语义与 Linux `MIPI_DSI_MODE_NO_EOT_PACKET` 一致。
- 【源码确认】`lcd-gop-fallback-1080p.patch` 仅在 `Mode == NULL` 时触发，不覆盖 `MIPI0` 返回的 `1024x600@60Hz`。

产物校验（本地保存于 Git 忽略目录 `output/uefi-dsi0-20261229/`）：

| 产物 | 字节数 | SHA-256 | 校验结果 |
| --- | ---: | --- | --- |
| `uefi-launcher-dsi0.img` | `5,251,560` | `36571d14c797653cc3cfc9ee322daf0991454787fa72eac99d04097f1027bbdf` | `ARM\x64`、`text_offset=0xa000000`、`image_size=0x5021e8`、`FV_ENTRY=0x98e0`、`flags=0xa`，本地复算 SHA-256 一致 |
| `BL33_AP_UEFI-lubancat4-launcher-dsi0.Fv` | `5,242,880` | `5a02bee675c1573e195e12c2dd616ae583ada91a9b388b34f0c76f71a809ed6c` | `VolInfo` `_FVH` / `0x00500000`（34% Full） |
| `RK3588Dxe.efi` | — | `53a44046f274f3b97d57da09f7730754e345c709161e3a8c05ea7237f5b695d1` | 包含 `EBF410173V1RQ` 标记与精确 43 B `panel-init-sequence` |
| `DwMipiDsi2Lib.efi` / `Vop2Dxe.efi` / `LcdGraphicsOutputDxe.efi` | — | 见 `SHA256SUMS.txt` | `346/346` PE32+ AArch64 模块通过；`NorFlashDxe.efi` 未编入 |
| 原版 `uefi-launcher.img`（回滚基线） | `5,251,560` | `d612c2436d41e3fca5b6d0a70abb5ac187d895ade3d8745ef1fff8dc2183974f` | 工作站原文件未改动 |

## 4. 实机验证前待确认风险【尚未确认】

1. **未上板运行**：`PD_VO0` / `dcphy0` / `dsi0` 时钟域与复位在无 U-Boot 预初始化状态下能否直接锁定、实际亮度与时序是否正常，均须明日实机验证（先在 `/boot/firmware/` 旁路新增文件并用 `booti` 手动加载 `uefi-launcher-dsi0.img`，保留原版 `uefi-launcher.img` 与 `boot.scr`）。
2. **`EmbedfireDsi0PanelPrepare()` 调用时序**：背光在 `Prepare()` 内开启，早于 400 ms 的 `11`/`29` 初始化延时完成，可能出现短暂黑屏或闪白；如实机有闪白，再把 `PWM2` 开启移至 `dw_mipi_dsi2_connector_enable` 末尾。
3. **`VOP2` `dclk_out2`/`dclk_core2` 与 `CrtcID`**：实机 Linux 日志使用 `vp2`（`CrtcID == 2`）且分频均为 `2`，明日通过串口 `Vop2Dxe` / `DwMipiDsi2Lib` 日志确认 UEFI 选择的 VP 与链路带宽打印。
4. **触摸 `GT911`**：本轮固件未启用 `i2c5` / `GT911` 驱动，UEFI/XNU 触摸操作需后续单独适配。
