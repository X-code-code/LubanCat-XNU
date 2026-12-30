# 51 Mali-G610 首次识别探针（G1）离线原型与板测准入

日期：2026-12-30（Windows 本机离线开发）
前置文档：[docs/50](50-gpu-bringup.md)
状态：**`BLOCKED`（不允许进入真实硬件 G1 板测）**

本文所有结论严格标注：【实机验证，引用既有记录】【主机验证】【源码确认】【官方文档记录】【技术推测】【尚未确认】【当前受阻】。

## 1. 离线原型设计（`tools/gpu_bringup/`）

G1 目标是建立一个**默认关闭、失败封闭（fail-closed）、零寄存器写、零高副作用、先决条件不完备即零 GPU MMIO 访问**的最小 `GPU_ID` 识别原型。

代码构成：
- [gpu_probe_core.h](../tools/gpu_bringup/gpu_probe_core.h)：C11/C++17 公共接口与固定常量（`CAT_GPU_PHYS_BASE = 0xFB000000`、`CAT_GPU_MMIO_SIZE = 0x200000`、`CAT_GPU_ID_OFFSET = 0x0`、`CAT_GPU_EXPECTED_PRODUCT = 0xA867`、`CAT_GPU_POWER_DOMAIN_ID = 12`）。
- [gpu_probe_core.c](../tools/gpu_bringup/gpu_probe_core.c)：无 OS 依赖、不解引用物理地址的核心状态机与前置门禁。
- [gpu_probe_fake_main.cpp](../tools/gpu_bringup/gpu_probe_fake_main.cpp)：主机 C++17 fake backend 与 22 项场景执行器，统计 `id_reads`、`mmio_writes`、`pmu_ops`、`cru_ops`、`reset_ops`、`noc_reads`、`l2_ops`、`dma_ops`、`fw_ops`。
- [serial_probe_parser.py](../tools/gpu_bringup/serial_probe_parser.py)：G1 串口日志离线解析器，防跨重启证据拼接、防合成样本误判实机通过。

### 1.1 严格隔离的四种模式

| 模式枚举 | 行为 | 允许 GPU 读？ | 允许任何写？ |
| --- | --- | --- | --- |
| `CAT_GPU_MODE_OFF`（默认） | 立即返回 `off` | 否（`0`） | 否（`0`） |
| `CAT_GPU_MODE_CHECK_ONLY` | 仅校验前置条件位掩码 | 否（`0`） | 否（`0`） |
| `CAT_GPU_MODE_SIM_READ_ID` | **仅限 `backend->is_simulated == 1`**；前置全过才调用固定 `read_gpu_id()` 一次 | 模拟最多 `1` 次 | 否（`0`） |
| `CAT_GPU_MODE_HW_POWER_RESET_FORBIDDEN` | 始终返回 `forbidden_phase`（本模块不含 PMU/CRU/复位/NoC/L2/DMA/固件代码） | 否（`0`） | 否（`0`） |

接口约束：
- 不提供任意地址、任意寄存器偏移、任意读取次数参数；`cat_gpu_reject_arbitrary_access()` 显式校验只有 `(0xFB000000, 0x200000, 0x0, 1)` 返回 `1`。
- 状态锁存 `state->executed` 在调用后端**之前**置位：无论模拟成功、超时或错误，重复调用一律返回 `repeat_blocked` 且追加读次数为 `0`。

### 1.2 先决条件门禁（任一非 `CAT_EV_OK` 即在访问前终止）

