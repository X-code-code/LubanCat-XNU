# 30 · Source 内核的 Image4 / AMFI / TrustCache 初始化审计

日期：2026-12-29  
范围：纯主机侧；读取第 9 轮独立实验树的补丁源码、1,010 个真实编译对象、链接归档与封装的 source 内核 Mach-O。未连接开发板、未执行内核、未下载 Apple IPSW、未伪造或替换任何 Image4/AMFI 接口。

## 1. 结论

- 【源码确认】本板 `board/lubancat4/configs/lubancat4_defconfig` 保留 `CONFIG_XNU_TRUST_CACHE_RUNTIME=y`；`scripts/build-xnu-4k-baseline.sh:241–252` 将它写成 `startup.o_CFLAGS_ADD=-DXNU_NATIVE_TRUST_CACHE=1`。`osfmk/kern/startup.c:758–765` 在 `BCM2837` 且该宏为 1 时无条件调用 `trust_cache_runtime_init()`，再调用 `load_static_trust_cache()`；该位置在 `STARTUP_SUB_EARLY_BOOT`（`startup.c:709`）之后、`STARTUP_SUB_LOCKDOWN`（`startup.c:768`）之前。
- 【主机验证 / 源码确认】本次链接的 `kern_trustcache.o` 采用**默认（非 TXM、非 PMAP_CS_PPL_MONITOR）实现**：`bsd/kern/kern_trustcache.c:451–479`。`trust_cache_runtime_init` 依次检查：
  1. `img4if == NULL` → `panic("image4 interface not available")`；
  2. `amfi == NULL` → `panic("amfi interface not available")`；
  3. `amfi->TrustCache.version < 2` → `panic("amfi interface is stale: %u", ...)`。
- 【主机验证】最终 source 内核中 `_img4if` 与 `_amfi` 均位于 `__DATA_CONST,__const`，文件初始 8 字节全 0；`_trust_cache_runtime_init` 的编译反汇编包含 3 个 `bl _panic` 分支、`_img4if`/`_amfi` GOT 引用和 `amfi->TrustCache.version` 的 `#0x118` 偏移检查；内核字符串包含三条对应 panic 文本。
- 【主机验证】扫描 1,010 个真实 XNU 编译对象（排除宿主工具 `genassym.o`）与全部 7 个参与链接的归档（`libfirehose_kernel.a`、namespaced `libcorecrypto_kernel_noasm-namespaced.a`、`libArmDTPlatform.a`、`libArmCpu.a`、`libpthread_kernel.a`、`libmockfs_fixture.a`、`libLinkStubs.a`），对 `_img4_interface_register` 和 `_amfi_interface_register` 的未定义引用均为 **0**。两者只在 `libkern/DEVELOPMENT/interface.o` 与 `libkern/DEVELOPMENT/amfi.o` 中各定义一次；源码中也只有声明/定义，没有调用点，也没有 `img4_interface_t`/`amfi_t` 实例。
- 【源码确认 / 当前受阻】在**只包含 XNU 与现有 7 个归档的裸内核**中，没有任何内建代码会在启动阶段给 `img4if`/`amfi` 赋值。若执行到达 `trust_cache_runtime_init()`，预期首个确定性 panic 是 `image4 interface not available`。这不是“可启动内核”的完成条件；本轮没有削弱检查、关闭开关或提供假接口。
- 【尚未确认】内核是否会在到达该函数前更早失败，以及真实硬件上的寄存器/内存/DT 行为，均未执行验证；更早的静默失败点见 [31 早期串口与首个故障点](31-early-serial-and-first-fault.md)。

## 2. 编译与链接证据

- 【主机验证】`startup.o.json` 的规范参数包含 `-DXNU_NATIVE_TRUST_CACHE=1`（`verify_xnu_source_kernel.py` 与 `audit_image4_amfi_trustcache.py` 均复核）；最终内核同时含 `_trust_cache_runtime_init` 与 `_load_static_trust_cache`。
- 【主机验证】编译命令无 `CONFIG_SPTM` / `PMAP_CS_PPL_MONITOR`，且内核符号中：
  - `_trust_cache_rt_storage` 存在；
  - `_ppl_trust_cache_rt`、`_txm_trust_cache_lck` 不存在。  
  因此可确认链接的是默认实现，而非 SPTM/TXM 或 PPL monitor 变体。
