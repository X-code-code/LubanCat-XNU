# `r13` 实机验证：受限 DW 看门狗保活、`IOMobileFramebufferLegacy` 上线及存储/触控/多核路线审计

日期：2026-12-29
目标板：Embedfire LubanCat-4 V1（RK3588S，8 GiB LPDDR4X，64 GB eMMC，`DSI0` `1024×600@60Hz`）
主线基线：`484aeb8`（未推送 GitHub；未改 `boot.scr`/GPT/分区/原版 `uefi-launcher.img`；`board/lubancat4/board.toml` 保持 `example = true`、`dram_size = "0x0"`、无 `[userdata]`）

## 1. 结论摘要

- **【实机验证】受限 DW WDT 保活器通过两轮连续验证（Run #10 `150 s`、Run #11 `60 s`）**：`cat-wdt-kick=150` 与 `cat-wdt-kick=60` 均每 `5,000 ms` 仅向 `0xFEAF0000` 写入 `CRR=0x76`，将 `CCVR` 从约 `0x78d892xx` 重置回 `0x7ffffffe`，到期停喂后分别于 `t=246 s` 与 `t=156 s` 触发预期硬件复位（均符合 `N + 89.5 + ~6.5 s`）。全程无 panic、无 `AMFI: No PMGR?`。
- **【实机验证】`IOMobileFramebufferLegacy`（`NativeLegacyDisplay`）在 `0xEE480000` `1024×600` 实机注册上线**：Run #11（`r13b-v2-display`）达 `stage 10 meta 0 init 1 size 0x2ef8 parent 1 probe 1 start 1 dt 1`，`IOSurface kext 0 found 1 video 0xee480000+0x258000 gop map 0xfffffff1e0f57850 1024x600`。此前 Run #8–#10 的 `unable to get display list` 与 `unable to get framebuffer` 全部消失，Apple 签名 `restored_external[6]` 成功打开 2 个 `IOMobileFramebufferUserClient` 实例并完成 5 次调用。
- **【尚未确认】物理屏幕肉眼画面**：因远程会话无法目视 MIPI 面板，Run #9–#11 的文字镜像与帧缓冲物理显示效果仍标注为【尚未确认】。
- **【源码确认 / 主机验证】主线收紧与支撑项审阅完成**：`lubancat4_defconfig` 切换 `CONFIG_XNU_SOURCE_MOCKFS=n`、新增无损 `RestoreTrustCache` v1→v2 追加脚本 [append_restore_trustcache.py](../scripts/remote/append_restore_trustcache.py) 及 [CatWdtKeeper.c](../board/lubancat4/package/CatWdtKeeper.c)；完成 `ApplePMGRNub`、`GT911` V1 引脚、`Rk3588Emmc`/`Rk3588Xhci` 存储可行性、`CAT_TIMER_IRQ` 补丁及 `6/7` 版本 pin 差异核查。

## 2. 三轮实机结果汇总（Run #9–#11）

全部原始日志仅存 Git 忽略目录 `logs/`。

| 轮次 | 载荷 / 参数变化 | 日志大小 / 行数 / SHA-256 前缀 | 关键结果 | 复位时刻 |
| --- | --- | --- | --- | --- |
| Run #9 (`r13a-wdt-vc`) | `kernel-r13a.macho`（`51,036,160` B，`a7c0043d…674`），`cat-wdt-kick=150 vc_mirror=1` | `455,976` B / `6,462` 行 | 用户态正常至 `enable_usb`；`cat-wdt` **未启动**（定位到 `bsd_init.c:1053` 对 `rd=md0` 跳过 `native_emmc_root_trusted()`）；仍见 `unable to get framebuffer` | `~93 s`（DW WDT） |
| Run #10 (`r13b-display`) | `kernel-r13b.macho`（`51,175,424` B，`3bd688d7…110d`），`bsd_autoconf()` 无条件调用 `cat_wdt_keeper_start_once()` + `NativeLegacyDisplay` | `457,176` B / `6,472` 行 / `06995e20…6ed0` | **`cat-wdt` 完成 `30/30` 喂狗（`150 s`）**，无 panic、无 `AMFI: No PMGR?`；显示探针报 `stage 0`（漏传 `offline-mobile-graphics-load=1`） | `t=246 s`（预期） |
| Run #11 (`r13b-v2-display`) | 仅更新 `unixnu.toml`（`51172279…62ff`）：补 `offline-mobile-graphics-load=1`、`cat-wdt-kick=60` | `460,597` B / `6,535` 行 / `079ffde5…d0db` | **`cat-wdt` 完成 `12/12` 喂狗（`60 s`）**；**`evb10: display late: stage 10`**，`restored_external[6]` 打开 2 个 `IOMobileFramebufferUserClient`，`unable to get display list/framebuffer` 消失 | `t=156 s`（预期） |

