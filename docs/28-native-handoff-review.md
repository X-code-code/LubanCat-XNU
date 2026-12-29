# 28 · LubanCat-4 V1 首次 XNU 启动前复核

2026-12-29，基于 `df4bfea` 的实机记录和 `0d9b4ac` 的主机工具。原始日志、备份、内核和编译目录留在 Git 之外。

**结论**　【实机验证】板上已到 UniXNU 菜单和 UEFI Shell，旧探针在 A55 引导核 EL1 运行。【主机验证】两份原生内核均被锁定版 DarwinBoot 的 Mach-O 解析器接受。临时 ADT 通过其窗口解析，15 次内存图采样支持 2 GiB 低地址窗口。【尚未确认】没有执行真实内存分配、退出启动服务或进入 XNU。首次验收只要求 UART2 出现可归因于 XNU 的日志，单独的加载器交接提示不能作为成功证据。

## 1. 内存描述和内核窗口分开设定

【实机验证 / 主机验证】两种解析入口均直接读取 `logs/uart-uefi-*.log`，不预先提取片段。下表列出原文件 SHA-256 前 12 位。所有区间右端均不包含，低地址最大连续空闲段的起点均为 `0x40000000`。

| 采样阶段 | 日志摘要 | 块数 | 低地址连续段末端 | conventional 总量 |
|---|---|---:|---|---:|
| launcher 至菜单 | `4560517bb64b` | 8 | 依次为 `0xee716000`、`0xee6ff000`、`0xed756000`，之后为 `0xed62d000` | 7,850–7,867 MiB |
| 菜单 | `2dfafb36c140` | 2 | `0xed62d000` | 7,850 MiB |
| Shell | `806b45564cba` | 2 | `0xed1e0000` | 7,847 MiB |
| 探针 | `1eaab1ba47cf` | 3 | `0xed1e0000` | 7,847 MiB |

【源码确认】`UniXNU/scripts/unixnu/devicetree.py:290–361` 要求一个连续的 DRAM 描述，`payload.dram_size` 等于 DTS 中的长度。`osfmk/arm/arm_init.c:635–656` 将 `/chosen/dram-base` 和 `dram-size` 读入 `gDramBase/Size`，内核管理的窗口来自 boot_args。EVB10 配置的 DRAM 描述是 4 GiB，所管窗口是 2 GiB，两者有不同用途。

【技术推测】本板首次实验采用下列临时输入。正式 `board.toml` 继续保持 `example=true`、`dram_size="0x0"`、无 `[userdata]`。

| 输入 | 候选值 | 依据 |
|---|---|---|
| DTS 第一段 DRAM、`payload.dram_size` | 基址 `0x00200000`，长度 `0xefe00000`，末端 `0xf0000000` | [Linux 运行树](14-board-baseline.md) 与 [U-Boot](27-first-real-uefi-and-probe.md) 一致。包含保留页，不能据此直接分配 |
| `payload.adt.owned_memory_size` | `0x80000000`，即 2 GiB | 输出 `/chosen/darwinboot-memory-size`。不设置该属性时加载器默认 256 MiB |
| 排除表、floor、outside | 均省略 | 当前场景只尝试完整连续段。暂不交付高地址 4 GiB，也不使用 UEFI 表中未见的 `[0x2f0000000, 0x300000000)` |

【源码确认】`DarwinBoot` 版本 `e27fa7b` 的 `DarwinBootPkg/Driver/DarwinBoot.c:565–600,1160–1228` 在没有排除表时走 `AllocateWindow`。按固件顺序遍历 `EfiConventionalMemory`，合并相邻空闲段，尝试能容纳整窗的候选。内核基址为最低非空段虚拟地址。起点为段首向上取整到 32 MiB 后加上该基址的低 25 位。只有带排除表才走 `AllocateSpan`，后者可动态改变窗口大小。`WindowSize.h` 约束配置为 256 MiB 至 16 GiB、2 MiB 的整数倍。

【主机验证】`0xfffffff007004000 & 0x1ffffff = 0x1004000`。15/15 块的首个候选都是 **`[0x41004000, 0xc1004000)`**。最小样本在窗口之后还剩 `0x2c1dc000` 字节。整窗物理地址可由 32 位表示。此结论不覆盖实际 DMA 缓冲、控制器行为、加载期间新分配或 `AllocatePages` 失败后换址。若重新链接改变最低段地址，须重新计算。最终以 `DARWINBOOT: ARM64 ... pa=... owned=...`、最终内存图和内核输出交叉核验。

## 2. 最小启动与两个独立的初始化问题