- 【主机验证】默认 `trust_cache_runtime_init` 的 `kern_trustcache.o` 反汇编（`llvm-objdump-18 --macho --disassemble-symbols=_trust_cache_runtime_init`）：
  - 首次 `_img4if` 解引用后 `cbz ... → panic`；
  - 随后 `_amfi` 解引用后 `cbz ... → panic`；
  - 读取 `amfi+0x118` 的 `TrustCache.version`，`cmp w10,#0x1` 后 `b.ls → panic`；
  - 共 3 次 `bl _panic`。
- 【主机验证】`_img4_interface_register` 与 `_amfi_interface_register` 各自定义一次，但对象/归档中没有任何未定义引用；内核中这两个全局函数仍被保留（未 dead-strip），不能把“符号存在”误判为“已有调用”。

## 3. 注册接口与静态 TrustCache 的下游行为

- 【源码确认】`libkern/img4/interface.c` 的 `img4_interface_register()` 把参数写入只读后写 (`SECURITY_READ_ONLY_LATE`) 的 `img4if`；`libkern/amfi/amfi.c` 的 `amfi_interface_register()` 同理写入 `amfi`，二者对重复注册都会 panic。
- 【主机验证】在 XNU 源码树 `osfmk/`、`bsd/`、`libkern/`、`iokit/`、`pexpert/`、`security/`、`san/` 中未发现对这两个注册函数的真实调用点，也未发现 `img4_interface_t`/`amfi_t` 结构体实例。实际提供者应为 Apple 的 Image4 与 AMFI kext/组件，不在本仓库的 XNU 源码中。
- 【源码确认】若 `trust_cache_runtime_init()` 通过，`load_static_trust_cache()`（`kern_trustcache.c:989` 起）还会检查 `amfi->TrustCache.version < 1`，并查询 `/chosen/memory-map` 的 `TrustCache` 属性；没有该属性或段长为 0 时打印 `no external trust caches found (segment length is zero)` 后返回，不会仅因没有静态 TrustCache 而 panic。但当前实现先被 `img4if == NULL` 拦截，**到不了**此处。
- 【技术推测】若后续用原版 kernelcache/prelink 引入 AppleImage4/AMFI 等 kext，仍需核对这些 kext 的真实注册路径、版本检查（`TrustCache.version >= 2` 及相应函数表）和签名；本轮没有原版 IPSW/kernelcache，不能假设已经解决，也不得用桩假装通过。

## 4. 为什么本轮不“修复”该 panic

- 【源码确认 / 约束】以下做法均被本轮任务与安全规则禁止，且会破坏真实校验语义：
  - 把 `XNU_TRUST_CACHE_RUNTIME` 置 0 或跳过 `trust_cache_runtime_init()`：削弱 TrustCache 初始化与安全检查，并改变板级配置；
  - 构造非 NULL 的假 `img4if`/`amfi` 指针或返回成功的桩：伪造 Image4/AMFI 校验能力，后续 `amfi->TrustCache.load`、version、函数表均不可信；
  - 跳过 POST/完整性检查：与本轮 “保持完整 POST” 要求直接冲突。
- 【当前受阻】本仓库内不存在可链接的真实 Image4/AMFI 实现，且本轮不下载大型 Apple 固件，所以 source 内核保留原始检查，并在此阶段报告阻断。真实解决路径只有：
  1. 引入经过审计的 AppleImage4/AMFI 真实实现（需要合法来源、ABI 版本匹配、完整校验流程审计）；或
  2. 后续在经批准的 prelink/IPSW 路线中由锁定原版 kernelcache 的 kext 注册接口（需要另行确认 Apple 固件来源与完整校验，不得伪造）。
- 【主机验证】本轮没有修改 `lubancat4_defconfig`、`board.toml`、`startup.c`、`kern_trustcache.c`、`libkern/amfi` 或 `libkern/img4`，也没有修改 `manifests/upstream.tsv` / `third_party` / `check-profile.py`。

## 5. 复现审计

在独立实验树和交付脚本可用时执行：

```bash
source experiments/r9/env-r9.sh
python3 -B experiments/r9/deliverable-repo/scripts/remote/audit_image4_amfi_trustcache.py \
  --tree experiments/r9/tree-lubancat4 \
  --out experiments/r9/analysis-trustcache
```

- 【主机验证】脚本输出 11 项审计检查全部 `PASS`（含默认变体、无注册调用者、`img4if`/`amfi` 初始为 NULL、三条 guard 存在、源码 guard 完整、无源码调用点），并输出 JSON 报告 `experiments/r9/analysis-trustcache/image4-amfi-trustcache.json`；`runtime_executed=false`、`provider_supplied=false`、`security_checks_weakened=false`。报告中的 `boot_blocked_without_real_provider=true` 是审计结论，不是启动执行结果。