| 位 | 门禁 | 拒绝原因 | 对应硬件/固件风险 |
| --- | --- | --- | --- |
| `0` | `CAT_GATE_MMIO_RANGE` | `mmio_range_mismatch` | 非 `0xFB000000 / 0x200000` |
| `1` | `CAT_GATE_POWER_DOMAIN` | `power_domain_unverified_or_off` | 域 `12` 掉电下读 GPU 可能挂死总线 |
| `2` | `CAT_GATE_SUPPLY_RAIL` | `supply_rail_unverified` | 供电轨状态未知或失败 |
| `3` | `CAT_GATE_SUPPLY_MATCH` | `mali_mem_supply_mismatch` | `mali-supply` 与 `mem-supply` 不一致 |
| `4–7` | `CAT_GATE_CLOCK_*` | `clk_*_unverified` | `core`/`coregroup`/`stacks`/`bus` 时钟未证实就绪 |
| `8` | `CAT_GATE_BUS_IDLE_RELEASED` | `bus_idle_or_ack_unverified` | 必须**同时**证明 PMU `ack` 与 `idle` 均释放 |
| `9` | `CAT_GATE_RESET_DEASSERTED` | `reset_state_unverified` | CRU 软复位释放未证实 |
| `10` | `CAT_GATE_FW_HANDOFF` | `fw_handoff_unverified` | UEFI 交接状态无独立证据 |
| `11` | `CAT_GATE_EVIDENCE_FRESH` | `evidence_stale_or_unknown` | 证据未知、无上限或超过 `max_evidence_age_ms`（默认 `5000 ms`） |
| `12–13` | `CAT_GATE_BACKEND_*` | `backend_missing` / `non_simulated_backend_blocked` | 缺失后端或非模拟后端误入模拟模式 |
| `14` | `CAT_GATE_VOLTAGE_RANGE` | `voltage_unmeasured_or_out_of_range` | 实测电压缺失（`0`）或越出 `min..max` |

参考板样本值说明：`0xA8670005` 仅作为 EVB10 参考测试样本注入 fake backend，不代表 LubanCat-4 V1 实测值。

## 2. `Mali.cpp` 最小补丁草案与工作站移交

- 【主机验证】补丁草案位于 `output/r16-gpu-work/mali-cpp-g1-probe.patch`（`2,208` B，SHA-256 `575ec7938a90c6ef81ab5d34dc3a0d643afacf3937fc4c760bcd5cf6e9872fb5`），针对锁定版本 `Mali.cpp`（`7167b67c`，SHA-256 `5452464d…6b955`）。
- 【主机验证】补丁零删行，不触及 `mali_start()`，仅在 `#ifdef CAT_GPU_G1_PROBE` 条件编译下新增 `extern "C" void cat_gpu_g1_probe_entry(void)`：
  - 默认关闭（无 `cat-gpu-g1-probe` 或为 `0` 立即返回）。
  - `cat-gpu-g1-probe=1` 时以 `cat_gpu_prereq_init_unknown()` 全未知初值调用 `CAT_GPU_MODE_CHECK_ONLY`（`backend = nullptr`），**失败封闭，零 GPU MMIO 读/写**。
  - 其他取值走 `CAT_GPU_MODE_HW_POWER_RESET_FORBIDDEN`。
- 【主机验证】已在独立临时副本通过 `git apply --check` 与 `git apply` 验证，并把补丁新增 C++ 代码片段搭配桩函数通过 `g++ -std=c++17 -Wall -Wextra -Werror` 编译运行；`output/r16-gpu-handoff/inputs/Mali/Mali.cpp` 原件哈希保持不变。
- 【尚未确认】本机无 ARM64 XNU 交叉编译工具链，未编出内核或 `.a` 归档；工作站移交清单见 `output/r16-gpu-work/workstation-cross-compile-checklist.md`。

## 3. 串口日志契约与离线解析器

统一格式（由 `cat_gpu_format_log_line()` 输出）：

```text
cat-gpu-probe: mode=<mode> status=<status> sim=<0|1> gates=0x<hex> id=0x<8hex> reads=<n> writes=<n> reason=<token>
```

