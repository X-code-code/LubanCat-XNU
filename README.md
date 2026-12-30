# Catintosh · LubanCat-XNU

在野火 LubanCat-4 V1（RK3588S，8 GiB LPDDR4X，64 GB eMMC）上研究从 UEFI 到原生 XNU 的启动路径。最终目标是 macOS，当前以 iPadOS 17.7.11（`arm64`，4 KiB 页）验证启动链和驱动。

**【实机验证】[Run #13](docs/47-run13-r15p-emmc-read.md) 的 XNU 23.6.0 已读取板载 eMMC 的主 GPT，分区布局与 Ubuntu 一致。** [Run #12](docs/44-r13c-8core-smp-live-verification.md) 的 8 核、显示 stage 10 和恢复用户态 `enable_usb` 均复现。测试后已回到 Ubuntu。完整 Apple 系统根盘、桌面及 GPU 尚未验证。板级草稿不可直接烧录。

## 快速入口

- 交接与进度：[PROJECT_STATUS.md](PROJECT_STATUS.md)
- 工程路线：[ROADMAP.md](ROADMAP.md)
- 协作与安全约定：[AGENTS.md](AGENTS.md)（执行前必读）
- 变更记录：[CHANGELOG.md](CHANGELOG.md)
- 板级适配雏形：[board/lubancat4/README.md](board/lubancat4/README.md)

## 技术研究文档

- [01 环境审计与资源基线](docs/01-environment-audit.md)
- [02 远程开发与单向同步流程](docs/02-remote-development.md)
- [03 UniXNU 架构与启动链解析](docs/03-unixnu-architecture.md)
- [04 RK3588 / RK3588S 公共支持分析](docs/04-rk3588-support.md)
- [05 参考开发板与 LubanCat-4 对比分析](docs/05-board-comparison.md)
- [06 iPadOS 与现代 macOS 移植可行性评估](docs/06-macos-feasibility.md)
- [07 eMMC 存储驱动与容量布局可行性分析](docs/07-emmc-feasibility.md)
- [08 分阶段开发路线图](docs/08-development-roadmap.md)
- [09 风险登记册](docs/09-risk-register.md)
- [10 LubanCat-4 专用 EDK2 仓库深度研究](docs/10-lubancat-edk2-research.md)
- [11 EDK2 交叉编译记录](docs/11-edk2-build.md)
- [12 XNU Linux 工具链评估与搭建](docs/12-xnu-linux-toolchain.md)
- [13 LubanCat-4 板级适配雏形设计](docs/13-lubancat-board-port.md)
- [14 LubanCat-4 V1 首次只读勘测](docs/14-board-baseline.md)
- [15 ARM64 CPU 特性与特权级检测审计](docs/15-arm64-cpu-feature-audit.md)
- [16 MMU 页粒度、地址宽度与 UniXNU 页表分析](docs/16-mmu-granule-analysis.md)
- [17 ARM64e 与现代 macOS 硬件可行性定论](docs/17-arm64e-hardware-feasibility.md)
- [18 XNU 完整工作树与 71 项补丁逐项重放验证](docs/18-xnu-patch-verification.md)
- [19 独立 XNU 树 Bootstrap 真实编译记录](docs/19-xnu-bootstrap-compile.md)
- [20 DarwinBoot→XNU 启动链逐段核对与离线产物检查](docs/20-boot-chain-audit.md)
- [21 DTS/ADT、内存窗口与 DMA 模型及离线 MEMMAP 解析](docs/21-dts-adt-memory-model.md)
- [22 eMMC 只读适配、GPT/分区与根窗口数据模型](docs/22-emmc-gpt-readonly-model.md)
- [23 可复现主机检查、自动化回归与资源/错误传播校验](docs/23-reproducible-build-regression.md)
- [24 UEFI 只读探针审计、主机模拟报告与串口日志离线解析器](docs/24-uefi-probe-serial-parser.md)
- [25 显示、GPU、USB、网络源码差异分析与离线小测试](docs/25-display-gpu-usb-net-diff.md)
- [26 独立 XNU 树完整内核链接（Bootstrap=0）执行记录](docs/26-full-kernel-link.md)
- [27 LubanCat-4 V1 首次串口、UEFI 启动与特权级探针实测](docs/27-first-real-uefi-and-probe.md)
- [28 首次 XNU 启动前复核、内存窗口及 DarwinBoot 主机验证](docs/28-native-handoff-review.md)
- [29 最小单核 XNU 诊断启动载荷准备与离线复核](docs/29-minimal-xnu-diag-payload.md)
- [30 第 9 轮：独立 source 模式 XNU 内核构建与验证](docs/30-source-crypto-kernel.md)
- [31 Source 内核的 Image4 / AMFI / TrustCache 初始化审计](docs/31-image4-amfi-trustcache-audit.md)
- [32 早期串口启动参数与 __start→首个故障点审计](docs/32-early-serial-and-first-fault.md)
- [33 DW 看门狗交接审计与独立受限喂狗方案的主机模型](docs/33-watchdog-handoff.md)
- [34 可复现 source 构建与组件版本治理审计](docs/34-reproducible-source-build-and-version-governance.md)
- [35 两次 XNU 实机复核与第 10 轮预链接分工](docs/35-r10-prelink-plan.md)
- [36 第 10 轮离线与真实 21H461 预链接验证](docs/36-r10-offline-prelink.md)
- [37 单核启动诊断分层、TrustCache 附件一致性与首个定时器中断观测方案](docs/37-single-core-diagnostics-and-timer-observation.md)
- [38 `r10` 首次实机启动（corecrypto 69 ms + AppleImage4）与 OS-ADT 缺项修复](docs/38-r10-first-prelinked-boot-and-os-adt.md)
- [39 `r10-adt` 第四次实机启动：越过 `PE_lockdown_iokit` 进入 `bsd_init` 与等待根盘](docs/39-r10-adt-bsd-init-and-root-wait.md)
- [40 LubanCat-4 V1 MIPI DSI0 屏幕参数勘测与独立 `uefi-launcher-dsi0.img` 构建](docs/40-dsi0-panel-and-uefi-launcher.md)
- [41 `r11` 整晚闭环：苹果标与显示机制审计、真实 `21H461` IPSW/TrustCache/RAMDisk 载荷及支撑项审阅](docs/41-r11-overnight-ramroot-display-audit.md)
- [42 `r11`/`r12` 四轮实机突破：DSI0 GOP、真实 TrustCache、APFS 挂载与 `launchd`/`restored_external` 用户态启动](docs/42-r11-r12-dsi0-trustcache-apfs-launchd.md)
- [43 `r13` 实机验证：受限 DW 看门狗保活、`IOMobileFramebufferLegacy` 上线及存储/触控/多核路线审计](docs/43-r13-wdt-keeper-display-and-storage-plan.md)
- [44 Run #12（`r13c-smp`）：LubanCat-4 V1 全部 8 核 SMP 实机上线验证](docs/44-r13c-8core-smp-live-verification.md)

### macOS 兼容性与图形桌面专题研究

- [验收摘要（REVIEW_SUMMARY）](docs/research-macos/REVIEW_SUMMARY.md)
- [01 macOS 版本矩阵](docs/research-macos/01-macos-version-matrix.md) · [02 ARM64 兼容性](docs/research-macos/02-macos-arm64-compatibility.md) · [03 XNU ABI 差异](docs/research-macos/03-xnu-macos-abi-gap.md) · [04 用户空间依赖](docs/research-macos/04-macos-userspace-dependencies.md) · [05 图形桌面链路](docs/research-macos/05-macos-graphics-bringup.md) · [06 移植路线图](docs/research-macos/06-macos-porting-roadmap.md) · [07 证据与参考索引](docs/research-macos/07-evidence-and-references.md)
- 离线只读分析工具：[tools/macos_research/](tools/macos_research/cli.py)（测试：`tests/test_macos_research.py`）
- [45 r14 板载 eMMC 备份与完整系统镜像验收](docs/45-r14-emmc-backup-and-root-review.md)
- [46 r15 独立验收与存储驱动虚表错位](docs/46-r15-independent-review.md)
- [47 Run #13 原生 XNU 读取板载 eMMC 分区表及 Ubuntu 备份核验](docs/47-run13-r15p-emmc-read.md)
- [48 R16-C 独立救援路径与 ext4 离线缩容演练](docs/48-rescue-rehearsal.md)
- [49 R16-A 板载 eMMC 布局只读试算](docs/49-emmc-layout-planner.md)
- [50 Mali-G610 GPU 专项 G0 离线勘测与参考驱动差异](docs/50-gpu-bringup.md)
- [51 Mali-G610 G1 首次只读探测门禁与原型验证](docs/51-gpu-first-probe.md)
- [52 Mali-G610 G2 最小上电与单次 `GPU_ID` 只读验证方案（评审稿）](docs/52-gpu-g2-power-and-id-plan.md)

## 约束提醒

- Windows `<LOCAL_ROOT>`（`main`）为唯一源码主线；Ubuntu 工作站 `<REMOTE_ROOT>` 仅保存逐提交快照、第三方依赖、项目内工具链与构建输出。
- 严格区分 Orange Pi 5、Orange Pi 5 Plus、EVB10 的参考结果与 LubanCat-4 的本板验证结果。
- 第三方源码、固件镜像、大型编译产物、日志和凭据不进入 Git。不要向公开仓库推送本地记录。
