# 38 · `r10` 预链接候选首次实机启动（corecrypto 69 ms + AppleImage4 加载）与 OS-ADT 缺项修复

2026-12-29。记录 LubanCat-4 V1 第三次原生 XNU 23.6.0 实机启动（`r10` 预链接候选内核 `51,007,488` B，未合并 OS profile `[adt]`），定位 `AppleImage4` 首个 panic 根因，并完成合并 `ipados-17.7.11-21H461` `[adt]` 后的 `r10-adt` 载荷主机验收。

## 1. `r10` 首次实机结果（`logs/uart-xnu-diag-20261229-171911-449.log`，`422,289` B）

- 【实机验证】仅将 `output/diag-payload-r10-20261229/` 3 个文件部署至板端 `/boot/firmware/EFI/UniXNU/`（`TOTAL=247`，`orig-242.sha256` 242/242 与 `SHA256SUMS` 3/3 全部通过，未改 `boot.scr` 与分区）。`U-Boot` 实测动态 `fdt_blob=0xeb9f9978`，`UniXNU` 确认菜单（`default=0:exit, timeout=-1 ms, input=yes`）后手动选 `2` 启动。
- 【实机验证】`DarwinBoot` 实机分配与主机模型逐字节一致：`va=0xFFFFFFF00427C000 pa=0x4027C000 args=0x442A0000 entry=0x434145B8 owned=0x80000000`；`KernelCache UUID: 99EE66BB3B1EC962CE0D71B8144C5FBA`、`Kernel UUID: 8064089A-D747-39AD-8AE5-9F633A266F25`（与 `r2` 原生内核一致）。
- 【实机验证】**原版 Apple `com.apple.kec.corecrypto` kext 加载并完成全部 19 项 `FIPSPOST_KEXT` v14.0 自检（`69 ms`，快于 `r9` 纯 C 版 `217 ms`）**：`corecrypto_kext_start (tracing disabled)` → `all tests PASSED (69 ms)` → `corecrypto_kext_start completed successfully`。
- 【实机验证】**原版 Apple `com.apple.security.AppleImage4` 加载并完成 `mpo_policy_init`**：
  - `kernel_bootstrap: mac_policy_initmach`
  - `Darwin Image4 Validator Version 6.3.0: Fri Jul 11 17:30:14 PDT 2025; root:AppleImage4-257.140.2~280/AppleImage4/RELEASE_ARM64`
  - `calling mpo_policy_init for AppleImage4`
  - `Security policy loaded: AppleImage4 hooks (AppleImage4)`
  - `AppleImage4: no legacy blob present`
  - `AppleImage4: magazine[pdmg/cptx/dvdi/c1bt/c1ab/c1gn/c1sm/c1ep]: failed to read nonce slot data: 2`
- 【实机验证】**首个新 panic（位于 `trust_cache_init` 之前）**：
  `panic(cpu 0 caller 0xfffffff004a982d4): panic: non-sensical crypto hash method: `
  随后 `MACH Reboot`，约 `t=27s` 回到 `DDR`/`SPL`/`BL31` 并正常启动回原 Ubuntu（SSH 在线，`TOTAL=247`）。
- 【主机验证】调用栈（lines 5554–5573）复核为：`_mac_policy_initmach+0x18` → `KLDBootstrap::loadSecurityExtensions()+0x174` → `OSKext::loadKextWithIdentifier` → `OSKext::load` → `OSKext::start+0x24c` → `AppleImage4.__TEXT_EXEC+0x3604` → `+0xd108` → `+0xc2d4` → `_Assert+0x0` → `_panic_trap_to_debugger+0x2fc`。
- 【主机验证】`diagnose_xnu_serial.py` 回放结果：`highest='XNU kernel_bootstrap'`、`matched_fault_ids=['F08_EARLY_PANIC']`、`post_trustcache_checkpoints.highest_state='not_reached'`、`first_timer_irq_observed=false`、`post_handoff_resets=[line 5578, mach_reboot_line 5577]`。

## 2. 根因分析与 OS-ADT 缺项修复

