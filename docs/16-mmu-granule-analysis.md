# 16 RK3588S MMU 页粒度、地址宽度与 UniXNU 页表模式深度分析

本文专门分析 RK3588S（LubanCat-4 V1：4×Cortex-A55 `r2p0` + 4×Cortex-A76 `r4p0`）的 MMU 页粒度（4 KiB / 16 KiB / 64 KiB）、Stage 1 / Stage 2 转换能力、物理/虚拟地址宽度、Linux EL0 寄存器伪装现象，以及在 `UniXNU` 中选择 **4 KiB 页模式** 与 **16 KiB CPU + 4 KiB 外设混合页表模式** 的可行性。

---

## 1. `ID_AA64MMFR0_EL1` 编码规则辨析（禁止将 `0` 一律视为不支持）

依据 *Arm Architecture Reference Manual for A-profile architecture*（ARM DDI 0487，章节 `ID_AA64MMFR0_EL1`）与 Linux `v6.1` `arch/arm64/include/asm/sysreg.h:675-688`，**不同页粒度字段采用了截然相反的编码约定**：

| 字段 | 位域 | 符号性（Linux `cpufeature`） | **不支持**编码 | **支持**编码 | 编码设计原因 |
| --- | --- | --- | --- | --- | --- |
| **`TGran4`**（Stage 1 4 KiB） | `[31:28]` | **有符号**（`FTR_SIGNED`） | **`0b1111`（`0xf` / `-1`）** | **`0b0000`（`0x0`）**；`0b0001` 为支持 52-bit LPA2 | ARMv8.0 早期默认实现 4 KiB，故用 `0x0` 表示支持，负值 `0xf` 表示未实现 |
| **`TGran64`**（Stage 1 64 KiB） | `[27:24]` | **有符号**（`FTR_SIGNED`） | **`0b1111`（`0xf` / `-1`）** | **`0b0000`（`0x0`）** | 同上，`0x0` 表示**支持** 64 KiB，`0xf` 才是不支持 |
| **`TGran16`**（Stage 1 16 KiB） | `[23:20]` | **无符号**（`FTR_UNSIGNED`） | **`0b0000`（`0x0`）** | **`0b0001`（`0x1`）**；`0b0010` 为支持 52-bit LPA2 | ARMv8.0 中 16 KiB 为后增可选粒度，旧核该位为 `RES0`，故 `0x0` 表示不支持、`0x1` 表示支持 |
| **`TGran4_2`**（Stage 2 4 KiB） | `[43:40]` | 无符号（`FTR_EXACT`） | **`0b0001`（`0x1`）**（或 `0x0` 且 `TGran4==0xf`） | **`0b0000`（跟随 `TGran4`）** 或 **`0b0010`（显式支持）**、`0b0011`（LPA2） | ARMv8.0–8.4 核心未单独拆分 Stage 2 字段（硬件 `RES0` = `0x0`，含义为“Stage 2 支持度与 Stage 1 相同”）；因此必须用 `0x1` 显式表示 Stage 2 不支持 |
| **`TGran64_2`**（Stage 2 64 KiB） | `[39:36]` | 无符号（`FTR_EXACT`） | **`0b0001`（`0x1`）**（或 `0x0` 且 `TGran64==0xf`） | **`0b0000`（跟随 `TGran64`）** 或 **`0b0010`（显式支持）** | 同上 |
| **`TGran16_2`**（Stage 2 16 KiB） | `[35:32]` | 无符号（`FTR_EXACT`） | **`0b0001`（`0x1`）**（或 `0x0` 且 `TGran16==0x0`） | **`0b0000`（跟随 `TGran16`）** 或 **`0b0010`（显式支持）**、`0b0011`（LPA2） | 同上 |
| **`ASIDBits`** | `[7:4]` | 无符号 | — | `0b0000` = **8-bit ASID**；`0b0010`（`0x2`）= **16-bit ASID** | `0x0` 不是“无 ASID”，而是 8 位 ASID |
| **`PARange`**（物理地址宽度） | `[3:0]` | 无符号 | — | `0x0`=32b (4GB), `0x1`=36b (64GB), **`0x2`=40b (1TB)**, `0x3`=42b (4TB), `0x4`=44b (16TB), `0x5`=48b (256TB), `0x6`=52b (4PB) | `0x0` 代表 32-bit PA，绝非“0 位” |

---

## 2. 为何本板 Linux EL0 读到 `ID_AA64MMFR0_EL1 = 0x00000111ff000000`

