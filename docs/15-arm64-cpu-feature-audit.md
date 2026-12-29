# 15 RK3588S（LubanCat-4 V1）ARM64 CPU 特性与特权级检测审计

本文针对目标开发板 **Embedfire LubanCat-4 V1**（SoC：Rockchip RK3588S，4×Cortex-A55 + 4×Cortex-A76，运行 Ubuntu 24.04.4 LTS / Linux `6.1.118`），结合 **ARM 官方技术参考手册（TRM）**、**Linux `v6.1` 内核源码**、**板上只读系统接口实测** 以及 **特权级 UEFI 探针设计**，系统核查指针认证（PAC）、分支目标标识（BTI）、MMU 页粒度及其他关键架构特性。

> **证据边界声明**：严禁将 Linux EL0 用户态 `MRS` 读取值直接等同于 EL1/EL2 原始硬件寄存器值。所有结论严格区分 `【实机验证】`、`【用户态验证】`、`【特权级验证】`、`【源码确认】`、`【ARM 官方资料确认】`、`【技术推测】`、`【尚未确认】`，并明确区分参考板（EVB10 / Orange Pi 5）与本板（LubanCat-4 V1）。

---

## 1. 核心身份与微架构修订版确认

通过普通用户只读读取 `/sys/devices/system/cpu/cpu*/regs/identification/{midr_el1,revidr_el1}`、`/proc/cpuinfo` 及绑核 EL0 `MRS MIDR_EL1`（本地归档 `output/cpuid-full-20261229-094001/cpuid-full.txt`）：

| 逻辑核心 | `MIDR_EL1` | `Implementer` | `Variant` | `PartNum` | `Revision` | 对应微架构与修订版 | `REVIDR_EL1` (sysfs) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `CPU0`–`CPU3` | `0x00000000412fd050` | `0x41` (Arm) | `0x2` | `0xd05` | `0x0` | **Arm Cortex-A55 `r2p0`**（ARMv8.2-A） | `0x0` |
| `CPU4`–`CPU7` | `0x00000000414fd0b0` | `0x41` (Arm) | `0x4` | `0xd0b` | `0x0` | **Arm Cortex-A76 `r4p0`**（ARMv8.2-A） | `0x0` |

- 【源码确认】Linux `v6.1` `arch/arm64/kernel/cpuinfo.c:289-336` 中的 `midr_el1` 与 `revidr_el1` sysfs 节点直接打印内核在每个核心上线时（EL2/EL1）调用 `read_cpuid_id()` / `read_cpuid(REVIDR_EL1)` 保存在 `per_cpu(cpu_data, cpu)` 中的原始值，不经 `arm64_ftr_regs` 脱敏。
- 【源码确认】Linux `v6.1` `arch/arm64/kernel/cpufeature.c:3385-3400` 的 `emulate_id_reg()` 对 EL0 `MRS MIDR_EL1` 直接返回当前所在核心的 `read_cpuid_id()`（单核真实值），而对 `MPIDR_EL1` 返回 `SYS_MPIDR_SAFE_VAL`，对 `REVIDR_EL1` 固定返回 `0`。

---

## 2. Linux `6.1.118` EL0 `MRS` 陷入模拟与过滤机制源码分析

核查对象：Linux `v6.1` `arch/arm64/kernel/cpufeature.c`、`cpuinfo.c`、`arch/arm64/include/asm/cpufeature.h`、`sysreg.h`、`uapi/asm/hwcap.h`，以及板上 `/proc/config.gz`。

### 2.1 EL0 执行 `MRS` 的两条路径

