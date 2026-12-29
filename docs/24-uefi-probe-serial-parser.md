# 24 · UEFI 只读探针审计、主机模拟报告与串口日志离线解析器

日期：2026-12-29  
范围：纯主机侧源码审计、主机模拟与合成日志测试；未连接开发板，未在固件中执行探针。

## 1. `src/uefi_probe.c` 只读性审计

【主机验证】以下记录对应首次上板的旧版。`0d9b4ac` 新增 `CLIDR_EL1` 后，EL1 模拟 19 项，EL2 模拟 22 项。新增输入尚未在板上采集。新解析器已直接回放含 ANSI、Shell 提示和倒计时文字的日志，见 [docs/28](28-native-handoff-review.md)。

- 【源码确认】探针只用固件 `SystemTable` 的 `console_out` 调用 `OutputString` 输出文本，并读取架构识别/状态寄存器：
  - 固定寄存器：`CurrentEL`、`MPIDR_EL1`、`MIDR_EL1`、`REVIDR_EL1`、`ID_AA64PFR0_EL1`、`ID_AA64PFR1_EL1`、`ID_AA64ISAR0_EL1`、`ID_AA64ISAR1_EL1`、`ID_AA64ISAR2_EL1`（用编码 `S3_0_C0_C6_2`）、`ID_AA64MMFR0_EL1`、`ID_AA64MMFR1_EL1`、`ID_AA64MMFR2_EL1`、`ID_AA64DFR0_EL1`、`CTR_EL0`、`DCZID_EL0`、`CNTFRQ_EL0`、`SCTLR_EL1`、`TCR_EL1`；
  - **仅在 `CurrentEL >> 2 == 2`（EL2）时**追加读取 `HCR_EL2`、`SCTLR_EL2`、`TCR_EL2`；
  - 无 `msr`/内存/缓存/TLB 写指令；无文件系统、块设备、GOP、`ExitBootServices`、`LoadImage`/`StartImage`、`SetVariable`、重置或 SMP 接管；无文件访问或全局可变状态；`SystemTable.console_out` 偏移 64 与 `Console.output` 偏移 8 由 `_Static_assert` 校验；无效参数返回 `(1ULL << 63) | 2`。
- 【主机验证】新增 `scripts/remote/audit_uefi_probe.py` 静态审计脚本，实际结果：
  - `PASS read-only UEFI probe audit: 2 mrs asm sites, 21 registers, EL2 guarded=True`（2 个内联汇编站点：`REPORT_ENC` 宏与 `CurrentEL`；21 个报告寄存器含 3 个 EL2 条件寄存器）；
  - `tests/test_serial_log.py::ProbeAudit.test_audit_negatives` 构造 7 个反例（`mrs`→`msr`、注入 `gBS->ExitBootServices`、解引用写 `*out = 0`、EL2 寄存器移出条件块、增加 `static` 可变全局、去掉 `console_out` 空指针校验等），审计均判失败。
- 【主机验证】主机模拟报告：`audit_uefi_probe.py --simulate --current-el 4` 输出 19 行、18 条寄存器记录且不含 EL2 行；`--current-el 8` 输出 22 行、21 条记录含 `HCR_EL2`/`SCTLR_EL2`/`TCR_EL2`；报告固定标记 `hardware_executed=false`、`firmware_executed=false`、`synthetic_values=true`，模拟值仅用于解析器测试，不代表任何实机寄存器采样。

## 2. 串口日志离线解析器 `scripts/remote/parse_serial_log.py`

- 输入规范化：去除 ANSI CSI 转义、统一 `\r\n`/`\r` 为 `\n`、去除可选 `[12.345]` 时间戳前缀与 NUL、按换页符 `\f` 拆分 DarwinBoot 大字调试块。
- 解析内容：
  - 探针：`CatintoshProbe: BSP read-only CPU ID dump` 公告、`Catintosh <REG> 0x<hex>` 寄存器（十进制整数保存、重复寄存器记录 `duplicate_registers`、畸形行记录 `malformed_lines`/warning）；
  - DarwinBoot：`loader v2 installed EL<n>`、`ARM64 va/pa/args/entry/owned`、`window auto`、`window head`、`excluded`/`outside` 范围、`video`、`command line`、`payload disk`/`initrd buffer`、`free memory outside the window`、`inputs validated; exiting boot services`、`hand-off to the kernel`、`boot refused`、`EBS FAIL`；
  - MEMMAP：调用 `memmap_model.parse_memmap_blocks()` 复用其严格校验（块数/why/描述符数/空闲/最大连续段）；坏 MEMMAP 仅写入 `memmap.error` 与 warning，不影响其余日志解析；
  - panic/错误：`Kernel panic`、`panic(...)`、`*** Panic Report ***`、`boot refused`、`EBS FAIL` 分类记录；输出 `summary` 标志（`probe_seen`、`el2_registers_present`、`darwinboot_handoff_seen`、`handoff_to_kernel`、`memmap_block_count`、`panic_count`、`error_count`、`warning_count`）。
- 【主机验证】`tests/test_serial_log.py::SerialParser` 共 5 个测试，使用合成日志（非实机采集）覆盖：ANSI/CRLF/时间戳健康的 EL1 启动日志（探针 18 寄存器、DarwinBoot 窗口/视频/命令行/root、MEMMAP、无 panic）、panic + boot refused + EBS FAIL、畸形/重复/截断寄存器行与坏 MEMMAP、最小空日志与 EL2 探针日志、CLI 往返 JSON。
- 运行结果：`tests/test_serial_log.py` 8 个测试全部 `OK`（3 个探针审计/模拟 + 5 个串口解析）。

## 3. 复现命令

```bash
python3 -B scripts/remote/audit_uefi_probe.py
python3 -B scripts/remote/audit_uefi_probe.py --simulate --current-el 4 --json-out /tmp/probe-sim.json
python3 -B scripts/remote/parse_serial_log.py --log /path/to/serial.log --json-out /tmp/serial.json
python3 -B -m unittest tests.test_serial_log -v
```

## 4. 边界

- 【主机验证】审计脚本是对源码的静态约束与主机模拟，不能替代实机/虚拟固件执行；`test-arm64.sh` 仍只做 PE32+/Mach-O 目标文件格式检查，不运行 `.efi`。
- 【尚未确认】本板 UEFI 特权级寄存器真实读数、`MEMMAP:` 与 DarwinBoot 实际输出仍待外部介质启动后通过只读串口采集，并用本解析器离线复核。
