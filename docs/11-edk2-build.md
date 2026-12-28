# 11 LubanCat-4 EDK2 固件交叉编译记录

本文记录在无 `sudo`、受 cgroup v2 限制的远程 Ubuntu 24.04 工作站（`<REMOTE_HOST>`）上，使用项目独立工具链成功交叉编译并校验 `LemonFan-maker/edk2-rk3588-lubancat4`（`189a9d32a2e29d39d939eaa5d3ebc01200ca7453`）`DEBUG` 固件的全过程、输入 SHA-256、排障记录及产物结构分析。

- **证据等级**：【主机验证】（**未实机烧录、未在 LubanCat-4 上执行**）。
- **自动化脚本**：[scripts/remote/build-edk2-lubancat4.sh](../scripts/remote/build-edk2-lubancat4.sh)。

## 1. 上游输入与 SHA-256 锁定

所有压缩包缓存在远端 `incoming/edk2-tarballs/`（不进 Git）。

| 组件 | 锁定提交 | SHA-256 |
| --- | --- | --- |
| `tianocore/edk2` | `fbe0805b2091393406952e84724188f8c1941837` | `01b2fb1b58bf44dc44f14e2f89b7d029869ff5c1dae1708e8e23b600743c0d57` |
| `tianocore/edk2-platforms` | `b1be341ee6f9ffde833779cf129660e510b8eb61` | `eb3a1c343e98ae34cd4f4768aae2bd4b480096601e08488215cbe049c685a699` |
| `tianocore/edk2-non-osi` | `ea2040c2d4e2200557e87b9f9fbd4f8fb7a2b6e8` | `a726656c45dd1e1698cc2ffd838b143197f6c574725a5c9bf42d1b01ea7f0719` |
| `google/brotli` | `f4153a09f87cbb9c826d8fc12c74642bb2d879ea` | `6d6cacce05086b7debe75127415ff9c3661849f564fe2f5f3b0383d48aa4ed77` |
| `devicetree-org/pylibfdt` | `cfff805481bdea27f900c32698171286542b8d3c` | `1193910f475fde07f3cd4fe1c1a353d69b8cedb574967134838fcdc8208d224e` |
| `kkos/oniguruma` | `abfc8ff81df4067f309032467785e06975678f0d` | `eea977380ebb1871d5de38c4f7f15442ee690c90bdf790590d930a6bbf347f28` |
| `openssl/openssl` | `98acb6b02839c609ef5b837794e08d906d965335` | `32f22a54c0119c9c7b7e812342d12d22b39bde61c46038bf401e7a356e4c7454` |
| `MIPI-Alliance/public-mipi-sys-t` | `370b5944c046bab043dd8b133727b2135af7747a` | `9fda3b9a78343ab2be6f06ce6396536e7e065abac29b47c8eb2e42cbb4c4f00b` |
| `ARMmbed/mbedtls` | `8c89224991adff88d53cd380f42a2baa36f91454` | `b5c7e7c54e013c168f4aae036e59912785f11b4aeebd57f6165a14e879b9a82c` |
| `DMTF/libspdm` | `98ef964e1e9a0c39c7efb67143d3a13a819432e0` | `634cbdf10bcaf32f3446b1bf8be7e8a60cecd1e9500e512f01e3c15b74cbcfd3` |
| `akheron/jansson` | `e9ebfa7e77a6bee77df44e096b100e7131044059` | `e7935c0d91d6d22f6dee710a26b23e228ecc4fe8ef7e8f756558c3599f68c3b4` |

### `misc/rkbin` 最小拉取文件（commit `7c35e21a8529b3758d1f051d1a5dc62aae934b2b`）

因 `--open-tfa 0` 直接复用 Rockchip 预编译 BL31/BL32，未拉取数百 MB 的完整 `rkbin` 与 `arm-trusted-firmware`：

