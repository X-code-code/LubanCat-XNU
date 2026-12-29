# 25 · 显示、GPU、USB、网络源码差异分析与离线小测试

日期：2026-12-29  
范围：纯主机侧源码/配置/DTS 对比；未连接开发板，未执行任何外设驱动或写盘。

## 1. 参考板与 LubanCat-4 差异矩阵

对四块板运行 `scripts/remote/compare_board_features.py`（`CAT_ROOT` 下的 `third_party/UniXNU-{orangepi5,opi5plus,evb10}` 与本仓库 `board/lubancat4`），编译各板 DTS 到临时 DTB 并用内置 FDT 解析器检查节点状态，同时提取 `board.toml` 的 archive 命令、内核参数和 defconfig 开关：

| 板 | 显示 DTS | GPU DTS | USB DTS | 网络 DTS | 显示 archive/参数 | GPU archive/参数 | USB archive/参数 | 网络 archive/参数 | 显示 defconfig |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EVB10 | 无 vop/hdmi 节点 | `gpu` disabled | 无 | `wlan` **okay**（仅 ADT 占位） | 1 个 archive，多个 VOP/legacy 参数 | 2 个 archive，多个 `mali=*` 参数 | 0 | 3 个 archive，0 个相关参数 | `evb10_display_defconfig` |
| Orange Pi 5 | 无 vop/hdmi 节点 | `gpu` disabled | 无 | 无 | 2 个 archive，多个 VOP/legacy 参数 | 2 个 archive，多个 `mali=*` 参数 | 2 个 archive，`opi5-usb=5` | 1 个 archive（`build-orangepi5-eth.py`） | `orangepi5_display_defconfig` |
| Orange Pi 5 Plus | `vop`/`hdmi` disabled | `gpu` disabled | 无 | 无 | 2 个 archive，多个 legacy/VOP 参数 | 2 个 archive，`mali=*` 参数 | 1 个 archive，`opi5-usb=5` | 0 | `opi5plus_display_defconfig` |
| **LubanCat-4** | `vop`/`hdmi` disabled | `gpu` disabled | 无（无 USB 节点） | 无（无 wlan/gmac） | **0 / 0** | **0 / 0** | **0 / 0** | **0 / 0** | **无**（全部 defconfig 显示开关为 `n`） |

- 【主机验证】LubanCat-4 的核心 archive 命令全部是基础内核/加密/CPU/平台/无驱动拒绝与 mockfs 组件（第 8 轮时 9 条；后续 `docs/26` 补入 `build-link-stubs.py` 与 `build-mockfs-fixture.py` 共 11 条：`build-libpthread-kernel.py`、`build-corecrypto-14.py`、`component:ArmDTPlatform`、`apply-armcpu-patches.py`、`component:ArmCpu`、`component:AppleKeyStoreState`、`component:SoftwareAES`、`build-software-aes-bindings.py`），**没有任何显示/GPU/USB/网络 archive**；`CONFIG_XNU_NATIVE_LEGACY_DISPLAY=n`、`CONFIG_XNU_NATIVE_MOBILE_DISPLAY=n`、`CONFIG_XNU_EXTRA_LD_ARCHIVES=""`。
- 【源码确认】四块板的 `[components].include` 都包含 `GopFramebuffer`（组件目录/构建阶段是通用显示后端），但 LubanCat-4 未启用 `NativeLegacyDisplay`/`NativeMobileDisplay` 配置，未构建/链接显示 archive，因此不能仅凭组件被选中推断显示已启用。

## 2. 分领域差异

### 2.1 显示

- 【源码确认】参考板均以 `GopFramebuffer` + `NativeLegacyDisplay`/VOP2 路径为核心：
  - EVB10 默认/显示 defconfig 启用 `evb10_display_defconfig`，archive 含 `build-evb10-display.py`，启动参数含 `evb10-vop=2`、`evb10-vop-direct=1`、`evb10-vop-fence=1` 与 `offline-legacy-*`；
  - Orange Pi 5 含 `build-orangepi5-display.py`、`build-rk3588-vop-direct.py`，参数含 `rk3588-vop-direct=1`、`rk3588-vop-esmart=2`、`rk3588-vop-vp=2`、`rk3588-vop-fence=1`；
  - Orange Pi 5 Plus 含 `build-opi5plus-display.py`、`build-rk3588-vop-direct.py`，同样带 VOP/legacy 参数，但其 DTS 中 `vop`/`hdmi` 明确 disabled（驱动按固定物理地址访问，不导出 ADT）；
  - `third_party/GopFramebuffer/README.md` 显示该组件支持 GOP 帧缓冲、BGRA/压缩/半浮点交换、`vsync` 定时、fence 等待与 macOS 控制台马表接管；这些能力只有在启用对应配置/archive/参数后参与构建。
- 【源码确认】LubanCat-4 `board/lubancat4/dts/lubancat4.dts` 将 `vop@fdd90000`（`rockchip,rk3588-vop`）与 `hdmi@fde80000`（`rockchip,rk3588-dw-hdmi`）声明为 `disabled`，仅作文档化占位；`board/lubancat4/board.toml` 无 VOP/HDMI 参数；配置文件注释明确“无显示”。Linux 只读勘测仅确认 DSI0 1024×600p60 与 HDMI0 VP0/GPIO4_PB6 的硬件绑定（见 `docs/13`、`docs/14`），XNU GOP/VOP 出图仍未验证。

### 2.2 GPU

