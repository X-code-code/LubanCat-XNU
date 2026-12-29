# 32 · 早期串口启动参数与 `__start`→首个故障点审计

日期：2026-12-29  
范围：纯主机侧；核对第 9 轮 source 内核源码、最终 Mach-O 字符串/入口与主机 ADT 解析。未连接开发板、未执行内核。

## 1. 建议参数的逐项核对

候选参数（来自 [28](28-native-handoff-review.md) 的首次单核实验建议）：

```text
-v serial=3 debug=0x10014e -enable_kprintf_spam cpus=1 sheng-smp=0 startup_debug=1
```

| 参数 | 源码确认 / 主机验证结论 |
| --- | --- |
| `-v` | 【源码确认】在 XNU 10063 的 `osfmk/`、`bsd/`、`pexpert/`、`libkern/`、`iokit/`、`security/` 中未找到 `"-v"` 与 `PE_parse_boot_argn` 的解析点（仅测试工具中出现）；它不是本内核的串口/kprintf 开关。是否对 DarwinBoot/UEFI 另有影响未在 XNU 源码中确认，因此不能把它当作“详细输出”的依据。 |
| `serial=3` | 【源码确认】`osfmk/console/serial_protos.h:52–55`：`SERIALMODE_OUTPUT=0x01`、`SERIALMODE_INPUT=0x02`，故 `3 = OUTPUT|INPUT`，不含 `SYNCDRAIN(0x04)`/`ON_DEMAND(0x40)`。`arm_init.c:553–590` 在 `serial_exists` 为真时打开串口控制台；仍需 ADT `/arm-io/uart16550` 与 `ml_io_map` 成功。 |
| `debug=0x10014e` | 【源码确认】`osfmk/kern/debug.h:523,547`：置位 `DB_KPRT=0x8`（清 `disable_serial_output`）、`DB_NMI=0x4`（`panicDebugging=TRUE`）、`DB_ARP=0x40`（KDP ARP 响应）、`DB_REBOOT_ALWAYS=0x100000`（panic 后不等待调试器直接重启）；`0x2` 与 `0x100` 是已废弃的 `DB_PRT`/`DB_LOG_PI_SCRN` 位；**未置位** `DB_HALT=0x1`。若只希望最小串口输出，理论上 `debug=0x8` 已足够，但本轮保留建议值并明确记录其余副作用。 |
| `-enable_kprintf_spam` | 【源码确认】`pexpert/arm/pe_kprintf.c:44–56`：仅 `#elif DEVELOPMENT` 分支解析该布尔开关，置 `disable_kprintf_output=false`；必须同时有 `debug` 的 `DB_KPRT` 位清 `disable_serial_output=false`，两者缺一都无法输出早期 `kprintf`。 |
| `cpus=1` | 【源码确认】`osfmk/arm64/machine_routines.c:1026–1095`：`cpus=N` 与 `cpumask=N` 互斥；`cpus=1` 在拓扑遍历时为尚未入表的 boot CPU 保留位置，即使 DT 先列 A76。`boot/lubancat4` 实机引导核为 A55（MPIDR Aff1=0），ADT 保留 `rk3588-boot-cpu-mpidr`，主机生成的临时 ADT 已通过该项检查。不能同时给 `cpumask`。 |
| `sheng-smp=0` | 【源码确认】`drivers/ArmCpu/ArmCpu.cpp:257,477–482`：`sheng-smp` 是 ArmCpu 驱动次核启动开关，等于 0 不请求从核；与 `cpus=1` 的单核实验一致，但仅作双保险。 |
| `startup_debug=1` | 【源码确认】`osfmk/kern/startup.c:220–241,399–425`：`startup_debug` 是 TUNABLE，值 1=`STARTUP_DEBUG_VERBOSE`；在 `startup_phase >= STARTUP_SUB_KPRINTF` 后打印 `kernel_bootstrap: <阶段>`、每个 startup entry 地址与 `reached phase`。 |
| `XNU_BOOT_PROGRESS` | 【源码确认】不是 boot-arg 而是编译开关；`scripts/build-xnu-4k-baseline.sh:88–96` 要求已审计 UFS/owner-root 与 source corecrypto 构建，本板无 UFS，本轮保持 `XNU_BOOT_PROGRESS=0`，未启用。 |

