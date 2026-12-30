# 50 Mali-G610 GPU 离线核对（G0）与后续路线（G2–G5）

日期：2026-12-30（Windows 本机离线开发）
目标板：Embedfire LubanCat-4 V1（RK3588S，8 GiB LPDDR4X，Mali-G610，铜散热片无风扇）
战略定位：最终研究目标为 macOS；当前以 `Darwin 23.6.0` / `XNU 10063.141.1` / `iPadOS 17.7.11 (21H461)` 恢复环境验证硬件链路。EVB10 与 Orange Pi 5 实测结果仅列为外部参考，不可等价于本板已验证。

本文所有结论严格标注：【实机验证，引用既有记录】【主机验证】【源码确认】【官方文档记录】【技术推测】【尚未确认】【当前受阻】。

## 1. 输入版本与核对状态

- 【主机验证】只读资料包 `output/r16-gpu-handoff/INPUTS.sha256-revision` 共 13 份文件，开工前与收尾前两次逐件 SHA-256 核对均为 `13/13` 匹配，原件零修改：
  - `Mali`：`7167b67ccb20d6c8a29260c0bb1ee30d487617f5`（`Mali.cpp` SHA-256 `5452464d…6b955`，3,155 行）
  - `MaliMetal`：`ed4d549635fe993e3a24c85a63727399521c3ef6`
  - `edk2-rk3588-lubancat4`（快照）：`189a9d32a2e29d39d939eaa5d3ebc01200ca7453`（`RockchipPlatformLib.c`、`LubanCat4.dsc`、`LubanCat4.dsc.inc`）
- 【主机验证】资料包未包含的 `amp-wifi` 分支提交 `e0808236bb957c81e3b94138bc20f074322c717f` 已从公开上游只读获取单提交补丁（URL：`https://github.com/LemonFan-maker/edk2-rk3588-lubancat4/commit/e0808236bb957c81e3b94138bc20f074322c717f.patch`，`4,345` B，SHA-256 `f049e4dd143ffb6a67d7938ba4f07d9bea18642402b7596d10356d1e1ab08283`，存至 `output/r16-gpu-work/amp-wifi-e0808236.patch`）。
- 【主机验证】本板当前 DSI0 启动器 `uefi-launcher-dsi0.img`（`5,251,560` B，`36571d14…bbdf`）经 Python 解压内部 GUID 定义 LZMA 段（偏移 `0xe81c`，解压后 `10,440,008` B）检索验证：阳性对照 `SafeInitNpu` 命中 `7` 次、`EBF410173V1RQ` 命中 `1` 次、`PlatformEarlyInit` 命中 `2` 次；`SafeInitGpu`、`[GPU] SafeInitGpu`、`BUS_ID_GPU`、`PD_GPU power gate`、`0xFB000000`、`CLKSEL_CON158` 均命中 **`0` 次**。确认当前已部署的 DSI0 固件**不包含** `amp-wifi` 补丁。
- 【实机验证，引用既有记录】Run #13（[docs/47](47-run13-r15p-emmc-read.md)）已实测 8 核、TrustCache `3/3`、APFS 恢复盘 `md0s1`、`launchd` 与 `enable_usb`；`DSI0` `1024×600` GOP 与 `IOMobileFramebufferLegacy stage 10` 已实测，120 s 统计仍为 `0` 帧，不能推出已完成画面渲染。Linux Panthor 在 Ubuntu 下识别 Mali-G610（[docs/14](14-board-baseline.md)），但 XNU 侧尚未验证 GPU。

## 2. G0 本板 GPU 硬件资源核对（引用追踪）

通过纯标准库只读工具 [dt_audit.py](../tools/gpu_bringup/dt_audit.py) 解析 `output/board-20261229-091337/live-redacted.dts`（动态解析 `phandle` 与 `#*-cells`，不硬编码 phandle 数值，不转储整树，脱敏结果见 `output/r16-gpu-work/g0-dts-audit.json` 与 `g0-dts-summary.md`）：

- 【主机验证】`ambiguous_phandles` 为空（`0` 个歧义），`overall_errors` 为空。