1. 【源码确认】当前构建采用 `prelinked`。`UniXNU/scripts/build-xnu-4k-baseline.sh:180–205,867–868` 对 `prng_random.o` 单独取消源码提供者入口。无 IPSW、无 XnuPrelink 的实验应在独立树使用 `XNU_CRYPTO_BOOTSTRAP=source`、`XNU_SOURCE_CORECRYPTO14=1`、`XNU_NATIVE_AES=0`，同步审查 SoftwareAES 绑定和依赖 NativeAES 的存储选项。保留 `seal-source-crypto-kernel.py` 及完整 POST，在最终产物确认 `source_corecrypto14_bootstrap` 和真实提供者。原始完整链接保留作对照。
2. 【主机验证 / 当前受阻】`startup.o.json` 有 `XNU_NATIVE_TRUST_CACHE=1`，`startup.o` 引用 `_trust_cache_runtime_init` 和 `_load_static_trust_cache`。`osfmk/kern/startup.c:758–766` 和 `bsd/kern/kern_trustcache.c:452–479` 显示前者要求 Image4 及 AMFI 接口，校验 AMFI 的 TrustCache 版本。带符号内核的 `llvm-objdump-18 --disassemble-symbols=_trust_cache_runtime_init` 确认三个 panic 分支。对 1,010 个 Mach-O 对象及 [8 个链接归档](26-full-kernel-link.md) 用 `llvm-nm-18 -A -u` 检查，未见对 `_img4_interface_register`、`_amfi_interface_register` 的直接外部引用。排除了文本形式的 `genassym.o`。注册函数存在不代表已有调用，间接注册和真实启动次序仍需核实。不能承诺切换 source 即可过此处，也不能据此断言首次停点。保持原有校验，记录可达阶段和首个准确错误。
3. 【源码确认 / 主机验证】`scripts/unixnu/kernel.py:378–406` 在 `skip_prelink` 分支前读取合并配置中的 `[kernel.prelink]` 和实际内核路径。`schema_version=2` 下 `profiles.load` 按 arch、SoC、OS、device 递归合并。本板没有单列该节，实测完整继承 `21H461` 的预链接配置，无须补写。执行预链接时须显式指定已核验的本地 kernelcache，缺输入时停止，避免自动联网。详见[第 10 轮复核](35-r10-prelink-plan.md)。MockFS 归档只能说明符号已链接，RAM 根盘挂载和用户态执行另行验收。

### 加载器与 ADT 检查表

- 【源码确认】`DarwinBoot.c:73–85,132–206,1067–1164` 接受普通 ARM64 `MH_EXECUTE` 和同路径追加 `.adt` 的设备树。校验段边界、可执行入口、树结构。`/chosen/memory-map` 内的 `RAMDisk` 或 `PackedRAMDisk`、`TrustCache`、`GpuAddon`、`RootPolicies` 须与相应输入一一匹配，有载荷时需 16 字节零占位。本次裸内核结构测试不带这些附件。加载器在找不到 GOP 时允许全零视频，已有 GOP 的格式仍需检查。
- 【主机验证】用本板 DTS 及 `UniXNU@32f4071` 的 `devicetree.generate` 生成 12,844 B 临时 ADT。回读 `/chosen` 的 DRAM、256 B random-seed 长度、空 memory-map，核对 `/arm-io/ranges`、`uart16550`（`0xfeb50000`）、`intc`（GICD `0xfe600000`、GICR `0xfe680000`、步长 `0x20000`）、`/psci/method=smc` 和 8 个 24 MHz CPU 节点。未保存或分发 ADT。
- 【源码确认】ADT 先列 A76，首项 `state=running`。本板实测引导核是 A55，低位 affinity 为 0。保留 `rk3588-boot-cpu-mpidr`，`osfmk/arm64/machine_routines.c:972–1090` 优先匹配真实 MPIDR，`cpus=1` 会为启动核保留位置。不要同时用 `cpumask`。
- 【技术推测】第一轮独立参数用 `-v serial=3 debug=0x10014e -enable_kprintf_spam cpus=1 sheng-smp=0`。先确认 XNU 串口，再确认 GICv3 与计时器中断增长。之后移除 `cpus=1`，改为 `sheng-smp=1 armcpu-self-ipi=1 armcpu-mmio-sgi=0 sched-slowcpus=240`。核查 PSCI 返回值、从核 EL2→EL1、逐核 timer 与 SGI，避免仅凭 CPU 节点数判为八核上线。

【主机验证】上游 `Test/test-kernel-parser.py` 与 `Test/test-adt-window.py` 编译实际 C 解析器和 `PlaceImage`，两份 [完整链接产物](26-full-kernel-link.md) 和 ADT 均通过，含 29 个 ADT 拒绝用例。候选基址下的布局如下。

| 内核 | 非空段跨度 | boot_args | ADT | 总占用 |
|---|---|---|---|---|
| 精简版 | `0xe8c000` | `0x41e90000` | `0x41e94000` | `0xe94000` |
| 带符号版 | `0x1224000` | `0x42228000` | `0x4222c000` | `0x122c000` |

## 3. CTR_EL0 的 IDC 差异

【实机验证】旧探针在 A55 EL1 读到 `0x84448004`。Linux EL0 在 A55 读到 `0x94448004`，A76 读到 `0x9444c004`。本板 Linux 启动日志有 `Data cache clean to the PoU not required for I/D coherence`。