`diagnose_xnu_serial.py` 对 Run #9–#11 均输出 `highest='XNU userspace'`、`db=True`、`handoff=True`、`xnu_exec=True`、`bootstrap=True`、`userspace=True`、`faults=['F07_WATCHDOG_RESET']`（`F07` 在 Run #10/#11 为保活窗口到期后的预期硬件复位）。

## 3. `r13b` 内核构建与关键修复

### 3.1 `CatWdtKeeper.c` 与 `bsd_autoconf()` 钩子

- 【实机验证 + 源码确认】Run #9 证实 `bsd/kern/bsd_init.c:1053` 以 `if (!bsd_rooted_ramdisk())` 包裹 `native_emmc_root_trusted()`，`rd=md0` 根盘不会触发该调用。
- 在工作站隔离树 `experiments/r13b-display` 的 `bsd_autoconf()`（`IOKitBSDInit()` 之后、`native_legacy_display_late_probe()` 之前）无条件调用 `cat_wdt_keeper_start_once()`，主线 [CatWdtKeeper.c](../board/lubancat4/package/CatWdtKeeper.c) 注释已同步更新。
- 实机寄存器观测（Run #10 摘录）：
  - 启动：`CR=0x9 TORR=0xf STAT=0x0 CCVR 0x7bce4239 -> 0x7ffffffe`
  - 周期：`feed 1/30`–`30/30` 每次 `CCVR 0x78d892xx -> 0x7ffffffe`（间隔 `5.00 s`、`~24 MHz`）
  - 停喂：`cat-wdt: window 150 s completed, stopping keeper (hardware reset expected after ~89.5 s)`

### 3.2 `NativeLegacyDisplay` 链接桩、绑定校验与载荷验收

- 【主机验证】在 `experiments/r13b-display` 隔离树（`XNU_NATIVE_LEGACY_DISPLAY=1`、`XNU_SOURCE_MOCKFS=0`）为 `CatDisplayStubs.c` 补齐 7 个弱桩（无 Mali / VopDirect / HID 语义）：`evb10_direct_pixel_hook = 0`、`evb10_hid_input_start`、`mali_fence_take -> 0`、`mali_fence_done -> 1`、`mali_fence_describe`、`native_legacy_gpu_bind`、`native_legacy_gpu_delivered`。完整链接退出码 `0`，`UNDEF=0`，`_mockfs_*` 不存在。
- 【主机验证】`analyze_prelink.py --emit-candidate`（`31` 个 roots，`all_checks_pass=true`）生成 `kernel-r13b.macho`（`51,175,424` B，`3bd688d7a73ed085f96c374e95eb65b734b30112b898bcc612e49ab26d9f110d`）。与 `kernel-r13a.macho` 逐项对比：`extents`/`module_entrypoints`/`early_security_initializers` 完全一致，**`libNativeLegacyDisplay.late.a` 绑定的全部 `193` 个 `IOMobileFramebufferLegacy` 地址字节逐项一致（`mismatches=0`）**。
- 【主机验证】`pkg-r13b-display`（`adt` `13,840` B `a0561909…e98e`，`trustcache` `67,792` B `abff642e…ecfa`，`scratch-data.img` `184,549,376` B `aadb59ed…fc05`）通过 `DarwinBoot` C 解析器、`test-adt-window.py`（29 项拒绝用例）与 `15/15` 实机 `MEMMAP` 回放（候选 `[0x4027c000, 0xc027c000)`，`used_bytes=252,657,664`，`all_16k_aligned=true`）。
- 【实机验证】Run #11 `unixnu.toml`（`51172279…62ff`，`args` 长度 `377` < `BOOT_LINE_LENGTH=1024`）使用实源码核实的 `offline-mobile-graphics-load=1 offline-legacy-gop=1 offline-legacy-phase=4 offline-legacy-register=1 offline-legacy-pm=1 offline-legacy-validate=1 offline-legacy-transfer=1 offline-legacy-retire=1 offline-legacy-cpu-present=1 sheng-vsync=60`。