| 属性 | `gpu@fb000000` | `gpu-panthor@fb000000` | 核对结论 |
| --- | --- | --- | --- |
| `status` | `disabled` | `okay` | 【主机验证】与 [docs/14](14-board-baseline.md) 一致 |
| `compatible` | `arm,mali-valhall` | `rockchip,rk3588-mali`, `arm,mali-valhall-csf` | 【主机验证】Panthor 节点启用 |
| `reg` | `0xfb000000` / `0x200000` | `0xfb000000` / `0x200000` | 【主机验证】符合预期 |
| `interrupts` 顺序 | `GPU(94)`, `MMU(93)`, `JOB(92)`（INTID `126/125/124`） | `job(92)`, `mmu(93)`, `gpu(94)`（INTID `124/125/126`） | 【主机验证】两节点顺序相反，后续驱动须按名解析 |
| `power-domains` | `/power-management@fd8d8000/power-controller` 域 `12` | 同左（域 `12`，`power-domain@12`） | 【主机验证】该域含 CRU 时钟 `276/277/278` 与 4 个 `pm_qos` 节点（`0xfdf35000/200/400/600`） |
| `clocks` / 名称 | SCMI `5` (`clk_mali`), CRU `277` (`clk_gpu_coregroup`), `278` (`clk_gpu_stacks`), `276` (`clk_gpu`) | SCMI `5` (`core`), CRU `277` (`coregroup`), `278` (`stacks`), `276` (`bus`) | 【主机验证】ID 相同，名称不同 |
| `assigned-clocks` | SCMI `5` → `200,000,000` Hz | CRU `276` → `198,000,000` Hz；SCMI `5` → `200,000,000` Hz | 【主机验证】另注：`/clock-controller@fd7c0000` 自身把 CRU `276` 设为 `200,000,000` Hz，存在节点级覆写差异 |
| `resets` | 未声明（`False`） | 未声明（`False`） | 【主机验证】两节点均无 `resets` 属性，不得假设默认由设备树托管复位 |
| `mali-supply` | 缺失 | `vdd_gpu_s0`（`/spi@feb20000/rk806single@0/regulators/DCDC_REG1`） | 【主机验证】`gpu-panthor` 声明 |
| `mem-supply` | 缺失 | `vdd_gpu_s0`（同上） | 【主机验证】与 `mali-supply` 同指 `DCDC_REG1` |
| `operating-points-v2` | `/gpu-opp-table`（24 项，300–1000 MHz，含 PVTM/leakage/OTP） | `/gpu-panthor@fb000000/opp-table`（9 项，200–1000 MHz，675–850 mV） | 【主机验证】`gpu-panthor` 表中 800 MHz=750 mV、900 MHz=800 mV、1000 MHz=850 mV |
| 散热 `gpu-thermal` | `tsadc@fec00000` 通道 `5`，`gpu-crit` = `115 °C`（滞后 `2 °C`） | 同左；`tsadc` 硬件关断 `120 °C`（CRU 复位），`cooling-maps` 为 `False` | 【主机验证】无主动风扇控制映射，与铜散热片无风扇硬件一致 |

补充核对：
- 【主机验证】`/pinctrl/gpu/gpu-pins` 虽存在（`rockchip,pins = <0x00 0x15 0x02 0x1d2>`），但整棵 `live-redacted.dts` 中 `gpu@fb000000` 与 `gpu-panthor@fb000000` 均未引用其 phandle（第 7006 行 `0x354` 是 CRU reset 编号 `852`，与 pinctrl 节点 phandle 同值巧合）。未取得原理图前不猜测对应引脚用途。

### 2.1 `vdd_gpu_s0` 电压三层证据区分

- 【主机验证】**电压约束**：DTS `DCDC_REG1` 声明 `regulator-min-microvolt = 550,000`、`regulator-max-microvolt = 950,000`、`regulator-ramp-delay = 12,500` uV/us、`regulator-enable-ramp-delay = 400` us；仅表示允许调压边界。
- 【源码确认】**软件意图**：DTS 含 `regulator-boot-on`、`regulator-always-on`、`regulator-off-in-suspend`；`edk2-rk3588-lubancat4` 的 `RockchipPlatformLib.c:142` 配置 `RK8XX_VOLTAGE_INIT(MASTER_BUCK1, 750000)`（750 mV），且 `Rk806Configure()` 位于第 260 行。
- 【尚未确认】**启动与交接时实际电压**：本资料包不含 `RK3588Dxe` 完整初始化顺序源码，无法仅凭 `RockchipPlatformLib.c` 证明 `Rk806Configure()` 一定在 `PlatformEarlyInit()` 之前且成功写入 PMIC；在无实板 PMIC 回读或原理图前，实际交接电压为【尚未确认】。