【用户态验证】在 LubanCat-4 V1 上绑核（`CPU0`–`CPU7`）执行 EL0 `MRS ID_AA64MMFR0_EL1`，8 个核心全部返回：

```text
ID_AA64MMFR0_EL1 = 0x00000111ff000000
ID_AA64MMFR1_EL1 = 0x0000000000000000
ID_AA64MMFR2_EL1 = 0x0000000000000000
```

若按字面解码 `0x00000111ff000000`，会得出“4K/16K/64K 在 Stage 1 和 Stage 2 全部不支持、仅 32 位物理地址、仅 8 位 ASID”的荒谬结论（当前内核明明正运行在 4 KiB 页、65536 个 16-bit ASID、DRAM 映射至 `0x2_FFFF_FFFF` 即 > 32-bit PA 上）。

【源码确认】核查 Linux `v6.1` `arch/arm64/kernel/cpufeature.c:298-342` 可精确复现该数值的每一位：

```c
static const struct arm64_ftr_bits ftr_id_aa64mmfr0[] = {
    ARM64_FTR_BITS(FTR_VISIBLE, FTR_STRICT, FTR_LOWER_SAFE, ID_AA64MMFR0_EL1_ECV_SHIFT, 4, 0),
    ARM64_FTR_BITS(FTR_HIDDEN,  ..., ID_AA64MMFR0_EL1_TGRAN4_2_SHIFT,  4, 1),                      // bits [43:40] -> 0x1
    ARM64_FTR_BITS(FTR_HIDDEN,  ..., ID_AA64MMFR0_EL1_TGRAN64_2_SHIFT, 4, 1),                      // bits [39:36] -> 0x1
    ARM64_FTR_BITS(FTR_HIDDEN,  ..., ID_AA64MMFR0_EL1_TGRAN16_2_SHIFT, 4, 1),                      // bits [35:32] -> 0x1
    S_ARM64_FTR_BITS(FTR_HIDDEN,..., ID_AA64MMFR0_EL1_TGRAN4_SHIFT,    4, ID_AA64MMFR0_EL1_TGRAN4_NI),  // bits [31:28] -> 0xf
    S_ARM64_FTR_BITS(FTR_HIDDEN,..., ID_AA64MMFR0_EL1_TGRAN64_SHIFT,   4, ID_AA64MMFR0_EL1_TGRAN64_NI), // bits [27:24] -> 0xf
    ARM64_FTR_BITS(FTR_HIDDEN,  ..., ID_AA64MMFR0_EL1_TGRAN16_SHIFT,   4, ID_AA64MMFR0_EL1_TGRAN16_NI), // bits [23:20] -> 0x0
    // BigEndEL0, SNSMem, BigEnd, ASIDBits, PARange 均为 FTR_HIDDEN, safe_val = 0                    // bits [19:0]  -> 0x00000
};
```

所有 `FTR_HIDDEN` 字段由 `init_cpu_ftr_reg()` 填入 `safe_val`，拼接结果恰好就是 **`0x0000_0111_ff00_0000`**。同理，`MMFR1`（仅 `AFP [47:44]` 可见）和 `MMFR2`（仅 `AT [35:32]` 可见，ARMv8.2 为 0）在 EL0 下全部返回 `0x0`。**这证明 EL0 `MRS` 完全无法用于观测 `ID_AA64MMFR0/1/2_EL1` 的硬件页粒度与地址宽度。**

---

## 3. Cortex-A55 与 Cortex-A76 的真实 MMU 硬件能力

### 3.1 官方 TRM 寄存器规格与同系特权级交叉印证

- 【ARM 官方资料确认】
  - *Arm Cortex-A55 Core Technical Reference Manual*（Doc ID `100442`，`r2p0`，对应本板 `CPU0`–`CPU3` `MIDR=0x412fd050`）：`ID_AA64MMFR0_EL1` 固定硬件复位值为 **`0x0000000000101122`**。
  - *Arm Cortex-A76 Core Technical Reference Manual*（Doc ID `100798`，`r4p0`，对应本板 `CPU4`–`CPU7` `MIDR=0x414fd0b0`）：`ID_AA64MMFR0_EL1` 固定硬件复位值同样为 **`0x0000000000101122`**。
- 【特权级验证（参考设备 EVB10，同系 RK3588）】`third_party/UniXNU-evb10/evidence/boot-v1-20261030.txt:54` 在 `DarwinBoot` EL1 移交前直接读取硬件寄存器并输出：
  `ID_AA64MMFR0_EL1 0x101122`、`ID_AA64PFR0_EL1 0x11112222`（注：此条为 EVB10 参考板记录，本板 LubanCat-4 V1 的 EL1/EL2 原始读数待后续运行扩充后的 `CatintoshProbe.efi` 做最终核对）。

