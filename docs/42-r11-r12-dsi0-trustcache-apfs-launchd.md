# 42 · `r11`/`r12` 四轮实机突破：DSI0 GOP、真实 TrustCache、APFS 挂载与 `launchd`/`restored_external` 用户态启动

日期：2026-12-29。范围：在野火 LubanCat-4 V1（RK3588S，8 GiB LPDDR4X，64 GB eMMC）上完成 Run #5 至 Run #8 共 4 轮实机 `COM7`（`1500000 8N1`）验证，并在隔离工作区 `experiments/r12-nomockfs/` 完成 `CONFIG_XNU_SOURCE_MOCKFS=n` 重建、预链接与 3 模块 TrustCache 封装。未改动 `boot.scr`、GPT、分区表或原版 `uefi-launcher.img`（`d612c243…974f`）；未推送 GitHub。

## 1. 四轮实机总览

| 轮次 | 启动器与载荷 | 串口日志（Git 忽略） | 大小 / 行数 / SHA-256 前缀 | 实机到达最高阶段 | 关键结论 |
| --- | --- | --- | --- | --- | --- |
| Run #5 | `uefi-launcher-dsi0.img`（旁路共存） | `logs/uart-dsi0-uefi-20261229-195407-933.log` | `124,450` B / `2,105` 行 / `2b98e3ee…efcc` | `UniXNU` `1024×600` 菜单 | 【实机验证】`MIPI0` `vp2` `1024×600p60`、`344460 Kbps×4`、`[DSI0] Panel power/reset/backlight enabled`；按键 `3` 正常重启回 Ubuntu |
| Run #6 | `uefi-launcher-dsi0.img` + `pkg-tc-only` | `logs/uart-r11-tc-only-20261229-200107-606.log` | `425,898` B / `5,797` 行 / `218ebc5f…cd97` | `XNU kernel_bootstrap`（无根盘终点） | 【实机验证】GOP 交接 `base=0xEE480000`、`1024×600`、`row=4096`、`32bpp`；真实 `21H461` 外部 TrustCache `2/2` 加载成功；无根盘按预期止于 `IOKitBSDInit.cpp:984` |
| Run #7 | `uefi-launcher-dsi0.img` + `pkg-ramroot-serial`（`176 MiB` `RestoreRamDisk.apfs.img`） | `logs/uart-r11-ramroot-20261229-200446-566.log` | `431,143` B / `5,936` 行 / `a16cfb26…434a` | `BSD root: md0` → `load_init_program` | 【实机验证】挂载 `md0` 后于 `load_init_program("/sbin/launchd")` 报 `errno 8`（`ENOEXEC`）`@kern_exec.c:8264`；已定位为 `r10` 内核启用了 `CONFIG_XNU_SOURCE_MOCKFS=y` 抢占 `apfs` |
| Run #8 | `uefi-launcher-dsi0.img` + `pkg-r12-nomockfs-tc3` | `logs/uart-r12-nomockfs-tc3-20261229-201810-193.log` | `456,147` B / `6,466` 行 / `e9689b45…ff6a` | **`XNU userspace`（`launchd` → `restored_external`）** | 【实机验证】`3/3` TrustCache 加载、`apfs_vfsop_mountroot` 挂载 `md0s1`、`launchd[1]` → `libignition` → `restored_external[3]/[6]` 监听 `[::]:5000`/`[::]:62078` 并抵达 `MAIN:[0x040E] enable_usb`；**全程无 kernel panic**，运行满 `89.5 s` 后由 DW WDT 复位回 Ubuntu 启动流程 |

> 边界说明：Run #5–#8 期间操作方处于远程环境，无法目视面板物理亮度与显示画面。`MIPI0`/`VP2`/`DCPHY`/`PWM2`/`GOP` 软件初始化为【实机验证】，面板实际肉眼可见效果仍为【尚未确认】。

## 2. Run #5：独立 `uefi-launcher-dsi0.img` 实机串口结果

