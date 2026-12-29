# macOS 兼容性与图形桌面研究验收摘要（REVIEW_SUMMARY）

日期：2026-12-29
对应报告：[01](01-macos-version-matrix.md) · [02](02-macos-arm64-compatibility.md) · [03](03-xnu-macos-abi-gap.md) · [04](04-macos-userspace-dependencies.md) · [05](05-macos-graphics-bringup.md) · [06](06-macos-porting-roadmap.md) · [07](07-evidence-and-references.md)

## 1. 一页结论

- **【源码确认 + 官方文档记录 + 当前受阻】**虽然当前本板运行的 `XNU 10063.141.1` / `Darwin 23.6.0` 与 **`macOS 14.6 Sonoma`** 处于同一源码分支，但 **Apple Silicon 上全部公开版本（`macOS 11–27.3`）的系统层（内核、kext、`launchd`、`WindowServer`、`dyld_shared_cache`）均为 `arm64e`（`FEAT_PAuth`）**；RK3588S 全 8 核缺乏 `FEAT_PAuth`，因此**原生运行任何 Apple 官方闭源 macOS 桌面镜像均不可行**。
- **【源码确认】**即使排除 PAC 阻断，当前 `r13b` 内核（`platform=iOS 17.0`）也不可直接用于 macOS：`XNU_TARGET_OS_OSX` 影响 **`146` 个文件 / `851` 处命中**（`IOUserClient PORT_HASH_SIZE` `4096` vs `256`、`sysv_*`、`firmlinks`、`config_arm_pfz`、`audit`/`csr`、虚表填充等）。
- **【实机验证 + 源码确认】**`iPadOS 17.7.11 (21H461)`（纯 `arm64`）仍是本板唯一现实且已验证至 `launchd` + `IOMobileFramebufferLegacy stage 10` + `8/8` 核 SMP 的原生 Apple 路线；若研究 macOS 语义，最有价值的对照版本是 **`macOS 14.6 Sonoma`**（源码分支对齐）。

## 2. 新获独立证据与旧结论纠偏

- **新增独立证据**：
  1. 对 `xnu-10063.141.1`（`d8b80295…`）完成精确宏定量统计（`XNU_TARGET_OS_OSX` `146f/851h`、`XNU_TARGET_OS_IOS` `11f/15h`、`ptrauth_calls` `60f/303h`、`IOUserServer` `13f/170h`、`iokit/DriverKit/` `37` 文件）。
  2. 从 `UniXNU` `macos-27.3-26C5035r` 核出 72 项真实补丁与 `macos-machine-config.patch`（完整 `MASTER.arm64.bcm2837` 增量）。
  3. 从 `GopFramebuffer` `NativeLegacyDisplay.cpp` 核出 macOS `WindowServer` 额外硬要求（`colorRemapMode=0`、`block 65`、`legacy-hw-color=1`、`displayUUID`、`kern.progressmeterenable=0`、`TimeSync` 时钟）。
  4. 新增只读 `tools/macos_research/` 工具并完成对本地 `r13b/kernel.macho` 的真实解析（`arm64`、`caps=0x00`、`10063.141.1.0.0`、`iOS 17.0`）。
- **需纠正/细化的旧表述**：
  - 此前 [docs/17](../17-arm64e-hardware-feasibility.md) 主要针对 `macos-27.3-26C5035r` 给出 `arm64e` 不可行结论；本次明确扩充为：**`macOS 11 Big Sur` 至 `27.3` 全系列 Apple Silicon 官方系统镜像均受同一 `FEAT_PAuth` 硬阻断**（不能因第三方 App 提供普通 `arm64` 切片而误判系统可运行）。
  - 明确区分「`Darwin 23.6.0` 源码对齐」与「`XNU_TARGET_OS_OSX` ABI 兼容」。

## 3. 当前最大的三个阻碍

1. **硬件 `FEAT_PAuth` 缺失**：阻断全系列 Apple Silicon 官方 macOS（`11–27.3`）系统层 `arm64e` 执行。【当前受阻】
2. **macOS 图形与用户态闭源耦合**：无 CPU 软件渲染 fallback，且 `WindowServer` 强依赖 `Metal`、完整 `IOMFB` 桌面协议、`Cryptex`/`SSV`/`firmlinks`、`TimeSync` 与 Mac Xcode 构建宿主。【源码确认 + 官方文档记录】
3. **本板存储与外设缺口（影响 `iPadOS` 主线与任何桌面试验）**：`p1+p2` 占满 `58.25 GiB` eMMC，`Rk3588Xhci` 缺 USB MSC，`GT911` V1 触控与 `Mali-G610`（供电轨待核）尚未接入。【实机验证 + 源码确认】

## 4. 验收清单

- [x] `docs/research-macos/01`–`07` + `REVIEW_SUMMARY.md` 全部落地（中文、证据标记、准确 URL/commit/路径/行号）。
- [x] `tools/macos_research/` 纯标准库只读工具（Mach-O/FAT/`LC_BUILD_VERSION`/dylib/宏扫描/`MASTER` 差异/兼容性报告）。
- [x] `tests/test_macos_research.py` `8/8` 通过（`0.055 s`），真实样本 `r13b/kernel.macho` 只读解析通过。
- [x] 未操作开发板、未下载 IPSW、未修改 Apple 二进制/签名、未推送 GitHub、`AGENTS.md` 保持未暂存。