### 2.2 XNU ADT、IOKit 接入与现有内核链接核查

- 【主机验证】`board/lubancat4/dts/lubancat4.dts` 中 `&gpu { status = "disabled"; };`。
- 【主机验证】只读解析 `output/run13-r15p-20261230/kernel.macho.adt`（`13,840` B，22 节点）：`/device-tree/arm-io/` 下仅有 `intc`、`emmc`、`uart16550`，**不存在 `gpu` 节点**（`r13b` ADT 同样无 GPU 节点命中）。
- 【主机验证】解析 `output/r13-packages-20261229/r13b/kernel.macho` 与 `output/run13-r15p-20261230/kernel.macho` 的 Mach-O `LC_SYMTAB` 与段内指令字节：
  - `MaliService`、`MaliClient`、`mali: Mali-G610`、`mali_csffw`、`mali_gpu_addon` 均 **`0` 命中**。
  - `_mali_start` 与 `_mali_fence_describe` 字节为 `c0035fd6`（`ret`）。
  - `_mali_clean_caches` 与 `_mali_fence_take` 字节为 `00008052 c0035fd6`（`mov w0, #0; ret`）。
  - `_mali_fence_done` 字节为 `20008052 c0035fd6`（`mov w0, #1; ret`）。
  - 证实两份既有板级内核均**未链接**真实 Mali 驱动，仅含显示层所需的空桩（`r13b`/`r15p` 均无真实 `mali` 实现）。
- 【源码确认】`Mali.cpp` 仅在第 31 行包含 `IODeviceTreeSupport.h` 用于第 2922 行 `mali_gpu_addon()` 读取 `/chosen/memory-map/GpuAddon`；其硬件基址 `kPmuPhys = 0xfd8d8000ULL`（57 行）、`kCruPhys = 0xfd7c0000ULL`（58 行）、`kGpuPhys = 0xfb000000ULL`（59 行）、`kGpuMapSize = 0x200000`（60 行）**全部硬编码**，且由 `mali_start()` 按 boot-arg `mali=N` 直接启动，不经 `IOService` 匹配 DTS 节点。因此，**将 DTS 中 `&gpu` 维持 `disabled` 不能阻止固定地址驱动误访掉电 GPU**，切勿直接改为 `okay`。

## 3. 上电、时钟、复位与固件交接四方对比

说明：本地资料包不含 Linux `panthor` 与 Rockchip `pm_domains.c` 源码全文，Linux 列引用本板已采集运行树与既有文档/上游说明，标注【官方文档记录】/【主机验证】；`Mali.cpp` 与 `edk2`/`amp-wifi` 均有直接源码。