### 3.3 Run #11 `IOMobileFramebufferUserClient` 细节

实机串口记录到：

- `virtual bool IOMobileFramebufferLegacy::start(IOService *): provider was not AppleARMIODevice.`（提示信息，未阻止 `start()` 返回成功）
- `evb10: display live: the console is no longer mirrored on the screen (evb10-vc-keep=1 keeps it)`
- `evb10: display t+5s: opened 2 (last pid 6 type 0 status 0 IOMobileFramebufferUserClient) seen 2 clients, 5 calls`
- `C0 pid=6`: `sel 8:1/0/0`、`sel 12:1/1/e00002c7`（`IOMobileFramebufferRequestPowerChange failed: e00002c7`，`kIOReturnUnsupported`）、`sel 88:1/0/0`
- `C1 pid=6`: `sel 8:1/0/0`、`sel 28:1/1/e00002f0`（`IOMobileFramebufferGetDotPitch failed: -536870160`，`kIOReturnNotFound`）
- `swap ok 0`：因 `restored_external` 停在 `MAIN:[0x040E] enable_usb` 等待 USB 主机，尚未提交 swap；后续进入完整 iPadOS 用户态或补齐 `sel 12`/`sel 28` 属性后再验证首帧 swap。

## 4. 主线加固内容

- [lubancat4_defconfig](../board/lubancat4/configs/lubancat4_defconfig)：`CONFIG_XNU_SOURCE_MOCKFS=n`（防止静态 `vfstable[]` 抢占 `apfs`）。
- [board.toml](../board/lubancat4/board.toml)：移除 `"build-mockfs-fixture.py"`；保持 `example = true`、`dram_size = "0x0"`、无 `[userdata]`。
- [append_restore_trustcache.py](../scripts/remote/append_restore_trustcache.py)：可复用无损 legacy v1（`22 B`/项）→ v2（`24 B`/项）IM4P `rtsc` 追加工具，保留前两模块字节不变，校验升序唯一 CDHash 与 `hash_type in 1..4`。
- [test_append_restore_trustcache.py](../tests/test_append_restore_trustcache.py) 与 [test_automation.py](../tests/test_automation.py)：覆盖上述加固。

## 5. 支撑项离线审计（未改动板端分区或引导）

### 5.1 `ApplePMGRNub`（【源码确认 + 实机验证】）

- `third_party/Rk3588Emmc/NativeEmmc.cpp:756–810` 记录：完整 iPadOS 中 `AMFI` 启动 `30 s` 后会 `waitForMatchingService("ApplePMGRNub")` 并在缺失时 panic `"AMFI: No PMGR?"`；`NativeEmmc` 通过发布无 provider 的原版 `ApplePMGRNub`（校验 `kPmgrNubClassSize == 0x740`、`kPmgrNubProviderOffset == 0x88`）满足检查。
- Run #10（`RestoreOS`）连续运行 `~240 s` 未触发 `"AMFI: No PMGR?"`，但在切换完整 iPadOS `SpringBoard` 根盘前应预置该发布器。

### 5.2 触摸 `GT911` V1 引脚差异（【实机验证 + 源码确认】）

来源：板端只读导出 `dsi0-dt-dump.json`（Git 忽略）对比 `third_party/UniXNU-evb10/package/Evb10Touch/Evb10Touch.cpp`。

| 项目 | EVB10 参考实现 | LubanCat-4 V1 实机 DT |
| --- | --- | --- |
| I2C 控制器 / 地址 | `i2c5` (`0xfead0000`) | `i2c@fead0000` / `reg = 0x5d` (`93`) |
| `reset-gpios` | `GPIO3_C1` (`0xfec40000`) | `phandle 312` (`gpio@fec20000`, `GPIO1`) pin `0` = **`GPIO1_PA0`**（低有效） |
| `irq-gpios` | `GPIO3_C0` (`0xfec40000`) | `phandle 156` (`gpio@fd8a0000`, `GPIO0`) pin `21` = **`GPIO0_PC5`**（`interrupts = [21, 8]`，`IRQ_TYPE_LEVEL_LOW`） |
| 面板分辨率 / 翻转 | `1080×1920` | `1024×600`，`touchscreen-inverted-x = 1`、`touchscreen-inverted-y = 1`（适配参数 `flipx=1 flipy=1 xmax=1024 ymax=600 addr=93`） |