- 【实机验证】通过 U-Boot `bdinfo` 读取动态 `fdt_blob=0xeb9f9978`，`fatload mmc 0:1 0x0a000000 uefi-launcher-dsi0.img` 并 `booti`：
  - `UEFI firmware (version 189a9d3-unixnu-dsi0 built at 18:08:21 on Dec 29 2026)`
  - `DetectDisplays: MIPI0 status: Success` / `DetectDisplays: Primary: MIPI0`
  - `[INIT]VOP update mode to: 1024x600p60, type: MIPI0 for VP2`
  - `fin=24000000, req_rate=344460000` / `fout=344460000, prediv=3, fbdiv=344`
  - `final DSI-Link bandwidth: 344460 Kbps x 4`（与实机 Linux `dmesg` 的 `344453 x 4 Kbps` 偏差 `0.002%`）
  - `[DSI0] Panel power/reset/backlight enabled`
  - `UNIXNU: ui: graphics 1024x600, scale 1, landscape layout, default theme`
  - 菜单保持安全默认（`default 0 'exit', timeout -1 ms, input yes`），发送按键 `3` 正常 `reset` 返回 Ubuntu。

## 3. Run #6：`pkg-tc-only` 实机验证 GOP 交接与真实 TrustCache

- 【实机验证】在 `uefi-launcher-dsi0.img` 下选取 `xnu-diag`：
  - `FSOpen: Open '\EFI\UniXNU\Payloads\kernel.macho.trustcache' Success`
  - `DARWINBOOT: video base=0xEE480000 display=1 row=4096 width=1024 height=600 depth=32`
  - `attempting to load 2 external trust cache modules` → `loaded external trust cache module: 0` → `loaded external trust cache module: 1` → `completed loading external trust cache modules`
  - 后续顺利通过 `OSKextRemoveKextBootstrap`、`machine_lockdown`、`PE_lockdown_iokit`、`AppleFSCompressionTypeZlib`、`apfs-2236.140.6`，因无根盘按预期止于 `Failed to mount root device @IOKitBSDInit.cpp:984`（`diagnose_xnu_serial.py`：`highest='XNU kernel_bootstrap'`、`matched_fault_ids=['F08_EARLY_PANIC', 'F10_NO_ROOT_DEVICE']`）。

## 4. Run #7：`/sbin/launchd` `errno 8`（`ENOEXEC`）根因闭环

- 【实机验证】`pkg-ramroot-serial` 加载 `176 MiB` `RestoreRamDisk.apfs.img`（`scratch-data.img`，`aadb59ed…fc05`）并传 `rd=md0`：
  - `Added memory device md0/rmd0 (03000000/0E000000) at FFFFFFF0082A8000 for 000000000B000000`
  - `BSD root: md0, major 3, minor 0`
  - `Serial keyboard started`
  - `load_init_program: attempting to load /sbin/launchd` → `failed loading /sbin/launchd: errno 8` → `panic(cpu 0 caller 0xfffffff0077116fc): Process 1 exec of /sbin/launchd failed, errno 8 @kern_exec.c:8264`
- 【主机验证 + 源码确认】解析 `RestoreRamDisk.apfs.img` APFS B-tree 并解压全部 `decmpfs` type `4` 可执行文件，排除架构与压缩问题：
  - 容器内常规文件统计：`UF_COMPRESSED + decmpfs type 4`（zlib 资源叉）`508` 个、`type 9` `320` 个、未压缩 `11` 个；`268` 个资源叉 Mach-O 全部为普通 `arm64`（`0x100000c / 0x0`）。
  - `/sbin/launchd`（inode `809`，`mode=0100755`，`bsd_flags=0x20`）为 `561,856` B 普通 `arm64` `MH_EXECUTE`（`com.apple.xpc.launchd`，`cdhash=1d52c697…df18`，**已在 `StaticTrustCache` 中**）；`/usr/lib/dyld`（inode `841`）为 `937,056` B `MH_DYLINKER`；`/usr/lib/libSystem.B.dylib`（inode `913`）存在。
  - **TrustCache 覆盖审计（全部 `268` 个 Mach-O）**：`Static` 命中 `38`、`Cryptex1 System` 命中 `2`、**仅 `RestoreTrustCache` 命中 `228`**（含 `libSystem.B`、`libdyld`、`libsystem_*`、`com.apple.restored_external`）。
  - **真正导致 `errno 8` 的根因**：`r10` 预链接内核沿用了 `lubancat4_defconfig:5` 的 `CONFIG_XNU_SOURCE_MOCKFS=y`（而 `UniXNU-orangepi5` 与 `UniXNU-evb10` 均为 `n`）。在 XNU `bsd/vfs/vfs_conf.c:196-213` 中，`mockfs` 处于静态 `vfstable[]`；`apfs_module_start` 动态注册排在其后。`mockfs_mountroot` 在 `md0` 上无条件挂载成功，日志也因此缺失 `apfs_vfsop_mountroot` 输出；`mockfs_vnops.c:135,189` 把 `/sbin/launchd` 映射到 `md0` 偏移 `0` 的原始 APFS 容器头（非 `MH_MAGIC_64`）并返回 `VREAD|VWRITE|VEXEC`，`exec_activate_image` 全部 activator 返回 `-1`，在 `kern_exec.c:2367` 转为 `ENOEXEC`（`errno 8`）。