| 分类 (`primary_outcome`) | 判定条件 | `gpu_init_proven` |
| --- | --- | --- |
| `not_compiled_in` | 无探针标记且无旧 `mali:` 行，且探针符号缺失或未知 | `false` |
| `not_enabled` | `mode=off`/`status=off`，或有旧 `mali:` 行无 G1 标记，或符号存在无输出 | `false` |
| `precondition_failed` | `status=precondition_failed`（记录 `gates` 与 `reason`） | `false` |
| `simulated_id_ok` | `sim=1` 或 `mode=sim_read_id` 且 ID 匹配 `0xA867xxxx`、`reads<=1` | **`false`**（永不混淆为实机通过） |
| `hardware_id_ok` | `sim=0`、ID 匹配、`reads==1`、`writes==0`、无跨重启拼接 | 仅 `source_kind=real_board` 时为 `true` |
| `bad_id` | `0x00000000`、`0xFFFFFFFF`、产品码非 `0xA867`、`reads>1` 或 `writes>0` | `false` |
| `no_return` | `before_mmio_read` 后无完成标记、尾部截断或 `timeout` | `false` |
| `panic` | 同一启动段出现 `panic(cpu`、`SError`、`ESR_EL*`/`FAR_EL*`/`ELR_EL*` | `false` |
| `watchdog_reset` | `before_mmio_read` 或探针后出现新的 `U-Boot SPL` / `DDR` 启动横幅 | `false` |

防混淆规则：按 `U-Boot SPL`、`DDR V*`、`Darwin Kernel Version` 切分独立启动段；若某段为 `precondition_failed` 而另一段为 `*_id_ok`，标记 `cross_boot_splice_detected = true` 且强制 `gpu_init_proven = false`。

- 【主机验证】**Run #13 真实日志对照**：运行 `parse-serial` 检查 `logs/uart-r15p-ro-20261230-100432-835.log`（`--source-kind real_board --probe-symbol-present false`），输出 `boot_count=2`、`primary_outcome="not_compiled_in"`、`gpu_init_proven=false`、`cross_boot_splice_detected=false`，报告 `output/r16-gpu-work/g1-run13-serial-check.json` 不含任何原始日志行或设备标识。

## 4. 自动化测试与自检修复记录

共 **30 项**自动化测试（`tests/test_gpu_bringup.py` 20 项 + `tests/test_gpu_bringup_serial.py` 10 项），含 22 个 C/C++ fake backend 场景（全量归档于 `output/r16-gpu-work/test-results.json`）：

| 运行环境 | 工具版本 | 编译选项 | 结果 |
| --- | --- | --- | --- |
| Windows 本机（MSYS2） | Python 3.14.3, GCC/G++ 15.2.0 | `-std=c11`/`-std=c++17 -Wall -Wextra -Werror -pedantic` | **`30/30` 通过（0 跳过、0 失败，1.017 s）** |
| WSL（Ubuntu-22.04） | Python 3.10.12, GCC/G++ 11.4.0 | `-std=c11`/`-std=c++17 -Wall -Wextra -Werror -pedantic` | **`30/30` 通过（0 跳过、0 失败，0.760 s）** |

全部 22 个 C/C++ 场景断言：`mmio_writes == 0`、`pmu_ops == 0`、`cru_ops == 0`、`reset_ops == 0`、`noc_reads == 0`、`l2_ops == 0`、`dma_ops == 0`、`fw_ops == 0`；全部关闭/仅检查/失败/禁区/非模拟场景 `id_reads == 0`；仅 `sim_id_ok`、`bad_id_*`、`timeout`、`repeat_call_blocked` 总计 `id_reads == 1`。

开发期间自测捕获并修复的 3 个缺陷：
1. `dt_audit.py` 的 `pm_qos`/`rockchip_grf`/`tsadc` `reg` 字段残余内部辅助键 `base_int`/`size_int` → 新增 `_decode_reg_with_ints()` 清理所有输出字段。
2. `gen_draft_patch.py` 首次将整块新增文本作为单一列表元素传给 `difflib.unified_diff()`，导致 `git apply` 仅写入首行 → 改为 `splitlines(keepends=True)` 并加入补丁应用后内容断言。
3. 补丁草案初版在匿名命名空间外引用 `kGpuPhys`/`kGpuMapSize` → 改为 `gpu_probe_core.h` 中的 `CAT_GPU_PHYS_BASE` / `CAT_GPU_MMIO_SIZE` / `CAT_GPU_POWER_DOMAIN_ID`，并通过独立片段编译检查。