| 环节 | Linux Panthor / RK3588 PD | EDK2 `189a9d32`（`uefi-launcher-dsi0.img` 基线） | `amp-wifi` `e0808236`（`SafeInitGpu` 补丁，**未启用**） | `Mali.cpp` `7167b67c`（EVB10 参考） |
| --- | --- | --- | --- | --- |
| 供电 `vdd_gpu_s0` | 【主机验证】`DCDC_REG1` 550–950 mV，Panthor `mali-supply`/`mem-supply` 同指 | 【源码确认】`RockchipPlatformLib.c:142` 设 `MASTER_BUCK1` = `750000` uV（执行顺序【尚未确认】） | 【源码确认】不读取/校验 PMIC，仅依赖 `rk806_init_data` | 【源码确认】完全不读取或校验 PMIC 电压（默认假设 UEFI 已设为 0.75 V，第 173 行注释） |
| PMU 电源域 `12` 上电与状态 | 【主机验证】`power-domain@12`（`pmu@fd8d8000`）；【技术推测】由 `rockchip_pd_power()` 按 PD 表操作 | 【源码确认】无 GPU 上电代码（`PlatformEarlyInit` 679–743 行仅做 FUSB302/音频/PWM 风扇/TSADC/NPU） | 【源码确认】补丁写 `0x014C` `(1<<16)|0`，轮询 `0x0180` bit 0 == 0；未查 `0x0290` repair 状态 | 【源码确认】`powerDomainOn()`（102–134 行）先读 `0x290` bit 1，若关写 `0x14C` `1<<16` 并等 `0x290` bit 1 == 1；未触及 `0x0180` |
| SRAM 门控 `0x01A0` | 【尚未确认】本地无 `pm_domains.c` 原文 | 【源码确认】无 | 【源码确认】写 `0x01A0` `(1<<16)|0`，无状态回读 | 【源码确认】未操作 `0x01A0` |
| 总线 `idle` / `ack` | 【主机验证】`power-domain@12` 绑定 4 个 `pm_qos` 节点 | 【源码确认】无 | 【源码确认】写 `0x010C` `(1<<16)|0`，仅轮询 `0x0120` bit 0 == 0；未查 `0x0118` ack | 【源码确认】写 `0x10C` `1<<16`，同时轮询 `0x118` bit 0 == 0 且 `0x120` bit 0 == 0 |
| 时钟 `CLKSEL`/`CLKGATE` | 【主机验证】`assigned-clocks`: CRU 276=198 MHz, SCMI 5=200 MHz | 【源码确认】无 GPU 时钟配置 | 【源码确认】在 PMU 上电**后**写 `0x0578`（GPLL/6=198 MHz），并**全开** `CLKGATE_CON66`（`0x0908`）与 `CON67`（`0x090C`）=`0xFFFF0000` | 【源码确认】`setClocks()`（168–201 行）在 PMU 上电**前**运行，写 `0x0578` 与 `0x0908` bits 1/4/6/7；未动 `CON67` |
| CRU 软复位 `SOFTRST` | 【主机验证】GPU DT 节点未声明 `resets` | 【源码确认】无 | 【源码确认】全释放 `SOFTRST_CON66`（`0x0B08`）与 `CON67`（`0x0B0C`）=`0xFFFF0000`，等 100 us | 【源码确认】不操作 CRU `SOFTRST_CON66/67`，仅做 GPU 内部 `kCmd = kSoftReset`（203–212 行） |
| 首次读 GPU 寄存器 | 【尚未确认】本地无 Panthor 驱动源码 | 【源码确认】无 GPU 读取 | 【源码确认】`MmioRead32(0xFB000000U)`（补丁无 `0x0118`/`0x0290` 复核） | 【源码确认】`mali_start()` 第 3096 行 `identify()` 读 `0x0` 及 18 个其他控制/特性寄存器 |
| 交接保留状态 | — | 【主机验证】固件不含 `SafeInitGpu`，GPU 电源/时钟/复位交接状态均为【尚未确认】 | 【源码确认】补丁提交信息声称防止 XNU 读掉电块挂死总线，但本板未部署 | 【源码确认】依赖 U-Boot/PMU 前置条件；注意超时仅退出软件循环，**不能保证避免掉电 MMIO 总线挂死（无 fault 直接卡死总线）** |

关键风险：
1. 【源码确认】`amp-wifi` 的 `SafeInitGpu()` 对 `CLKGATE_CON66/67` 与 `SOFTRST_CON66/67` 使用 `0xFFFF0000` 整字全开/全释放，且缺少 `0x0118` ack 和 `0x0290` repair 检查，未在 TRM 逐位核实前**不应直接合入**本板 UEFI。
2. 【源码确认】`Mali.cpp` 先 `setClocks()`（3092 行）再 `powerDomainOn()`（3093 行），而 `amp-wifi` 顺序相反。两个实现均缺少对电源域掉电态下读 `PMU`/CRU 之外任意 GPU 地址导致总线挂死的硬件隔离（如注释与 `amp-wifi` 所述，掉电块读可能挂死总线而非触发可捕获异常，等待超时无效）。

## 4. `mali_start()` 逐级副作用审计（`Mali.cpp` `7167b67c`）

即使只传入 `mali=1`，`mali_start()` 也不是只读识别探针：