| 文件 | SHA-256 |
| --- | --- |
| `RKBOOT/RK3588MINIALL.ini` | `f3b56dea75d5b7e8d1ad16ad3a5c0625762a4a3f67273d4b51f427be22156fb2` |
| `RKTRUST/RK3588TRUST.ini` | `8ebe7dea9ac09aa1809ef51bb279f01886061cd53d4580ecd8885fa6d7619deb` |
| `bin/rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.18.bin` | `d89d40a8183b099589bfcffc5cc2ce9d874eb5b1d19b78bdad2cfcf45b9cb68f` |
| `bin/rk35/rk3588_spl_v1.13.bin`（实际打包按 upstream 规避 bug 使用 `misc/rk3588_spl_v1.12.bin`） | `2134bffc64b9a9434fbeeb6bbbbc8218bd8933ee7765fc7a05be5603d8437480` |
| `bin/rk35/rk3588_bl31_v1.47.elf` | `226567ab56b5d5ba5201e93111c117472a38f7e5881d2fd4e5b8124d5d330cfa` |
| `bin/rk35/rk3588_bl32_v1.17.bin` | `66e4b7a4cd05b86d45085ccc6f676d596c581d7e5c981c916c874abd0ebfad54` |

### `dt-bindings` 头文件来源差异核对结果

- 【主机验证】已通过 `git.kernel.org` `devicetree-rebasing @ 0449e8973a84b92f615badc9ebcce97ca0a6bd30` 逐字节核对两份头文件：
  - `clock/rockchip,rk3588-cru.h`（SHA-256 `c587027a682d8e1fad79cae6cd176d7ccde71499c1742a778ba26b23938d2671`）：与上游 **逐字节一致**（`MATCH=True`）；
  - `power/rk3588-power.h`（本地 `a46321c7...` vs 上游 `9b19aa4c...`）：仅第 1 行 SPDX 注释大小写不同（`or` vs `OR`），`RK3588_PD_CPU_0`（`0`）至 `RK3588_PD_PMU1`（`43`）全部宏定义完全一致。

## 2. 编译环境与排障过程

1. **无 sudo `uuid-dev` 与 `pyelftools`**：通过 `apt-get download` 下载至 `toolchain/packages-extra/` 并解包到 `toolchain/local-extra/`（见 `manifests/ubuntu-noble-extra.sha256`）；修复 `libuuid.so` 软链接指向系统 `/usr/lib/x86_64-linux-gnu/libuuid.so.1.3.0`。
2. **`BaseTools` 跳过 `Tests`**：`make -C edk2/BaseTools` 末尾调用 `Tests` 时因缺少 `python` 命令失败（系统仅有 `python3`）。改为分别执行 `make -C edk2/BaseTools/Source/C` 与 `make -C edk2/BaseTools/Source/Python` 并显式导出 `PYTHON_COMMAND=python3`。
3. **`tools_def.template` 与子模块 `.dec` 硬依赖**：`edk2 @ fbe0805b20` 已提供 `*_GCC_AARCH64_CC_PATH`（第 1819 行），因此直接使用 `-t GCC`；`MdePkg.dec`、`CryptoPkg.dec`、`SecurityPkg.dec`、`RockchipPkg.dec`、`RedfishPkg.dec` 无条件声明的 include 路径均已按上表补齐。
4. **`aarch64-linux-gnu-gcc-ar` 缺失**：项目内 `toolchain/local/usr/bin/` 仅带 `-13` 后缀工具（如 `aarch64-linux-gnu-gcc-ar-13`）。脚本在 `$OUT_BASE/bin-wrappers/` 下自动建立软链接（`gcc-ar`、`gcc-nm`、`gcc-ranlib`、`cpp`、`gcov`），不改动 `toolchain/local/`。
5. **EDK2 单模块并发竞争**：外层导出的 `MAKEFLAGS=-j6` 渗入单模块 `tbuild GNUmakefile`，导致 `Ip4Dxe.offset` 与 `Ip4Dxe.efi` 并发竞争报 `没有规则可制作目标`。在调用 `build` 前显式 `unset MAKEFLAGS`，仅保留 `-n 6` 模块级并行后顺利编完。

## 3. 编译命令与产物清单（`DEBUG / GCC / -n 6`）

执行命令（耗时 `32` 秒，退出码 `0`）：

