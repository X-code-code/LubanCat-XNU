# 17 RK3588S（LubanCat-4 V1）ARM64e 与现代 macOS 硬件可行性定论

本文结合 `UniXNU` 官方 `arm64e` / `macos` / `page-tables` 规范、Apple XNU 源码、ARM Cortex-A55 / Cortex-A76 官方技术参考手册（TRM）及 LubanCat-4 V1 实机检测结果，给出 `arm64e`、iPadOS 17.7.11、现代 macOS 以及大小核异构架构在 RK3588S 上的明确工程结论。

---

## 1. UniXNU `arm64e` 路线的最低硬件要求与本板逐项核对

依据 `third_party/UniXNU/docs/zh/porting/arm64e.md` 与 `profiles/arch/arm64e/`，`arm64e` 目标（包括 `ipados-27.0.1-24A446` 与 `macos-27.3-26C5035r`）的硬性前提如下：

| UniXNU `arm64e` 硬件要求 | 检查判据 | LubanCat-4 V1（RK3588S）核对结果 | 是否满足 |
| --- | --- | --- | --- |
| 1. 每个启用的 CPU 实现 `FEAT_PAuth`（含地址密钥与通用密钥） | `ID_AA64ISAR1_EL1.{APA/API, GPA/GPI} != 0` 或 `ID_AA64ISAR2_EL1.{APA3, GPA3} != 0` | 【ARM 官方资料确认】+ 【实机验证】4×A55 `r2p0`（`0x412fd050`）与 4×A76 `r4p0`（`0x414fd0b0`）均为 ARMv8.2-A 核心，**全 8 核上述 6 个字段全为 `0`**（`TAINT_CPU_OUT_OF_SPEC=0`） | **不满足（硬阻断）** |
| 2. XNU 在 EL1 可读写五组 PAC 密钥寄存器且不陷入 | EL1 读写 `APIAKey`/`APIBKey`/`APDAKey`/`APDBKey`/`APGAKey` 不产生异常 | 【ARM 官方资料确认】两簇核心硬件**未实现**上述系统寄存器，访问必触发 `Undefined Instruction` 同步异常 | **不满足（硬阻断）** |
| 3. `PAC*` / `AUT*` 指令在 EL1 与 EL0 正常签名/验签且不陷入 | 每个核上 `PACIA` 改变指针、`AUTIA` 还原指针 | 【ARM 官方资料确认】仅 HINT 空间的 `PACIASP`/`AUTIASP` 退化为 NOP；非 HINT 空间的 `PACIA`/`AUTIA`/`PACGA`/`BLRAA`/`LDRAA` 在无 `FEAT_PAuth` 核心上直接触发 `UNDEFINED`（`SIGILL`） | **不满足（硬阻断）** |
| 4. CPU 运行在 EL1（无 Hypervisor 拦截） | 固件/启动桩从 EL2 降级至 EL1 | 【实机验证】板上全部 CPU 从 EL2 启动；`UniXNUHelper.S` 与 `rk3588-smp-el2.patch` 已实现 EL2→EL1 降级 | 满足 |
| 5. 原生 4 KiB（或 16 KiB）Stage 1 页翻译 | `ID_AA64MMFR0_EL1.TGran4 == 0x0`（或 `TGran16 == 0x1`） | 【实机验证】+ 【ARM 官方资料确认】4 KiB 与 16 KiB Stage 1 均支持 | 满足 |

### 为什么软件无法在不破坏安全与二进制的前提下“模拟” `arm64e`

- 【源码确认】`arm64e` 镜像（包括 `macos-27.3` 与 `ipados-27.0.1` 的原版 kext、dyld 共享缓存和用户态二进制）含有海量带 PAC 的虚表调用（`BLRAA`/`BRAA`）、带认证指针加载（`LDRAA`/`LDRAB`）和通用签名（`PACGA`），并且 Mach-O 链式修复（chained fixups）在启动/加载期要求内核与 `dyld` 使用硬件 PAC 为每个认证指针现场签名。
- 这些指令**不属于** ARMv8.0 HINT 编码空间（不会自动退化为 NOP）。在缺少 `FEAT_PAuth` 的 RK3588S 上，若通过异常陷入逐条软件模拟，每次函数调用与虚表派发都会退化为 EL1 同步异常，性能损耗达数个数量级且无法满足中断/实时路径约束；而项目安全准则亦明确禁止篡改或削弱系统安全机制。
- **定论**：**RK3588S（LubanCat-4 V1）在物理硅片层面不具备原生运行 `arm64e`（`iPadOS 27` 及现代 `macOS 27.3`）的硬件条件。**（即使屏蔽全部 Cortex-A55 小核、只开 4 个 Cortex-A76 大核也同样不支持，因为 Cortex-A76 `r4p0` 同样没有 `FEAT_PAuth`。）

