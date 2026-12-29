# 37 · 单核启动诊断分层、TrustCache 附件一致性与首个定时器中断观测方案

2026-12-29。在本地离线分层诊断基础上补充工作站 `ArmCpu.cpp` 与 `pe_identify_machine.c` 源码核对结果。未连接串口或开发板，未修改 `parse_serial_log.py` 折行合并与 `diagnose_xnu_serial.py` 复位逻辑（沿用 `ee8c094`），诊断参数保持 `cpus=1 sheng-smp=0`。

## 1. TrustCache / Image4 / AMFI 与越过阶段分类

【主机验证】在本地已保存的 `r2`/`r9` `kernel.macho` 中直接提取 `__cstring` 精确文本（不含任何种子或设备身份），并对照 [31](31-image4-amfi-trustcache-audit.md) 与 [35](35-r10-prelink-plan.md)，在 [diagnose_xnu_serial.py](../scripts/remote/diagnose_xnu_serial.py) 中新增 `details.trustcache` 与 `details.post_trustcache_checkpoints`（保留既有 `matched_fault_ids` 语义，两份实机日志仍只命中 `F08_EARLY_PANIC`）：

| 类别 | `details.trustcache` 字段与值 | 匹配的内核精确字符串 / 规则 |
| --- | --- | --- |
| Image4 接口缺失 | `runtime_init_result = "img4_interface_missing"` | `image4 interface not available`（r9 实机 line 5508，`@kern_trustcache.c:472`） |
| AMFI 接口缺失 | `runtime_init_result = "amfi_interface_missing"` | `amfi interface not available` |
| AMFI 接口版本不符 | `runtime_init_result = "amfi_interface_stale"` + `amfi_interface_version` | `amfi interface is stale: %u`（默认实现要求 `TrustCache.version >= 2`） |
| 静态接口不支持 | `static_cache_status = "interface_unsupported"` | `unable to load static trust cache: interface not supported` / `unable to get static trust cache capabilities: interface not supported` / `unable to check for loaded trust cache: interface not supported` |
| 静态缓存缺失（空段） | `static_cache_status = "missing_zero_length"` | `no external trust caches found (segment length is zero)`（返回而非 panic，不代表已加载） |
| `memory-map` 缺失 | `static_cache_status = "memory_map_missing"` | `unable to find chosen/memory-map in the device tree: %d` |
| 静态缓存加载失败 | `static_cache_status = "load_failed"` | `failed to load static trust cache module:`、`unable to load trust cache module:`、`unable to load trust cache`（含 invalid/unknown type）、`unable to load legacy trust cache`、`legacy trust caches are not supported on this platform`、`trust cache UUID check failed`、段长/偏移/属性尺寸/区域位置不一致报错 |
| 仅跳过工程模块 | `static_cache_status = "skipped_only"` | `skipping engineering trust cache module:`（无已加载模块时不判为 `loaded`） |
| 已加载外部模块 | `static_cache_status = "loaded"` | 至少出现一条 `loaded external trust cache module:` |
| 越过但无静态缓存行 | `static_cache_status = "indeterminate_passed_trust_cache_init"` | 已进入 `OSKextRemoveKextBootstrap` 但未见静态缓存日志（不误判为 `loaded`） |

【主机验证】基于本地 `r9` 内核 `__cstring` 确认顺序：`trust_cache_init` → `OSKextRemoveKextBootstrap` → `machine_lockdown` → （`kernel_do_post - done` / `Tests failed`）→ `PE_lockdown_iokit`；并严格区分“进入”与“越过”：

- `entered = true` 仅证明出现 `kernel_bootstrap: <step>`。
- `passed = true` 必须在其后出现更高阶的有序阶段行（`PE_lockdown_iokit` 之后为 `BSD root:`、`Got boot device`、`Waiting for root device`、`cannot mount root`、`mountroot` 或用户空间 `launchd`），且两者之间**不得存在** `panic_or_exception` 行。
- 注意 `lockdown_mode: lockdown mode in nvram is off`（r9 line 5502）与 `kernel_bootstrap: PE_init_iokit`（r9 line 5457）均不匹配 `machine_lockdown` 或 `PE_lockdown_iokit`。

【实机验证 / 主机验证】对两份本地实机日志的回放结果：

| 日志 | `runtime_init_result` | `static_cache_status` | `highest_state` | `matched_fault_ids` |
| --- | --- | --- | --- | --- |
| `uart-xnu-diag-20261229-154800-036.log`（r2） | `not_observed` | `not_observed` | `not_reached` | `["F08_EARLY_PANIC"]` |
| `uart-xnu-diag-20261229-162035-611.log`（r9） | `img4_interface_missing` | `not_observed` | `trust_cache_init_entered`（`entered=true, passed=false`） | `["F08_EARLY_PANIC"]` |