1. **硬件陷入与内核模拟路径（`ID_AA64*` 等标识寄存器）**：
   - 【源码确认】ARM64 架构默认在 EL0 禁止直接读取 `ID_AA64*_EL1`。Linux 通过 `cpufeature.c:3451-3465` 注册 `mrs_hook`（匹配掩码 `0xffff0000`、指令值 `0xd5380000`、`PSR_MODE_EL0t`），将未定义指令异常路由至 `emulate_mrs()` -> `do_emulate_mrs()` -> `emulate_sys_reg()`。
   - `is_emulated()`（`cpufeature.c:3370-3377`）仅放行 `Op0 == 3, Op1 == 0, CRn == 0` 且 `CRm == 0` 或 `CRm ∈ [2, 7]` 的编码。
   - 对 `CRm ∈ [2, 7]` 的特性寄存器，内核**不会读取当前 CPU 的物理寄存器**，而是返回全局统一的 `arm64_ftr_reg_user_value(regp)`（`cpufeature.h:569-572`）：
     ```c
     return (reg->user_val | (reg->sys_val & reg->user_mask));
     ```
     其中：
     - `reg->sys_val`：所有在线 CPU 经过 `FTR_LOWER_SAFE` / `FTR_HIGHER_SAFE` / `FTR_EXACT` 归约后的**全系统安全交集值**；
     - `reg->user_mask`：仅对 `FTR_VISIBLE`（或满足编译宏的 `FTR_VISIBLE_IF_IS_ENABLED`）字段置全 `1`；
     - `reg->user_val`：对所有 **`FTR_HIDDEN`** 字段填入静态定义的“不支持安全默认值” `ftrp->safe_val`（`cpufeature.c:919-925`）。

2. **另有访问控制的寄存器（`CTR_EL0`、`DCZID_EL0`、`CNTFRQ_EL0`）**
   - 【源码确认】`Op1 == 3` 只排除了前述通用 MRS 钩子。Linux 可清除 `SCTLR_EL1.UCT`，让 `ctr_read_handler` 返回系统可见的有效 CTR。字段按核有差异也不能证明整条读数来自直通。
   - 【实机验证】Linux EL0 绑核读到 A55 `0x94448004`、A76 `0x9444c004`。UEFI 在 A55 引导核 EL1 读到 `0x84448004`。两次 A55 读数差在 IDC。有效值模拟和待验证的 CLIDR 条件见 [docs/28](28-native-handoff-review.md)。

### 2.2 字段可见性分类与本板实测对照

板上 `/proc/config.gz` 实测已开启：`CONFIG_ARM64_PTR_AUTH=y`、`CONFIG_ARM64_PTR_AUTH_KERNEL=y`、`CONFIG_ARM64_BTI=y`、`CONFIG_ARM64_SVE=y`、`CONFIG_ARM64_MTE=y`、`CONFIG_ARM64_PAN=y`、`CONFIG_ARM64_LSE_ATOMICS=y`。

| 分类 | 代表寄存器字段 | EL0 返回规则 | 本板 EL0 实测值 | 能否据 EL0 下结论 |
| --- | --- | --- | --- | --- |
| 单核标识 | `MIDR_EL1` | 当前核物理值 | A55 `0x412fd050`，A76 `0x414fd0b0` | 可与 sysfs 交叉验证 |
| 缓存特征 | `CTR_EL0` | 取决于 UCT 和内核模拟 | A55 `0x94448004`，A76 `0x9444c004` | 不能据此判定硬件原始 IDC |
| 系统交集可见（`FTR_VISIBLE` / 已启用的 `FTR_VISIBLE_IF_IS_ENABLED`） | `ISAR0.{AES,SHA*,CRC32,Atomic,RDM,DP}`、`ISAR1.{DPB,LRCPC,APA,API,GPA,GPI}`、`ISAR2.{APA3,GPA3}`、`PFR0.{FP,AdvSIMD,SVE,DIT}`、`PFR1.{BT,SSBS,MTE}` | 全核归约后的 `sys_val` | `ISAR0=0x100010211120`、`ISAR1=0x100001`、`ISAR2=0x0`、`PFR0=0x110011`、`PFR1=0x0` | 结合 `FTR_STRICT` 与 `tainted` 评估跨核差异（见 2.3） |
| 内核强制隐藏（`FTR_HIDDEN`） | **`MMFR0` 除 `ECV` 外全部字段**（`TGran*`、`TGran*_2`、`PARange`、`ASIDBits`）、**`MMFR1` 除 `AFP` 外全部字段**（`PAN`、`VH`、`HAFDBS`）、**`MMFR2` 除 `AT` 外全部字段**（`UAO`、`CnP`、`VARange`）、`PFR0.{EL0..EL3,GIC,RAS}` | 固定返回 `ftrp->safe_val` | `MMFR0=0x00000111ff000000`、`MMFR1=0x0`、`MMFR2=0x0` | **绝对不能**据此判断硬件不支持；EL0 看到的是内核伪装的“不支持”编码 |

