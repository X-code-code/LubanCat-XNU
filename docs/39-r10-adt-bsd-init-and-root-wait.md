# 39 · `r10-adt` 第四次实机启动：越过安全扩展与 `PE_lockdown_iokit`，到达 `bsd_init` 与等待根盘

2026-12-29。记录补合并 `ipados-17.7.11-21H461` OS profile `[adt]` 后，LubanCat-4 V1 上的第四次单核原生 XNU 23.6.0 实机启动。

## 1. 部署与捕获概要

- 【实机验证】仅替换 `/boot/firmware/EFI/UniXNU/` 中的 `kernel.macho.adt`（`13,696` B，`3edbbf3e…9f35`）与 `unixnu.toml`（`831` B，`afbf0c83…649b`），保留既有 `kernel.macho`（`51,007,488` B，`01e51df2…36ab`）。`orig-242.sha256` `242/242`、`SHA256SUMS` `3/3`、`TOTAL=247` 全部通过，未改 `boot.scr` 与分区。
- 【实机验证】`COM7`（`1500000 8N1`）完整捕获 `logs/uart-xnu-diag-20261229-172850-069.log`（`426,434` B，`5,859` 归一化行）；`U-Boot` 动态 `fdt_blob=0xeb9f9978`，菜单确认后手动选 `2` 启动，保持 `cpus=1 sheng-smp=0 startup_debug=1 kt_fixed_zones=120`。

## 2. 实机里程碑（按串口发生顺序）

| 阶段 | 行号 | 证据等级 | 关键输出 |
| --- | ---: | --- | --- |
| `corecrypto` 自检 | 5457–5479 | 【实机验证】 | 原版 `com.apple.kec.corecrypto`，19/19 `FIPSPOST_KEXT` v14.0 `PASSED`（`69 ms`） |
| `AppleImage4` | 5501–5513 | 【实机验证】 | `Darwin Image4 Validator Version 6.3.0`，hooks 注册成功；`crypto-hash-method` panic 消失；`nonce slot data: 2` 与 `root power domain not yet available: 19` 未阻塞 |
| `AMFI` | 5514–5517 | 【实机验证】 | `queried model name from device tree: iPad7,1`，`Security policy loaded: Apple Mobile File Integrity (AMFI)`，`Booted in a VM` |
| `Sandbox` | 5518–5519 | 【实机验证】 | `Security policy loaded: Seatbelt sandbox policy (Sandbox)` |
| `trust_cache_init` | 5522–5523 | 【实机验证】 | `no external trust caches found (segment length is zero)`（按无 `.trustcache` 附件预期返回，`static_cache_status=missing_zero_length`） |
| `OSKextRemoveKextBootstrap` | 5525 | 【实机验证】 | 进入并越过至 `machine_lockdown` |
| `machine_lockdown` | 5526–5528 | 【实机验证】 | 进入并完成 `kernel_do_post - done` |
| `PE_lockdown_iokit` | 5529 | 【实机验证】 | 进入并越过至 `bsd_init` / `Still waiting for root device` |
| `BSD` / 网络 / 文件系统 | 5539–5587 | 【实机验证】 | `CoreAnalyticsHub start completed`、`MAC Framework successfully initialized`、`mbinit: done [64 MB]`、`DLIL` SUM16 通过、`Skywalk` 18/18 自检通过、`lo0` 线程调度完成、`AMFI: Enabling developer mode`、`AppleFSCompressionTypeZlib`、`com.apple.filesystems.apfs v2236.140.6`、`IOSurfaceRoot::installMemoryRegions()` |
| `ArmCpu` 单核注册 | 5579–5581 | 【实机验证】 | `IOCPUInterruptController: not registry member at registerService()`、`ml_processor_register>pset_find(cluster_id=0) returned pset 0`、`cpu_number 0 is type 0`（印证旧 `pe_arm_map_interrupt_controller` 提示无碍 `ArmCpu` 匹配 `/arm-io/intc`） |
| 预期无根盘停点 | 5551, 5593–5595 | 【实机验证】 | `Couldn't alloc class "NativeEmmc"` → `Waiting on <IOMedia / Apple_HFS>` → `Still waiting for root device` → `panic(cpu 0 caller 0xfffffff00797c5b0): Failed to mount root device @IOKitBSDInit.cpp:984` |

## 3. 时间推进、复位与诊断器修正

- 【实机验证】`NVRAM sync`（约 `t=4s`，`431,544,552` ticks / 24 MHz ≈ `17.98 s`）至 panic（`mach_absolute_time=0x6f9062bb` = `1,871,733,435` ticks ≈ `77.99 s`），Epoch `Boot: 0x6b324e1a` → `Calendar: 0x6b324e56`（`+60 s`），`dlil_init` / `ifnet_attach(lo0)` 多内核线程调度与 60 s 根盘等待超时均正常推进。
- 【技术推测】上述 60 s 定时超时与多线程调度强烈暗示 24 MHz 虚拟定时器中断 PPI 27 已工作，但未编入 `CAT_TIMER_IRQ` 一次性计数探针前，`diagnose_xnu_serial.py` 仍严格保持 `first_timer_irq_observed=false`。
- 【实机验证 / 技术推测】本轮在 `t=64s`（panic 后立即）进入 `DDR 9fa84341ce` 并回到原 Ubuntu（`TOTAL=247`），`mach_reboot_line` 未出现；因总耗时 `< 89 s` 硬件看门狗窗口且紧跟 `Stackshot Incomplete`，疑似 `DB_REBOOT_ALWAYS` 触发 PSCI 复位但未刷出 `MACH Reboot` 文本。
- 【主机验证】修正 [diagnose_xnu_serial.py](../scripts/remote/diagnose_xnu_serial.py) 中 `F10_NO_ROOT_DEVICE` 的大小写匹配（`waiting for root`），使其准确命中 `Still waiting for root device`；同步在 [test_xnu_serial_diag.py](../tests/test_xnu_serial_diag.py) 加入本轮实机回放断言。
- 【实机验证】其余预期非致命提示：`AppleARMBootPerf`、`AppleARMSFRManifest`（无 `/chosen/secure-boot-hashes` / `boot-manifest-hash` / `/chosen/iBoot`）、`AppleImage4: magazine[cptx/zine]` 写入错误 `30`、`IONVRAMCHRPHandler: No _nvramController`。

## 4. 下一步方向

1. **首个根文件系统方案（二选一，先审后改）**：
   - 轻量验证：RAM 根盘（`RAMDisk` + `StaticTrustCache` + `Cryptex1 SystemTrustCache`，验证 `/sbin/launchd` 用户空间拉起与 `trust_cache_init` 静态缓存真实加载，不写 eMMC 分区）；
   - 持久化路线：审阅 `Rk3588Emmc`（`ADMA2 < 4 GiB` 窗口，注意本板 `r10` 窗口为 `[0x4027c000, 0xc027c000)` 已全在 4 GiB 以下）与独立非破坏分区布局（严禁套用 64 GiB 参考表或覆盖 Ubuntu）。
2. **多核与看门狗**：在单核稳定前暂不开启 `sheng-smp=1`；如需长时间运行根盘/用户空间，须补齐 `Rk3588Emmc` 或独立受限 DW WDT keeper（`0xFEAF0000`，89.5 s 窗口）。
3. **直接定时器探针（可选）**：如需 `【实机验证】` 确认 PPI 27 计数，可在隔离树加入 `CAT_TIMER_IRQ` 一次性探针（见 [docs/37](37-single-core-diagnostics-and-timer-observation.md)）。
