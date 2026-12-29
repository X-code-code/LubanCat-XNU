# 01 macOS 版本矩阵与 XNU / Darwin 对应关系

日期：2026-12-29
当前运行基线：`iPadOS 17.7.11 (21H461)` / `Darwin 23.6.0` / `XNU 10063.141.1` / `arm64`（非 PAC）/ `4 KiB` 页

## 1. 结论摘要

- **【官方文档记录】源码谱系最近的版本是 `macOS 14 Sonoma`（14.6–14.7，`Darwin 23.6.0`，`xnu-10063.141.1/.2`）**：它与当前已跑通的 `iPadOS 17.7.11 (21H461)` 共享同一条 `rel/xnu-10063` 内核源码分支。
- **【官方文档记录 + 当前受阻】但没有任何一款公开的 Apple Silicon macOS（11 Big Sur 至 27.3）提供原生非 PAC `arm64` 系统用户态**：自 macOS 11.0 Big Sur 起，Apple Silicon 的内核、kext、`/sbin/launchd` 与 `dyld_shared_cache` 均使用 `arm64e`（`FEAT_PAuth`），普通 `arm64`（非 PAC）仅用于第三方应用映射 `arm64e` 共享缓存。
- **【源码确认】唯一具备现成社区移植配置的版本是 `UniXNU` 的 `macos-27.3-26C5035r`**（`UniXNU @ 32f40716dffe7b051b6412dc8330e80bb00a63ca`），同样硬性要求 `arm64e` 与 Mac Xcode 构建主机。

## 2. Apple Silicon macOS 全版本矩阵

| macOS 版本 | 营销名 | Darwin 版本 | XNU 分支 / 代表版本 | Apple Silicon 系统切片（内核/launchd/缓存） | 第三方普通 `arm64` App | `dyld_shared_cache` 位置 | Cryptex 要求 | LubanCat-4 V1 原生可行性 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| macOS 11 | Big Sur | `20.x` | `xnu-7195`（如 `7195.41.8`） | `arm64e`（PAC）【官方文档记录】 | 支持【官方文档记录】 | `/System/Library/dyld/` | 否 | **不可行**（缺 `FEAT_PAuth`）【当前受阻】 |
| macOS 12 | Monterey | `21.x` | `xnu-8019`（如 `8019.41.5`） | `arm64e`（PAC）【官方文档记录】 | 支持【官方文档记录】 | `/System/Library/dyld/`（split subcaches） | 否 | **不可行**（缺 `FEAT_PAuth`）【当前受阻】 |
| macOS 13 | Ventura | `22.x` | `xnu-8792` / `8796` | `arm64e`（PAC）【官方文档记录】 | 支持【官方文档记录】 | `/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/` | 是 | **不可行**（缺 `FEAT_PAuth`）【当前受阻】 |
| **macOS 14.5** | Sonoma | `23.5.0` | `xnu-10063.121.3` | `arm64e`（PAC）【官方文档记录】 | 支持【官方文档记录】 | `/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/` | 是 | **不可行**（缺 `FEAT_PAuth`）【当前受阻】 |
| **macOS 14.6 / 14.7** | **Sonoma** | **`23.6.0`** | **`xnu-10063.141.1` / `.2`** | **`arm64e`（PAC）**【官方文档记录】 | 支持【官方文档记录】 | `/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/` | 是 | **原生用户态不可行**（缺 `FEAT_PAuth`）【当前受阻】；仅源码 ABI 研究参考价值最高 |
| macOS 15 | Sequoia | `24.x` | `xnu-11215`（如 `11215.1.10`–`81.4`） | `arm64e`（PAC）【官方文档记录】 | 支持【官方文档记录】 | `/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/` | 是 | **不可行**（缺 `FEAT_PAuth` + 高于 `xnu-10063`）【当前受阻】 |
| macOS 26.5 (`25F71`) | `sheng` 社区实验 | 见社区记录 | `macOS-ForSheng` 记录 | `arm64e`（PAC）【源码确认】 | 【尚未确认】 | Cryptex 布局【技术推测】 | 是【技术推测】 | **不可行**（缺 `FEAT_PAuth`）【当前受阻】 |
| macOS 27.3 (`26C5035r`) | `UniXNU` 官方 profile | `25.5.0` 适配（注：Apple 原版为 `xnu-13432.60.57`） | `xnu-12377.121.6` + 72 项补丁 | `arm64e`（PAC）【源码确认】 | 【尚未确认】 | Cryptex 布局【源码确认】 | 是（`OS`/`SystemOS`/`App`）【源码确认】 | **不可行**（缺 `FEAT_PAuth` + 需 Mac Xcode）【当前受阻】 |