### 3.2 `0x0000000000101122` 逐字段解码与 `MMFR1` / `MMFR2` 能力汇总

| 寄存器 / 字段 | A55 (`r2p0`) 硬件值 | A76 (`r4p0`) 硬件值 | 硬件含义确认 | 本板佐证 |
| --- | --- | --- | --- | --- |
| `MMFR0.PARange [3:0]` | `0x2` | `0x2` | **40-bit 物理地址宽度（1 TiB）** | 【实机验证】运行设备树 DRAM 段达 `0x2_FFFF_FFFF`（需 >= 34-bit PA）；注意 Linux 编译项 `CONFIG_ARM64_PA_BITS=48` 是内核页表最大支持上限，实际运行时受 `PARange=40-bit` 约束 |
| `MMFR0.ASIDBits [7:4]` | `0x2` | `0x2` | **16-bit ASID（65,536 个地址空间 ID）** | 【实机验证】`dmesg: ASID allocator initialised with 65536 entries` |
| `MMFR0.BigEnd [11:8]` | `0x1` | `0x1` | 支持混合字节序 | — |
| `MMFR0.SNSMem [15:12]` | `0x1` | `0x1` | 支持 Secure / Non-secure 内存区分 | — |
| `MMFR0.BigEndEL0 [19:16]` | `0x0` | `0x0` | 无独立 EL0 混合字节序 | — |
| **`MMFR0.TGran16 [23:20]`** | **`0x1`** | **`0x1`** | **Stage 1 原生支持 16 KiB 页粒度** | 【ARM 官方资料确认】A55 与 A76 均支持 |
| **`MMFR0.TGran64 [27:24]`** | **`0x0`** | **`0x0`** | **Stage 1 原生支持 64 KiB 页粒度** | 【ARM 官方资料确认】A55 与 A76 均支持 |
| **`MMFR0.TGran4 [31:28]`** | **`0x0`** | **`0x0`** | **Stage 1 原生支持 4 KiB 页粒度** | 【实机验证】本板 Linux `6.1.118` 当前正在 8 核上运行 4 KiB 页 |
| **`MMFR0.TGran16_2 [35:32]`** | **`0x0`** | **`0x0`** | **Stage 2 支持 16 KiB 页粒度**（`0x0` = 跟随 `TGran16=0x1`） | 【ARM 官方资料确认】+ 【实机验证】KVM EL2 已在板上正常初始化 |
| **`MMFR0.TGran64_2 [39:36]`** | **`0x0`** | **`0x0`** | **Stage 2 支持 64 KiB 页粒度**（`0x0` = 跟随 `TGran64=0x0`） | 【ARM 官方资料确认】 |
| **`MMFR0.TGran4_2 [43:40]`** | **`0x0`** | **`0x0`** | **Stage 2 支持 4 KiB 页粒度**（`0x0` = 跟随 `TGran4=0x0`） | 【实机验证】本板 4 KiB 内核成功初始化 KVM Stage 2 |
| `MMFR1.HAFDBS [3:0]` | 支持 AF/DBM | 支持 AF/DBM | 硬件访问位与脏状态更新 | `CONFIG_ARM64_HW_AFDBM=y` |
| `MMFR1.VMIDBits [7:4]` | `0x2` (16-bit) / `0x0` (8-bit) | `0x2` (16-bit) | 虚拟机 ID 位宽（Linux `verify_hyp_capabilities` 校验无冲突） | 【实机验证】`kvm [1]: VHE mode initialized successfully` |
| `MMFR1.VH [11:8]` | `0x1` | `0x1` | **支持 VHE** | 【实机验证】`dmesg: Virtualization Host Extensions` |
| `MMFR1.PAN [23:20]` | 支持（含 `AT S1E1*`） | 支持（含 `AT S1E1*`） | **支持 PAN** | 【实机验证】`dmesg: Privileged Access Never` |
| **`MMFR2.VARange [19:16]`** | **`0x0`** | **`0x0`** | **48-bit 虚拟地址宽度**（每 TTBR 最高 256 TiB；不支持 ARMv8.2 可选 52-bit LVA） | 与 `CONFIG_ARM64_VA_BITS=48` 对齐 |
| `MMFR2.UAO [7:4]` | `0x1` | `0x1` | **支持 UAO** | 【ARM 官方资料确认】 |
| `MMFR2.CnP [3:0]` | `0x1` | `0x1` | **支持 CnP** | 【实机验证】`dmesg: Common not Private translations` |