```bash
bash scripts/remote/build-edk2-lubancat4.sh --build --release DEBUG --toolchain GCC --jobs 6
```

输出目录（远端，未进 Git）：`<REMOTE_ROOT>/build/edk2-lubancat4/DEBUG/`

| 产物文件 | 大小（字节） | SHA-256 |
| --- | --- | --- |
| `RK3588_NOR_FLASH.img` | `8,323,072`（`0x7F0000`） | `d43376d4176c2bc94c9d6e1ca3ee44d4a470a001f43430dc27dbda6c548081ce` |
| `NOR_FLASH_IMAGE.fd` | `8,323,072`（`0x7F0000`） | `0e90d9f541d406b43f27105f3883e3fc53a068106bbe9301c6a2c7a3d33a8048` |
| `lbc-4_EFI.itb` | `5,985,792`（`0x5B5600 < 0x6C0000`） | `d267a3d458c331d8f3650753b7cb6e398b7f922c7abd93bfd67ebc77589ac1d6` |
| `idblock.bin` | `307,200` | `d6e5f10327a765eb0dd98636afb3c21041dad324296e91c53d99f2e0fcea9c3f` |
| `BL33_AP_UEFI.Fv` | `5,242,880`（`0x500000`） | `d00d23172ad702c5e8fb60208ebf095f9ae24cae04af0788754c1d16b928e334` |

- 【主机验证】注意：`RK3588.fdf` 最后一个区域 `NV_FTW_SPARE` 止于 `0x7E0000 + 0x10000 = 0x7F0000`，因此实际镜像为 `8,323,072` B，比文档常称的 “8 MB” 少 64 KiB。
- 【主机验证】`FVMAIN`：`10,579,200` B 总计、`10,579,192` B 已用（**99% Full**，仅余 8 字节）；压缩放入 `BL33_AP_UEFI` 后为 `1,775,312` B（**33% Full**，余 `3,467,568` B）。

## 4. 产物结构核验（FIT / FV / PE32+）

### 4.1 FIT 镜像节点（`fdtget`）

| 节点 | `type` | `os` | `arch` | `load` | 备注 |
| --- | --- | --- | --- | --- | --- |
| `edk2` | `standalone` | `U-Boot` | `arm64` | `0x200000` | 兼容 Rockchip v1.12 SPL 移交要求 |
| `atf-1` | `firmware` | `arm-trusted-firmware` | `arm64` | `0x40000` | BL31 PT_LOAD 段 1 |
| `atf-2` | `firmware` | `arm-trusted-firmware` | `arm64` | `0xf0000` | BL31 PT_LOAD 段 2 |
| `atf-3` | `firmware` | `arm-trusted-firmware` | `arm64` | `0xff100000` | BL31 PT_LOAD 段 3（PMU SRAM） |
| `optee` | `firmware` | `op-tee` | `arm64` | `0x8400000` | BL32 v1.17 |
| `fdt` | `flat_dt` | — | `arm64` | — | `misc/rk3588_spl.dtb` |
| `nvdata` | `standalone` | — | `arm64` | `0x7c0000` | NVRAM 变量区 |

### 4.2 `BL33_AP_UEFI.Fv` 与 PE32+ AArch64 模块检查