> 注：【源码确认】`UniXNU/profiles/os/macos-27.3-26C5035r/profile.toml`（commit `32f40716dffe7b051b6412dc8330e80bb00a63ca`）明确记录：因 Apple 尚未发布 Darwin 26 XNU 源码，`26C5035r` 暂基于 `xnu-12377.121.6`（`ac9718fb1af618d5ce8678d0dc6e8a58f252216f`）叠加 Darwin 26 系统调用与 macOS KPI 补丁运行。

## 3. 为什么「Darwin 版本号相同 ≠ 用户空间可直接运行」

1. **架构切片不兼容**：当前实机运行的 `iPadOS 17.7.11 (21H461)` 来自 `iPad7,1`（A10X，无 PAC），其 `launchd`、`dyld_shared_cache` 与 kext 均为普通 `arm64`；而同属 `Darwin 23.6.0` 的 `macOS 14.6`（Apple Silicon）全套系统组件为 `arm64e`（PAC）。【实机验证 + 官方文档记录】
2. **编译目标宏不同**：本机当前 `r13b` 内核经 [tools/macos_research](../../tools/macos_research/cli.py) 只读解析确认 `LC_BUILD_VERSION` 为 `platform=iOS (2), minos=17.0.0, sdk=17.0.0`、`source_version=10063.141.1.0.0`、`arch=arm64`（【主机验证】）；而 macOS 目标须启用 `-DXNU_TARGET_OS_OSX`（影响 146 个文件 / 851 处条件编译，见 [03-xnu-macos-abi-gap.md](03-xnu-macos-abi-gap.md)）。【源码确认】
3. **系统布局与策略差异**：`macOS 14` 采用 SSV + firmlinks + `Cryptex1,OS` / `Cryptex1,AppOS`、`System V IPC`、配额、`config_arm_pfz` 等机制，与 `iPadOS` 单卷/恢复环境差异显著（见 [04-macos-userspace-dependencies.md](04-macos-userspace-dependencies.md)）。【源码确认 + 官方文档记录】

## 4. 「最有希望的路线」客观排序

1. **继续完成 `iPadOS 17.7.11 (21H461)` 完整根盘（`arm64`）**：【实机验证】唯一已被本板跑通到 `launchd` + `IOMobileFramebufferLegacy stage 10` + 8/8 核 SMP 的原生 Apple 用户空间。
2. **研究参考价值最高的 macOS 版本：`macOS 14.6 Sonoma`（`Darwin 23.6.0` / `xnu-10063.141.1`）**：【源码确认】内核源码分支与当前运行内核完全对齐，最适合做 `XNU_TARGET_OS_OSX` 编译验证、KPI/宏差异分析与开源 Darwin 命令行对照，但**无法直接在本板原生运行 Apple 官方闭源 `arm64e` 用户空间**。
3. **无 PAC 纯开源 Darwin 用户态（如 `PureDarwin arm64` 或自编开源 CLI 工具）**：【技术推测】作为「在 RK3588S + `XNU 10063.141.1` 上验证桌面/POSIX 差异」的替代目标可行，但不等价于运行商业 macOS 桌面（`WindowServer`/`Finder`/`AppKit`）。
4. **直接排除的路线**：在 RK3588S 原生运行任何 Apple 官方 `macOS 11–27` 闭源 `arm64e` 用户态（受 `FEAT_PAuth` 物理缺失硬阻断）。【当前受阻】

## 5. 参考链接

- Apple OSS `xnu` 分支 `rel/xnu-10063`：<https://github.com/apple-oss-distributions/xnu/tree/rel/xnu-10063>
- UniXNU 主仓库与中文文档：<https://github.com/UniXNU/UniXNU>、<https://unixnu.com/zh/porting/macos>
- PureDarwin（开源 Darwin `arm64` 参考）：<https://www.puredarwin.org/>
