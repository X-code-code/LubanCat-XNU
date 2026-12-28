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

### `dt-bindings` 头文件来源差异披露

- 【主机验证】`git.kernel.org` 对 `devicetree-rebasing` 单文件 plain 接口存在限流/重置，因此在编译时改从 GitHub raw 获取两份头文件：
  - `clock/rockchip,rk3588-cru.h`（SHA-256 `c587027a682d8e1fad79cae6cd176d7ccde71499c1742a778ba26b23938d2671`）：来自 `torvalds/linux` tag `v6.12`；
  - `power/rk3588-power.h`（SHA-256 `a46321c7ec60c47b556d2bbfc5ee747830eb5c26fff8e97dfc5a0a7429a96fba`）：来自 `LubanCat/kernel` commit `d841bee35630aca69cdc4d71089c82761bfeb023`。
- 【尚未确认】尚未与 `devicetree-rebasing @ 0449e8973a84b92f615badc9ebcce97ca0a6bd30` 做逐字节比对，后续严苛复现时需核对一致。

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

## 5. 已知限制与后续步骤

- 【尚未确认】以上固件为原版 `LemonFan-maker/edk2-rk3588-lubancat4` 基础 UEFI，**尚未集成** `UniXNUPkg` / `DarwinBootPkg` / `UniXNUPlatformLib`（EL2->EL1）/ `UniXNUBootWdtDxe` / `UniXNUMemMapDxe`，也未在 8 GB LubanCat-4 实机测试。
- 【尚未确认】未生成 `MiniLoaderAll.bin`（`boot_merger` 未按需拉取，避免依赖闭源二进制；后续仅在真正需要 MaskRom 恢复工具时再评估）。
- 下一步（纯软件）：基于已编通的 `BL33_AP_UEFI.Fv` 与 `uefi-orangepi5` 模式，设计独立的 `UniXNULubanCat4` overlay 与 `-L` 启动器版（关闭 `RK_NOR_FLASH_ENABLE`），以便将来从 TF 卡由 U-Boot 链式启动而不碰板载 eMMC。
