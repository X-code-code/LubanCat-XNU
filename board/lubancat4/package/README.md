# LubanCat-4 板级驱动包预留目录

本目录后续将按 `UniXNU` 设备仓库约定存放板级内核驱动包（在构建树中映射为 `kits/lubancat4/`）：

- `Rk3588Emmc/`：拟复用 `Ken-u/Rk3588Emmc`（`f871660b68ce0f9ae92b5d2e82db958f468522aa`），需先满足：
  1. 实机核对 eMMC 真实字节容量与 512 B 逻辑扇区；
  2. 完成 iPadOS 17.7.11 kernelcache `IOBlockStorageDevice` 审计绑定（参考 `UniXNU-evb10/scripts/bind-emmc-storage.py`）；
  3. 确保内核窗口或 ADMA2 bounce buffer 落在 4 GiB 以下物理地址；
  4. 先以只读模式验证，再评估 Data 写窗口。
- `Rk3588DvfsBoard.cpp` / `Rk3588XhciBoard.cpp`：待野火原理图与实机供电/电压表核对后再引入。
- `Mali/`：待最小启动、存储和 GOP 显示稳定后再接入。

当前阶段无任何板级存储/显示/GPU/USB 驱动实现，不伪造绑定审计文件。
- `LinkStubs.c`：当前阶段唯一的板级 package 编译单元：为 SoC 公共补丁 `rk3588-root-trust.patch` 引用的 `native_emmc_root_trusted` 提供 weak 定义，**返回 0（无 eMMC 驱动时拒绝 root 担保）**，不伪造任何已验证结果；将来接入真实 `libRk3588Emmc.a` 时由强符号覆盖。由 `scripts/build-link-stubs.py` 生成 `build/link-stubs/libLinkStubs.a` 并在 `CONFIG_XNU_EXTRA_LD_ARCHIVES` 中 force-load。