---

## 4. UniXNU 中 4 KiB 与 16 KiB 页表模式的工程评估

依据 `third_party/UniXNU/docs/zh/porting/page-tables.md`、`docs/zh/xnu/four-k-page-tables.md` 及 `UniXNU-orangepi5` / `UniXNU-evb10` 源码对比：

### 4.1 硬件结论：4 KiB 与 16 KiB 在 RK3588S CPU MMU 上均具备硬件基础

- **不存在“Cortex-A55 或 Cortex-A76 不支持 16 KiB 页”的硬件限制**：两类核心的 `ID_AA64MMFR0_EL1.TGran16` 均为 `0x1`，且 XNU 直接在裸机 EL1 运行（`UniXNUHelper.S` 置 `HCR_EL2 = 1 << 31`，无 Hypervisor Stage 2 限制 `TCR_EL1.TG0/TG1`）。
- 64 KiB 页虽为硬件支持，但 XNU 源码（`osfmk/arm64/sptm/pmap/pmap_data.h:997-1003`）仅实现 `ARM_PGSHIFT == 14`（16 KiB）或 `ARM_PGSHIFT == 12`（4 KiB），否则直接 `#error Unsupported ARM_PGSHIFT`。

### 4.2 软件与生态结论：当前 RK3588S 移植应继续锁定 **4 KiB 页模式** 为主线

尽管 CPU 硬件支持 16 KiB 页，当前阶段 **4 KiB 模式（`CONFIG_XNU_ARM64_16K_PAGES=n`、`CONFIG_XNU_NATIVE_CS_HASH_CACHE=y`）仍是 LubanCat-4 V1 的首选且已打通基线**，原因如下：

1. **上游 Profile 与参考板现状**：
   - 【源码确认】`UniXNU/profiles/arch/arm64/profile.toml` 声明 `[arch] page_size = 4096`；
   - 【源码确认】同为 RK3588S 的 `UniXNU-orangepi5` 与同系 RK3588 的 `UniXNU-evb10` 全部运行在 **4 KiB 页模式**（`CONFIG_XNU_NATIVE_CS_HASH_CACHE=y`），并已在该模式下跑通 `ipados-17.7.11-21H461` 的 `launchd`、`Rk3588Emmc`、`Rk3588Nvme`、`GopFramebuffer` 与 `Mali` / `MaliMetal`。
2. **代码签名转换已在 4 KiB 下闭环**：
   - 【源码确认】`native-4k-signature-hash-cache` 补丁在内核验证原始 16 KiB `CodeDirectory` 块后自动派生只读 4 KiB 页哈希缓存，解决了 Apple 16 KiB 签名二进制在 4 KiB 内核上的运行问题。
3. **外设 IOMMU / DMA 与驱动假设风险**：
   - `sheng`（SM8550）之所以使用 `16 KiB CPU + 4 KiB GPU` 混合页表，是因为其配套的是高通 `ArmSmmu4K` 栈；
   - 而 RK3588 系的 `Rk3588Emmc`（32-bit ADMA2 描述符）、`Mali`（Rockchip MMU / Mali CSF 页表按 4 KiB 页管理）及 `UniXNU-rk3588-common` 补丁集（如 `rk3588-wc-batch-flush.patch`）均只在 `PAGE_SIZE = 4096` 下经过社区实机验证。若贸然在 LubanCat-4 V1 首次点亮时改开 `CONFIG_XNU_ARM64_16K_PAGES=y`，任何驱动中将 `PAGE_SIZE` 当作 4 KiB 硬件 DMA 页的代码都会引发隐蔽的内存越界或 IOMMU 故障。

### 4.3 后续实验建议

1. **第一优先级（Bring-up 主线）**：保持 `board/lubancat4/` 使用 `4096` 页大小（`CONFIG_XNU_NATIVE_CS_HASH_CACHE=y`），与 `UniXNU-rk3588-common`、`UniXNU-orangepi5`、`UniXNU-evb10` 严格对齐。
2. **第二优先级（特权级确认与后期专题）**：在首次外部介质 UEFI 启动时运行扩充版 `CatintoshProbe.efi`，在 LubanCat-4 V1 实机上取回 EL1 `ID_AA64MMFR0_EL1 == 0x00101122` 的本板特权级证据；待 4 KiB 模式下 UART、SMP、eMMC 只读挂载全部稳定后，再单独评估 `16 KiB CPU` 编译模式的驱动兼容性与 TLB 收益。