---

## 2. 各 Apple 操作系统路线的可行性分层结论

### 2.1 `iPadOS 17.7.11`（`21H461`，`arm64`）—— **硬件完全兼容，当前唯一主线**

- 【源码确认】`UniXNU/profiles/os/ipados-17.7.11-21H461/profile.toml` 采用纯 `arm64` 架构（对应 `iPad7,1` / A10X 世代无 PAC ABI），不依赖 `FEAT_PAuth`、`FEAT_BTI`、`FEAT_MTE` 或 `FEAT_SVE`。
- 【实机验证 / ARM 官方资料确认】LubanCat-4 V1 的 CPU 核心能力（4 KiB / 16 KiB MMU、40-bit PA、48-bit VA、16-bit ASID、`FEAT_PAN`、`FEAT_LSE`、`FEAT_LRCPC`、64 B Cache Line、24 MHz Generic Timer、GICv3 系统寄存器接口、PSCI 1.1 EL2 启动）**全部满足** XNU `10063.141.1`（Darwin `23.6.0`）的运行要求，不存在任何 CPU 指令集或 MMU 硬件阻碍。
- 当前剩余工作均属板级固件交接、内存窗口确定与外设驱动（UART2 M0、eMMC `Rk3588Emmc`、VOP2/DSI0/HDMI、USB、Mali-G610）范畴。

### 2.2 `iPadOS 18`（`arm64`）—— 理论上限，当前无现成 Profile

- 【官方文档记录】`UniXNU/docs/zh/porting/arm64e.md` 指出 iOS / iPadOS 18 是最后一个仍提供 `arm64`（非 PAC）切片的主版本。
- 【源码确认】当前 `UniXNU` 仓库未内置 iPadOS 18 的 OS profile 与补丁集，因此在跑通 `ipados-17.7.11-21H461` 前不建议分心探索。

### 2.3 现代 `macOS`（Apple Silicon `arm64e`，含 `macos-27.3-26C5035r`）—— **原生硬件不可行**

1. **ABI 硬门槛**：Apple Silicon 版 macOS 自 macOS 11（Big Sur）起的所有系统级内核集合（kernel collection）、原版驱动（kext）与系统框架均以 `arm64e` 发布，强依赖 `FEAT_PAuth`（硬件 PAC）。RK3588S 的 Cortex-A76 / Cortex-A55 无 `FEAT_PAuth`，无法原生执行。
2. **构建与存储门槛**：【源码确认】`UniXNU` 的 `macos-27.3-26C5035r` 路线另需搭载 Xcode 26.6 与 macOS SDK 的 Mac 主机、`sudo` 权限以及 210 GiB Data 卷 seed，既超出当前无 `sudo` Ubuntu 工作站（100 GB 预算）条件，也超出板载 64 GB（实测用户区 `58.25 GiB`）eMMC 容量。
3. **结论**：在 LubanCat-4 V1 上应**正式排除“原生运行现代 `arm64e` macOS”作为工程目标**，集中精力攻克原生 XNU + `iPadOS 17.7.11`（`arm64`）启动链与驱动栈。

---

## 3. Cortex-A55 + Cortex-A76 混合异构架构对 XNU 的具体影响与对策

RK3588S 在同一 DynamIQ 共享单元（DSU，共享 3 MiB L3 Cache，行长 64 B）内集成 4 个乱序大核（Cortex-A76 `r4p0`，板上 `CPU4`–`CPU7`，`MPIDR Affinity1 = 4..7`）与 4 个顺序小核（Cortex-A55 `r2p0`，板上 `CPU0`–`CPU3`，`MPIDR Affinity1 = 0..3`）。对 XNU 移植有五项直接工程影响：

