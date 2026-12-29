# 32 · DW 看门狗交接审计与独立受限喂狗方案的主机模型

日期：2026-12-29  
范围：纯主机侧。核对 UEFI 启动器/驱动、XNU 源码与 Rk3588Emmc 现有喂狗代码的源码常量与交接逻辑，并用主机时序模型验证独立方案的边界。未访问硬件、未修改内核、未加入新驱动。

## 1. 现状：谁在喂狗，窗口有多长

- 【源码确认】`third_party/uefi-orangepi5/tools/stub/launcher.S:93–107` 在进入 UEFI 前按顺序写 DW WDT（`0xFEAF0000`）：`CR=0`、`TORR=0xF`、`CRR=0x76`、`CR=0x9`（EN|RPL2）；一旦武装不能靠写寄存器解除，只能复位。
- 【源码确认】`third_party/uefi-orangepi5/UniXNUOrangePi5/BootWdt/UniXNUBootWdtDxe.c:62–74,128–163,222–277`：
  - `WDT_BASE=0xFEAF0000`、`WDT_CR_ARM=0x09`、`WDT_TORR_MAX=0x0F`、`WDT_KICK=0x76`、`WDT_COUNTS=0x7FFFFFFF`；
  - 发现已武装时直接 `Kick()` 并 `MeasureWindow("already armed")`；
  - 每 `5 s` 的周期定时器写 `CRR=0x76`；`ExitBootServicesNotify`（`:103–118`）取消该定时器并**最后喂一次**，之后没有任何 UEFI 代码再喂；
  - `MeasureWindow` 用 `MicroSecondDelay(10000)` 读取 CCVR 差计算计数频率，打印整数秒 `WDT_COUNTS / Rate` 和 `kicked every 5 s until ExitBootServices`。
- 【实机记录 / 主机验证】[docs/27](27-first-real-uefi-and-probe.md) 的实机串口日志记录 `counter about 24000700 Hz => window about 89 s`。主机模型按 `0x7FFFFFFF / 24,000,700` 得 **89.4758756 s**（UEFI 整数显示 89 s；按标称 24 MHz 为 89.4784853 s）。`docs/27` 所说“约 89 秒”与源码常量/实测频率一致。
- 【源码确认 / 主机验证】当前第 9 轮 source 内核**没有**链接 Rk3588Emmc，也没有其他 DW WDT 驱动：
  - `mach.development.bcm2837.linkarchives` 仅含 firehose、namespaced corecrypto、ArmDTPlatform、ArmCpu、libpthread、mockfs、link-stubs，不含 `Rk3588Emmc`/`NativeEmmc`；
  - 扫描补丁树 `osfmk`、`bsd`、`pexpert`、`libkern`、`iokit`，未发现 `0xFEAF0000` 寄存器访问；`osfmk/kern/debug.c:2248` 的 `/arm-io/wdt` 只读取 `awl-scratch-supported` 属性（Apple 平台休眠用），不喂狗；`osfmk/arm/arm_init.c:499–519` 的 `wdt` boot-arg 只在 `SCHED_HYGIENE_DEBUG` 下调虚拟超时调试模式，**与硬件 DW WDT 无关**。
  - `third_party/Rk3588Emmc/NativeEmmc.cpp:43,720–753,1613–1625` 确有 `wdtKicker`：映射 `0xFEAF0000`，只写 `CRR=0x76`，读 CR/TORR/CCVR/STAT 仅用于日志，每 5 s 喂一次，按 `wdt-kick=N` 秒数循环后停止。但它只在 `NativeEmmc::start()` 中启动，依赖整个 NativeEmmc 服务与驱动；当前最小 source 内核没有链接该归档，因此 **`wdt-kick=...` 在本轮内核中完全无效**，不能依靠它接管看门狗。
- 【当前受阻 / 技术推测】UEFI 退出后若 source 内核在 89.48 s 内未接管，SoC 会复位；本轮没有上板，无法知道当前内核从 EBS 到 `kprintf initialized`、到 source corecrypto POST 完成、再到 TrustCache 阻断各耗时多少，也无法验证板子在复位后是否如预期回到 U-Boot。

## 2. 独立受限喂狗方案（本轮仅设计 + 主机模型，不编入内核）

设计目标：不依赖 eMMC/存储/IOKit 服务，在 UEFI 的最后一次喂狗之后、89.48 s 窗口耗尽前接上，并保持“挂死最终仍会复位”的安全属性。

