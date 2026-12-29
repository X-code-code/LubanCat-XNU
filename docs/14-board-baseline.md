# 14 LubanCat-4 V1 首次只读勘测

2026-12-29，通过已验证主机密钥的 SSH 连接，以普通用户读取现有 Ubuntu 的硬件信息。未写入板上文件、读取裸盘、安装软件、改变引导、重启或刷板。UEFI 和 XNU 仍未在本板运行。

**保留现有 eMMC 和 TF 卡。** 两者都有已挂载分区。参考布局与当前系统重叠，不能直接使用。

## 1. 板型和启动链

- 【实机验证】运行设备树的 model 为 `Embedfire LubanCat-4 V1`，首项兼容串为 `rockchip,rk3588s-lubancat-4-v1`。`ubuntuEnv.txt` 选择 `rk3588s-lubancat-4-v1.dtb`。当前为 Ubuntu 24.04.4 LTS、Linux 6.1.118 aarch64。尚未现场核对 PCB 丝印。
- 【实机验证】`/` 和 `/boot/firmware` 均来自 eMMC。Linux 未暴露 EFI 接口。启动分区的 `boot.scr` 为 1,608 字节，头部和载荷 CRC32 正确，脚本文本与 `boot.cmd` 一致。首段长度 `0x600`，第二个长度字为 `0x00000000`。脚本读取环境、内核、initrd、DTB 和覆盖层，调用 `booti`。
- 【技术推测】后续优先比对零终止词的 `boot-std.scr`。启动文件无法证明实际引导器位置和版本，也无法确认 `boot_targets`、加载地址、`fdtcontroladdr` 和 TF 扫描顺序。
- 【实机验证】`/fiq-debugger` 使用串口 2、1,500,000 波特、`uart2m0-xfer`。控制台为 `ttyFIQ0`，早期输出为 `uart8250,mmio32,0xfeb50000`。普通 `serial@feb50000` 节点禁用，指向另一组 M1 引脚。核对 UEFI 时应检查 M0 复用，外部 TTL 仍待验证。
- 【实机验证】Linux 报告全部 CPU 从 EL2 启动，PSCI 1.1 走 SMC，架构计时器 24 MHz。GICv3 分发器和重分发器基址为 `0xFE600000` 和 `0xFE680000`。

证据见本机 `boot-path.txt`、`boot-storage.txt`、`boot-kernel.txt`、`live-redacted.dts` 和 `inventory-v2.txt`。

## 2. 存储容量与冲突

【实机验证】`mmcblk0` 是不可移除的 eMMC，控制器位于 `0xFE2E0000`，驱动为 `sdhci-dwcmshc`。逻辑和物理扇区均为 512 字节。用户区有 122,159,104 个扇区，合计 **62,545,461,248 字节（58.25 GiB）**，不含两个独立的 4 MiB boot 区。Linux 协商到 HS400 Enhanced Strobe，设备树声明 8 位总线、最高 200 MHz。固件交接后的控制器状态待验证。

| 分区 | 首 LBA | 末 LBA（含） | 状态 |
|---|---:|---:|---|
| eMMC p1 | 32,768 | 1,081,343 | FAT，512 MiB，挂载到 `/boot/firmware` |
| eMMC p2 | 1,081,344 | 122,159,070 | ext4，当前根文件系统 |
| TF p1 | 32 | 62,410,751 | ext4，已挂载，DOS 分区表 |

【主机验证】使用 `tools/check_layout.py`，按 512 字节扇区、盘尾 33 扇区 GPT 预留复算。比较依据为参考布局的末扇区与 eMMC 总容量。

| 参考方案 | 最低字节数 | 相对本板总容量 | 与当前分区相交 |
|---|---:|---:|---|
| Orange Pi 5 | 68,988,977,664 | 缺 6,443,516,416 | p1、p2 |
| EVB10 | 62,537,056,768 | 余 8,404,480（8.015 MiB） | p2 |

EVB10 的 `userdata` 整段位于现有 Ubuntu 根分区内。**8.015 MiB 代表两种容量的差值，不能当作空闲空间。** 目前 p2 之后正好只剩 33 扇区。TF 卡总容量 31,954,305,024 字节，已有数据分区。本次未备份原始 GPT 或分区内容。

证据见 `boot-storage.txt`、`boot-path.txt`、`boot-kernel.txt` 和 `analysis.json`。参考布局见 [存储研究](07-emmc-feasibility.md)。

## 3. CPU、页大小与内存

