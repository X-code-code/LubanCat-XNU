# 工程路线

1. 【已完成·主机验证】核对本机、SSH 免密、cgroup 资源隔离、单向源码同步与上游锁定。
2. 【已完成·主机验证】审计 `edk2-rk3588-lubancat4`，并无 `sudo` 编通基础 UEFI 与集成 `UniXNU`/`DarwinBoot` 的 `-L` 链式启动器版（`uefi-launcher.img`，剔除 `NorFlashDxe`，见 `docs/10`、`docs/11`）。
3. 【已完成·主机验证】无 `sudo` 集齐全部 UniXNU Linux XNU 构建工具链（含带 `__builtin_xnu_type_*` 补丁的定制 `clang-24`，仅 GPU 阶段 `rustc`/`cargo` 未装，见 `docs/12`）。
4. 【已建立雏形·主机验证】设计 `board/lubancat4/`（`UniXNU` schema v2 草稿，保留未知内存与存储占位），通过配置解析与 DTS 拓扑检查（见 `docs/13`）；已在独立完整树上重放并验证全部 71 项 XNU 补丁（见 `docs/18`），并完成 `XNU_BOOTSTRAP=1` 真实对象编译（1,010 个 arm64 对象，停于 `native_emmc_root_trusted` 配置/补丁不一致与待构建 archive，见 `docs/19`），并在补齐真实归档后于独立树完成 `XNU_BOOTSTRAP=0` 完整链接，产出 arm64 `MH_EXECUTE` 原生内核（`mach.development.bcm2837.unstripped.noctf`，18,165,728 B，0 未定义符号，见 `docs/26`）；尚未 prelink/打包/启动，组件版本 pin 不一致待统一。主机侧第 3–8 轮已完成启动链/产物检查、MEMMAP 与内存/DMA 模型、只读 GPT 存储模型、默认检查加固、只读探针与串口日志解析、显示/GPU/USB/网络差异分析（见 `docs/20`–`docs/25`）。第 9 轮在隔离树从空 staging 完成两次可重复的 source 模式内核构建/封装（1,010 对象、0 未定义符号、POST HMAC 匹配，见 `docs/29`），并完成 Image4/AMFI/TrustCache 初始化审计（`docs/30`）、早期串口与首个故障点审计（`docs/31`）、看门狗交接审计与独立受限方案主机模型（`docs/32`）及组件版本治理审计（`docs/33`）；source 内核当前仍受真实 Image4/AMFI 提供者缺失阻断，无看门狗独立内核 keeper 实现，尚未上板。
5. 【待硬件阶段】在保留板上 Ubuntu 的前提下只读采集运行设备树、内存、串口、eMMC 真实字节容量与逻辑扇区大小、CPU 特性寄存器及硬件修订版本（LubanCat-4 vs V1）。
6. 【待硬件阶段】准备可恢复的外部 TF 卡启动器实验（不动板载 eMMC 与引导程序），取得串口 `CatintoshProbe.efi` 寄存器与 UEFI `MEMMAP:` 证据。
7. 【待硬件阶段】验证最小 XNU 启动链、UART2、定时器、GICv3、EL2→EL1、8 核 SMP 与 `< 4 GiB` 内存窗口。
8. 【待硬件阶段】先用内存根盘隔离故障，再分别验证 `Rk3588Emmc` 只读挂载、HDMI 显示、USB 输入与网络；持久化写入前必须具备完整备份与恢复方案。
9. 【待硬件阶段】依据实测 `ID_AA64ISAR1/2_EL1`、ABI 与驱动进展决定是否进入 iPadOS 17.7.11、Mali-G610/Metal 和 macOS 可行性闭环。

每一步都要保存日志、版本与 SHA-256，未验证的目标不得标为已支持。详细退出判据见 [docs/08-development-roadmap.md](docs/08-development-roadmap.md)。
