# r14 板载 eMMC 备份与完整系统镜像验收

2026-12-29，Run #12 之后的准备工作。未进行 Run #13，未写 eMMC 分区或改变默认启动。

## 板端状态

- 【实机验证】原 Ubuntu 的用户区为 62,545,461,248 B，即 122,159,104 个 512 B 扇区。`sfdisk --json` 和主 GPT 一致。p1 从 LBA 32,768 开始，占 1,048,576 扇区。p2 从 1,081,344 开始，覆盖到最后一个可用 LBA 122,159,070。前 16 MiB 含 GPT 和引导内容，不能当成可用空间。没有可直接放入完整系统镜像的空闲分区。
- 【实机验证】21:55 开始经 SSH 在线只读采集。两个硬件启动区各 4 MiB，内容全零，和旧副本一致。用户区至 9,441,378,304 B 时网络失联。22:06 通过串口读取 `/proc/net/wireless` 时，Ubuntu 6.1.118 报 `cmd queue crashed`，栈包含 `aicwf_get_wireless_stats`、`cmd_mgr_queue [aic8800_fdrv]` 和 `spinlock already unlocked`，随后内核 panic。该事件发生在 Linux。Wi-Fi 最初失联的诱因尚未确认。避免在驱动失联后重复查询无线统计。
- 【当前受阻】串口无进一步响应，USB 网卡离线，SSH 不通。需一次硬件复位或单独给板子重新上电，默认启动 Ubuntu。未验证自动恢复或实机还原。

## D 盘已有内容

- 【主机验证】原始 `.partial` 逐块复读，2,251 / 14,912 个 4 MiB 块符合清单。主 GPT 头与条目 CRC 正确，前 16 MiB 与旧备份相同。备份缺少大部分 ext4 根分区和尾部 GPT，**禁止用于整盘恢复**。硬件保护的 RPMB 不在普通块镜像范围内。
- 【主机验证】FAT32 分区完整，两个 FAT 表相同。`boot.scr`、两个 UEFI launcher、`EFI/UniXNU/unixnu.toml` 与 `EFI/UniXNU/payloads/kernel.macho` 的摘要符合历史清单和 [Run #12](44-r13c-8core-smp-live-verification.md) 记录。`fsck.fat` 在独立副本上仅清除偏移 65 的脏标记，复检 257 个文件，原件未改。
- 【主机验证】D 盘私有目录内的 `reacquire.py` 和 `test_reacquire.py` 已通过 7 项模拟测试。重启后从偏移 0 重新读设备，逐块比对旧缓存，对变化的块重新传输。接收文件单独创建，检查源端摘要、写后回读、主备 GPT 与原布局。实机重新采集尚未验证。
- 【主机验证】`be2721d` 修复 Windows 下临时文件无法再次打开的问题，并检查整扇区对齐、保护 MBR 覆盖、主备分区项数组的边界和原始内容。Windows 存储测试 10/10。隔离工作站 `make -j6 check` 通过，Python 128 项通过、2 项因缺少原始串口日志跳过，另有 5 项存储模型测试通过。

## 21H461 完整系统镜像

【主机验证】工作站 `experiments/r14-emmc-review/userdata` 生成 SHNGROOT v1 镜像，长 9,382,658,048 B，SHA-256 为 `fd43ee7035ce185ce4215ac93fdc006fd784a54b3b7442e21457c226cbe03093`。已逐窗口复核摘要。`Rk3588Emmc` 的 `f871660` 版本 `RootManifest.h` 接受实际镜像，拒绝容量少 512 B 或摘要被改动的样例。

| 驱动发布次序 | 窗口 | 偏移 B | 长度 B |
| --- | --- | ---: | ---: |
| 1 | SystemOS | 6,079,643,648 | 3,303,014,400 |
| 2 | OS | 1,048,576 | 6,077,580,800 |

【源码确认】`NativeEmmc.cpp` 第 988–991、1148–1151 行要求持久化 Data 预留 1 MiB 头和 64 MiB 间隔。按 2 GiB Data 容器估算，至少需要 8,948 + 64 + 1 + 2,048 = 11,061 MiB。12 GiB 只是主机试算容量。生成器附带的刷写命令不适用于当前板端布局。

## 继续条件

1. 【尚未确认】复位后检查 Ubuntu、分区布局和错误日志。优先稳定链路。在线读盘无法保证同一时间点的一致性，完整读回后仅在独立副本上做 FAT 检查、ext4 日志回放及 `e2fsck -fn`。若不一致则改用独立环境冷备。先验证独立救援路径，再考虑离线缩容演练。
2. 【源码确认】`CatWdtKeeper.c` 和 `NativeEmmc.cpp` 都定义了 `native_emmc_root_trusted`。集成时保留驱动真实实现并分离看门狗。`NativeEmmc::start` 默认另启 Data RAM 发布线程，保留 `rd=md0` 进行只读探测时须显式设 `emmc-data-ram=0`，避免争用 RestoreRamDisk。应先验证驱动链接、设备匹配和单一看门狗来源，再测试 `emmc=1`。当前 r13b 内核并未链接真实 eMMC 驱动。
3. 【尚未确认】板上真实 eMMC 读卡、完整 OS 根挂载、Data 和 SpringBoard 都待验证。当前实机基线仍是恢复系统的 `enable_usb` 检查点。