## 5. 真实硬件首次读 `GPU_ID` 仍缺的独立证据（当前阻断）

在允许向 `0xFB000000` 执行哪怕一次真实只读读取之前，必须补齐：
1. 【当前受阻】**PMU 域 12 实时状态证据**：在已知安全的 UEFI/TF-A 上下文中只读核对 `0xFD8D8290` bit 1（repair）、`0xFD8D8180` bit 0（pwr gate st）、`0xFD8D8118` bit 0（ack）与 `0xFD8D8120` bit 0（idle），且确认 `0xFD8D81A0`（SRAM）未处于掉电门控。
2. 【当前受阻】**`vdd_gpu_s0` 交接电压与时序证据**：核实 `RK3588Dxe` 中 `Rk806Configure()` 与 `PlatformEarlyInit()` 的真实执行顺序及 `DCDC_REG1` 实际输出电压（回读 RK806 寄存器或实测测试点）。
3. 【当前受阻】**CRU 时钟与复位只读证据**：按 RK3588 TRM 逐位核对 `CLKSEL_CON158`、`CLKGATE_CON66/67`、`SOFTRST_CON66/67` 与 SCMI 时钟 `5` 的交接实态；解释 `clock-controller` 200 MHz 与 `gpu-panthor` 198 MHz 的差异。
4. 【当前受阻】**UEFI 交接一致性**：确认 `uefi-launcher-dsi0.img` 不含 `amp-wifi` 后，明确走「独立、最小核验版 UEFI 预上电」还是「受控核内检查」，避免误假设固件已上电。

## 6. 下一次独立 G1 板测准入清单

**当前结论：`BLOCKED`（不满足进入 G1 实机读取条件）。** 仅当以下条目全部满足且获用户单独书面确认后方可解除：

- [ ] **人员现场**：操作者在开发板旁，可立即断电/按 RESET/按 MaskRom。
- [ ] **电源与复位**：稳定供电，已验证物理 RESET 可恢复默认 Ubuntu 启动。
- [ ] **USB 串口**：`COM7`（`1500000 8N1`）在线并完成基线登录提示确认。
- [ ] **看门狗恢复**：已确认 DW WDT 窗口（`~89.5 s`）及受限 keeper 行为，总线挂死时具备复位恢复路径（如先做不读 GPU 的 `cat-gpu-g1-probe=1` CHECK_ONLY 验证）。
- [ ] **无风扇温度监控**：铜散热片无风扇环境下，板测前记录初始 `tsadc` 温度；超过预设停机阈值立即中止（留意 `gpu-crit` 115 °C、`hw-tshut` 120 °C 仅是极限保护阈值，不可当作安全工作温度）。
- [ ] **单变量原则**：baseline 与候选包之间**仅改变一个变量**（建议第一步仅验证 `cat-gpu-g1-probe=1` CHECK_ONLY 输出 `precondition_failed` 与零 MMIO 访问）。
- [ ] **严禁混跑**：不得与 eMMC 新探测、分区变更或 `mali=1` 高副作用路径同时运行。
- [ ] **独立恢复配置**：保留 Run #12/`r13b` 已验证的 3 个基线文件、`uefi-launcher-dsi0.img` 与原始 `uefi-launcher.img`（未改动），异常时可立即回退；独立救援 TF 卡冷启动按 [docs/48](48-rescue-rehearsal.md) 完成验收。
- [ ] **工作站交叉编译验收**：完成 `output/r16-gpu-work/workstation-cross-compile-checklist.md` 中全部门禁检查（不含未授权板端动作）。