- 【源码确认】参考板 archive 均包含 `build-mali-firmware.py` 与板级 Mali 驱动构建（`build-evb10-drivers.py Mali` / `build-orangepi5-drivers.py Mali` / `build-opi5plus-drivers.py Mali`），内核参数含 `mali=8`、`mali-metal=1` 等；`third_party/Mali/README.md` 说明驱动针对 Mali-G610 CSF/Valhall（10.8），需要 vendor `mali_csffw.bin` 生成 `mali_csffw.inc`，通过 Panthor 风格 `IOUserClient` 暴露给 `third_party/MaliMetal`（PanVK/libdrm 替身/Metal 插件）。
- 【源码确认】所有参考板及 LubanCat-4 的 DTS 中 `gpu@fb000000`（`rockchip,rk3588-mali`/`arm,mali-valhall-csf`）均为 `disabled`：驱动用固定物理地址，节点不导出 ADT；SoC 共享目录 `UniXNU-rk3588-common/scripts/data/Rk3588Dvfs` 还包含 `Rk3588Gpu.cpp`/电源/时钟控制。
- 【源码确认】LubanCat-4 无 `libMali.a`/`build-mali-firmware.py`/Mali 相关内核参数，且 `[components]` 不含 `Mali`/`MaliMetal`；`board/lubancat4/configs/lubancat4_defconfig` 注释明确“待完成 IPSW 审计与实机容量核实后再接入 libMali.a”。Linux 只读勘测识别 Panthor，仅说明内核有 Linux 驱动，不代表 XNU 可启用 Mali。

### 2.3 USB

- 【源码确认】Orange Pi 5 archive 含 `build-orangepi5-usb.py` 与 `build-rk3588-xhci.py kits/orangepi5/Rk3588XhciBoard.cpp`，参数 `opi5-usb=5`；Orange Pi 5 Plus 含 `build-opi5plus-usb.py` 与 `opi5-usb=5`；EVB10 默认 archive 无独立 USB host 驱动条目（仅有触摸/音频/HID 类板级条目）；共享 SoC `Rk3588Xhci` 头文件/测试位于 `third_party/UniXNU-rk3588-common/scripts/data/Rk3588Xhci/`。
- 【源码确认】LubanCat-4 无 USB archive、无 USB 相关启动参数、DTS 无 USB/xHCI/Type-C 节点；虽然 UEFI 固件 DSC 构建包含 `XhciDxe`/`UsbDpPhyDxe` 等模块，但内核侧没有 USB host 驱动归档，因此 XNU 阶段 USB 输入/存储不可用（且当前阶段禁止向板载存储写入）。

### 2.4 网络

- 【源码确认】EVB10 是唯一有 ADT `wlan` 节点（`brcm,bcm4329-fmac`，仅占位无寄存器）的参考板，并有 `build-wifi-firmware.py`、`build-evb10-drivers.py Evb10Wifi`、`build-evb10-wifinet.py` 三个网络相关 archive；Orange Pi 5 有 `build-orangepi5-eth.py`（GMAC1 以太网）archive；Orange Pi 5 Plus 默认计划无网络 archive/参数；共享 SoC 目录提供 `Rk3588Dvfs` 等基础设施。
- 【源码确认】LubanCat-4 无网络 archive、无网络/无线参数、DTS 无 `gmac`/`wlan` 节点；UEFI DSC 虽设 `PcdGmac1Supported = TRUE`，XNU 内核侧未链接任何网络驱动。

## 3. 离线可验证小测试

新增 `scripts/remote/compare_board_features.py` 与 `tests/test_feature_diff.py`（6 个测试）：

- 内置最小 FDT 解析器（`parse_fdt`）与节点分类（显示/GPU/USB/网络，兼容名与节点名匹配，`status` 缺省视为 `okay`）；
- 合成 FDT 正向分类（`vop`/`hdmi` disabled、`gpu` disabled、`dwc3` enabled、`gmac`/`wlan` enabled）及 5 个反例（坏 magic、截断、总长/块越界、缺 `FDT_END`、坏 token）；
- 合成 board.toml/defconfig 归档/参数/库标记分类（`libMali.a`、`libDemoUsb.a`、`libDemoEth.a` 等）；
- LubanCat-4 真实配置断言：4 类 archive/参数标记均为空、所有 defconfig 显示开关为 `n`、无 `[userdata]`、`dram_size="0x0"`、`example=true`、`board.toml` 运行前后字节一致；
- 若 `dtc` 可用，编译 LubanCat-4 DTS 断言四类 enabled 节点计数均为 0、`gpu` disabled ≥1、`display` disabled ≥2；并编译 Orange Pi 5 DTS 验证 GPU disabled 与 Mali archive 标记至少 1，确保不是空比较；
- 运行结果：`tests/test_feature_diff.py` `Ran 6 tests ... OK`；实际 CLI 产出矩阵见 `experiments/r2/board-feature-matrix.json`（未进入 Git）。

## 4. 结论与边界

- 【主机验证】源码/DTS/配置层面，LubanCat-4 与三块参考板在显示、GPU、USB、网络四个领域均存在明确差异：参考板各自启用了对应的板级/SoC 驱动与启动参数，LubanCat-4 全部保持禁用/未接入；本轮只验证了配置与源码差异，**未证明任何一方硬件功能在 LubanCat-4 上可用**。
- 【尚未确认】显示/GPU/USB/网络的实机测试、固件/时钟/电源域时序、IPSW kernelcache 驱动绑定与 Metal 用户态兼容性均留待后续硬件阶段；在此之前不得修改 `board/lubancat4` 为 `example=false` 或写入真实内存/分区布局。
