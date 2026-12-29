# 35 · 两次原生 XNU 实机复核与第 10 轮分工

2026-12-29。目标是在保留完整校验的前提下，验证原版 AppleImage4 与 AMFI 能否在本板内核初始化 TrustCache 之前完成注册。先在工作站做离线验证，保留 r9 作为实机对照。

## 本板已经走到哪里

【实机验证 / 主机验证】以下行号来自 `parse_serial_log.normalize_lines` 归一化后的本地 UART2 记录。两个 `owned` 均为 `0x80000000`，启动参数分别与对应 `unixnu.toml` 相符。

| 本地日志（不入库） | 最后一个 `kernel_bootstrap` 步骤 | 首个 panic | `MACH Reboot` → DDR |
|---|---|---|---|
| `uart-xnu-diag-20261229-154800-036.log` | r2，`zalloc`，2139 行 | 2159 行，`kalloc.c:1779` 断言 | 2160 → 2161 |
| `uart-xnu-diag-20261229-162035-611.log` | r9，`trust_cache_init`，5507 行 | 5508 行，`image4 interface not available @kern_trustcache.c:472` | 5562 → 5563 |

【实机验证】r9 已经过 `machine_init`、`clock_init` 和 `PE_init_iokit`，FIPSPOST 19 项通过，合计 217 ms。日志的内核 UUID 与本地封装版 `kernel.macho` 的 `LC_UUID` 一致。两轮同时改变了内核和参数，只能确认 r9 加 `kt_fixed_zones=120` 越过了旧停点。`MACH Reboot` 表示系统请求重启，最终复位来源尚未确认。

【源码确认】`osfmk/kern/startup.c:758–818` 先调用 `trust_cache_runtime_init()`，再调用 `load_static_trust_cache()`。前者依次要求 Image4、AMFI 和 `TrustCache.version >= 2`，见 `bsd/kern/kern_trustcache.c:452–479`。单独添加 `.trustcache` 文件无法解决第一项。后者在没有外部缓存时也可能打印提示后返回（989–1037 行），因此跨过该阶段仍需另验静态缓存是否加载。详见[注册审计](31-image4-amfi-trustcache-audit.md)。

## 现有输入和缺口

- 【主机验证】工作站 `UniXNU@32f4071` 的 `unixnu.profiles.load(ctx, allow_fetch=False)` 以本地 `rk3588-common@10df4ce`、`ipados-17.7.11-21H461` 和本板 `board.toml`（SHA-256 前缀 `1ddcbdf66b6d`）加载。合并后的 `kernel.prelink` 与 OS 层内容完全相同，`kernel.archives` 仍为板级列表。31 个根组件含 `com.apple.security.AppleImage4`、`com.apple.driver.AppleMobileFileIntegrity`、`com.apple.kec.corecrypto`，另有 AMFI 的 `early_security_init`。这是配置清单，实际组件尚未装入。
- 【主机验证】用 `XnuPrelink@0ac4483` 的 `native_prelink.macho/exports/backed_offset` 读取两棵树的 `mach.development.bcm2837.unstripped.noctf`。`_kalloc_sparse_prelink_index_version` 和 `_native_prelink_security_init_version` 在每份文件各定义一次，值均为 1，符合 `emit_prelink.py:117–145`。r2 文件 SHA-256 前缀 `b49c423302cb`，适合作为 `prelinked` 路线的首个候选输入。r9 文件 `973fb85b3750` 是 `source` 封装前中间产物，已含 `_corecrypto_kext_start`，不要把它当作实机 r9 或直接叠加原版 corecrypto。
- 【当前受阻】本地仓库和工作站项目区按文件名未找到匹配原件。首个必要输入是 `iPad7,1` / `j120ap` / `21H461` 的解压后 arm64 kernelcache Mach-O，锁定 SHA-256 为 `f18b4df865405f2a287b84977d7aca745e056d656d9fc9df1662970ce2969de7`，见 OS profile 和 `scripts/unixnu/ipsw.py:388–424`。不要拿完整 IPSW、压缩包成员或自编内核的哈希作比较。后续再核对同版本 StaticTrustCache、Cryptex1 SystemTrustCache 和载荷的 `trust_cache_sha256`。

## 可分别交给两位协作者的任务

### OpenCode · 工作站预链接验证

> 先读 `AGENTS.md`、`PROJECT_STATUS.md` 和 docs/35，按项目资源限制在独立 `experiments/r10/` 做离线验证。只读使用 r2、r9 和锁定依赖。先做本地输入预检，覆盖缺文件、错误版本和哈希不符，缺输入时不调用会自动联网的预链接入口。用 r2 的 `prelinked` 配置核对 4 KiB 页、NativeAES、SoftwareAES 绑定、corecrypto 提供者和 31 个根组件所需的本机导出。若已有获准且哈希匹配的原件，再显式传本地 `--kernelcache`，检查依赖、未解析符号、重定位、AMFI 早期初始化及实际注册顺序。按 `libkern/c++/OSKext.cpp:8446–8496` 区分静态可达与实机执行。输出输入哈希、首个可复现失败点、离线测试、补丁与结果清单。保留所有安全检查，不伪造接口，不下载固件、上板、改主线或推送。原件缺失时注明尚未执行真实预链接。

### Gemini · 本地单核启动证据与载荷检查

> 先读 `AGENTS.md`、`PROJECT_STATUS.md`、docs/29、31、33、35。用已有日志和合成样本补齐单核诊断，区分接口缺失、接口版本不符、静态 TrustCache 缺失或加载失败，以及越过 `OSKextRemoveKextBootstrap`、`machine_lockdown`、`PE_lockdown_iokit` 的证据。校验有无 TrustCache 附件时 `/chosen/memory-map` 占位与载荷一致性。核对旧 `interrupt-controller` 提示与 ArmCpu 的 `/arm-io/intc` 路径，给出能判定首个定时器中断的最小观测方案。保持 `cpus=1 sheng-smp=0`，不连接串口、板子或工作站，不重复改折行和复位逻辑，不上传日志。交付测试结果和限定文件清单。

【技术推测】参考板 EVB10 的 `docs/bring-up-notes.zh-CN.md` 第 16 项记录 AppleImage4 等待 `IOAESAccelerator`。应检查 SoftwareAES 服务依赖，本板尚未观察到该等待。`clock_init` 也不能证明定时器中断已到达。

## 下一次上板的条件

1. 【主机验证目标】原件来源及哈希符合锁定版本，真实预链接成功，报告能解释两个接口的提供者和启动顺序。对最终内核与配套 ADT 重跑 DarwinBoot 解析和内存窗口检查，保留 r9 回退文件。
2. 【实机验证目标】经用户单独批准部署并核对备份后，继续用单核手动菜单。首个新里程碑是 `trust_cache_init` 之后出现 `kernel_bootstrap: OSKextRemoveKextBootstrap`。随后记录 `machine_lockdown`、`PE_lockdown_iokit` 和首个新故障。每条日志只说明进入该步骤。
3. 【尚未确认】静态缓存加载、BSD、根盘挂载、用户态、定时器中断和多核上线分别验收。当前先不改分区、接入 eMMC 根盘或启用 SMP。
