# 13 LubanCat-4 板级适配雏形设计

本文记录 `board/lubancat4/` 的设计原则、文件布局、与 `UniXNU` `schema_version = 2` 规范的对齐方式、以及离线验证结果。

## 1. 目录结构

在保留原有 `board/lubancat4/console.dts`（供顶层 `make check` / `scripts/remote/test-arm64.sh` 使用）的基础上，新增符合 `UniXNU` 设备仓库规范的结构：

```text
board/lubancat4/
├── console.dts                 # 原有拓扑与 UART 检查 DTS（保留未删，不可启动）
├── README.md                   # 板级目录说明与未知参数清单
├── board.toml                  # schema_version = 2，example = true（草稿保护）
├── feeds.toml                  # 锁定 UniXNU-rk3588-common @ 10df4ce8b58a32c80ff08017ea5cca56c83abf90
├── local.toml.example          # [[source]] 本地覆盖模板（与 UniXNU 解析器一致）
├── porting.toml                # 区域移植状态（全 planned，hardware_verified = false）
├── configs/
│   └── lubancat4_defconfig     # 最小无显示、MOCKFS、无持久化写入配置雏形
├── dts/
│   └── lubancat4.dts           # 继承 rk3588.dtsi，未知内存窗口严格保持 0x0 占位
├── patches/
│   └── xnu/series              # 设备层空补丁序列（暂仅继承 arch/soc/os）
├── package/
│   └── README.md               # 预留后续 Rk3588Emmc / DVFS / Mali 接入说明
└── scripts/
    └── check-board.py          # TOML 不变量、DTS 编译拓扑校验与 UniXNU 离线解析测试
```

## 2. 严格禁止伪造未知硬件参数的设计

| 参数 | 当前取值 | 原因 | 解除条件 |
| --- | --- | --- | --- |
| `board.example` | `true` | 防止草稿配置被误送入构建/镜像流水线 | 完成实机采集与内存/存储确认 |
| `memory@0 reg` / `payload.dram_size` | `<0 0 0 0>` / `"0x0"` | 未知实机 UEFI `MEMMAP:` 可用连续窗口 | 运行 `MemMap` 探针，并考虑 `Rk3588Emmc` 的 `< 4 GiB` DMA 限制 |
| `[userdata]` LBA 范围 | 省略 | 64 GB eMMC 真实字节容量与 `LOG-SEC` 未知 | 实机 `lsblk -b` + 独立备份 |
| `CONFIG_XNU_SOURCE_MOCKFS` | `y` | 暂无经审计绑定的存储驱动 | 绑定 `Rk3588Emmc` 并验证只读挂载后切为 `n` |
| `CONFIG_XNU_EXTRA_LD_ARCHIVES` | `""` | 未编译 `libRk3588Emmc.a` / `libMali.a` | 完成 IPSW 审计与驱动编译 |
| `sdmmc@fe2c0000` / `vop@fdd90000` / `hdmi@fde80000` / `gpu@fb000000` | `disabled` | 文档化物理基址，避免误导出至 ADT 或拉伸 `/arm-io` 窗口 | 对应阶段验证后再启用 |

## 3. 硬件映射与 `rk3588.dtsi` 继承核对

- 【源码确认】CPU 拓扑：继承 `UniXNU-rk3588-common/dts/rk3588.dtsi`，`/cpus` 顺序为：
  - 逻辑 CPU 0–3：`cpu@400`、`cpu@500`、`cpu@600`、`cpu@700`（Cortex-A76 大核）
  - 逻辑 CPU 4–7：`cpu@0`、`cpu@100`、`cpu@200`、`cpu@300`（Cortex-A55 小核）
  - `kernel_args` 配置 `sched-slowcpus=240`（`0b11110000`）覆盖逻辑核 4–7。
- 【源码确认】PSCI：`/psci` `compatible = "arm,psci-1.0"`、`method = "smc"`。
- 【源码确认】GICv3：`/soc/interrupt-controller@fe600000` `compatible = "arm,gic-v3"`、`unixnu,adt-name = "intc"`。
- 【源码确认】UART2：`/soc/serial@feb50000` `status = "okay"`、`unixnu,adt-name = "uart16550"`（1500000 8N1）。
- 【源码确认】eMMC：`/soc/mmc@fe2e0000` `status = "okay"`、`unixnu,adt-name = "emmc"`（与野火 DTS `8-bit HS400 ES 200 MHz` 对应，尚未实机验证）。
- 【源码确认】`feeds.toml` 锁定 `UniXNU-rk3588-common` commit `10df4ce8b58a32c80ff08017ea5cca56c83abf90`（与 `manifests/upstream.tsv` 及 `UniXNU-orangepi5` 一致）。
- 【源码确认】`local.toml.example` 必须使用 `[[source]]` TOML 表数组格式（初版曾误写为 `[sources]` 映射表，在远端联调时已发现并修正）。

## 4. 验证记录

执行命令：`python3 -B board/lubancat4/scripts/check-board.py`（于 `<REMOTE_HOST>` 远端临时目录，带 `CAT_ROOT=$HOME/workspace/LubanCat-XNU`）。

- 【主机验证】实测输出：
  - `PASS board/lubancat4 TOML invariants`
  - `PASS board/lubancat4 DTS compile & topology checks (non-bootable draft)`
  - `PASS UniXNU lubancat4 resolve: {"board": "lubancat4", "example": null, "configured": true, "arch": {"name": "arm64", "page_size": 4096}, "os": "ipados-17.7.11-21H461", "xnu": "d8b80295118ef25ac3a784134bcf95cd8e88109f", "patch_count": 71}`
- 【源码确认】71 项补丁对应 `arch` + `soc` + `os` 公共层补丁总和；相比 `Orange Pi 5` 的 78 项，少了 7 项参考板专属补丁（NVMe/显示/USB/GPU 等）。
- 【源码确认】`status --json` 返回 `example: null` 是因为当前 `UniXNU` `cli.py` 未将该字段透出到 JSON（`refuse_example()` 仅在构建命令阶段生效）。
- 【尚未确认】`check-board.py` 仅校验配置解析与 DTS 拓扑，**未执行** `devicetree.py` ADT 二进制生成（因 `memory@0` 为零范围）、**未应用** 71 项补丁至 XNU 源码树、**无**任何实机启动验证。

## 5. 后续演进路径

1. 实机采集后，创建 `lubancat4-v1` 处理（如需区分 DSI0/TP1 引脚与 `compatible`）。
2. 根据 `MEMMAP:` 更新 `memory@0`、`payload.dram_size` 与 `owned_memory_size`（优先考虑 `< 4 GiB` 以兼容 `Rk3588Emmc` ADMA2）。
3. 核实 64 GB eMMC 真实扇区数与逻辑块大小，决定是否采用独立缩小布局并纳入 `[userdata]`。
4. 在具备 XNU Linux 工具链和合规输入后，逐步接入 `Rk3588Emmc`（只读优先）、HDMI GOP（`Vop2Dxe` + `GopFramebuffer`）、USB HID 与网卡。