| 步骤（行号） | 调用函数 | 首次写操作 / 资源动作 | 失败退出 | 潜在副作用 |
| --- | --- | --- | --- | --- |
| 1（3085–3086） | `PE_parse_boot_argn("mali", ...)` | 无 | `mali=0` 或缺失直接返回 | 无 |
| 2（3089–3091） | `ml_io_map(kPmuPhys/kCruPhys)` | 内核 IO 映射 | 映射失败返回 | 无硬件写 |
| 3（3092） | `setClocks()`（168–201） | 写 `CRU+0x578`、`CRU+0x908`；可选改 `NPLL` `CON120`（141–166）与 `CRU+0x57C` | 无（不中断启动） | 改变 GPU 时钟源/分频/门控；`mali-npll` 改写系统 NPLL 倍频 |
| 4（3093） | `powerDomainOn()`（102–134） | 若 `0x290` bit 1 为 0，写 `PMU+0x14C`、`PMU+0x10C` | 10 ms 超时返回 `false` | 实际给电源域 12 上电并撤 idle；未核 `0x0180`/`0x01A0` |
| 5（3094） | `ml_io_map(kGpuPhys, 0x200000)` | 内核 IO 映射 | 映射失败返回 | 无硬件写 |
| 6（3096） | `identify()`（214–223） | 无（纯读 19 个 GPU 寄存器） | 无 | 若前序电源/时钟/复位实际未就绪，首读 `0xFB000000` 可挂死总线 |
| 7（3097） | `softReset()`（203–212） | 写 `GPU+0x24 = 0xffffffff`、`GPU+0x30 = 0x101` | 100 ms 超时返回 `false` | 清除全部 GPU 中断并触发软复位 |
| 8（3099） | `identify()` | 无（再次读 19 个寄存器） | 无 | 复位后再次识别 |
| 9（3100–3104） | `l2Test()`（282–288） | **默认 `l2=1`**：写 `GPU+0x24`、`GPU+0x1A0` | 仅打印 `FAILED`，不退出 | 给 L2 cache 上电（增加功耗与热负荷） |
| 10（3105） | `dumpNoc()`（229–245） | **默认 `which=1`**：映射并读 4 个 GPU NoC QoS；`mali-noc=2` 时另读 2 个 VOP QoS | 映射失败跳过 | 若 VOP 域掉电且 `mali-noc=2` 可挂死总线 |
| 11（3106） | `pokeRegisters()`（249–280） | 若设 `mali-poke=`：对**任意物理地址**执行最多 4 次 32 位写 | 解析/对齐失败跳过 | 极高风险：任意物理 MMIO 写 |
| 12（3107–3121） | GPU 时钟探针 | **无条件**写 `GPU+0x30 = 0x103`（`TIME_ENABLE`） | 无 | 开启 GPU 周期计数器并忙等 21 ms |
| 13（3122–3142） | CPU 内存基准 | **无条件**分配 64 MiB 并执行 4×32 MiB `memset`/`memcpy` | 分配失败跳过 | 启动期峰值内存与功耗波动 |
| 14（3143–3149） | `mali-sample=1` | 可选注册延迟 `thread_call` | 无 | 每 1.8 s 忙轮询 GPU 状态 200 ms |
| 15（3152） | `boPoolInit()`（928–956） | **无条件**默认尝试申请 **512 MiB**（256×2 MiB 物理连续颗粒）并改写 cache 属性为 `0x6` | 申请不足降级 | 大幅挤压 8 GiB 低地址物理连续内存，可能影响后续 ADMA2 / 系统稳定 |
| 16（3154） | `m1()`（2007+） | `mali>=2` 时载入 `mali_csffw.inc`、建 AS0、启 MCU | 任一步失败中止 | 进入 CSF 固件与用户态服务路径 |

结论：【源码确认】**禁止直接把上游 `mali_start()`（即使 `mali=1`）编入本板首次探测内核**。首次硬件识别必须走独立、默认关闭、先决条件失败即停的 G1 路径（见 [docs/51](51-gpu-first-probe.md)）。

## 5. G2–G5 演进路线与适用边界