- 【技术推测 / 设计约束】
  1. **独立于 NativeEmmc**：不使用 `NativeEmmc` 类或存储栈；可做成一个只映射 `0xFEAF0000` 的最小内建组件（或未来经审核的 kernel patch/driver）。
  2. **只写 CRR=0x76**：读取 `CR` 确认 `EN=1`、读取 `CCVR/TORR` 记录日志；不尝试清除 CR.EN（硬件不可解除）；若 CR.EN=0 则只记录并不伪造“已喂狗”。
  3. **尽早首次 kick**：`ml_io_map` 在 `arm_vm_init` 之后可用（`serial_init` 已在同阶段用它映射 UART）；最稳妥是在 VM 映射就绪后的早期 startup 阶段做一次无依赖 kick，立刻获得完整约 89.48 s 新窗口，再由后续 kernel thread 每 5 s 喂。
  4. **受限时长**：周期 5 s（远小于窗口，满足 `period < window`）；持续时间由显式 boot-arg（如沿用 `wdt-kick=N` 语义）给定，并设硬上限；到达 N 秒后停止喂狗，让真正挂死的板子仍会复位。默认关闭（0）或显式开启，不改变当前失败安全语义。
  5. **失败可见**：记录首次/末次喂狗、CCVR 前后值、CR/TORR/STAT；任何映射失败/线程启动失败都返回失败日志，不吞掉 panic/reset。
  6. 不修改 UEFI 固件、不修改 launcher、不修改现有 `NativeEmmc`。
- 【主机验证】主机模型（`watchdog_model.py`，仅基于源码常量与 24,000,700 Hz 实测频率）验证：
  - **无内核 keeper**：UEFI 从 t=0 起每 5 s 喂、EBS 最后喂一次后停止；watchdog 在 EBS 后 **89.4758756 s** 复位（`expired=true`）。
  - **受限 keeper（示例）**：假设 EBS 后 0.5 s 首次喂、周期 5 s、持续 300 s：共 60 次 kick，最大间隔 5.0 s，喂狗窗口内不超时；停止后按最后一次 kick 再计 89.4758756 s 复位（EBS 后 384.9759 s），满足 `expired_after_stop=true`、`bounded_reset_after_stop=true`。
  - **迟到 keeper**：首次喂在 EBS 后 90.4759 s（超过窗口）→ 在首次 kick 前已复位（`expired_before_first_kick=true`）。
  - **漏喂**：周期 90.4759 s（大于窗口）→ 首次 kick 后下一周期到来前已超时（`expired_during_feed_window=true`，在 EBS 后 89.9759 s 复位）。
  - 【主机验证】`launcher.S`/`UniXNUBootWdtDxe.c`/`NativeEmmc.cpp` 源码常量审计通过；XNU 源码无 DW WDT 驱动命中；最终 linkarchives 无 NativeEmmc。
  - 【主机验证】所有模型检查通过，报告 `experiments/r9/artifacts/watchdog-model.json`；字段 `model_only_not_hardware_executed=true`、`proposed_independent_keeper.status="proposed only; not compiled, linked or executed in round 9"`。
- 【尚未确认】独立 keeper 的真实实现、首次 kick 的具体启动阶段选择、0xFEAF0000 在 EL1/V=P 映射后的实际可访问性、真实挂死时看门狗复位后的串口起始点，均需要在后续轮次实现/审查且经硬件验证；本轮没有把设计写成已实现或已验证。

## 3. 对首次上板实验的意义

- 【源码确认】按当前 source 内核与配置，首次启动在 EBS 后只有约 89.48 s 的 UEFI 遗留窗口；`wdt-kick=300` 等参数在本轮产物上不会生效（没有 NativeEmmc 驱动）。
- 【技术推测】如果后续审核决定在首轮串口实验中使用独立 keeper，必须先补齐独立组件并重新构建/审计 source 内核（可能改变内核代码与 POST HMAC，需重新封装），不能靠只加 boot-arg；若暂不加入 keeper，则应把“约 89 s 后复位”当作失败安全行为并提前准备计时串口日志，确认复位后能否回到 U-Boot 再继续后续轮次。
- 【主机验证】本轮没有操作开发板、没有测试硬件看门狗寄存器、没有修改 UEFI/内核源码；以上时序结论只来自源码与主机模型。