- 【主机验证】`audit_early_boot.py` 对推荐参数解析得到：`send_to_uart_possible=true`、`recommended_ok=true`；debug 有效位为 `DB_NMI/DB_KPRT/DB_ARP/DB_REBOOT_ALWAYS`，废弃位为 `0x2/0x100`；serial 位为 `OUTPUT|INPUT`；无 `DB_HALT`。

## 2. 串口输出的源码顺序

- 【源码确认】`osfmk/arm/arm_init.c:534–556` 的顺序：
  1. `boot_progress_stage("arm_vm_init enter")` → `arm_vm_init(xmaxmem, args)`；
  2. `const unsigned int serial_exists = serial_init();`；
  3. `kernel_startup_initialize_upto(STARTUP_SUB_KPRINTF)`；
  4. `kprintf("kprintf initialized\n");`
  5. `serialmode = 0` → `PE_parse_boot_argn("serial", &serialmode, sizeof(serialmode))`；
  6. `kprintf("Serial mode specified: %08X\n", serialmode);`（`serial=3` 时输出 `Serial mode specified: 00000003`），随后才按 `SERIALMODE_OUTPUT` 打开串口控制台。
- 【源码确认】`PE_init_kprintf_config` 是 `STARTUP(TUNABLES, STARTUP_RANK_LAST, ...)`（`pe_kprintf.c:36–56`），因此在 `arm_init` 前段的 `kernel_startup_bootstrap()` 中已完成 TUNABLES 阶段，提前把 `disable_serial_output/disable_kprintf_output` 清零；`PE_init_kprintf` 是 `STARTUP(KPRINTF, STARTUP_RANK_FIRST, ...)`（`pe_kprintf.c:60–74`），在 `serial_init()` 成功后把 `PE_kputc` 指向 `serial_putc_crlf`。所以第 4 步是第一条可归因于 XNU 的 UART 验收行。
- 【主机验证】最终 sealed 内核字符串包含 `kprintf initialized`、`Serial mode specified: %08X`、`kernel_bootstrap: %s`、`corecrypto_kext_start (tracing disabled)`、`corecrypto_kext_start completed successfully`、`FIPS Kernel POST Failed`、`image4 interface not available`、`amfi interface not available`、`source corecrypto verification requires complete default POST`。
- 【源码确认 / 主机验证】UART2 路径：`pexpert/arm/pe_serial.c:636–743,958–976` 注册 `/arm-io` 下 `name="uart16550"` 节点；`u16550_init` 只写 `IER=0`，不改 LCR/DLL/DLH（固件已配置 1.5 Mbaud、8N1），发送等待 LSR.THRE 上限 20,000 次读后置 wedged 丢弃；`check_native_handoff.py` 主机生成的临时 ADT 回读为 `/arm-io` APB base `0xfe000000` + `reg offset 0xb50000` = `0xfeb50000`，size `0x100`，`reg-shift` 默认 2、`reg-io-width` 默认 4。最终 source 内核也通过该 ADT 窗口布局主机检查（见 [30](30-source-crypto-kernel.md) 第 4 节）。

## 3. `__start` 到首个故障点的分段次序

【源码确认 + 主机静态检查】入口 `LC_UNIXTHREAD` 的 PC = `__start`（`0xfffffff0074285b8`），`osfmk/arm64/start.s:334–336` 的 `_start` 跳 `start_first_cpu`。按执行顺序可划分为：