- 【主机验证】`VolInfo` 验证签名 `_FVH (4856465F)`、Revision `0x0002`、块大小 `0x1000`、块数 `0x500`、总大小 `0x00500000`、`EFI_FV_FILETYPE_SECURITY_CORE` 存在且有效。
- 【主机验证】扫描全部生成的 `.efi`：**339 / 339 个文件均为合法 PE32+（`0x20B`）AArch64（`0xAA64`）镜像，0 异常**。
- 【主机验证】关键模块存在性：`DwMmcHcDxe`（49,152 B）、`RkSdmmcDxe`（20,480 B）、`EmmcDxe`（45,056 B）、`SdDxe`（36,864 B）、`SdMmcPciHcDxe`（57,344 B）、`Vop2Dxe`（69,632 B）、`LcdGraphicsOutputDxe`（40,960 B）、`NvmExpressDxe`（57,344 B）、`FdtPlatformDxe`（61,440 B）、`AcpiPlatformDxe`（24,576 B）、`RkFvbDxe`（262,144 B）、`I2cDxe`（36,864 B）、`UsbDpPhyDxe`（28,672 B）、`OhciDxe`（49,152 B）、`EhciDxe`（49,152 B）、`XhciDxe`（69,632 B）、`GmacPlatformDxe`（28,672 B）、`LogoDxe`（430,080 B）、`Shell`（1,105,920 B）、`UiApp`（176,128 B）。
- 【主机验证】`Guid.xref` 确认包含 `DeviceTree-Vendor`、`DeviceTree-Mainline`、`AcpiTables`、`LogoDxe`、`DwMmcHcDxe`、`EmmcDxe`、`Vop2Dxe`、`FdtPlatformDxe`、`RK3588Dxe`。

## 5. `UniXNULubanCat4` `-L` 链式启动器版构建（不覆盖板载 eMMC）

在保留上述基础版验证的基础上，已新增独立板级叠加配置与树外构建脚本：

- 叠加 DSC：[board/lubancat4/uefi/UniXNULubanCat4/UniXNULubanCat4.dsc](../board/lubancat4/uefi/UniXNULubanCat4/UniXNULubanCat4.dsc)
- 模块列表：[board/lubancat4/uefi/UniXNULubanCat4/UniXNULubanCat4.Modules.fdf.inc](../board/lubancat4/uefi/UniXNULubanCat4/UniXNULubanCat4.Modules.fdf.inc)
- 构建脚本：[scripts/remote/build-edk2-unixnu-lubancat4.sh](../scripts/remote/build-edk2-unixnu-lubancat4.sh)

### 关键适配点（不修改 `third_party/`）

1. **EL2 → EL1 降级与调试保护**：构建时暂存复用 `uefi-orangepi5` 的 `UniXNUPlatformLib`（SEC 入口降级至 EL1）、`UniXNUBootWdtDxe`（DW 看门狗 `0xfeaf0000` 兜底）、`UniXNUMemMapDxe`（串口打印 `MEMMAP:`），并把 `lcd-gop-fallback-1080p.patch` 打到树外 `overlay/`。保留 `edk2-rk3588-lubancat4` 自带的 `RockchipPlatformLib`（已设为 `vdd_gpu_s0 = 750 mV` 且不覆写 eMMC pinconf）。
2. **`RK_NOR_FLASH_ENABLE=FALSE`**：`-L` 启动器模式关闭 `NorFlashDxe`，构建完成后脚本断言构建目录中不存在 `NorFlashDxe.efi`，避免访问板载 SPI NOR。
3. **`edk2 @ fbe0805b20` API 兼容**：
   - `Rockchip.dsc.inc` 全局绑定 `EmbeddedPkg/Library/FdtLib`，故在 DSC 中按模块将 `UniXNU`、`UniXNUDxe`、`DarwinBoot`、`UniXNUBootWdtDxe` 覆盖为 `MdePkg/Library/BaseFdtLib`；
   - `gFdtTableGuid` 在该版 `edk2` 中位于 `EmbeddedPkg/EmbeddedPkg.dec`，且 `BaseFdtLib` 编入了 `libfdt`（含 `fdt_overlay.c`）但未封装 `FdtGetProp`/`FdtSetProp`/`FdtDelNode`/`FdtOverlayApply`，脚本仅在树外 `overlay/` 与暂存副本注入最小兼容垫片。
4. **禁用大地址加载**：设置 `PcdImageLargeAddressLoad = FALSE`，防止 `RtkUndiDxe` 切碎 4 GiB 以上连续内存段。

### 构建产物与校验（`launcher / DEBUG / GCC / -n 6 / WDT=1`）

