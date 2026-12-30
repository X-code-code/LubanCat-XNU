# Run #13 · 原生 XNU 读取板载 eMMC 分区表

2026-12-30，LubanCat-4 V1，RK3588S，8 GiB。沿用 [Run #12](44-r13c-8core-smp-live-verification.md) 的 Ubuntu 默认启动和恢复 RAM 盘。下文时间按 Windows 工作机记录，板端系统时钟没有对齐。

**【实机验证】XNU 23.6.0 读取了本板 eMMC 的主 GPT 表头与分区条目。** 两项 CRC 均通过，盘标识、分区类型及 LBA 与 Ubuntu 备份一致。驱动报告 33 个块、34 条命令，无重试或失败。XNU 的根仍是内存中的 APFS 恢复卷。本轮未发布真实系统卷，未验证从 eMMC 启动完整 Apple 系统或持久写入。

## 备份与恢复边界

- 【主机验证】[上次中断](45-r14-emmc-backup-and-root-review.md)后从偏移 0 重新采集。源端逐块重读，旧缓存 2,251 块中只有 2,217 块匹配，34 块已重新传输。板端流摘要、D 盘完整回读、14,912 个 4 MiB 块校验一致。用户区 62,545,461,248 B，两个硬件启动区分别 4 MiB，均为全零。独立核对主备 GPT 和分区布局。未采集 RPMB。
- 【主机验证】Ubuntu 在线采集跨越多次文件系统写入。保留原件，在独立副本清除 FAT 脏位。ext4 回放日志后第五阶段检出位图及空闲计数不一致，仅修复副本，保留撤销记录。`fsck.fat -n` 和 `e2fsck -fn` 复检通过。`systemd`、`sshd` 和 `bash` 文件摘要与板上匹配。用修复副本和未变的头尾重新组装恢复镜像。
- 【主机验证】原始在线镜像和修复后的分区副本均保留在 D 盘。`Ubuntu-recovery.img.zst` 共 13,173,270,589 B，完整解压后 62,545,461,248 B，摘要与组装时一致。镜像头尾与原件对应区间的摘要相同，只有 FAT 和 ext4 两个区间发生变动。私有目录内有 `RECOVERY.sha256`、`recovery-verified.json` 和 `README-恢复说明.md`。
- 【尚未确认】文件系统结构检查无法保证正在变化的应用数据一致。未从独立介质实机还原。镜像、原始日志和设备标识不纳入版本控制。

## 临时启动

【主机验证】只使用 [公开存储头重编的 r15p](46-r15-independent-review.md)，内核 SHA-256 为 `d701eac91333749c7d5f74ac5375eb25b328df7aa9b2a96d7ba883a482015285`。原 `7f665cbe` 虚表错位，仍禁止使用。实验驱动尚未合入。

【实机验证】串口重插后先通过 1,500,000 baud、8N1 收到 Ubuntu 登录提示。启动前验证 GPT、原内核、ADT、TOML、两个 UEFI 启动器、`boot.scr`、TrustCache 和恢复盘摘要。

【实机验证】经内存暂存并验证候选文件，在 FAT 启动分区保留 Run #12 三项原件，临时切换内核、ADT 和 TOML。通过串口一次性选择 DSI0 启动器和手动 XNU 入口。没有修改 U-Boot 持久环境、`boot.scr`、分区表或 Ubuntu 默认启动路径。**只读范围指 XNU 的存储探测**。Ubuntu 下的临时部署与回退会写 FAT 文件及元数据。

保留 `rd=md0 sheng-smp=1 cat-wdt-kick=45` 及原显示参数，新增 `cpus=8 emmc=1 emmc-data-ram=0 emmc-data-persist=0`。禁用额外的 Data RAM 盘及持久化 Data。原 TrustCache 和 RestoreRamDisk 保持不变。

## 串口与交叉核对

【实机验证】原始串口记录 `logs/uart-r15p-ro-20261230-100432-835.log`，472,460 B，SHA-256 为 `f6687ca8f132fe2df933e2291bcb4c5fbdf8afefd520b5ea8a16a3aca8c5c1ef`。行号按原始 LF 计，忽略行内 CR。下表不含设备标识。

| 证据 | 观测值 |
| --- | --- |
| 2116 行起 | DarwinBoot 交接，出现 Darwin 23.6.0 和 XNU 启动日志 |
| 5615–5625 行 | 控制器 `0xfe2e0000` 长 `0x10000`，CMD13 返回 RCA 1、状态 `0x00000900`、state 4 |
| 主 GPT | 122,159,104 个 512 B 扇区，主表头位于 LBA 1，备用表头指针为 122,159,103，表头与条目 CRC 均通过 |
| 第一个分区 | `primary`，LBA 32,768–1,081,343，与 Ubuntu 的 FAT 启动分区一致 |
| 第二个分区 | `primary`，LBA 1,081,344–122,159,070，与 Ubuntu 的 ext4 根分区一致 |
| 读取统计 | 33 块、34 条命令、3,321 µs，重试、恢复、失败、控制器复位各 0 次 |
| 5704、5722、6054 行 | `BSD root: md0`，`md0s1 mount-complete volume ramdisk`，`restored_external` 到达 `enable_usb` |
| 6076、6083、6138 行 | 喂狗 9/9 后结束 45 秒窗口，显示服务持续到 120 秒，随后再次出现 U-Boot SPL |

【实机验证】`no partition named "userdata"` 符合原盘布局。33 块对应一个主表头和 128 × 128 B 的条目数组。仅凭主表头中的备用位置不能证明 XNU 读取过备用表头。备用 GPT 另由主机及回退后的 Ubuntu 复核。

【实机验证】3 个外部 TrustCache 全部载入。引导核 4 与 `armcpu` 报告 `running` 的 0、1、2、3、5、6、7 共 8 核。GOP 为 1024 × 600，显示服务达到 stage 10，120 秒时仍为 2 个客户端、5 次调用、0 帧，选择器 12/28 仍报错。未确认面板画面、触控或 USB 可用性。

【主机验证】本机重跑串口分阶段诊断 15 项、基础串口 10 项和 GPT 10 项测试，35/35 通过。`python3.11 -B scripts/remote/diagnose_xnu_serial.py --log <本地日志>` 返回 `XNU userspace`，唯一标记为 `F07_WATCHDOG_RESET`。结合停喂日志与串口监视器从内核交接到再次输出 SPL 约 138 秒的时间差，符合预期复位。未见 XNU panic。

## 回退和下一步

【实机验证】复位后默认 Ubuntu 6.1.118 和 SSH 恢复。还原 Run #12 的三个文件并再次验证摘要，只清理本轮临时副本。两个启动器、`boot.scr`、TrustCache、恢复盘均与试验前一致。板上前 16 MiB 与末尾 16,896 B 的 SHA-256 分别与 D 盘原件对应区间一致。根盘仍为 `mmcblk0p2`，启动分区为 `mmcblk0p1`。

【实机验证】本次 Ubuntu 内核日志的 `sda` 离线读错指向 4.05 MB 的 AIC USB 设备，未见 `mmcblk0` 的 I/O 错误。摄像头初始化和等待网络上线服务失败，前两次启动也有相同服务失败记录。NetworkManager 和 SSH 当前均处于 active。未调整这些服务。

【尚未确认】下一步先从独立救援介质冷启动，验证可以在 eMMC 未挂载时读取备份和核对目标容量，再做离线冷备及副本缩容演练。之后才评估单独的 `userdata` 区域和只读系统窗口。当前没有可直接写入的空闲分区。完整 iPadOS 用户态、macOS 二进制兼容性、eMMC 大范围读写和异常恢复仍需分别验证。