| 阶段 | 源码位置 | 串口可观察性 | 主要失败模式 |
| --- | --- | --- | --- |
| 1. 入口与早期页表 | `start.s:572–761` `start_first_cpu` / `common_start` | 无（异常向量 `LowExceptionVectorBase` 只 `b .`） | boot_args 指针/字段无效、`bootstrap_pagetables` 池耗尽（`Lbootstrap_tables_exhausted` 自旋）、MMU/TTBR/TCR 配置异常 → 静默挂死；串口尚未初始化 |
| 2. `arm_init` 早期 | `arm_init.c:347–534`：`arm_setup_pre_sign`、`arm_slide_rebase_and_sign_image`、`PE_init_platform(FALSE,args)`、`ml_parse_cpu_topology`、`cpu_bootstrap`、`rtclock_early_init`、`kernel_startup_bootstrap` | 无（panic 在 `PE_kprintf` 配置前） | ADT 非法/缺 `/cpus`/boot CPU 不匹配、`cpus`+`cpumask` 冲突断言、`kernel_startup_bootstrap` 阶段表异常 → 静默或早期 panic；未执行主机无法排除 |
| 3. VM 与串口 | `arm_init.c:534–551`：`arm_vm_init(xmaxmem,args)` → `serial_init()` → 启动到 `STARTUP_SUB_KPRINTF` | 到 `kprintf("kprintf initialized")` 前仍无输出 | `arm_vm_init` 映射失败、`/arm-io` 或 `uart16550` 缺失导致 `serial_exists=0`（转视频/无输出）；主机 ADT 已核对节点，但真实内存映射未执行 |
| 4. 首两行验收点 | `arm_init.c:551–556` | **有**：`kprintf initialized`、`Serial mode specified: 00000003` | 若出现这两行，说明串口/VM/早期启动已过；缺这两行不能单独断言“未进入内核”（可能在前三阶段静默失败） |
| 5. `kernel_bootstrap` 线程 | `arm_init.c:604–670` → `machine_startup` → `kernel_bootstrap` → 线程上下文；`startup.c:442–709` | 有：`startup_debug=1` 的阶段日志；`corecrypto_kext_start` 行 | `PE_init_platform(TRUE)`、chosen `dram-base`/`dram-size`、线程创建、各 STARTUP 阶段（locks/kmem/zalloc/ktrace/percpu/event/codesigning/oslog/mach_ipc/thread_call/sysctl）失败均可能 panic |
| 6. Source corecrypto POST | `startup.c:709` 启动到 `EARLY_BOOT`；`prng_random.c:425–453` rank first → `corecrypto_kext_start` → `fipspost_post` | 有：`corecrypto_kext_start (tracing disabled)`，成功则 `completed successfully`；失败 panic `FIPS Kernel POST Failed (N)!` 或 `source corecrypto initialization failed` | 真实 HMAC/KAT 任一失败；POST 依赖的内核设施或 PRNG 注册失败；`fips_mode` 非 0 被 source bootstrap 拒绝。**未执行，不能预判一定会通过** |
| 7. TrustCache 初始化 | `startup.c:758–765`：`kernel_bootstrap_log("trust_cache_init")` → `trust_cache_runtime_init()` → `load_static_trust_cache()` | 有（`startup_debug=1` 的 `kernel_bootstrap: trust_cache_init` 后随即 panic） | 【当前受阻】默认实现检查 `img4if/amfi` 均 NULL，且无内建注册者，预期 `panic("image4 interface not available")`（见 [31](31-image4-amfi-trustcache-audit.md)） |

- 【源码确认】`startup_debug=1` 的逐阶段日志在 `STARTUP_SUB_KPRINTF` 之后才输出；在它之前的阶段（1–3）仍是静默区间。
- 【主机验证】最终 source 内核主机 `ParseKernel`/ADT 检查通过（段边界、入口、临时 ADT 12,844 B、UART2、GICv3、PSCI、8 CPU、24 MHz、2 GiB 窗口）；该检查不执行 `AllocatePages`、不退出启动服务、不运行内核代码。

## 4. 首次上板验收建议（只定义，不执行）

- 【源码确认】最低 UART 验收证据：UART2（`0xFEB50000`，1.5 Mbaud 8N1）出现 `kprintf initialized` 与 `Serial mode specified: 00000003`；单独的 DarwinBoot/加载器交接提示不算。
- 【源码确认】下一层证据：`startup_debug=1` 阶段日志、`corecrypto_kext_start` 行与 POST 结果；按本轮审计，即使 POST 成功，若没有真实 Image4/AMFI 提供者，后续围绕 `trust_cache_init` 的 panic 是**预期且安全**的拒绝，不应被当作可启动完成。
- 【尚未确认】未验证真实硬件上的早期异常向量输出、EL2→EL1 状态、ADT/DT 实际地址和内核 post-POST 行为；本轮不操作开发板、不改 `board.toml` 草稿参数；是否把上述参数写入正式板级配置留待 Codex 审核。