- 【主机验证】编译耗时 `32` 秒，复位向量 `first instruction 0x14002638 = B +0x98e0`。
- 【主机验证】`FVMAIN`：`10,435,784 / 10,435,840` B（`99% Full`，余 `56` B）；`BL33_AP_UEFI`：`1,788,656 / 5,242,880` B（`34% Full`，余 `3,454,224` B）。
- 【主机验证】`VolInfo` 确认 `_FVH`、Revision `0x0002`、块长 `0x1000`、总大小 `0x00500000`（解析 LZMA 段因未传 `GuidedSectionTools.txt` 返回状态码 2，属正常现象）。
- 【主机验证】**`346 / 346` 个 `.efi` 模块均为合法 PE32+ AArch64 镜像**；`Guid.xref` 确认包含 `UniXNU`、`UniXNUDxe`、`DarwinBoot`、`UniXNUBootWdtDxe`、`UniXNUMemMapDxe`、`Vop2Dxe`、`DwMmcHcDxe`、`EmmcDxe`、`LogoDxe`；确认无 `NorFlashDxe.efi`。
- 【主机验证】`uefi-launcher.img` ARM64 Linux Image 魔数 `ARM\x64`、`text_offset=0xa000000`、`image_size=0x5021e8`、`flags=0xa`、内嵌 FV `_FVH` 校验通过。

| 产物文件（远端 `build/edk2-unixnu-lubancat4/launcher-DEBUG/`） | 大小 | SHA-256 |
| --- | --- | --- |
| `BL33_AP_UEFI-lubancat4-launcher.Fv` | `5,242,880` B | `aa873eb519789329890068654f3d8428866fcf53996fce8a0da522768fb1960f` |
| `uefi-launcher.img` | `5,251,560` B | `d612c2436d41e3fca5b6d0a70abb5ac187d895ade3d8745ef1fff8dc2183974f` |
| `boot.scr`（Rockchip `0xffffffff` 终止词，CRC32 通过） | `1,209` B | `ba191cdc7ed1c7abdad7e1ad11a9f49e6cef1e828c822eb33af01293af4f0405` |
| `boot-std.scr`（标准 `0x0` 终止词，CRC32 通过） | `1,209` B | `a3ec81ace9d95be5b017c7c4976ca1febac375f44571de0d4fb4d5ad1efbe8c6` |
| `UniXNU.efi` | `112` KiB | `e3114071a9229b046d6eaec3c36e1abd3b2969909599a728c32c724568ea620b` |
| `UniXNUDxe.efi` | `20` KiB | `3f5a879ece5f49e3ee7e6a96eca62be5a0aaf30c31edf46ab4b41369e5a7b09b` |
| `DarwinBoot.efi` | `56` KiB | `7be085aed78420df248bf0009309f8e612108417b54923fd7196236474ca0a92` |
| `UniXNUBootWdtDxe.efi` | `24` KiB | `2e662fee5c0adeec5c9d1d13f02d0dd04079c8c7073a2ec324b46b42ab9b3838` |
| `UniXNUMemMapDxe.efi` | `84` KiB | `3129764d7b3961ae3bf6e5f0c54e1ed41a474f585a76928e8951620851198dc0` |

### 外部 TF 卡非破坏启动边界

- 【尚未确认】**零实机验证**：LubanCat-4 现有 U-Boot 的 `boot_targets` 顺序、`boot.scr` 终止词（`0xffffffff` vs `0x0`）、`LubanCat-4` vs `V1` 修订版均待板上核实。
- 严禁使用 `rkdeveloptool` 向板载 eMMC 刷写 `RK3588_NOR_FLASH.img` / `lbc-4_EFI.itb`（会导致原系统引导被覆盖且 `rkdeveloptool rd 3` 失效）。若后续用户授权进入实机阶段，仅应把 `uefi-launcher.img` 与 `boot.scr` 放入独立 FAT32 TF 卡分区，通过现有 U-Boot `booti 0xa000000 - ${fdtcontroladdr}` 链式拉起，并先以串口采集 `MEMMAP:`（此时尚无 XNU 内核/根盘，只会停留在 UEFI Shell / UniXNU 菜单）。
- 【尚未确认】基础版仍未生成 `MiniLoaderAll.bin`（避免依赖闭源 `boot_merger`）。