1. **逻辑核编号与引导核识别（`rk3588-boot-cpu-mpidr.patch`）**
   - 【源码确认】XNU 在 `BCM2837` 平台配置下把所有核心视作同构单簇（无法识别 Apple 私有的 P/E 簇寄存器），默认优先唤醒和分配编号靠前的空闲逻辑核。
   - 对策：`UniXNU-rk3588-common/dts/rk3588.dtsi` 与本板 [board/lubancat4/dts/lubancat4.dts](../board/lubancat4/dts/lubancat4.dts) 将 **4 个 Cortex-A76（`cpu@400..700`）排在 `/cpus` 前四项（逻辑 CPU 0–3）**，将 **4 个 Cortex-A55（`cpu@0..300`）排在后四项（逻辑 CPU 4–7）**；`rk3588-boot-cpu-mpidr.patch` 按当前启动核的真实 `MPIDR` 匹配引导核（因为固件通常在物理核 0 即 `cpu@0` A55 上启动），使调度器天然优先挑选大核。

2. **交互线程避开慢核调度（`rk3588-slow-cores.patch`）**
   - 【源码确认】XNU 原生非 Apple 调度器不知道逻辑核 4–7 比 0–3 慢得多，若渲染或 UI 交互线程落到 A55 上会导致明显掉帧。
   - 对策：启动参数传入 `sched-slowcpus=240`（`0b11110000`，即逻辑核 4–7，已在 [board/lubancat4/board.toml](../board/lubancat4/board.toml) 中预置）。当优先级 `>= sched-slowpri`（默认 37，覆盖 UI / user-initiated QoS）的线程就绪时，只要存在空闲大核或可抢占的低优先级大核，调度器就会避开 A55 小核。

3. **L1 指令缓存策略异构（A55 `VIPT` vs A76 `PIPT`）与用户态 `CTR_EL0` 访问**
   - 【实机验证】`CPU0`–`CPU3`（A55）`CTR_EL0 = 0x94448004`（`L1Ip = 2`，VIPT，32 KiB 4-way = 每路 8 KiB > 4 KiB 页大小，可能存在 VIPT 别名考量）；`CPU4`–`CPU7`（A76）`CTR_EL0 = 0x9444c004`（`L1Ip = 3`，PIPT）。两簇的 `IminLine`、`DminLine`、`CWG`、`ERG`、`DCZID` 均为 **64 B**，且均为 `IDC=1`（无需为 I/D 一致性额外刷 D-cache 到 PoU）、`DIC=0`（仍需执行 I-cache 失效）。
   - 对策：
     - `rk3588-sctlr-uct.patch` 在 XNU `SCTLR_EL1` 中开启 `UCT`，允许用户态（如 Mesa / PanVK）直接执行 `MRS CTR_EL0` 读取 64 B 行长而不触发 `SIGILL`；
     - 在 4 KiB 页模式下，XNU 的 I-cache 维护需要遵循全核广播失效（Inner Shareable `IC IALLUIS` / `IC IVAU`），避免在 A76 上修改代码后迁移到 A55 VIPT I-cache 命中陈旧指令；
     - `rk3588-wc-batch-flush.patch` 确保内存页转为 Write-Combine（如显示/视频缓冲）前清刷 64 B 脏行。

4. **PSCI 从核启动运行级别（`rk3588-smp-el2.patch`）**
   - 【实机验证】本板 PSCI `1.1`（SMC）使所有核心从 **EL2** 启动。
   - 对策：BSP 由 UEFI `UniXNUHelper.S` 降级到 EL1；7 个从核由 `PSCI CPU_ON` 跳入 XNU `reset_vector` 时仍处于 EL2，由 `rk3588-smp-el2.patch` 配置 `HCR_EL2`、`CNTHCTL_EL2`、`ICC_SRE_EL2` 后执行 `ERET` 降级到 EL1h，再开启 MMU。

5. **三组独立频域与功耗/温控（`Rk3588Dvfs`）**
   - 【实机验证】本板 Linux `cpufreq` 实测存在三个频域：`CPU0–3`（A55，最高 `1.800 GHz`）、`CPU4–5`（A76 big0，最高 `2.352 GHz`，`I2C0` `RK8602@0x42`）、`CPU6–7`（A76 big1，最高 `2.256 GHz`，`I2C0` `RK8603@0x43`）。
   - 对策：早期最小内核阶段保持 UEFI 设定的安全电压与频率即可启动；进入图形与高负载阶段后，结合 `rk3588-cpu-idle.patch` 与 `Rk3588Dvfs` 按簇管理调频调压。