### 5.3 非破坏存储路线对比（【实机验证 + 源码确认】）

- **板载 eMMC 现状**：`62,545,461,248` B（512 B 扇区）；`p1`（`32,768..1,081,343`）与 `p2`（`1,081,344..122,159,070`）已占满全盘，不可套用 EVB10 分区表。完整 iPadOS root 需 `OS 5,796 MiB` + `SystemOS 3,150 MiB`（另加 Data 空间）。
- **`Rk3588Emmc`**：【源码确认】仅支持 32-bit `ADMA2`（扇区寻址上限 `0xffffffff`，现有 `[0x4027c000, 0xc027c000)` 窗口满足 `< 4 GiB`），写入严格限制在 `userdata` 尾部 Data 窗口。若使用板载 eMMC，须在独立确认与全盘离线备份前提下，通过缩容 Ubuntu `p2` 腾出约 `10–12 GiB` 独立分区。
- **`Rk3588Xhci`（USB）**：【源码确认】`third_party/UniXNU-rk3588-common/scripts/data/Rk3588Xhci/UsbHost.h` 仅实现 `kModeEnumerate = 3`、`kModeHubs = 4`、`kModeHid = 5`（hub 与 HID boot 键鼠），**不含 USB 大容量存储（MSC/BOT/SCSI）**，无法直接作为根盘载体。
- **TF 卡（`sdmmc@fe2c0000`）**：当前 `third_party/` 未提供现成 XNU `SDMMC` 驱动，需要单独编写或移植控制器驱动。
- **结论**：短期最快非破坏根盘路径是经用户独立确认与完整备份后缩容 Ubuntu `p2` 复用现有 `Rk3588Emmc`；USB `Rk3588Xhci` 优先用于键盘/鼠标输入。

### 5.4 `CAT_TIMER_IRQ`、`sheng-smp=1` 与版本 pin 核对（【主机验证 + 源码确认】）

- `experiments/r11-overnight/patches/0002-armcpu-cat-timer-irq-93a5030.patch` 在 `ArmCpu 93a5030` 独立副本上通过 `patch -p3 --dry-run`（观测 PPI 27 首次与第 100 次中断，未改动 `r9` 或主线 `ArmCpu`）。
- `ArmCpu.cpp` 支持按需启用 `sheng-smp=1`（及 `sheng-smp-gic=1`），PSCI 方法取自 `/psci`（`smc`）。后续单步实验先验 `cat-timer-irq=1` 确认 PPI 27，再单独验 `sheng-smp=1`。
- `manifests/upstream.tsv` 与 `UniXNU/components.toml` 共同 7 项中仍有 6 项 pin 不一致（`AppleKeyStoreState`、`ArmCpu`、`ArmDTPlatform`、`DarwinBoot`、`GopFramebuffer`、`XnuPrelink`；仅 `SoftwareAES` 一致）；本轮继续保持上游清单不变，隔离树固定兼容组合 `ArmCpu 93a5030` + `AppleKeyStoreState 8c70daf` + `ArmDTPlatform 8491e986`。

## 6. 下一步建议

1. 现场目视确认 `DSI0` 面板背光与显示状态（补齐【实机验证】）。
2. 在独立实验包验证 `cat-timer-irq=1`（确认 PPI 27）与 `sheng-smp=1`（多核启动）。
3. 补齐 `sel 12`（电源状态）/`sel 28`（dot pitch）与 `ApplePMGRNub` 预置，为完整 iPadOS root 与 `SpringBoard` 做准备。
4. 决策并独立确认根盘载体：推荐完整备份后非破坏缩容 Ubuntu `p2` 复用 `Rk3588Emmc`；并行适配 `GT911` V1 引脚与 `Rk3588Xhci` HID 键鼠。
