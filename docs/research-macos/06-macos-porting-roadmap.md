# 06 面向桌面目标的务实移植路线图

日期：2026-12-29

## 1. 战略定调（【实机验证 + 源码确认 + 当前受阻】）

- **排除路线**：在 LubanCat-4 V1（RK3588S，无 `FEAT_PAuth`）上原生运行任何 Apple 官方 `macOS 11–27` 闭源 `arm64e` 系统镜像（`WindowServer`/`launchd`/`dyld_shared_cache_arm64e`）。
- **主线路线**：继续完成 **`iPadOS 17.7.11 (21H461)`**（纯 `arm64`）完整桌面化（非破坏 eMMC 根盘 → `SpringBoard` → `GT911` 触控 + `Rk3588Xhci` HID 键鼠 → `Mali-G610` Metal 加速 → 大小核调度与 DVFS）。
- **并行研究支线**：以 `xnu-10063.141.1` 为基线验证 **`XNU_TARGET_OS_OSX`** 编译配置差异与无 PAC **开源 Darwin CLI**（参考 `PureDarwin`），不依赖商业闭源 `arm64e` 用户空间。

## 2. 阶段划分

| 阶段 | 目标 | 关键交付与验证判据 | 前置条件 / 风险 |
| --- | --- | --- | --- |
| P0（已完成） | 启动链、安全栈、WDT、显示注册与 8 核 SMP | 【实机验证】Run #1–#12 已完成（`launchd`/`restored_external`、`cat-wdt` `150 s`/`60 s`/`45 s`、`IOMobileFramebufferLegacy stage 10`、`8/8` 核） | 远程操作下 MIPI 面板目视效果仍【尚未确认】 |
| P1 | `iPadOS 17.7.11` 完整根盘与 `SpringBoard` | 完整备份后非破坏缩容 Ubuntu `p2` 腾出 `10–12 GiB`；接入 `Rk3588Emmc` + `ApplePMGRNub` + `sel 12`/`sel 28`；看到真实 `swap ok > 0` | 需用户独立确认分区操作；须避开 `AMFI: No PMGR?` |
| P2 | 交互外设与多核性能调优 | 改写 `Evb10Touch` 为 `GT911` V1 引脚（`GPIO0_PC5`/`GPIO1_PA0`/`0x5d`/`flipx=1 flipy=1`）+ `Rk3588Xhci` HID 键鼠；启用 `sched-slowcpus=240` 与 `Rk3588Dvfs`（先核实 V1 供电轨） | 禁止照抄参考板 `0.85 V`/`2.4 GHz` 升压参数 |
| P3 | `Mali-G610` Metal 图形加速（`iPadOS 17.7.11`） | 接入 `Ken-u/Mali`（`mali_csffw.bin`）与 `Ken-u/MaliMetal`（`evb10-gpu-addon`），验证硬件合成 | 需 Rust/Mesa/LLVM 交叉工具链及 V1 GPU PMIC 供电审计 |
| P4（独立研究） | `XNU_TARGET_OS_OSX` 离线编译与开源 Darwin CLI | 在隔离树以 `macos-machine-config`（`sysv`/`firmlinks`/`config_arm_pfz`/`audit`/`csr`）对比编译 `10063.141.1`，运行纯 `arm64` 开源 CLI 测试程序 | 仅验证内核/POSIX 兼容性，不等同运行闭源 macOS GUI |

## 3. 下一轮最值得执行的五项实验

1. **现场目视确认 `DSI0` 背光与画面**（成本最低，补齐 Run #5–#12 唯一未目视项）。
2. **`cat-timer-irq=1` 单步观测实验**：把 `0002-armcpu-cat-timer-irq-93a5030.patch` 编入隔离包，直接取得 8 核模式下 PPI 27 首次与第 100 次中断硬件计数。
3. **`ApplePMGRNub` + `sel 12`/`sel 28` 最小补齐**：在 `r14` 验证 `IOMobileFramebufferRequestPowerChange` 与 `GetDotPitch` 不再返回 `e00002c7`/`e00002f0`，为 `SpringBoard` 铺路。
4. **完整离线备份 + 非破坏缩容 `p2` 接入 `Rk3588Emmc`**：在用户独立确认后验证 `OS 5,796 MiB` + `SystemOS 3,150 MiB` 挂载，冲击首次 `SpringBoard` 与 `swap ok > 0`。
5. **隔离树 `XNU_TARGET_OS_OSX` 语法/宏对照编译（纯主机）**：使用 `tools/macos_research diff-master` 与 `diff-xnu` 量化 `10063.141.1` 在 `OSX` 目标下的未定义符号与额外依赖（零上板风险）。

## 4. 明确排除的技术路线

- 原生运行 `macOS 11–27` Apple Silicon 闭源 `arm64e` 系统镜像（缺 `FEAT_PAuth`）。【当前受阻】
- 通过异常陷入软件模拟 `PAC*` 指令运行 `arm64e` 系统代码（性能不可接受且违背安全边界）。【技术推测】
- 用 `Rk3588Xhci` 直接挂载 USB 大容量存储作为根盘（当前实现仅支持 hub 与 HID，不含 MSC/BOT/SCSI）。【源码确认】
- 套用 `EVB10` 64 GiB 参考分区表到本板 eMMC（会覆盖现有 Ubuntu `p2`）。【实机验证】
- 把 `iOS` 目标编出的 `r13b` 预链接内核直接拿去挂载 macOS 根盘或加载 macOS kext（缺 `XNU_TARGET_OS_OSX` 与对应虚表布局）。【源码确认】