【主机验证】用本地 `r9` 未剥离 `LC_SYMTAB` 复核 r9 日志 lines 5548–5558 调用栈：`0xfffffff0072d8940` = `_kernel_bootstrap_thread+0x3d4` → `0xfffffff0077683a0` = `_trust_cache_runtime_init+0xac` → `0xfffffff007a0e79c` = `_Assert+0x0` → `_panic_trap_to_debugger+0x2fc` → `_DebuggerTrapWithState+0xb0` → `_handle_debugger_trap+0x4a8`。

## 2. TrustCache 附件与 `/chosen/memory-map` 占位一致性

【源码确认】依据 [20](20-boot-chain-audit.md)、[28](28-native-handoff-review.md) 与本地 `r9` Mach-O 错误字符串（`Unexpected /chosen/memory-map/TrustCache property size %u != %zu`、`Unexpected location of TrustCache region`），`DarwinBoot` 要求 `EFI/UniXNU/Payloads/kernel.macho.trustcache` 与 ADT `/device-tree/chosen/memory-map/TrustCache` 一一对应，有附件时文件须满足 `1 <= size <= 16 MiB` 且占位属性须为 **16 字节全零**（交接时回填 `(phys_addr, length)`）。

【主机验证】更新 [build_diag_payload.py](../scripts/remote/build_diag_payload.py) 的 `verify_adt_file` / `verify_payload_dir` 与 [verify_darwinboot_payload.py](../scripts/remote/verify_darwinboot_payload.py) 的 `validate_trustcache_layout`：

- 无 `kernel.macho.trustcache`：文件集合须为 3 项，`/chosen/memory-map` 严禁含 `TrustCache`（仅允许 `{"name"}`）。
- 有 `kernel.macho.trustcache`：拒绝符号链接/目录/空文件/`> 16 MiB`；文件集合须为 4 项且 `SHA256SUMS` 全覆盖；`/chosen/memory-map` 仅允许 `{"name", "TrustCache"}`，且 `TrustCache` 必须为 16 字节全零占位。
- `RAMDisk`、`PackedRAMDisk`、`GpuAddon`、`RootPolicies` 在诊断载荷中仍始终禁止。
- `verify_darwinboot_payload.py` 改为按实际 `tc_size` 调用 `layout_test`，并校验非空槽位满足 16 KiB 对齐、非零、不与 `DeviceTree` 重叠、不越过 `TopOfKernelData`。已在工作站用 `r10` 候选载荷（`51,007,488` B，无 TrustCache）实测通过 Linux C `libubsan.so.1` 测试台与 15/15 `MEMMAP` 回放（见 [36](36-r10-offline-prelink.md)）。
- 既有 `r2`/`r9`/`r10` 本地载荷目录均通过 `--verify-only`（均 `trustcache=absent files=3`）。单独放置 `.trustcache` 仍无法解决 `image4 interface not available`。

## 3. 旧 `interrupt-controller` 提示与 `ArmCpu` 的 `/arm-io/intc` 路径核对

【实机验证】两份实机日志均出现以下两条提示（r2 lines 2080–2081；r9 lines 2202–2203）：

```text
pe_arm_map_interrupt_controller: soc_phys:  0xfe000000
pe_arm_map_interrupt_controller: failed to find the interrupt-controller.
pe_arm_init_debug: failed to find cpu-debug-interface
```

均未出现 `pe_arm_map_interrupt_controller: failed to find the timer.`。【源码确认】工作站 `pe_identify_machine.c:212–215` 在 `gPicBase == 0` 时直接打印 `failed to find the interrupt-controller.` 并 `return 0`，不会继续执行第 217 行的 `device_type="timer"` 检查。BL31 日志（r9 lines 83–84）已确认 `GICv3 without legacy support detected.` / `ARM GICv3 driver initialized in EL3`。

【主机验证】直接回读本地 `r9` `kernel.macho.adt` 与 `r9` Mach-O 字符串：

| 对象 | 路径 / 关键属性或字符串 | 结论 |
| --- | --- | --- |
| 本地 `r9` ADT `/device-tree/arm-io` | `ranges`: child `0x0`, parent `0xfe000000`, size `0x1000000` | 覆盖 GICD/GICR/UART2 |
| 本地 `r9` ADT `/device-tree/arm-io/intc` | `name="intc"`, `compatible="arm,gic-v3"`, `reg=(0x600000, 0x10000, 0x680000, 0x100000)`, `#interrupt-cells=4`, `redistributor-stride=0x20000`, `interrupt-controller=<empty>` | `interrupt-controller` 是布尔**属性**，不是**节点名**；无 `interrupt-controller`、`timer` 或 `cpu-debug-interface` 同名子节点 |
| `r9` Mach-O 中旧平台路径 | `pe_arm_map_interrupt_controller: failed to find the interrupt-controller.`、`failed to find cpu-debug-interface node in the EDT! (required by panic_trace=...)` | 按 Apple 风格节点名查找的传统提示 |
| `r9` Mach-O 中 `ArmCpu` | 字符串 `/arm-io/intc`、`arm,gic-v3`、`redistributor-stride`；符号 `ArmCpu::mapGic` / `initDistributor` / `wakeRedistributor` / `prepareGic` / `enableGic` / `enableCPUTimeBase` / `interrupt` | 与本板 ADT 路径严格匹配；**禁止**为消除旧提示而把 `/arm-io/intc` 改名 |