## 5. `r12-nomockfs` 重建、3 模块 TrustCache 与主机验收

- 【主机验证】在隔离目录 `experiments/r12-nomockfs/`（不改动 `experiments/r2/`、`r9/`、`r10-review/`、`r11-*` 与 `third_party/`）基于 `r2` 树副本以 `XNU_SOURCE_MOCKFS=0` 重建（其余 `XNU_*` 开关保持一致，耗时 `1m07s`）：
  - 原生内核 `mach.development.bcm2837.unstripped.noctf`：`18,170,424` B，SHA-256 `e208a858d49e3a397a18078bc8f5f270244132d81ce4956d8835149be366823c`；确认 `_mockfs_mountroot`、`_mockfs_vfsops`、`_mockfs_vnodeop_opv_desc` 均已消失，7 项 prelink/安全/VFS 关键导出全部存在，`undef_count=0`。
  - 经 `analyze_prelink.py` 对 `21H461` `kernelcache.decompressed`（`f18b4df8…9de7`）重新预链接，全部检查 `pass=true`：`kernel-nomockfs.macho` `51,015,680` B，SHA-256 `b28406acd4dbf62aa942cd2b41f6fbb7c8ac457843e27b9fc9e479c0d0ae8d17`（`mockfs_mount=0`、`mockfs_vfsops=0`、`apfs_module_start=1`、`-restore=8`）。
- 【主机验证】构建 `21H461-trustcache-with-restore.bundle`（`67,792` B，SHA-256 `abff642e324ef7cd6ffac94e877e3253397532b0b9241be21d4b03ffe14fecfa`，条目 `[2478, 76, 267]`）：
  - 模块 `0`（`StaticTrustCache`）与模块 `1`（`Cryptex1_SystemTrustCache`）与官方 `21H461-trustcache.bundle` 逐字节一致。
  - 模块 `2` 对 Apple 签名的 `RestoreTrustCache.bin`（IM4P `rtsc`，payload version `1`、UUID `cfc8a0d56fb24d6c8b9bd3976ce18057`、`267` 项、`22 B`/项、`hash_type=2`、`flags=0`）按上游 `trust-append-module.py` 格式做无损容器升级为 version `2`（`24 B`/项，补 `constraint_category=0, reserved=0`），**零伪造哈希**。
  - 直接编译执行 `DarwinBoot.c` 原函数通过 `ValidTrustCaches(67792)=1`。
- 【主机验证】产出两份独立候选包（均保持 `cpus=1 sheng-smp=0 startup_debug=1 kt_fixed_zones=120 rd=md0`、不传 `amfi_get_out_of_my_way=1` 或 `amfi_allow_any_signature=1`），均通过 `build_diag_payload.py`（`--merge-os-adt --require-os-adt`）及 `verify_darwinboot_payload.py` 上游 DarwinBoot C 与 15/15 实机 `MEMMAP` 回放（候选 `[0x4027c000, 0xc027c000)`）：
  - `pkg-r12-nomockfs-tc3`：`kernel.macho.adt` `13,840` B（`9b8772be…2cd0`），`unixnu.toml` `869` B（`1ac6d538…8d75`）。
  - `pkg-r12-nomockfs-tc3-restore`（附加 `-restore`，备用未部署）：`kernel.macho.adt` `13,840` B（`e755b4e0…1c56`），`unixnu.toml` `878` B（`714dbd67…459e`）。

## 6. Run #8：`pkg-r12-nomockfs-tc3` 实机抵达 `launchd` 与 `restored_external`

