# LubanCat-4 板级驱动包预留目录

本目录后续将按 `UniXNU` 设备仓库约定存放板级内核驱动包（在构建树中映射为 `kits/lubancat4/`）：

- `Rk3588Emmc/`：拟复用 `Ken-u/Rk3588Emmc`（`f871660b68ce0f9ae92b5d2e82db958f468522aa`），需先满足：
  1. 实机核对 eMMC 真实字节容量与 512 B 逻辑扇区；
  2. 完成 iPadOS 17.7.11 kernelcache `IOBlockStorageDevice` 审计绑定（参考 `UniXNU-evb10/scripts/bind-emmc-storage.py`）；
  3. 确保内核窗口或 ADMA2 bounce buffer 落在 4 GiB 以下物理地址；
  4. 先以只读模式验证，再评估 Data 写窗口。
- `Rk3588DvfsBoard.cpp` / `Rk3588XhciBoard.cpp`：待野火原理图与实机供电/电压表核对后再引入。
- `Mali/`：待最小启动、存储和 GOP 显示稳定后再接入。

当前阶段无任何可编译的板级驱动实现，不伪造绑定审计文件。
