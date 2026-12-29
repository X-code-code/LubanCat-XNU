# Run #12（`r13c-smp`）：LubanCat-4 V1 全部 8 核 SMP 实机上线验证

日期：2026-12-29
目标板：Embedfire LubanCat-4 V1（RK3588S，4×Cortex-A55 + 4×Cortex-A76，8 GiB LPDDR4X）
基线提交：`0249528`（未推送 GitHub；未改 `boot.scr`/GPT/分区/原版 `uefi-launcher.img`）

## 1. 结论

**【实机验证】LubanCat-4 V1 在原生 XNU 23.6.0（`r13b` 内核，未重编）下一次性成功拉起全部 8/8 个物理核心（4×Cortex-A76 + 4×Cortex-A55）**，并稳定运行至 `restored_external[6]`（`MAIN:[0x040E] enable_usb`）与 `IOMobileFramebufferLegacy` `stage 10`，全程无 panic，`cat-wdt-kick=45` 到期停喂后于 `t=141 s` 预期硬件复位。

## 2. 测试方法

复用 Run #10/#11 已部署的 `kernel-r13b.macho`（`51,175,424` B，`3bd688d7…110d`），仅更新 `/boot/firmware/EFI/UniXNU/unixnu.toml`（SHA-256 `33fe713153d8a1d307955de1be471bd6d31159c43d699b03aeacb59cc6e34efe`，`args` 长度 `406` < `1024`；旧 `unixnu-r13b-v2.toml` 已备份于板端 `~/cat-backup-r13a/`）：

- 移除 `cpus=1`，`sheng-smp=0` 改为 `sheng-smp=1`；
- 对齐 `UniXNU-evb10` / `UniXNU-orangepi5` 补加 `armcpu-self-ipi=1 armcpu-mmio-sgi=0`；
- 保留 `cat-wdt-kick=45` 与全部 `NativeLegacyDisplay` 参数。

原始串口日志（Git 忽略）：`logs/uart-r13c-smp-20261229-214030-984.log`（`462,292` B，`6,578` 行，SHA-256 `bc63b5dd39bc033d01b7a034d3cefaea9b40445f65c5bd3686290fc42c087e9`）。

## 3. 逐核上线与调度证据（【实机验证】）

ADT `/cpus` 节点顺序：`0x400, 0x500, 0x600, 0x700`（A76）在前，`0x000, 0x100, 0x200, 0x300`（A55）在后，引导核为 `0x000`（逻辑 `cpu 4`）。

| 逻辑核 | MPIDR `reg` | 核心类型 | 注册日志 | `smpWatch`（5 s 后）实测结果 |
| --- | --- | --- | --- | --- |
| `cpu 4` | `0x000` | Cortex-A55 | `[4]ml_processor_register>... cpu_number 4 is type 0` | 引导核（无 `smpWatch`；全程驱动启动与调度） |
| `cpu 0` | `0x400` | Cortex-A76 | `[4]ml_processor_register>... cpu_number 0 is type 0` | `armcpu: cpu 0 running, 1812 MHz` |
| `cpu 1` | `0x500` | Cortex-A76 | `[4]ml_processor_register>... cpu_number 1 is type 0` | `armcpu: cpu 1 running, 1812 MHz` |
| `cpu 2` | `0x600` | Cortex-A76 | `[4]ml_processor_register>... cpu_number 2 is type 0` | `armcpu: cpu 2 running, 1820 MHz` |
| `cpu 3` | `0x700` | Cortex-A76 | `[4]ml_processor_register>... cpu_number 3 is type 0` | `armcpu: cpu 3 running, 1820 MHz` |
| `cpu 5` | `0x100` | Cortex-A55 | **`[0]`**`ml_processor_register>... cpu_number 5 is type 0` | `armcpu: cpu 5 running, 1851 MHz` |
| `cpu 6` | `0x200` | Cortex-A55 | `... cpu_number 6 is type 0` | `armcpu: cpu 6 running, 1851 MHz` |
| `cpu 7` | `0x300` | Cortex-A55 | `... cpu_number 7 is type 0` | `armcpu: cpu 7 running, 1851 MHz` |

关键观察：

- **实际跨核调度证据**：日志第 5668 行出现 `[0]ml_processor_register>... cpu_number 5`，表明从核 `cpu 0`（Cortex-A76）已参与内核线程调度并执行后续从核注册。
- **速度变化**：`MAIN:[0x040E] enable_usb` 在内核时钟 `11:55:07.0334-GMT` 抵达（Run #11 单核为 `11:55:08.0670-GMT`）。
- **稳定运行**：`cat-wdt` 完成 `9/9` 喂狗（`45 s`），`evb10: display t+5s/30s/60s/90s/120s` 持续心跳，2 个 `IOMobileFramebufferUserClient` 与 5 次调用保持一致，无 panic、`t=141 s` 触发预期 DW WDT 硬件复位。
- `diagnose_xnu_serial.py`：`highest='XNU userspace'`、`db=True`、`handoff=True`、`xnu_exec=True`、`bootstrap=True`、`userspace=True`、`faults=['F07_WATCHDOG_RESET']`。

## 4. 已知边界与待办

- **异构簇与调度策略**：当前 8 个核均报告 `cluster_id 0`、`is type 0`（尚未开启大小核区分与 `sched-slowcpus=240` / `armcpu-edge=1` / `Rk3588Dvfs` 调频调压）；主频读数（`1812–1851 MHz`）为固件默认电压/时钟下 `ArmCpu` 测量值，非 DVFS 目标频率。
- **定时器中断精细观测**：虽然 8 核调度与 `5 s`/`30 s` 心跳均正常，尚未在 `r13b` 编入 `CAT_TIMER_IRQ` 探针直接打印 PPI 27 计数。
- **GPU / NPU**：本次未变动（`mali_start()` 仍为空桩，NPU 无现成 XNU 驱动）。