- 【实机验证】备份板端 `r11` 载荷至 `~/cat-backup-r11-ramroot/` 后部署 `pkg-r12-nomockfs-tc3`（复用板端既有 `scratch-data.img`，5 文件 SHA-256 逐项一致，`TOTAL_FILES=250`，`/boot/firmware` 可用 `210M`）。完整 `COM7` 日志核心序列如下：
  - `attempting to load 3 external trust cache modules` → `loaded external trust cache module: 0 / 1 / 2` → `completed loading external trust cache modules`。
  - `apfs_vfsop_mountroot:2965: apfs: mountroot called!` → `container_rootmount:2531: boot from ramdisk /dev/md0` → `handle_mount:817: md0s1 vol-uuid: 9071148B-B025-402D-AD7A-48464D8B5FFF block size: 4096 block count: 45056` → `md0s1 mount-complete volume ramdisk`。
  - `load_init_program: attempting to load /sbin/launchd` → `Darwin Ignition Sequence Version 1.0.0`（`libignition-56~62436`）→ `hello from launchd.1` → `ignition sequence complete`。
  - `com.apple.xpc.launchd`: `hello, launchd UUID: 4B525992-8C69-315E-A51A-CC9433E45B51` → `Darwin Bootstrapper Version 7.0.0` → `Restore environment starting.` → 完成 `commit-boot-mode`、`init-with-data-volume`、`fixup-mobile-tmp` 等早期启动任务。
  - 经 `xpcproxy[3]` 拉起 `com.apple.restored_external`（`[3]`/`[6]`）：`CHECKPOINT` 依次通过 `set_progress_0 [0x0406]`、`start_gasgauge_thread [0x0407]`、`listen_for_log_client [0x0408]`（`[::]:5000`）、`create_listen_socket [0x040D]`（`[::]:62078`）、`update_root_mount [0x0404]`、`disable_watchdog [0x0405]`、`usbcretimer_dfucheck [0x0410]`，进入 **`MAIN:[0x040E] enable_usb`**（`enabling USB (blocking) with description: standardRestore`）。
  - **显示链路缺口实测印证**：`unable to get display list` → `unable to get framebuffer` → `ramrod_display_set_granular_progress_forced: 0.000000`。
  - **全程无 kernel panic**；在 `enable_usb` 阻塞等待期间运行满约 `89.5 s`（`t=3.5s` 至 `t=93s`），由 DW WDT `0xFEAF0000` 复位回到 U-Boot 并启动 Ubuntu。
- 【主机验证】`diagnose_xnu_serial.py` 回放 Run #8：`highest_stage='XNU userspace'`、`matched_fault_ids=['F07_WATCHDOG_RESET']`、`bsd_root_seen=True`、`launchd_seen=True`、`gui_compositor_seen=False`、`springboard_seen=False`、`post_handoff_resets=1`。
- 【尚未确认】日志末尾 Ubuntu 已正常引导至 `[4.386704]`（网络接口驱动探测阶段），但捕获结束后的两次 SSH 连接在 banner exchange 超时，板端在线状态待用户侧复查（`/boot/firmware/EFI/UniXNU/` 载荷变更不影响默认 Ubuntu 启动）。

## 7. 当前阻断与下一步

1. **【当前受阻】持续保活**：无 `0xFEAF0000` DW WDT 内核喂狗驱动，到达用户态后固定在 `~89.5 s` 硬件复位；下一步需接入独立受限 DW WDT keeper（参考 `docs/33`、`docs/41`）。
2. **【当前受阻】内核显示驱动**：`restored_external` 已打印 `unable to get framebuffer`；下一步需评估并移植 `GopFramebuffer` / `NativeLegacyDisplay`（基于已实测 `0xEE480000` `1024×600` `32bpp` GOP），以及可选的 `evb10-vc-mirror.patch` 以在屏幕显示启动日志。
3. **【当前受阻】完整系统根盘与输入**：`RestoreRamDisk` 仅含恢复环境（无 `backboardd`/`SpringBoard`）；冲击完整 iPadOS 需另行审批不覆盖 Ubuntu 的 eMMC 存储方案（`< 4 GiB` ADMA2 约束，参考 `docs/07`、`docs/41`），并评估 `Rk3588Xhci` / `GT911`（V1 `i2c5 0x5d`，`reset=GPIO1_PA0`，`irq=GPIO0_PC5`）与多核 `sheng-smp=1`。
4. **【待固化】主线板级配置**：确认是否将 `board/lubancat4/configs/lubancat4_defconfig` 中的 `CONFIG_XNU_SOURCE_MOCKFS` 由 `y` 同步调整为 `n`（并移除 `build-mockfs-fixture.py` 依赖），本轮尚未改动主线 `board/lubancat4/` 安全占位。