【源码确认】Linux v6.1.118 的 [cache.h](https://github.com/gregkh/linux/blob/v6.1.118/arch/arm64/include/asm/cache.h#L100-L109) 在原始 IDC 为 0 时检查 `CLIDR_EL1`。若 `LoC=0` 或 `LoUIS=LoUU=0`，则有效 IDC 置 1。[cpufeature.c](https://github.com/gregkh/linux/blob/v6.1.118/arch/arm64/kernel/cpufeature.c#L1530-L1554) 的 `cpu_emulate_effective_ctr` 在系统支持有效 IDC 而本核原值为 0 时清除 UCT，[traps.c](https://github.com/gregkh/linux/blob/v6.1.118/arch/arm64/kernel/traps.c#L586) 的 `ctr_read_handler` 返回用户可见值。

【技术推测】Linux 的有效值模拟最符合现有证据。当前没有证据说明 TCR 或特定勘误直接改写了 IDC。`rk3588-sctlr-uct.patch` 只放行读取，建议保留。`osfmk/arm64/caches_asm.s:72–77,264–269` 有 `ic ivau`、`dc cvau` 和屏障。生成或修改指令时保留数据清理、DSB、指令失效、DSB、ISB 及跨核同步，不能靠 Linux EL0 的 IDC 优化掉 XNU 的维护。各个 pmap/JIT 调用路径仍须独立验证。

【尚未确认】未实测 CLIDR、A76 原始 CTR 或厂商 Linux 实际陷入路径。新探针新增 `CLIDR_EL1`，主机模拟 EL1/EL2 分别 19/22 项，`CatintoshProbe.efi` 3,584 B，SHA-256 `3bbacec77f516e8c2ae8c4eeea586079a5cc94f8115fc32ca21c2d08e09b56a1`，未部署。旧固件的 18 项实测记录保持原样。

## 4. 版本、存储和显示

- 【技术推测】在本仓维护板级兼容清单，记录完整 commit、tree、补丁顺序及摘要、构建目标和归档摘要。保留 `manifests/upstream.tsv` 与 `check-profile.py` 对上游 gitlink 的校验。只在隔离副本应用板级覆盖，另做兼容构建校验。锁定候选见 [docs/26](26-full-kernel-link.md) 的完整 ID。已复核 ArmCpu 实验树 HEAD `93a5030`，ArmDTPlatform 用 `8491e98`，AppleKeyStoreState 的 `8c70daf` 尚需核对完整来源，实验目录无独立 Git 元数据，且未进本轮内核。
- 【源码确认】无 eMMC 版暂留 `LinkStubs.c` 的 weak 返回 0，保持根卷认证。长期用板级条件排除仅供该驱动的可选钩子，分别检查两套配置的链接和拒绝路径。不得用成功桩。无 sudo 构建还需固定工具路径、Make 变量、tcsh 和依赖恢复步骤，并从空 staging 复现。
- 【实机验证 / 源码确认】U-Boot 的 `fdtcontroladdr` 为空。此前的 `fdt_blob` 是当次重定位结果。自动脚本在缺失有效 FDT 时应停止，不硬编码旧地址。`UniXNUBootWdt` 日志显示每 5 秒喂狗至 ExitBootServices，窗口约 89 秒。`Rk3588Emmc/NativeEmmc.cpp:1614–1625` 才处理 `wdt-kick`，当前内核未链接该驱动，单加该参数不能接管看门狗。提前准备计时串口证据，设计独立的受限时长接管机制。
- 【技术推测】保留现有 launcher，后续先由 UEFI 从 FAT 读取独立载荷、尝试 RAM 根盘。此轮不启用 eMMC 持久化驱动、DSI0、GPU。UEFI 变量不持久化的告警不能证明整个固件无写入。FAT 文件包、头部 32 MiB、boot0、boot1 四份校验匹配，覆盖范围不含完整 Ubuntu 根分区。部署新文件、写盘或更改启动链均须另行确认并具备对应的备份和恢复方案。

## 5. 复现

Windows 本地主线执行以下只读回放。原始串口日志保留在本机。

```powershell
Get-ChildItem logs/uart-uefi-*.log | Where-Object Name -Match 'launch|menu|shell-probe|probe-run' | ForEach-Object {
    python3.11 -X utf8 -B scripts/remote/parse_serial_log.py --log $_.FullName
    python3.11 -X utf8 -B scripts/remote/memmap_model.py --log $_.FullName --block all --window-size 0x80000000 --kernel-base 0xfffffff007004000
    if ($LASTEXITCODE) { throw '内存图或窗口检查失败' }
}
```

工作站在已核对身份和资源限制的快照目录中，使用项目工具链环境。可选检查依赖完整内核，未加入默认 `make check`。运行时只临时编译主机解析器和 DTB。

```bash
export PATH="$CAT_ROOT/toolchain/local/usr/lib/llvm-18/bin:$CAT_ROOT/toolchain/local/usr/bin:$PATH"
export LD_LIBRARY_PATH="$CAT_ROOT/toolchain/local/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
K="$CAT_ROOT/experiments/r2/tree-lubancat4/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837"
python3 -B scripts/remote/check_native_handoff.py --physical-base 0x41004000 "$K" "$K.unstripped.noctf"
```