### 2.3 `FTR_STRICT` 与 `TAINT_CPU_OUT_OF_SPEC` 能提供的证据

- 【源码确认】Linux v6.1.118 在 `arch/arm64/kernel/cpufeature.c` 检出受严格掩码约束的差异时会报告 `SANITY CHECK` 并设置 `TAINT_CPU_OUT_OF_SPEC`。按 [include/linux/panic.h](https://github.com/gregkh/linux/blob/v6.1.118/include/linux/panic.h)，这是 bit 2（掩码 `0x4`），bit 18 是 `TAINT_TEST`。
- 【源码确认】`APA`、`API`、`APA3`、`GPA`、`GPI`、`GPA3`、`BT`、`SVE`、`MTE`、`Atomic`、`PAN`、`VH`、`UAO`、`CnP` 全部定义为 **`FTR_STRICT`**（`cpufeature.c:180-375`）。
- 【实机验证】本板 `dmesg`（`dmesg_restrict=0`，普通用户完整可读）全文 **0 条 `SANITY CHECK` 告警**；`/proc/sys/kernel/tainted` 实测值为 `4096`（仅 `1 << 12 = TAINT_OOT_MODULE`，对应树外 USB 无线网卡驱动 `aic8800_fdrv`），**`TAINT_CPU_OUT_OF_SPEC` 位为 `0`**。
- 【技术推测】`4096 & 0x4 = 0`。未发现 Linux 报告这些严格字段有大小核差异，支持两簇均无 PAC/BTI 的判断。厂商内核与上游的差异未逐项核对，尚不能用这一结果代替 A76 的特权级采样。

### 2.4 `root` 权限在现有标准 Linux 接口下能否拿到原始 `ID_AA64*`

- 【源码确认】核查 `arch/arm64/kernel/cpuinfo.c:285-336`：`cpuregs_id_attrs[]` **仅导出 `midr_el1` 和 `revidr_el1`**（支持 SME 时附加 `smidr_el1`）。Linux `6.1` 在 `/sys`、`/proc` 及 `debugfs` 中**不存在**导出 `per_cpu(cpu_data, cpu).reg_id_aa64*` 的标准只读文件。
- 【实机验证】本板 `dmesg_restrict=0`、`/proc/config.gz` 全局可读；仅 `/sys/firmware/fdt`（已由 `/sys/firmware/devicetree/base` 等价重建）、`/sys/kernel/debug` 和 `/dev/mem` 需要 `root`。
- **结论**：无需向用户申请执行 `root` 只读命令；在不加载内核模块、不直读 `/dev/mem` 的安全红线下，`root` 无法比普通用户多拿到任何原始 `ID_AA64*` 寄存器值。

---

## 3. 逐项硬件特性深度核查

### 3.1 指针认证（`FEAT_PAuth`：`PACA` / `PACG`）与分支目标标识（`FEAT_BTI`）

- 【ARM 官方资料确认】
  - *Arm Cortex-A55 Core Technical Reference Manual*（Doc ID `100442`，`r2p0`）：Cortex-A55 实现 **Armv8.2-A**（外加可选 RAS、DotProd、`LDAPR`/`LRCPC`），**未实现** Armv8.3-A `FEAT_PAuth`（`ID_AA64ISAR1_EL1.{APA,API,GPA,GPI} = 0`，无 `ID_AA64ISAR2_EL1` PAC3，无 `AP*Key` 寄存器），亦**未实现** Armv8.5-A `FEAT_BTI`（`ID_AA64PFR1_EL1.BT = 0`）。
  - *Arm Cortex-A76 Core Technical Reference Manual*（Doc ID `100798`，`r4p0`）：Cortex-A76 实现 **Armv8.2-A** 及部分 Armv8.3-A 指令（仅 `LDAPR` / `FEAT_LRCPC`，无 `FEAT_PAuth`）与 `SSBS`，**未实现** `FEAT_PAuth`（`APA=API=GPA=GPI=0`）和 `FEAT_BTI`（`BT=0`）。
- 【用户态验证 / 实机验证】
  - `AT_HWCAP = 0x119fff`（`HWCAP_PACA = 0`、`HWCAP_PACG = 0`），`AT_HWCAP2 = 0x0`（`HWCAP2_BTI = 0`）。
  - 8 核绑核 EL0 `MRS`：`APA=API=GPA=GPI=APA3=GPA3=BT=0`；结合 `/proc/config.gz` 已开 `CONFIG_ARM64_PTR_AUTH=y`、`CONFIG_ARM64_BTI=y` 且 `TAINT_CPU_OUT_OF_SPEC = 0`，确认 8 核均无 PAC 与 BTI。
- 【实机验证】A55 引导核 EL1 的 `ID_AA64ISAR1_EL1=0x100001`、`ID_AA64PFR1_EL1=0x10` 见 [docs/27](27-first-real-uefi-and-probe.md)。其余核特权级原值尚未采集。

### 3.2 MMU 页粒度与地址宽度（摘要，详析见 `docs/16`）

- 【ARM 官方资料确认】Cortex-A55 TRM（`100442`）与 Cortex-A76 TRM（`100798`）均给出 `ID_AA64MMFR0_EL1 = 0x0000000000101122`：
  - **Stage 1 与 Stage 2 均原生支持 4 KiB（`TGran4=0x0`）、16 KiB（`TGran16=0x1`）、64 KiB（`TGran64=0x0`）三种页粒度**（`TGran*_2 = 0x0` 表示与 Stage 1 支持一致）；
  - 物理地址宽度 **`PARange = 0x2`（40-bit，1 TiB）**；虚拟地址宽度 **`VARange = 0x0`（48-bit）**；**16-bit ASID**（`ASIDBits = 0x2`，板上 `dmesg` 实测 `ASID allocator initialised with 65536 entries`）。
- 【特权级验证（参考设备 EVB10）】`UniXNU-evb10/evidence/boot-v1-20261030.txt:54` 在 RK3588 EL1 实测打印 `ID_AA64MMFR0_EL1 0x101122`（仅作同系 SoC 佐证，不替代本板特权级实测）。

### 3.3 其他关键 ARM64 架构特性与 XNU 影响

| 特性 | 架构寄存器字段 | A55 (`r2p0`) & A76 (`r4p0`) 确认状态 | 本板实机证据 | 对 XNU / UniXNU 移植的实际影响 |
| --- | --- | --- | --- | --- |
| **LSE Atomics** (`FEAT_LSE`) | `ID_AA64ISAR0_EL1.Atomic [23:20] = 0b0010` | 【ARM 官方资料确认】两簇均支持 | 【实机验证】`dmesg: LSE atomic instructions`；`HWCAP_ATOMICS=1`；EL0 `ISAR0.Atomic=2` | 兼容 ARMv8.1+ 原子指令（`CAS`/`LDADD`/`SWP`），用户态库与 kext 若含 LSE 指令可直接硬件执行，不会触发 `SIGILL` |
| **PAN** (`FEAT_PAN`) | `ID_AA64MMFR1_EL1.PAN [23:20]`（支持 `PAN` + `AT S1E1RP/WP`） | 【ARM 官方资料确认】两簇均支持（EL0 因 `FTR_HIDDEN` 读到 `0`） | 【实机验证】`dmesg: Privileged Access Never` | **直接启用**：`UniXNU` `common.config` 默认 `CONFIG_XNU_NATIVE_PAN=y`（`native-arm-pan.patch` 定义 `__ARM_PAN_AVAILABLE__=1`），保护内核免受非法用户指针直访 |
| **UAO** (`FEAT_UAO`) | `ID_AA64MMFR2_EL1.UAO [7:4] = 0b0001` | 【ARM 官方资料确认】ARMv8.2-A 必选，两簇均支持（EL0 因 `FTR_HIDDEN` 读到 `0`） | 【源码确认】Linux 6.1 已移除独立 UAO 特性打印，无 `FTR_STRICT` 冲突 | **无阻碍/不使用**：XNU 通过 `PAN` 开关管理 `copyio`，不依赖 `PSTATE.UAO` |
| **VHE** (`FEAT_VHE`) | `ID_AA64MMFR1_EL1.VH [11:8] = 0b0001` | 【ARM 官方资料确认】两簇均支持（EL0 因 `FTR_HIDDEN` 读到 `0`） | 【实机验证】`dmesg: Virtualization Host Extensions` 及 `kvm [1]: VHE mode initialized successfully` | **需主动绕开**：本板全部 CPU 从 EL2 启动，但 XNU 只在非 VHE 的 **EL1** 运行；`UniXNUHelper.S`（BSP）与 `rk3588-smp-el2.patch`（AP）在进入 XNU 前清零 `HCR_EL2.E2H`（仅留 `RW=1`）并 `ERET` 降级到 EL1h |
| **SVE** (`FEAT_SVE`) | `ID_AA64PFR0_EL1.SVE [35:32] = 0b0000` | 【ARM 官方资料确认】两簇均**不支持** | 【用户态验证】`CONFIG_ARM64_SVE=y` 下 `HWCAP_SVE=0`、`PFR0.SVE=0` | **无影响**：Apple ARM64 ABI 与 XNU 上下文切换不使用 SVE |
| **MTE** (`FEAT_MTE`) | `ID_AA64PFR1_EL1.MTE [11:8] = 0b0000` | 【ARM 官方资料确认】两簇均**不支持** | 【用户态验证】`CONFIG_ARM64_MTE=y` 下 `HWCAP2_MTE=0`、`PFR1.MTE=0` | **无影响**：`ipados-17.7.11-21H461` 及 `UniXNU` 不依赖硬件 MTE |
| **ARM Generic Timer** | `CNTFRQ_EL0` / `CNTP_*_EL0` / `CNTV_*_EL0` | 【ARM 官方资料确认】两簇均实现 | 【实机验证】`dmesg: arch_timer: cp15 timer(s) running at 24.00MHz (phys)`；EL0 `CNTFRQ_EL0 = 0x016e3600` | **核心依赖**：`CONFIG_XNU_NATIVE_ARCH_TIMER=y` 与 `ArmCpu` 直接使用 24 MHz 架构定时器；EL2→EL1 降级时必须设置 `CNTHCTL_EL2 |= 3` 且 `CNTVOFF_EL2 = 0` |
| **Cache Line Size 与层级** | `CTR_EL0` / `DCZID_EL0` | 【ARM 官方资料确认】两簇行长均为 **64 B**；A55 为 VIPT L1I，A76 为 PIPT L1I | 【实机验证】sysfs 与 `CTR_EL0`：A55 L1 32K/L2 128K `0x94448004`（VIPT）；A76 L1 64K/L2 512K `0x9444c004`（PIPT）；共享 L3 3 MiB；`DCZID_EL0=0x4`（64 B）；`IDC=1, DIC=0` | **直接影响两处补丁**：① `rk3588-sctlr-uct.patch` 开启 `SCTLR_EL1.UCT` 供用户态（Mesa/PanVK）读 `CTR_EL0`；② `rk3588-wc-batch-flush.patch` 在页属性切为 Write-Combine 前刷掉 64 B 脏缓存行；此外 `DIC=0` 要求 JIT/dyld 代码写入后仍须执行 `IC IVAU` |
| **GIC System Register Interface** | `ID_AA64PFR0_EL1.GIC [27:24] = 0b0001`（`ICC_*_EL1`） | 【ARM 官方资料确认】两簇均支持 GICv3 系统寄存器接口 | 【实机验证】`dmesg: GIC system register CPU interface`；GICv3 `480 SPIs, 16 PPIs`，GICD `0xFE600000`，GICR `0xFE680000..0xFE760000` | **核心依赖**：EL2 降级时必须置 `ICC_SRE_EL2 = 0x9`（`SRE | Enable`），否则 EL1 `ArmCpu` 访问 `ICC_*_EL1` 会陷入 EL2；另需注意 RK3588 SGI 路由需配合 `ArmCpu` 补丁 |
| **LRCPC** (`FEAT_LRCPC`) | `ID_AA64ISAR1_EL1.LRCPC [23:20] = 0b0001` | 【ARM 官方资料确认】两簇均支持 `LDAPR` | 【实机验证】`dmesg: RCpc load-acquire (LDAPR)`；`HWCAP_LRCPC=1` | 满足 ARMv8.2/8.3 弱序获取指令需求，注意未实现 `LRCPC2`（`LDAPUR`/`STLUR` 偏移寻址，`ILRCPC=0`） |
| **CnP** (`FEAT_TTCNP`) | `ID_AA64MMFR2_EL1.CnP [3:0] = 0b0001` | 【ARM 官方资料确认】两簇均支持 | 【实机验证】`dmesg: Common not Private translations` | XNU 当前不置位 TTBR `CnP`，硬件存在不影响兼容性 |

---

## 4. 特权级（EL1 / EL2）原始寄存器检测方案评估与实现

针对“不在 Linux EL0 过滤层下，直接读取 EL1/EL2 原始硬件寄存器”的工程需求，评估四种正规方案：

| 方案 | 运行级别 | 覆盖核心 | 风险评估 | 当前状态 |
| --- | --- | --- | --- | --- |
| **A. UEFI 只读诊断应用（`src/uefi_probe.c` -> `CatintoshProbe.efi`）** | EL2（原版 UEFI）或 EL1（`UniXNULubanCat4` 降级后） | 默认仅引导核（BSP）；若结合 `EFI_MP_SERVICES_PROTOCOL` 或 PSCI 可扩至多核 | **低风险**（通过外部介质链式启动，不写盘、不调 `ExitBootServices`、不写控制寄存器） | **【主机验证】已完成扩充并通过交叉编译校验** |
| **B. Linux 启动日志 + `cpufeature` 严格性不变量审计** | 内核启动期 EL2 原生读取 | 全部 8 核（`CPU0`–`CPU7`） | **零风险**（纯只读 `dmesg` + `/proc/sys/kernel/tainted`） | **【实机验证】已完成**，确认 `TAINT_CPU_OUT_OF_SPEC=0` |
| **C. 正规只读 Linux 内核诊断模块（`smp_call_function_single`）** | EL2（本板内核运行在 VHE EL2） | 全部 8 核原始 `MRS` | **中风险**：需匹配板上 `6.1.118` 内核构建树/Module.symvers，加载模块会修改运行态内核并触发 taint，违反当前“禁加载内核模块”约束 | 仅作备选，当前**不执行** |
| **D. `/dev/mem` 读取内核 `per_cpu(cpu_data)`** | EL0 `root` 直读物理内存 | 全部 8 核缓存副本 | **高风险且禁止**：受 `CONFIG_STRICT_DEVMEM` 与 `kptr_restrict=1` 限制，直读物理内存违反安全红线 | **严禁采用** |

### `src/uefi_probe.c` 扩充与交叉编译验证

已在 [src/uefi_probe.c](../src/uefi_probe.c) 中保持**纯只读、零文件访问、零寄存器写入、不调用 `ExitBootServices`** 的约束，扩充读取并串口打印：
- 核心与执行级：`CurrentEL`、`MPIDR_EL1`、`MIDR_EL1`、`REVIDR_EL1`
- 处理器与指令集特性：`ID_AA64PFR0_EL1`、`ID_AA64PFR1_EL1`、`ID_AA64ISAR0_EL1`、`ID_AA64ISAR1_EL1`、`ID_AA64ISAR2_EL1`（使用数值编码 `S3_0_C0_C6_2` 兼容旧汇编器）
- 内存模型与调试：`ID_AA64MMFR0_EL1`、`ID_AA64MMFR1_EL1`、`ID_AA64MMFR2_EL1`、`ID_AA64DFR0_EL1`
- 缓存、清零块与时钟包括 `CTR_EL0`、`DCZID_EL0`、`CNTFRQ_EL0`。首次实测后才添加 `CLIDR_EL1`，下列哈希对应旧探针。
- 当前控制状态：`SCTLR_EL1`、`TCR_EL1`，并**仅在 `CurrentEL == EL2` 时条件读取** `HCR_EL2`、`SCTLR_EL2`、`TCR_EL2`（避免在已降级至 EL1 的 `UniXNULubanCat4` 固件中触发同步异常）。

- 【主机验证】在远程工作站以 `-std=c11 -ffreestanding -Wall -Wextra -Werror -O2 -fshort-wchar -fno-stack-protector` 完成三项交叉编译格式校验：
  - `aarch64-linux-gnu-gcc` ELF 目标文件：`Machine: AArch64` 通过；
  - `clang + lld-link` UEFI 应用 `CatintoshProbe.efi`（`3,584` B，SHA-256 `bd6dbfa240299934f9b85ac1bfd4fcdcebfd0db2cdbd61e88375b8f0347b6625`）：PE32+（`0x20B`）/ ARM64（`0xAA64`）/ Subsystem `10`（`EFI_APPLICATION`）通过；
  - `clang --target=arm64-apple-darwin` Mach-O 目标文件：魔数 `0xfeedfacf` 通过。

---

## 5. LubanCat-4 V1（RK3588S）CPU 硬件能力总矩阵

| CPU 特性 | A55 (`r2p0`) | A76 (`r4p0`) | Linux 可用 | 原始硬件确认 | 对 XNU 的影响 |
| --- | --- | --- | --- | --- | --- |
| **PACA**（地址指针认证） | 不支持 | 不支持 | 否（`HWCAP_PACA=0`，EL0 `APA=API=APA3=0`）【用户态验证】 | **不支持**：【ARM 官方资料确认】（A55/A76 TRM）+ 【实机验证】（`CONFIG_ARM64_PTR_AUTH=y` 且 `TAINT_CPU_OUT_OF_SPEC=0`）；本板引导核 EL1 已验证，A76 原值待测 | **阻断原生 `arm64e`**（iPadOS 27 / macOS 27.3）；不影响 `arm64`（iPadOS 17.7.11） |
| **PACG**（通用指针认证） | 不支持 | 不支持 | 否（`HWCAP_PACG=0`，EL0 `GPA=GPI=GPA3=0`）【用户态验证】 | **不支持**：【ARM 官方资料确认】+ 【实机验证】（`TAINT_CPU_OUT_OF_SPEC=0`）；本板引导核 EL1 已验证，A76 原值待测 | 同上，无法生成/校验 `arm64e` 通用签名 |
| **BTI**（分支目标标识） | 不支持 | 不支持 | 否（`HWCAP2_BTI=0`，EL0 `PFR1.BT=0`）【用户态验证】 | **不支持**：【ARM 官方资料确认】（ARMv8.5 特性）+ 【实机验证】（`CONFIG_ARM64_BTI=y` 且无严格性冲突） | 无阻碍：XNU `arm64` 不要求 BTI（`BTI` 指令在 HINT 空间退化为 NOP） |
| **4KB 页**（Stage 1 & 2） | 支持 (`TGran4=0x0`, `TGran4_2=0x0`) | 支持 (`TGran4=0x0`, `TGran4_2=0x0`) | **是**（当前运行在 4096 B 页，`AT_PAGESZ=0x1000`）【实机验证】 | **支持**：【实机验证】（当前内核正在使用）+ 【ARM 官方资料确认】（`MMFR0=0x101122`） | **当前主线方案**：匹配 `UniXNU` `arm64` 4 KiB 模式（`CONFIG_XNU_NATIVE_CS_HASH_CACHE=y`） |
| **16KB 页**（Stage 1 & 2） | 支持 (`TGran16=0x1`, `TGran16_2=0x0`) | 支持 (`TGran16=0x1`, `TGran16_2=0x0`) | 当前内核未选用（编译为 `4K_PAGES`；EL0 `MMFR0` 被 `FTR_HIDDEN` 掩蔽为 `0`）【源码确认】 | **硬件支持**：【ARM 官方资料确认】（A55/A76 TRM `MMFR0=0x101122`）+ 同系参考板 EVB10 【特权级验证】；本板引导核 EL1 已验证，A76 原值待测 | **硬件具备 `16 KiB CPU + 4 KiB SMMU` 混合页表潜力**，但 `UniXNU-rk3588-common` 现有参考板均按 4 KiB 验证，切 16 KiB 需额外审计驱动 DMA 页假设 |
| **64KB 页**（Stage 1 & 2） | 支持 (`TGran64=0x0`, `TGran64_2=0x0`) | 支持 (`TGran64=0x0`, `TGran64_2=0x0`) | 当前内核未选用（EL0 被掩蔽为 `0xf`）【源码确认】 | **硬件支持**：【ARM 官方资料确认】（A55/A76 TRM `MMFR0=0x101122`）；本板引导核 EL1 已验证，A76 原值待测 | **不使用**：XNU 仅支持 `ARM_PGSHIFT` 12（4K）或 14（16K），不支持 64K |
| **PAN**（特权访问禁止） | 支持 | 支持 | **是**（内核态已启用，`dmesg: Privileged Access Never`）【实机验证】 | **支持**：【实机验证】（`dmesg`）+ 【ARM 官方资料确认】 | **正向支持**：`UniXNU` 默认开启 `CONFIG_XNU_NATIVE_PAN=y` |
| **UAO**（用户访问覆盖） | 支持 (`MMFR2.UAO=0x1`) | 支持 (`MMFR2.UAO=0x1`) | 内核具备（ARMv8.2 基础特性，EL0 `FTR_HIDDEN`）【源码确认】 | **支持**：【ARM 官方资料确认】（ARMv8.2-A 必选，A55/A76 TRM）；本板引导核 EL1 已验证，A76 原值待测 | 无影响：XNU 不使用 `PSTATE.UAO` |
| **VHE**（虚拟化宿主扩展） | 支持 (`MMFR1.VH=0x1`) | 支持 (`MMFR1.VH=0x1`) | **是**（`dmesg: Virtualization Host Extensions`，KVM VHE 已初始化）【实机验证】 | **支持**：【实机验证】（`dmesg`）+ 【ARM 官方资料确认】 | 固件与从核启动桩（`UniXNUHelper.S` / `rk3588-smp-el2.patch`）须显式关闭 `E2H` 并从 EL2 降级至 EL1 进入 XNU |
| **LSE**（大系统原子指令） | 支持 (`ISAR0.Atomic=0x2`) | 支持 (`ISAR0.Atomic=0x2`) | **是**（`dmesg: LSE atomic instructions`，`HWCAP_ATOMICS=1`）【实机验证】 | **支持**：【实机验证】（`dmesg` + 用户态 `ISAR0.Atomic=2`）+ 【ARM 官方资料确认】 | 正向兼容：内核、驱动与用户态执行 ARMv8.1 LSE 原子指令不会产生非法指令异常 |