【实机验证】8 核在线，CPU 0–3 为 A55，4–7 为 A76。Linux 频率策略对 0–3、4–5、6–7 三组给出的上限分别为 1.8、2.352、2.256 GHz。内核使用 4 KiB 页，编译配置启用了指针认证和 BTI 支持。`getauxval` 返回 `AT_HWCAP=0x119fff`、`AT_HWCAP2=0`，未公布 PACA、PACG 或 BTI。`/proc/cpuinfo` 与之相符。

【实机验证】2026-12-29 补测。确认 `HWCAP_CPUID` 后，将测试进程依次绑定到 CPU 0–7，通过用户态 MRS 读取 Linux 暴露的标识寄存器。每次核对实际 CPU 编号和 MIDR，0–3 为 Cortex-A55，4–7 为 Cortex-A76。AES 阳性对照与 HWCAP 一致。字段位置取自当前内核的 arm64 头文件，自测记录为本地 `cpuid.txt`。

| 能力 | 字段 | 8 次查询结果 |
|---|---|---|
| PACA，地址指针认证 | ISAR1.APA、API 和 ISAR2.APA3 | 全 0 |
| PACG，通用指针认证 | ISAR1.GPA、GPI 和 ISAR2.GPA3 | 全 0 |
| BTI，分支目标标识 | PFR1.BT | 全 0 |

【当前受阻】本板当前 Linux 用户态没有上述能力，继续普通 arm64 路线。Linux 可以对 EL0 可见的寄存器做汇总和过滤，绑核不能替代在 EL1/EL2 直接读取原始值。未测试认证或分支强制行为。也不能据当前页大小断言硬件缺少 16 KiB 粒度。

【实机验证】运行树 `/memory/reg` 按 64 位基址和长度解码，忽略零长度项，与内核早期内存日志相符。

| 首地址 | 末地址（含） | 长度 |
|---|---|---:|
| `0x00200000` | `0xEFFFFFFF` | 3,838 MiB |
| `0x100000000` | `0x1FFFFFFFF` | 4,096 MiB |
| `0x2F0000000` | `0x2FFFFFFFF` | 256 MiB |

三段共 8,190 MiB。内核另报告 8 MiB CMA，起点 `0x2FF800000`。Linux 内存范围包含保留或已占用区域，须获取 UEFI 内存图后再选连续窗口，同时检查 eMMC ADMA2 低地址缓冲区。保持板级草稿的 `dram_size=0x0` 和未定义的 `userdata`。

证据见 `inventory-v2.txt`、`cpu-memory-io.txt`、`boot-kernel.txt` 和 `analysis.json`。

## 4. 显示、供电与外设

- 【实机验证】当前输出为 VP2 → MIPI DSI0，1024×600p60。HDMI0 驱动已绑定，接口报告 disconnected，EDID 长度为 0。DP 也未连接。启动日志先出现 VOP 调频初始化告警，随后成功设置 DSI 模式。尚未验证 HDMI 出图。
- 【实机验证】传统 `gpu@fb000000` 禁用，实际启用 `gpu-panthor@fb000000`。Panthor 1.5.0 识别 Mali-G610，CSF 接口 v1.1.0。未执行 GPU 负载，未验证 Metal。系统识别 RK806，GPU 电源配置调压范围为 550–950 mV。七个热区采样约 31.5–33.3 °C。
- 【实机验证】处于 up 状态的 USB 网络设备经 EHCI 总线 4 的集线器连接，接口驱动 `aic8800_fdrv`，USB 枚举速率为 480 Mbit/s。板载 GMAC 当时为 down。另有 OHCI 总线上的 USB HID。VID/PID 留在本机，GMAC 驱动无法替代当前 USB 网络适配器的驱动。

证据见 `cpu-memory-io.txt`、`boot-path.txt`、`boot-kernel.txt` 和运行设备树。

## 5. 采集边界和下一步

【主机验证】原始 FDT 接口仅 root 可读。使用普通用户可见的 `/sys/firmware/devicetree/base` 和板上 DTC 1.7.0 重建 DTS/DTB，剔除序列号、本地 MAC 地址和完整启动参数，在内存中重新编译并回读。两份文件仅用于分析，不是原始固件备份。勘测文件和校验清单仅留在 Windows 的 Git 忽略目录。

【尚未确认】下一阶段优先采集正常开机串口记录，核对 U-Boot 版本、介质顺序和 M0 引脚。另行确认前不重启、不更换介质、不写盘。
