# 02 ARM64（非 PAC）与 macOS 兼容性深度评估

日期：2026-12-29
对象：LubanCat-4 V1（RK3588S：4×Cortex-A55 `r2p0` `0x412fd050` + 4×Cortex-A76 `r4p0` `0x414fd0b0`）

## 1. 关键纠偏：不要混淆「第三方 `arm64` 应用」与「系统 `arm64e` 组件」

- **【官方文档记录】**在 Apple Silicon 上，`macOS 11–15` 确实支持运行普通 `arm64`（非 PAC）**第三方应用程序**，但这依赖内核和 `dyld` 在进程地址空间内同时映射 **`arm64e`（PAC）版本的 `dyld_shared_cache`**。
- **【官方文档记录】**Apple 官方分发的 macOS 核心系统层——内核、`kernelcache` kext、`/sbin/launchd`、`WindowServer`、全部 `System/Library` 框架与 `dyld_shared_cache_arm64e`——自 `macOS 11.0` 起均为 `arm64e`（`CPU_SUBTYPE_ARM64E = 2`，携带 `PAC` 指针认证 ABI 位 `caps=0x80`）。
- **【尚未确认】**此前 [docs/17](../17-arm64e-hardware-feasibility.md) 主要围绕 `macos-27.3-26C5035r` 下结论；本次独立复查确认，该 `arm64e` 阻断**同样适用于 `macOS 11 Big Sur`、`12 Monterey`、`13 Ventura`、`14 Sonoma` 与 `15 Sequoia` 的全系列 Apple Silicon 官方系统镜像**，并非仅限于 `macOS 27`。

## 2. 本板硬件能力与 macOS 运行前提逐项对照

| 硬件特性 | LubanCat-4 V1 实测/手册值 | macOS（Apple Silicon `arm64e`）要求 | 纯 `arm64` XNU / 开源 Darwin 要求 |
| --- | --- | --- | --- |
| `FEAT_PAuth` (`APA`/`API`/`GPA`/`GPI`/`APA3`/`GPA3`) | **全 8 核为 `0`**（无 `APIAKey` 等 5 组密钥寄存器）【实机验证 + 官方文档记录】 | **必需**（否则 `PACIA`/`AUTIA`/`BLRAA`/`LDRAA` 触发 `UNDEFINED`）【源码确认】 | 不需要【实机验证】 |
| `FEAT_BTI` | `0`【实机验证】 | 视版本/切片而定【尚未确认】 | 不需要【实机验证】 |
| `4 KiB` Stage 1 页表 | 支持（`TGran4 = 0`）【实机验证】 | 正常 Apple Silicon 为 `16 KiB`；`UniXNU` 提供 `4 KiB` 补丁但仍需 `arm64e`【源码确认】 | 支持（Run #1–#12 已跑通）【实机验证】 |
| `16 KiB` Stage 1 页表 | 支持（`TGran16 = 1`）【实机验证】 | Apple Silicon 原生默认 | 理论上可移植，需重编内核与驱动【尚未确认】 |
| `PA` / `VA` / `ASID` | 40-bit PA / 48-bit VA / 16-bit ASID【实机验证】 | 满足基础地址宽度 | 满足（Run #1–#12 已跑通）【实机验证】 |
| `EL2 -> EL1` 降级 | 全核 EL2 启动，已降级 EL1【实机验证】 | 需在 EL1 运行 XNU（无 EL2 拦截 PAC） | 满足【实机验证】 |
| `SMP`（8 核） | **Run #12 已实机上线 8/8 核**【实机验证】 | 支持（含异构簇感知） | 基本可用，缺 DVFS/大小核调度调优【实机验证】 |
| `L1 I-Cache` | A55 `VIPT` / A76 `PIPT`，行长均 `64 B`，`IDC=1` `DIC=0`【实机验证】 | Apple Silicon 一致 `PIPT`/广播失效 | 4K 页下须用 `IC IALLUIS` / `IC IVAU`【源码确认】 |

## 3. 为什么无法通过「关闭 PAC」或「软件模拟」绕过

1. **二进制指令硬约束**：【源码确认】`arm64e` 编译产物大量使用非 HINT 空间的 `PACIA`/`AUTIA`/`PACGA`/`BLRAA`/`BRAA`/`LDRAA`/`LDRAB` 指令，在无 `FEAT_PAuth` 的 Cortex-A55 / Cortex-A76 上直接产生同步 `Undefined Instruction` 异常，而非自动退化为 NOP。
2. **链式修复（Chained Fixups）**：【源码确认】`UniXNU/patches/xnu-12377/arm64e-threaded-starts.patch` 证明 `arm64e` Mach-O 在内核/dyld 加载期依赖硬件 PAC 现场对绑定指针签名；即使静态分析 `tools/macos_research` 检出某 FAT 文件包含 `x86_64` + `arm64e` 切片，也**不存在**可替换的系统级 `arm64`（非 PAC）切片。
3. **禁止削弱安全机制**：本项目严格遵循安全约束，不篡改 Apple 二进制文件或伪造指令集签名语义；通过 EL1 异常陷入逐条软件模拟 `PAC*` 不仅违背工程目标，且在虚表/系统调用高频路径上存在数个数量级的性能开销。【技术推测】

## 4. `tools/macos_research` 实际样本验证

【主机验证】使用本轮新增的只读工具 [tools/macos_research/cli.py](../../tools/macos_research/cli.py) 对本地 `r13b` 内核 `kernel.macho`（`51,175,424` B）执行 `inspect-macho`：

```json
{
  "is_fat": false,
  "format": "macho64",
  "architectures": ["arm64"],
  "has_plain_arm64": true,
  "has_arm64e_pac": false,
  "slices[0].filetype": "MH_EXECUTE",
  "slices[0].flags": "0x200001",
  "slices[0].uuid": "A282AA05-532E-3F87-AB29-10BE121CFF5D",
  "slices[0].source_version": "10063.141.1.0.0",
  "slices[0].build_versions[0]": {"platform": "iOS", "minos": "17.0.0", "sdk": "17.0.0"}
}
```

- 证明当前已跑通内核为纯 `arm64`（`cpusubtype=0x0`、`caps=0x00`）、`iOS 17.0` 平台标记、`xnu-10063.141.1` 源码版本。
- 该工具同时支持解析 `FAT_MAGIC` / `FAT_MAGIC_64`、`arm64e`（`cpusubtype=0x80000002`、`caps=0x80`），可用于后续对任何合法取得的本地样本进行快速切片排查。

## 5. 「纯 `arm64` macOS」是否存在例外？

- **Apple 官方分发渠道**：不存在 Apple Silicon 非 PAC `arm64` 系统镜像。【官方文档记录】
- **Rosetta 2**：用于 `arm64e` 主机上转译 `x86_64`，不提供将 `arm64e` 降为非 PAC `arm64` 的路径。【官方文档记录】
- **唯一可行的非 PAC 桌面/类 macOS 路径**：【技术推测】
  1. 在 `XNU 10063.141.1` 上编译运行开源 Darwin `arm64` 用户态（参考 [PureDarwin](https://www.puredarwin.org/)），不包含 Apple 闭源 AppKit/WindowServer；
  2. 在 `iPadOS 17.7.11`（纯 `arm64`）上完成桌面级外设驱动与 `Mali-G610` 加速，作为本板最接近原生 Apple 图形系统的实用方案。

## 6. 参考链接

- UniXNU `arm64e` 要求：<https://unixnu.com/zh/porting/arm64e>
- UniXNU 页表文档：<https://unixnu.com/zh/porting/page-tables>
- PureDarwin `arm64`：<https://www.puredarwin.org/>