| 阶段 | 目标 | 核心输入 | 工具链 / 依赖 | 通过标准 | 失败回退 | 依赖完整用户态？ | 当前证据缺口 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **G2** | CSF 固件加载、MCU 启动、全局接口握手 | `mali_csffw.bin`（上游记录 `274,432` B，SHA-256 `8e7c821a…712df5`，CSF header `0.3`，接口 v1.1.0，属厂商闭源二进制，本轮未下载）+ `gen-fw-inc.py` | 工作站 ARM64 XNU 交叉工具链 + `Mali.cpp`（AS0 4 KiB 页表，`0x04000000–0x08000000` shared region） | `MCU status 1`、`job irq raw 0x80000000`、global `config + ping` ACK | 关闭 `mali` 参数，回退无 GPU 启动包；保持独立 DW WDT 保活 | 否（内核态可完成） | 固件合法来源、本板是否接受 EVB10 同版固件、`vdd_gpu_s0` 实测压降、无风扇温升 |
| **G3** | 命令流提交与最小 Valhall 着色器计算 | G2 基础设施 + `store.asm` 编码（`RUN_COMPUTE`、`FLUSH_CACHE2`）+ AS1 映射 | Mesa `valhall/asm.py` 或 `v10_pack.h` 参考（仅核对布局，本轮不构建 Mesa） | CPU 读回约定魔数且 `cs fault=0 fatal=0`、`SHADER_READY` 匹配 | 退回 G2 或关闭 GPU | 否（内核态自测） | 本板 `SHADER_PRESENT` 实测值（EVB10 为 `0x50005`）、cache flush 行为、中断缺失下轮询风险 |
| **G4** | PanVK 交叉编译与最小 Vulkan 三角形/计算 | Mesa 26.1-devel（`external/mesa3d`）+ `MaliMetal/mesa-patches/`（文档注明 README 列 11 个、mesa-build README 写 `0001…0008`，须核对上游真实目录）+ `darwin-drm` 垫片 + `iPhoneOS16.5.sdk` | Linux 主机构建 LLVM 20.1.8、SPIRV-Tools、glslang、`llvm-spirv`、libclc、meson（参考笔记约 5 GB / ~20 min，本轮不构建） | `libvulkan_panfrost.dylib`（Mach-O arm64）在板端 `vkCreateDevice` + compute/triangle 校验全过 | 移除 `owner` 测试载荷与 trust cache 条目 | **是**（需用户态执行、`owner` TrustCache、`/private/var/evb10` mmap 放行与 `SCTLR_EL1.UCT=1`） | 上游 `MaliMetal` 资料未包含 `mesa-patches/` 实体文件、`darwin-drm/` 源码及 `usertest/`；本板 `SCTLR_EL1.UCT` 现状未测 |
| **G5** | Metal 插件桥接与显示提交（`AGXAccelerator`） | `metal2vulkan`（`720ef1ce` + 上游 37 补丁 + `BLOCK_BYTES=8 MiB`）+ Rust 桥 + `NativeMaliMetal.bundle` (`NGPUADD2` GpuAddon) + `IOGPUFamily` | Rust 交叉工具链 + Clang 20 + iPhoneOS SDK + `NativeLegacyDisplay` 栅栏 + `mali-sched-wait=2` | `backboardd` 打开 `AGXAccelerator`、`swap ok > 0 rej 0`、无 MMU fault / `STALL`、CSG `SUSPEND/RESUME` 稳态 | 关闭 `mali-metal` 与 `evb10-gpu-addon`，回到纯 CPU/GOP 显示 | **是**（需完整 iPadOS 用户态、`OS`/`SystemOS`/`Data`、Touch/HID 与 `ApplePMGRNub`） | 需先解决存储线（R16-A/B）及 `IOMobileFramebufferLegacy` `sel 12`/`sel 28`；EVB10 曾依赖 `SUSPEND/RESUME` 修复 CSG 逐出故障，本板未验证 |

### 5.1 `MaliMetal` 对 iPadOS 与 macOS 的适用边界

- 【源码确认】`MaliMetal`（`ed4d5496`）面向 **`arm64-apple-ios17.0`**（iPadOS 17.7.11）：`mesa-build/README.md` 交叉目标为 `arm64-apple-ios17.0` + `iPhoneOS16.5.sdk`，插件绑定 `IOAcceleratorES`（`Mali.cpp:2860–2888`）及 QuartzCore `b3a8`/`CAEnableDeepFramebuffer` 兼容逻辑，依赖 `mali_uapi.h` 私有 `IOUserClient`（`MaliService`）。
- 【官方文档记录 / 源码确认】**对现代 macOS（如仓库锁定的 `macos-27.3-26C5035r`）不能直接套用**：
  - 如 [docs/17](17-arm64e-hardware-feasibility.md) 与 [docs/46](46-r15-independent-review.md) 所述，仓库锁定的 macOS 目标依赖本板硬件缺失的 `arm64e` PAC。
  - macOS 使用不同的 SDK/ABI（`macOS` 平台 Mach-O、`WindowServer` / `IOFramebuffer` 或 `IOMobileFramebuffer` 链路、`DriverKit` 等），不可将 `iOS 17` 下的 `NativeMaliMetal.bundle` 或 `libvulkan_panfrost.dylib` 直接视作可用于 macOS。
  - 除仓库已核实的 `macos-27.3-26C5035r` 外，其余历史 macOS 版本的图形软件渲染路径与逐件二进制兼容性仍为【尚未确认】（见 [docs/46](46-r15-independent-review.md)）。