【尚未确认】尽管 r9 在 `trust_cache_init` 前已进入 `PE_init_iokit`（line 5457），串口日志没有任何 `ArmCpu` 启动或中断输出；仅能确认 ADT 命名与 `ArmCpu` 二进制字符串一致，**不能**据此判定 `ArmCpu::mapGic()`、`enableGic()` 或 `enableCPUTimeBase()` 已执行或成功。

## 4. 判定首个定时器中断的最小观测方案（保持 `cpus=1 sheng-smp=0`）

【实机验证 / 主机验证】现有日志中以下证据均**不能**证明定时器中断已到达（`diagnose_xnu_serial.py` 已显式置 `clock_init_proves_timer_irq=false`、`counter_advance_proves_timer_irq=false`）：

- `kernel_bootstrap: clock_init`（r9 line 3177）：仅说明时钟子系统初始化。
- `FIPSPOST_KEXT` 时间戳递增（r9 共 21 行，`418487723` → `423707546`，panic 时 `mach_absolute_time = 0x1946728a = 424047242`）：仅说明自由运行计数器（24 MHz，差值 `5,219,823` ≈ `217.5 ms`）递增，不证明比较器触发了 PPI 并经 GICv3 送达 `ArmCpu::interrupt()` → `rtclock_intr()`。
- 【源码确认】工作站 `ArmCpu.cpp` 已明确：
  - 第 108 行：`kSgiPpiEnable = 0xffffU | (1U << 27)`（使能 SGIs 0–15 与 **虚拟定时器 PPI 27**）；
  - 第 662–664 行：`if ((id & 0xffffff) == 27)` 递增 `armcpu_timer_interrupts`、`armcpu_core_timer[logicalId & 7]` 并调用 `rtclock_intr(0)`；
  - 第 828 行：写 `cntv_ctl_el0`；
  - 第 443 行：`armcpu-diagnostics=1` 仅开启异常/超时 panic 检查（第 661 行 `IRQ drain exceeds 1000000` 与第 834 行 `unsupported quiesce`），不会打印正常首跳。

分层最小观测方案：

1. **前置条件**：保持 `cpus=1 sheng-smp=0 startup_debug=1`（不开启 `armcpu-skip-gic`），先通过第 10 轮解除 `trust_cache_init` 阻断；确认 `UniXNUPlatformLib` 降级设置 `CNTHCTL_EL2`、`CNTVOFF_EL2`、`ICC_SRE_EL2`（见 [15](15-arm64-cpu-feature-audit.md)）。
2. **层级 0（零代码改动）**：`armcpu-diagnostics` 不提供正常首跳打印，仅作为排障检查开关。若需确证首个虚拟定时器中断到达，必须使用层级 1。
3. **层级 1（隔离实验树单次一次性探针）**：在 `ArmCpu::interrupt()` 的 `INTID == 27` 分支（或 `rtclock_intr()` 入口）加 `_Atomic` 一次性守卫，仅在 `count == 1` 与 `count == 100`（禁止每 tick 刷屏）打印一行短文本：
   `CAT_TIMER_IRQ cpu=<c> intid=27 count=<k> cntvct=<t> daif=<x> ctl=<x>`
   并在 `enableGic()` / `enableCPUTimeBase()` 出口各打一次只读快照（`ICC_SRE_EL1`、`ICC_PMR_EL1`、`ICC_IGRPEN1_EL1`、`GICD_CTLR`、`GICR_WAKER`、`GICR_ISENABLER0`、`CNTFRQ_EL0`、`CNTV_CTL_EL0`）。若改动的是 `source` 内核，须重新执行 `seal-source-crypto-kernel.py`；若为 `prelinked` 路线，须重走预链接校验。
4. **离线判定标准**（已接入 `diagnose_xnu_serial.py` 的 `details.interrupt_and_timer`，严格要求行首 `CAT_TIMER_IRQ` 且 **`intid == 27`**）：
   - 仅见 `clock_init` / counter 递增 / 非 27 号中断 → `first_timer_irq_observed = false`；
   - 见 `CAT_TIMER_IRQ ... intid=27 count>=1` → `first_timer_irq_observed = true`（证明首个虚拟定时器中断到达）；
   - 见 `intid=27` 且 **`count >= 2`** → `recurring_timer_irq_observed = true`（重复打印 `count=1` 不会误判为重装成功）；
   - 见 `ArmCpu: unexpected architectural IRQ` / `IRQ drain exceeds` / `GICv3 system register interface unavailable` → 记入 `armcpu_irq_errors`。

## 5. 测试与未覆盖边界

- 【主机验证】工作站运行 `tests.test_r10_prelink`、`tests.test_xnu_serial_diag`、`tests.test_diag_payload` 共 44 项测试全部通过（跳过 2 项因隔离目录无 `dtc`），稍后在 Windows 本地再执行全量回归。
- 【尚未确认】`CAT_TIMER_IRQ` 探针尚未编入任何内核或上板执行。