- 【主机验证 / 源码确认】在 `r10` 候选内核 `0x11afe9a` 处确认字符串 `crypto-hash-method\0sha1\0sha2-384\0panic: non-sensical crypto hash method: %s\0`；同时在候选内核中确认 `AMFI` 紧随其后检查：`"AMFI: no /model device tree node!"`、`"AMFI: no chosen device tree node!"`、`"AMFI: no root device tree node!"`、`"AMFI: no amfi-only-platform-code device tree node!"`、`certificate-production-status`、`effective-production-status-ap`、`certificate-security-mode`。
- 【源码确认】此前 [build_diag_payload.py](../scripts/remote/build_diag_payload.py) 仅读取 `board/lubancat4/board.toml`，未合并 `third_party/UniXNU/profiles/os/ipados-17.7.11-21H461/profile.toml` 的 `[adt]` 表（`arch` 与 `soc` 层均无 `[adt]`），导致 `/chosen/crypto-hash-method` 等属性缺失。
- 【主机验证】为 [build_diag_payload.py](../scripts/remote/build_diag_payload.py) 增加 `--merge-os-adt`（复用 `unixnu.profiles.merge(os_adt, board_adt)`）与 `--require-os-adt` 独立回读校验，保持 `board/lubancat4/board.toml` 草稿不变；补齐 [test_diag_payload.py](../tests/test_diag_payload.py) 对应正反例测试。

## 3. `r10-adt` 载荷主机验收（未上板）

产物保存在 Git 忽略目录 `output/diag-payload-r10-adt-20261229/`（`--kernel-role prelinked-diag --merge-os-adt`，保持 `cpus=1 sheng-smp=0 startup_debug=1 kt_fixed_zones=120`、无 `.trustcache` 且无占位、`timeout=-1`、`default="exit"`）：

- `kernel.macho`：`51,007,488` B，SHA-256 `01e51df229c89255035bd863b3df7f655e75c54dd244d7d3c4a587975f0c36ab`（与板上现有文件相同，下次仅需替换 `.adt` 与 `unixnu.toml`）。
- `kernel.macho.adt`：`13,696` B（`22` 节点），SHA-256 `3edbbf3ef27099cec9107aff9b858ea87bad209911abbabcec0f2f2a12a69f35`；已回读确认 `/device-tree/model="iPad7,1"`、`/chosen/crypto-hash-method="sha2-384"`、`/chosen/osenvironment="main"`、`/chosen/amfi-only-platform-code=1`、`certificate-production-status=0`、`effective-production-status-ap=0`、`certificate-security-mode=1`、`effective-security-mode-sep=1`、`/defaults/kern.maxvnodes=66560`。
- `unixnu.toml`：`831` B，SHA-256 `afbf0c837b30518240aea1a6e65f00e6e3eee997a2f835d2a3f624a6c6b3649b`。
- 工作站上游 DarwinBoot C `ParseKernel`、`AdtNode`（29 项拒绝用例）、`PlaceImage` 与 4 份实机日志 15/15 `MEMMAP` 回放全部通过（`[0x4027c000, 0xc027c000)`，`boot_args_pa=0x442a0000`，`device_tree_pa=0x442a4000`，`top_of_kernel_data_pa=0x442a8000`，`used=0x402c000`）；Windows 本地 `--verify-only --require-os-adt` 通过。

## 4. 下一步门禁

- 【尚未确认】`AppleImage4` 读取 `crypto-hash-method="sha2-384"` 后是否顺利推进至 `AMFI` 注册、`trust_cache_init` 与 `OSKextRemoveKextBootstrap`；`magazine[...]: failed to read nonce slot data: 2` 是否仅告警还是后续阻碍；无 `.trustcache` 附件时 `load_static_trust_cache` 与 `IOAESAccelerator` 服务等待行为均待实机验证。
- 需用户单独批准后再将 `kernel.macho.adt`（`13,696` B）与 `unixnu.toml`（`831` B）部署至板端并执行第 4 次单核串口采集。