- 【技术推测】未来若存在不依赖硬件 PAC 的 macOS 验证目标，仅 `Mali.cpp` 底层硬件控制逻辑与 Panthor uAPI 设计概念具备参考迁移价值；用户态 Metal 插件、前端适配与 Mesa 交叉目标均须按目标平台重编和重审。

## 6. 2026-12-30 补充：Ubuntu `6.1.118` 无 `sudo` 纯只读实机基线

经用户明确批准执行方案 2（普通用户 SSH 只读采集，零写入、零 `sudo`、零重启、零 `0xFB000000` MMIO、未触碰无线接口，脱敏存档见 `output/r16-gpu-work/g0-ubuntu-readonly-baseline.json`）：

- 【实机验证】**`panthor 1.5.0` 实板识别参数**（`dmesg`）：
  - `GPU_ID` = **`0xa8670005`**（`id 0xa867 major 0x0 minor 0x0 status 0x5`），与 EVB10 参考值一致。
  - `L2:0x7120306 Tiler:0x809 Mem:0x301 MMU:0x2830 AS:0xff`，`shader_present=0x50005`（4 核）、`l2_present=0x1`、`tiler_present=0x1`。
  - 探测时钟 `200,000,000` Hz；当前空闲 `devfreq` = `200 MHz`（`min=200 MHz`、`max=1000 MHz`、`simple_ondemand`）。
  - `CSF FW` 接口 `v1.1.0`、`Features 0x0`、`Instrumentation features 0x71`，`Firmware git sha: 814b47b551159067b67a37c4e9adda458ad9d852`。
  - 另报 `Looking up sram-supply property in node /gpu-panthor@fb000000 failed`（与 DTS 使用 `mem-supply` 而非 `sram-supply` 一致）。
- 【实机验证】**板载 CSF 固件哈希差异**（未拷出板外，仅在板端管道计算摘要）：
  - `/lib/firmware/arm/mali/arch10.8/mali_csffw.bin.zst` 压缩大小 `54,708` B（SHA-256 `96dd46223b0976c868b182257bd58d7856a64ca5f5d638bad1324c045a800813`）。
  - 解压后 **`274,432` B**（与 EVB10 同长），但 **SHA-256 = `43c3c36b914c031d88ae152fd89019d8f99ad41d9879fb5ab7496ed13f7b378b`**，**不同于** EVB10 `gen-fw-inc.py` 锁定的 `8e7c821a55ca1c345cc79f61243616dd25fc35b81f090946f302886d67712df5`。G2 阶段不可假设两者比特级一致。
- 【实机验证】**`vdd_gpu_s0`（RK806 `ver:0x2, 0x1`，`regulator.16`）与温度基线**：
  - `dmesg` 初始化报告：`550 <--> 950 mV at 750 mV at 6500 mA, enabled`（`vcc5v0_sys` 供电）。
  - 空闲当前报告：`state=enabled`、`uv=675000`（`675 mV`，对应 `opp-200000000`）。仍属 Linux regulator 框架报告值，非万用表实测。
  - 无风扇空闲温度：`gpu-thermal` **`37.923 °C`**，其余热区 `38.846–39.769 °C`。
- 【尚未确认】`/sys/kernel/debug/clk/clk_summary` 与 `pm_genpd_summary` 普通用户无权限读取（本轮未用 `sudo`）。**本节数据仅证明本板 Linux 侧硬件规格与固件基线，不能证明 `uefi-launcher-dsi0.img` 在 `ExitBootServices` 时的 GPU 电源/时钟/复位交接状态，G1 首次真实读 `0xFB000000` 仍保持 `BLOCKED`。**

