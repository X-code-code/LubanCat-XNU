# 项目状态

**项目最终目标为 macOS。** 按原始交接说明，iPadOS 17.7.11 是阶段性实验，用来验证 XNU、驱动和 `arm64` 用户态。【实机验证】Run #12 已运行八核 XNU 和 iPadOS 恢复环境。【源码确认】[docs/17](docs/17-arm64e-hardware-feasibility.md) 所评估的 macOS 目标依赖 `arm64e` 指针认证，本板缺少对应硬件支持。尚未跑通 macOS，后续需单独评估目标版本与二进制兼容性。

  - 【实机验证（**R25 根因修复成功：Linux 标准 `goodix_reset` + `goodix_int_sync(55 ms)` 一次装载真实配置**）】
    - 日志 `logs/uart-r25-goodix-20261230-173457-311.log`（`466,463` B，SHA-256 `f4dc9ac4…3b35`）：`kernel-r25.macho`（`51,367,936` B，`aec6d3eb…ca1e`，`K25=cdf4e40e`），`xnu-r25-goodix`（无演示动画，`cat-wdt-kick=600`）。
    - `pre-reset` 全部 `rc=-2`（NAK）；执行 `mode=1 goodix_int_sync`（`RST=0` `25 ms` → `INT=0` `5 ms` → `RST=1` `10 ms` → 保持 `INT=0` `55 ms` → `INT=IN` `60 ms`）后，`post-reset` **立即恢复与 Linux 完全一致的真实配置**：`cmd=0xff`、`ver=0x42`、**`configured 1024x600, 5 contacts`**、`mod_sw1=0xcd (int_mode=1)`、`cks=0x49`（`sum+cks=0x00`）、`vid=0x00`，并首次观测到 `status=0x80 INT=0 (#1..#3)` 及 `INT edge 0 -> 1 (#1)`。
    - 完整 `186 B` Ubuntu 配置备份保存于 `output/r25-gt911-reset/gt911-linux-cfg.txt`（未进 Git）。
    - **【实机验证（真实手指多点触控首通，零错零丢帧）】** 日志 `logs/uart-r25-finger-test-20261230-173631.log`（`5,403` B，`dc856504…54eff`）及随后实时 `COM7` 采样：在无演示动画条件下连续捕获真实 `INT` 边沿（`edges=181`、`low=1262`）、`status reads 1337`、`frames 1337 with contact 1286 errors 0`、**`HID reports 1080`**；`IOHIDEventDriver` `wrapper 1, contacts begun 25 (at an edge 1), skipped events 0, reports with 2+ fingers 20`；手指交互驱动 `IOMobileFramebufferLegacy` `swap ok 136 rej 0 copy 136 retired 136 gen 136/136`（`busiest second 54` 提交 / `55` 扫描输出，均拷贝 `5,056 us`）。
    - **【实机验证（用户操作视频复核，方向一致）】** 视频 `VID_20261230_174100.mp4`（`8,448,184` B，约 `15 s`，未进 Git）确认：`flipx=1 flipy=1 swap=0` 跟手方向正确；已完整走通 ① 锁屏（`00:00`）→ ② 主屏与 Dock（`00:02`/`00:08`：`Messages`/`Safari`/`Photos`/`Settings` 图标清晰）→ ③ 右滑进入小组件/搜索页（`00:04`/`00:06`）→ ④ 点击打开原生 `Messages` 与 `iMessage` 激活页（`00:10`/`00:12`）→ ⑤ 底部上滑触发退出动画返回桌面（`00:14`）。可见视觉缺陷：小组件卡片与搜索栏表现为纯亮蓝/青色矩形块（缺乏 `Metal`/GPU 模糊与材质着色回退，以及 `1024×600` 在 `scale=2` 下逻辑分辨率仅 `512×300` 导致布局偏宽）。
    - 下一步：清理 `r25` 冗余转储日志并可选延长 `cat-wdt-kick=1800` 作为日常触控基线；并行决定是否推进 ① `Mali-G610` G2 最小 `PMU` 上电与单次 `GPU_ID` 读取（基于已测 G1 值）、② `macOS` `arm64` 主机实验。

## 2026-12-30 R26 稳定触控基线构建 + G2 评审稿 + `macOS` `arm64` 契约工具

- 【主机验证（`r26` 稳定触控内核，暂存待部署）】`experiments/r26-touch-stable/artifacts/kernel-r26.macho`（`51,363,840` B，SHA-256 `9e572611…f332`）与 `.gz`（`9,550,332` B，`cbfa8a81…44a7`），已暂存 `D:\Catintosh-Flash\r26\` 及 `unixnu-r26.toml`（去掉 `r25` 冗余转储日志，仅保留 `goodix_reset` + `goodix_int_sync(55 ms)` 与 `0x8048` 失败告警，`cat-wdt-kick=1800`，保留 `r22` 回退）；链接、`prelink`、`190/190` 虚表校验及 DarwinBoot C 解析全部 `PASS`。当前板端仍运行 `r25`，未擅自复位。
- 【源码确认 / 文档】新增 [docs/52](docs/52-gpu-g2-power-and-id-plan.md)（`Mali-G610` G2 最小域 12 上电与单次 `GPU_ID` 只读验证评审稿），逐位记录 G1 U-Boot 实测值与缺失核对项（`vdd_gpu_s0`、CRU `0x1f80` `SPLL/1` vs `GPLL/6`、`PMU +0x1A0` SRAM 位域、`CLKGATE_CON66` bit 2）；**未写任何板端 GPU 寄存器**，推荐以独立受限 UEFI 探针验证。
- 【主机验证（`macOS` `arm64` 契约工具）】新增只读模块 [tools/macos_research/osx_contract.py](tools/macos_research/osx_contract.py)（接入 CLI 子命令 `check-cli`、`audit-osx-tokens`、`scan-osx-risks`）及测试 [tests/test_macos_research.py](tests/test_macos_research.py)；WSL 下全量单测 **`55/55 PASS`**（`test_macos_research.py` `10/10`、`test_gpu_bringup*.py` `30/30`、`test_rescue_rehearsal.py` `15/15`）。`README.md` 已补齐 `docs/48`、`50`–`52` 索引，敏感信息扫描干净。

## 2026-12-30 R24 + G1，`Mali-G610` 域 12 在 U-Boot 下电已证实，`GT911` 根因锁定为 XNU 复位/配置装载差异

- 【实机验证（**`Mali-G610` G1 纯只读 `md.l`，零写入、未读 `0xFB000000`**）】
  - 在 `U-Boot 2017.09` 提示符读取（日志 `logs/uart-r24-g1-touch-20261230-163212-833.log`，`485,421` B，SHA-256 `f6e1c528…d194`）：
    - `PMU` `0xFD8D8000`：`+0x10C=0x00000000`、`+0x118=0x00021fff`（`ACK` bit 0=`1`）、`+0x120=0x00021fff`（`IDLE` bit 0=`1`）、`+0x14C=0x0000fff9`（`PWR` bit 0=`1`）、`+0x180=0x0011fff9`（`PWR_GATE_ST` bit 0=`1`）、`+0x1A0=0x00000000`、`+0x290=0xfff70001`（`REPAIR_ST` bit 1=`0`）。
    - `CRU` `0xFD7C0000`：`+0x578=0x00001f80`、`+0x908=0x00000004`、`+0x90C=0x00000000`、`+0xB08=0x00000000`、`+0xB0C=0x00000000`。
  - 判定：**冷启动 U-Boot 下 GPU 电源域 12 处于下电/门控状态**，G1 门禁按规范停止，未访问 `0xFB000000`。
- 【实机验证（**R24：`GT911` 根因定锤 — 硬件有配置、I2C5 读正常、XNU 复位后未装载配置**）】
  - Ubuntu `(initramfs)` `i2ctransfer -f -y 5` 实读 `5-005d`：`0x8040=0xff`、`0x8047=0x42`、`0x8048..0x804c=00 04 58 02 05`（`1024×600`、`5` 触点）、`0x804d=0xcd`、`0x80ff=0x49`、`0x8140..0x814a=39 31 31 00 60 10 00 04 58 02 00`。
  - XNU `r24`（`kernel-r24.macho`，`51,367,936` B，`3ffcfd92…f6b0`，`xnu-r24-touch` 无演示动画，`cat-wdt-kick=600`）实读：`len-test 0x8140: r1=0[39] r4=0[39 31 31 00] r5=0[39 31 31 00 60]`（`I2C5` 读 `1/4/5/16/24 B` 全部 `rc=0`）；**但 `0x8047..0x8100` 全为 `0x00`，`0x8146..0x814a` 为 `00 00 00 00 ff`（`vid=0xff`），`status reads 0 INT 1 low=0 edges=0`**。
  - 锁屏渲染正常（`swap ok 25 rej 0`，均拷贝 `3,321 us`，零 panic / 零崩溃）；R22 回退（`780fe924`）完好保留在 `p1`。
  - 下一步：构建 `r25` 对照复位前/后及 Linux 标准 `goodix_reset`（`INT` 低保持 `50 ms`）与延迟重读 `0x8047..0x8056` / `0x8140..0x814f`。

## 2026-12-30 R23，`GT911` 触摸 + `IOHID` 解锁动画 + `1800 s` 看门狗首次打通

- 【实机验证（**R23：`GT911@0x5d` 识别 + `IOHID` 输入 + 解锁出帧 `311` 帧 + `1800 s` 保活**）】
  - 基于实时 `/proc/device-tree/i2c@fead0000/` 确认 `i2c5m3-xfer`（`GPIO1_PB6`/`PB7` func 9）、`INT = GPIO0_PC5`（`PMU2_IOC + 0x08` / `BUS_IOC + 0x14`）、`RST = GPIO1_PA0`（`BUS_IOC + 0x20`）、`touchscreen-inverted-x/y = 1`。
  - 在 `experiments/r23-touch-wdt/` 构建 `kernel-r23.macho`（`51,363,840` B，SHA-256 `c4063efa…a843`，`.gz` `9,549,271` B，`ca35651e…e4e`）：`CatTouchGt911.cpp`（`1024×600`、`0x5d` 复位、`flipx=1/flipy=1`）+ `NativeHidInput.cpp`（`1024×600`）+ `Evb10HidProbe.cpp` + `CatWdtKeeper` 上限 `600 s → 1800 s`。`IOHIDFamily` `7e4c5104…b72` 字节核对及 `IOHIDDevice` `207` 槽（`10` 覆写）、`NativeEmmc` `190/190` 槽、预链接、`DarwinBoot` 解析全部 `PASS`；移除板端旧 `r21`，保留 `r22` 为菜单项 `4` 回退基线（`p1` 余 `54,300 KiB`）。
  - 经 `COM7` 零重试上传（`83.4 s`，`112.1 KiB/s`），启动菜单项 `3`（`xnu-r23-demo`，`cat-wdt-kick=1800`，`evb10-touch-demo=115`），日志 `logs/uart-r23-touch-demo-20261230-143952-670.log`（`514,912` B，SHA-256 `59724543…1501c`）：
    - `cat-wdt: started (req=1800 s clamped=1800 s feeds=360 period=5000 ms)`，运行期间正常喂狗，零 kernel panic、零 `SpringBoard`/`mediaserverd`/`contextstored` 崩溃。
    - `evb10: hid: IOHIDFamily 0 IOHIDEventDriver 0 IOHIDResource found`、`input device ... init 1 attach 1 start 1`、`digitizer properties published`。
    - `evb10: touch: I2C5 scan: 3 device(s) answer: 0x51 0x59 0x5d`、**`Goodix at 0x5d, product id 911. (39 31 31 00), configured 0x0, 0 contacts`**、`axes 1024x600 -> 1024x600, swap 0 flipx 1 flipy 1`；10,000+ 轮询 `errors 0`（均耗时 `539 us`）。
    - **`demo gesture 0: swipe up` 及后续 `swipe left/right` 驱动解锁与滑动动画**：`IOMobileFramebufferLegacy` `8` 客户端 / `1,273` 调用，**`swap ok 311 rej 0 copy 310 (status 0, 2457600 B) retired 310 gen 310/310`**（峰值 `28 fps` 提交 / `27 fps` 扫描输出，均拷贝 `11.5 ms`）。
  - 【尚未确认】抓包期间未人工触屏，真实手指触控坐标与 `configured 0x0` 下的实际 X/Y 行程待用户现场触屏确认（当前板子仍在 `1800 s` 运行窗口内）。
- 【主机验证（`Mali-G610` G1 门禁清单 & macOS `arm64` 差量核对）】
  - G1 纯只读门禁表（本机 `opencode` `output/r23-consult/gpu_g1.jsonl` + `Mali.cpp` 偏移核对）已备齐：下次复位进 U-Boot 可先用纯只读 `md.l` 读取 `PMU` `0xFD8D810C/118/120/14C/180/1A0/290` 与 `CRU` `0xFD7C0578/908/90C/B08/B0C`；未证实域 12 上电且 `ack=idle=0` 前严禁读 `0xFB000000`。
  - macOS 差量核对（`output/r23-consult/macos_eval.jsonl`、`macos_next.jsonl` + 工作站只读复核 `experiments/r24-macos-osx-diff/full-osx-audit.json`）：【源码确认】纠正此前仅看底部 `options` 行（`+CONFIG_HYPERVISOR_PUBLIC`、`+CONFIG_MACF_LAZY_VNODE_LABELS`、`-CONFIG_UBSAN_MINIMAL`）的偏差；`MASTER.arm64.iPhoneOS → MacOSX` 实际有 `45` 个 `# GROUP = [...]` 配置组变化（`bcm2837 → MacOSX` `43` 组），其中 `bcm2837` 在 `28` 个关键 macOS token 中缺 `25` 项（含 `sysv_sem/msg/shm`、`config_firmlinks`、`config_audit`、`config_csr`、`config_rosv_startup`、`config_arm_pfz` 等，`config/MASTER` 本身缺 `4` 项）。在完整 `xnu-10063.141.1` 树（`experiments/r1/replay-lbc4`）共扫到 `XNU_TARGET_OS_OSX` **`145` 个文件 / `850` 处命中**（`bsd` 73/391、`osfmk` 54/346、`iokit` 9/85、`libkern` 4/18、`pexpert` 3/4、`security` 2/6；敏感点含 `IOUserClient.cpp` `9`、`kern_exec.c` `27`、`vm_shared_region.c` `15`、`bsd_init.c` `5`）。`third_party/GopFramebuffer/NativeLegacyDisplay.cpp` 含 `25` 处 `NATIVE_LEGACY_MACOS`/colorRemap/displayUUID/progressmeter 命中。`macos-27.3-26C5035r` 为 `arm64e`，本板无 `FEAT_PAuth`，可行研究基线仍为 `xnu-10063.141.1` `XNU_TARGET_OS_OSX` + 开源 `arm64` Darwin CLI。
  - 苹果开机标轻微拉伸确认并非 `vc_display_icon`（`video_console.c:2411` 为 1:1 居中拷图），系用户态启动图标在 `1024×600` 横屏渲染比例问题，锁屏比例正常。

## 2026-12-30 Run #14–R22，**iPadOS 17.7.11 锁屏已在 7 寸 MIPI `1024×600` 屏真实点亮**

- 【实机验证（**R22 里程碑：苹果开机标 + 锁屏真实出帧，零 panic / 零崩溃**）】
  - 在 `experiments/r22-gestalt-fix/` 构建 `kernel-r22.macho`（`51,331,072` B，SHA-256 `9dd87699…ed4e`，`0` 未定义符号、预链接 `PASS`、`190/190` 槽位 `0` 失配、DarwinBoot C 解析 `PASS`），叠加：`lbc4-wipe-mg=1`（每次启动无条件删除 3 个 `MobileGestalt` 缓存文件）、`evb10-gpu-prefs=1`（写入 `backboardd.plist` 禁用 `CAEnableDeepFramebuffer`/`CAEnableFramebufferCompression`/`CAEnableIOSurfaceCompression`）、`mobile` 目录权限修正及 `lbc4_crash_trace`。
  - 经 `COM7` `(initramfs)` 原始二进制通道免人工上传 `kernel-r22.macho.gz`（`9,537,303` B，`37/37` 分块 `0` 重试，`83.6 s`，`111.6 KiB/s`），删除旧 `kernel-r20.macho*`（保留本机备份及板端 `r17`/`r21`/`r22`，`p1` 余 `54,336 KiB`），逐项回读 CRC32 一致后重启运行菜单 `2`（`xnu-r22-scale2`，含 `offline-legacy-unit-scale=2`）。
  - 日志 `logs/uart-r22-gestalt-scale2-20261230-142815-458.log`（`483,936` B，SHA-256 `c3b5002a…0907b`）：
    - `lbc4: mg-unlink .../systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist rc 0`（精确命中并清除残留的 `MainScreenScale=0` 缓存）；`lbc4: gpu-prefs backboardd.plist (no deep/compressed FB), 0 failures`。
    - **`SpringBoard`、`mediaserverd`、`contextstored` 崩溃全部归零**（此前 R20/R21 为 `12–15` 次 `SIGTRAP`）；仅 `fairplayd.A2` 正常退出（`code=0`）`18` 次。
    - `IOMobileFramebufferLegacy` `stage 10` 打开 `7` 个客户端 / `128` 次调用：**`swap ok 25 rej 0 (reason 0) copy 25 (status 0, 2457600 B, 25 copies) retired 25 gen 25/25 frames 25`**；单帧 `2,457,600 B`（`1024×600×4`）拷贝均值 **`4,586 us`**，最后一次 **`2,346 us`**，`prepare failures=0`。
    - 用户实拍两张照片确认：先显示苹果开机标（存在轻微横向拉伸），随后进入 **`Monday, December 28 / 3:56`** 锁屏界面，右上角电池图标可见，文字与布局清晰。
  - 下一步待用户选择：① 接入 `GT911` 触摸（`I2C5 0x5d`，`GPIO0_PC5`/`GPIO1_PA0`）或 `Rk3588Xhci` USB HID；② 延长 `cat-wdt-kick`、修正苹果开机标宽高比；③ 按 [docs/51](docs/51-gpu-first-probe.md) 门禁在 UEFI/TF-A 做 `Mali-G610` G1 只读核验；④ 推进最终目标 macOS `arm64` 兼容评估。
- 【实机验证（R19b–R21 定位链）】
  - R19b（`logs/uart-r19b-scale2-20261230-134147-956.log`，`465,008` B，SHA-256 `ccfafabd…4530`）：未清缓存仅传 `offline-legacy-unit-scale=2`，仍为 `swap ok 0`。
  - R20（`logs/uart-r20-exit-trace-20261230-135312-261.log`，`474,189` B，SHA-256 `0c4d3908…0035`）：打通 `COM7` `(initramfs)` 原始二进制上传（`111.6 KiB/s`，`0` 重试，无需 `RKDevTool`/按键）；`lbc4_exit_trace` 捕获 `SpringBoard`（`15×`）、`mediaserverd`（`15×`）、`contextstored`（`14×`）全部以 `SIGTRAP`（`reason 2/0x5`）退出，`backboardd[57]` 与 `mobileactivation[109]` 存活。
  - R21（`logs/uart-r21-crash-trace-20261230-140442-002.log`，`478,682` B，SHA-256 `0826344e…0771`）：实测 `/private/var/mobile` 与 `/private/var/mobile/Library` 为 `0711 501:501` 并修正为 `0755 501:501`（`/private/var/mobile/tmp` 原已 `0755 501:501`）；`lbc4_crash_trace` 定位三者崩溃于同一 `dyld` 共享缓存地址 `unslid 0x19f3d0744`（`slide 0x954c000`，`FrontBoardServices +0xf744`，`brk #0`）。从 `044-76034-038.dmg` 直接解码 `CFString 0x1e7a9b008` 为 **`FBSDisplayMode cannot be configured as requested : %@`**。
  - R21 `scale=2`（`logs/uart-r21-scale2-trace-20261230-142019-675.log`，`477,261` B，SHA-256 `fc51dccd…6c4ad`）：仍崩在 `0x19f3d0744`（`slide 0x11f50000`），证实问题源于持久 `Data` 卷上残留的 `MobileGestalt` `MainScreenScale=0` 缓存（与 `UniXNU-opi5plus` `0002-mount-data-volume.patch:1244-1257` 一致），随后由 R22 一次验证消除。
- 【主机验证（本机 `opencode` 会诊）】确认本机 `opencode 1.19.3` 可经 `< NUL --format json` 非交互调用 `vercel/deepseek/deepseek-v4.1-flash-1214`，已产 R22 后 5 项只读检查清单（`output/r22-plan-consult/reply.jsonl`）。

## 2026-12-30 Run #14（`r16-emmc4-probe`），`userdata` 实盘刷写完成，XNU 通过 ADMA2 发布 `OS` 与 `SystemOS` 卷

- 【实机验证】直插 USB 口（`1-1-3`）完成 `RKDevTool v3.15` 写入（先取消 `Loader` 行避免 `4716` IDB 拦截）：`head16M-with-userdata-gpt.img`（`0x00000000`，`0.496 s`，还原被 `下载IDB` 覆盖的原始 LubanCat-4 SPL/U-Boot 并写入 `userdata` 主 GPT）、`userdata-root.img`（`0x00108000`，`256.8 s` ≈ `36.5 MB/s`）、`backup-gpt-33.bin`（`0x0747FFDF`，`0.020 s`），返回 `ret=1`。
- 【实机验证】`p1`（`/boot/firmware/EFI/UniXNU/`）已部署 `b-run14` 载荷与 6 项手动菜单（保留 Run #12 全部文件及 `unixnu.toml.r12.bak`，剩余 `161 MiB`）。重启经 `COM7` 捕获完整日志 `logs/uart-r16-emmc4-probe-20261230-120622-661.log`（`468,375` B，`6,664` 行，SHA-256 `e953ea60…c9e1`）：
  - `CMD13 rca=1 status=0x00000900 state=4`，双表 CRC 均 `ok`，识别 `primary`（`32768-1081343`）与 `userdata`（`1081344-122157055`，`59119 MiB`）。
  - `userdata` 起始 `SHNGROOT`；单块读 `6,473 KiB/s`、128 块多块读 `15,788 KiB/s`、**ADMA2 DMA 开启后 `47,262–60,427 KiB/s`**（CRC32 均为 `0x7d2d9b24`）；总计 `6,187` 块 / `2,117` 条命令、`0` 重试 / `0` 恢复 / `0` 失败 / `0` 复位。
  - 按 `SystemOS → OS` 顺序发布 APFS 卷：`SystemOS`（`disk1s1`，`3,150 MiB`，UUID `8846FE78-2910-4297-AF97-D59BB6F8FC16`，`Online sealed Yes`，`61` 请求 `0` 失败）与 `OS`（`disk3s1`，`5,796 MiB`，UUID `04769D26-2CA0-4825-B443-E2E5F88300F2`，`Online sealed No`，`142` 请求 `0` 失败）。
  - `ApplePMGRNub` 已发布，根盘暂仍为 `md0`（只读测试，未写 eMMC），到达 `launchd` 与 `enable_usb`；`cat-wdt` `9/9` 后于 `t=142 s` 按预期复位，全程无 panic。
- 【实机验证（R17a 首轮）】完成 `head16M`（`0x00000000`）+ `p1-r17.img`（`0x00008000`）+ `userdata-head512M.img`（`0x00108000`）修复写入（`ret=1`），`logs/uart-r17-emmc4-userland-20261230-130658-926.log`（`442,591` B，`7c338e37…25e2`）首次达成：
  - `BSD root: disk5s1 (OS)` 挂载成功，`rootauth: skipped (emmc-root-trust=1)`；
  - `SystemOS union` 挂载成功（`device 1,2 readonly 1 union-root 1 authorized 1`，**`stage 5 status 0`**）；
  - 尾部 `2048 MiB` 持久 `Data` 窗口在 `891 ms` 内格式化并发布为可写块设备；
  - `IOMobileFramebufferLegacy` 达 **`stage 10`**（`0xee480000+0x258000` `1024×600`）；
  - 精确捕获两处 1 行根因：`Data` 匹配成 `/dev/disk3`（`invalid fsindex: -1`，因 `mkapfs -U` 写容器 UUID 而非 `-u` 卷 UUID）；`launchd` 报 `disallowing unsupported code signature page shift: 14`（因 `ubc_subr.c` 编译参数为 `XNU_NATIVE_CS_HASH_CACHE=0`）。
- 【实机验证（R19，全自动经 `COM7` `(initramfs)` 写入 ADT，**首次拉起 `SpringBoard`**）】
  - 发现 `p2` 变为 `userdata` 后，保留的 Ubuntu `p1` 引导每次复位会自动进入带 `mount/base32/gunzip/crc32/dd/ip/wget/reboot` 的 `(initramfs)` root 壳。据此全自动将补入 `/chosen/chip-id = 0x1` 与随机非零 `u64` `/chosen/unique-chip-id` 的 `kernel-r19.macho.adt`（`14,092` B，`crc32=80b50e4a`）经 `COM7` 写入并校验（保留 `.r17bak`），免除按 `MR` 键与 `RKDevTool`。
  - `logs/uart-r19-aks-id-20261230-133404-239.log`（`473,614` B，`6,586` 行，SHA-256 `d9ac0837…978e`）240 s **零 kernel panic**：
    - **`evb10: aks: software key wrapping, device identity 12 bytes`** 生效；
    - **`SpringBoard` 首次启动（`pid 210`）**，随后反复崩溃（`Process[210] crashed: SpringBoard. Too many corpses being created.`）；
    - 持久 `Data` 持续复用（`stage 5 status 0`）；`IOMobileFramebufferLegacy` `stage 10`（`4` 客户端 / `15` 调用，`swap ok 0`）。
- 【实机验证（R18，`sheng-aks=1` + 持久 `Data` 跨重启复用）】刷入 `p1-r18.img`（`0x00008000`），`logs/uart-r18-aks-display-20261230-132147-373.log`（`480,332` B，`6,799` 行，SHA-256 `8b5b9e90…784e`）**240 s 零 panic**（`cat-wdt` 后 `t=335 s` 预期复位）：
  - **持久 `Data` 跨重启验证通过**：未重格，直接识别 `.evb10-seeded` 并保留树与偏好（`stage 5 status 0`）。
  - **用户态推进至 `mobileactivationd[125]`**（`amfid[47]`、`tccd[39]`、`MobileGestaltHelper[97]`、`locationd[62]`、`mobileactivationd[125]`）。
  - **发现缺失 `/chosen` 设备身份**：`sheng-aks=1` 已生效但打印 `evb10: aks: no device identity in /chosen yet (1..3)`（ADT 未填 `chip-id` / `unique-chip-id`），`MKB_INIT` 仍报 `-8`；`IOMobileFramebufferLegacy` `stage 10` 打开 `4` 客户端 / `15` 次调用，仍 **`swap ok 0`**（`C0 pid=57` 多项 selector 返回 `e00002c7`）。
- 【实机验证（R17b 完整 eMMC iPadOS 17.7.11 首通，无 panic）】刷入 `p1-r17b.img`（`0x00008000`），`logs/uart-r17b-emmc4-userland-20261230-131103-745.log`（`501,742` B，`7,258` 行，SHA-256 `e158a4e2…4b7d`）完成 **240 s 零 panic 运行**（`cat-wdt` `48/48` 后于 `t=334 s` 预期复位）：
  - **7 寸 MIPI 屏（`EBF410173V1RQ` `1024×600`）物理点亮**（用户实拍照片确认原生 XNU `-v` 启动字符清晰无撕裂）。
  - **存储全链路**：`OS`（`disk5s1`）挂载并跳过 `rootauth`；`SystemOS union`（`device 1,2 readonly 1 union-root 1 authorized 1`，**`stage 5 status 0`**）；尾部 `2048 MiB` 持久 `Data` 窗口（`/dev/disk3s1`，`device 1,5 writable 1 apfs 1`）`877 ms` 格式化并完成首次 `/private/var` 拷贝（`165` 目录、`39` 文件/`597 KiB`、`1` 链接、`5` 个跳过向导/禁熄屏偏好、`0` 失败，已写 `.evb10-seeded`，**`stage 5 status 0`**，`1,235` 次写/`151,370` 块/`0` 失败）。
  - **用户态与显示**：`XNU_NATIVE_CS_HASH_CACHE=1` 解除 `dyld` 共享缓存 `page shift: 14` 拒载；`launchd` 输出 **`Early boot complete. Continuing system boot.`**；`amfid[47]`、`tccd[39]`、`MobileGestaltHelper[94]`、`locationd[62]`、`accountsd[115]` 等真实 iPadOS 服务拉起；`IOMobileFramebufferLegacy` 达 `stage 10`（`7` 客户端 / `20` 次调用，`swap ok 0`）。
  - **下一轮（R18，冲刺 `swap ok > 0` 与锁屏 UI）**：实测捕获 `MKB_INIT: FATAL KEYBAG ERROR: failed to load system bag`（本轮未传 `sheng-aks=1`），且显示 `C0 (pid=57)` 在 `sel 12/15/22/27/29/33/50/57/74/79/84` 返回 `e00002c7` 未发起 `swap`；下一轮加 `sheng-aks=1`、`offline-key-events=1`、`evb10-ps=15` 并按 EVB10 对照 `IOMobileFramebufferLegacy` `backboardd`/`SpringBoard` 出帧链。

## 2026-12-30 R16 并行工作

- 【主机验证】已完成 `p2 → userdata` 全部离线准备与校验（未触板写入、未改 `p1`/GPT/`p2`）：
  - 工作站 R16-D（`experiments/r16d-independent-3bfe314`）`SHA256SUMS` 95/95 复核通过，`scripts/accept_serial.py` 回放真实 Run #13 日志返回 `PRIMARY_GPT_RUN13`（`EXIT=0`）。
  - `userdata-root.img`（`9,382,658,048` B，`fd43ee70…3093`）已传至 `D:\Catintosh-Flash\` 并校验 SHA-256；`peek-root-image.py` 确认 `OS`（`04769D26-2CA0-4825-B443-E2E5F88300F2`，unsealed）与 `SystemOS`（`8846FE78-2910-4297-AF97-D59BB6F8FC16`，SEALED）校验和均通过。
  - 基于 `mmcblk0-head32M.img` 生成并双重验证（`emmc_gpt_model.py` + 真实 `NativeEmmc` `Gpt.h`）双表：`primary-gpt-34.bin`（`17,408` B，`bca56c00…973a`，LBA `0`）与 `backup-gpt-33.bin`（`16,896` B，`11a77687…8350`，LBA `122,159,071`）；保留 `LBA 34..63` 全 0、`LBA 64..32,767`（`RKNS` SPL/U-Boot）及 `p1`（`32,768..1,081,343`）逐字节不变，将 `p2` 改名为 `userdata` 并对齐末端至 `LBA 122,157,055`（`59,119.0 MiB`）。
  - 【源码确认】`b-run14` 内核（`c6e82ef4…eb2e`）具备 `emmc=4` / `SHNGROOT` / `emmc-root-trust=1` / `emmc-ro-selftest=1`，可用于验证实机读取并发布 `OS`/`SystemOS` 窗口（`rd=md0`）；**尚未合入** `evb10-userland-mounts.patch`（`emmc-systemos-union=1`、`emmc-data-mount=1`），亦尚无 `mkapfs` 生成的 `Data` 种子镜像与带 `root-matching` 的 ADT，故当前包不宣称直接启动 eMMC 版 `/sbin/launchd`。
  - 【实机验证】只读核对板端 `p1`（`/boot/firmware`）剩余 `210 MiB`、`/dev/mmcblk0` 为 `122,159,104` 扇区（`62,545,461,248` B）。已在 `D:\Catintosh-Flash\staging-p1\` 备份原 `unixnu.toml`（`33fe7131…34efe`）并备好 6 项手动菜单（`tomllib` 校验通过）与 `b-run14` 载荷，以及 `FLASH-PLAN.md`、`SHA256SUMS`。等待用户独立确认后再执行 `p1` 更新与 MaskRom 写入。
- 【用户决策】用户确认**暂不保留板端 Ubuntu、直接使用 `p2` 空间放置 iPadOS `userdata`（后续如需 Ubuntu 再从 D 盘备份刷回）**，从而免去 `ext4` 缩容与 58 GiB 整盘回写（保留引导区与 `p1` `/boot/firmware`）；开始准备前先在工作站独立验收 R16-D、`userdata` 窗口与 `p1` 载荷（未擦盘、未改 GPT）。
- 【用户决策】用户明确确认**无 TF 卡读卡器**，且已持有板端整套系统的已校验备份（D 盘原始在线备份与 `Ubuntu-recovery.img.zst`，见 [docs/47](docs/47-run13-r15p-emmc-read.md)），后续方案**不再将 TF 卡独立救援 Linux 列为必选前置条件**，不再反复要求整盘重备；主线恢复/缩容策略切换为 **MaskRom / Loader + OTG**（在电脑副本离线缩容再经独立确认写回），详见 [docs/48](docs/48-rescue-rehearsal.md) §5。
- 【实机验证】2026-12-30 完成一次 U-Boot `rockusb 0 mmc 0` 只读识别与测速（零写入、未擦盘）：Windows 正常枚举 `Rockusb Device`（`VID_2207&PID_350B`，`rockusb.sys 5.13.0.0`），`FLASH_INFO` 返回 `122,159,104` 扇区（`62,545,461,248` B），`LBA 0..1` 校验为 `55aa` / `'EFI PART'`；读速 `64/512/1024 KiB` 块均为 **`0.86–0.87 MB/s`**（与 `ums` `0.81 MB/s` 同上限，不适合整盘）。对比本机 `RKDevTool v3.15` 历史日志（`Log2026-10-19.txt`），`51 分 27 秒` 完成 `lubancat4-emmc-repaired` 写回（按整盘计约 **`20.26 MB/s`**），故整盘写回须走 `MaskRom/MiniLoaderAll` 而非 U-Boot `rockusb`/`ums`。
- 【主机验证 / 实机验证】GPU 专项 G0–G1 离线原型（[docs/50](docs/50-gpu-bringup.md)、[docs/51](docs/51-gpu-first-probe.md)）完成本机 `30/30`（Windows + WSL）与 Run #13 对照；Ubuntu 无 `sudo` 纯只读基线实测 `GPU_ID=0xa8670005`、`mali_csffw.bin.zst` 解压 `274,432` B / `43c3c36b…78b`（不同于 EVB10 参考哈希）、`vdd_gpu_s0` 空闲 `675 mV`、`gpu-thermal` `37.923 °C`。UEFI 交接状态仍未验证，XNU 首次读 `0xFB000000` 保持 `BLOCKED`。

- 【主机验证】已为反重力准备 GPU G0–G1 离线任务书 `output/r16-gpu-handoff/Antigravity-GPU-G0-G1.txt`，本机已核对 13 份锁定版本的 Mali、MaliMetal 及板级 EDK2 参考文件。资料包未包含 `amp-wifi` 分支改动。任务范围为硬件资源核对、最小识别原型与模拟测试，未启用板端 GPU。
- 【源码确认】GPU 可并行开展离线适配。已采集的 V1 设备树中 `gpu-panthor@fb000000` 的 `mali-supply` 和 `mem-supply` 同指 `vdd_gpu_s0`，电源域编号 12。工作站 `third_party/Mali/Mali.cpp` 的 `mali_start()` 即使使用 `mali=1` 也会设置时钟、处理电源域、软复位并默认测试 L2。建议先核实 DSI0 固件交接和电源状态，再单独验证 GPU_ID。未在板上启用 XNU GPU，Run #13 显示服务 120 秒仍为 0 帧。
- 【主机验证】10:45 进度核对。工作站 R16-B 报告已复现虚表正反例，正在实现只读诊断。R16-D 已独立启动并建立检查点。本机 R16-C 的 `output/r16-rescue/rehearsal-report.json` 记录合成 ext4 从 256 MiB 缩至 128 MiB，缩容与回退的内容比对通过。三项均待独立验收。最新板测仍为 Run #13，根卷仍在 RAM 中。
- 【主机验证】[R16-A 只读布局规划](docs/49-emmc-layout-planner.md) 的 28 项新测试和 10 项 GPT 测试通过。用 D 盘原始备份及 sfdisk 记录独立复核，模拟 12 GiB userdata 时 p2 上限为 46,831 MiB。尚未测定 ext4 可缩下限，未修改分区。
- 【主机验证】工作站 OpenCode 的 R16-B 已在 `experiments/r16-run13-3bfe314` 后台启动，目标是只读单块与多块读取对照、备用 GPT 和构建验证。先核对 runner.pid、runner.exit 和报告，避免重复启动。后续独立验收任务书在工作站 `experiments/r16-handoff-3bfe314/OPENCODE-LONG-R16D-R17.md`。R16-C 由本机反重力负责独立救援与合成 ext4 演练。B、C、D 均待验收，本轮未新增板测。

## 2026-12-30 Run #13，XNU 已读到板载 eMMC

- 【实机验证】[Run #13](docs/47-run13-r15p-emmc-read.md) 的修正版 `r15p`（`d701eac9`）读取主 GPT 和分区条目，33 块、34 条命令、两项 CRC 通过、零重试和失败。两个 `primary` 分区与 Ubuntu 一致。原盘无 `userdata`。8 核、TrustCache 3/3、APFS 恢复盘 `md0s1`、`launchd` 和 `enable_usb` 均到达，未见 panic。未从 eMMC 挂载系统卷。
- 【实机验证】看门狗喂满 9 次后如期复位，Ubuntu 6.1.118 和 SSH 恢复。已还原 Run #12 三个文件。GPT、引导区、两个启动器、`boot.scr`、TrustCache 与恢复盘核对通过。未改分区、默认启动或持久化 Data。
- 【主机验证】D 盘原始在线备份全量回读通过，用户区 62,545,461,248 B 及两个 4 MiB 硬件启动区齐全。原件保留，修复副本通过 FAT 和 ext4 检查。修复版 `Ubuntu-recovery.img.zst` 已完整解压并核对长度和 SHA-256，恢复前阅读同目录的 `README-恢复说明.md`。
- 【尚未确认】实板整盘还原和独立救援启动待验证。下一步先验证独立启动和离线冷备，随后在副本上演练缩容。修正版驱动尚未合入，原 r15 仍禁止使用。

## 2026-12-30 r15 验收，禁止部署原候选

- 【主机验证】原 `7f665cbe` 在最终内核的 190 个存储虚表项中有 14 个与 Apple 锁定公开头编译的结果不符。工作站隔离修正版 `d701eac9` 逐槽 190/190、预链接 9/9、MEMMAP 15/15。尚未合入主线，未连接开发板，未实测 I/O。详见 [docs/46](docs/46-r15-independent-review.md)。
- 【主机验证】本机 macOS 工具 8/8。下方原研究报告涉及所有版本和图形渲染的概括尚缺逐版原始证据。以本次验收范围为准。

## 2026-12-29 XNU 与 macOS（含 Sonoma 14）兼容性、图形桌面专题研究与离线工具

- 【源码确认 + 官方文档记录 + 当前受阻】交付 [docs/research-macos/](docs/research-macos/REVIEW_SUMMARY.md) 全套 8 篇报告（`01`–`07` + `REVIEW_SUMMARY.md`）：确认 `macOS 14.6 Sonoma` 与当前 `iPadOS 17.7.11` 共享 `Darwin 23.6.0` / `xnu-10063.141.1`，但全系列 Apple Silicon 官方 `macOS 11–27.3` 系统层均为 `arm64e`（`FEAT_PAuth`），受 RK3588S 硬件缺 PAC 阻断；完成 `xnu-10063.141.1` 定量扫描（`XNU_TARGET_OS_OSX` `146` 文件/`851` 命中、`ptrauth_calls` `60`/`303`、`IOUserServer` `13`/`170`）、`macos-machine-config.patch` 增量核对、`WindowServer`/`IOMobileFramebufferLegacy`/`MaliMetal` 差异评估及 5 项下一轮实验建议。
- 【主机验证】新增纯标准库只读离线分析工具 [tools/macos_research/](tools/macos_research/cli.py) 与单元测试 [tests/test_macos_research.py](tests/test_macos_research.py)（`8/8` 通过），并只读解析本地 `r13b/kernel.macho`（`arm64`、非 PAC、`10063.141.1.0.0`、`iOS 17.0`）。未触板、未下 IPSW、未改签名、未推送 GitHub。

## 2026-12-29 macOS 无板联测

- 【主机验证】隔离工作站在 `07a73eb` 通过 `check-macos-storage.py` 四组合成用例及 `make -j6 check`（Python 128 通过、2 跳过），本机串口诊断 15/15。真实打包器与 eMMC 驱动解析器支持 `SystemOS → App → OS` 发布顺序，尚未验证 macOS 实际启动。
- 【源码确认】210 GiB 是参考逻辑容量。上游工具生成至少 3 GiB 的逻辑 Data 卷，当前驱动只接收至多 2 GiB 的普通 `RAMDisk`，无法直接消费 `PackedRAMDisk`。详见 [docs/06](docs/06-macos-feasibility.md)。CPU 的原生 PAC 要求仍是独立阻碍。

## 2026-12-29 r14 备份中断，待板子复位

- 【实机验证】22:24 SSH 仍超时。此前采集的本板运行设备树中，`soc-crit` 为 115 °C，`tsadc@fec00000` 已启用且 `rockchip,hw-tshut-temp` 为 120 °C。【尚未确认】当前温度、风扇状态和内核 panic 后硬件过温保护是否实际生效，配置阈值不能视作安全工作温度。
- 【当前受阻】Ubuntu 无线失联后，串口读取无线统计触发 `aic8800_fdrv` 内核 panic。SSH、USB 网卡与串口尚未恢复。需按 RESET 或重新上电，默认进 Ubuntu。未刷盘、未改分区或默认启动。最近一次 XNU 实机基线仍为 Run #12。
- 【主机验证】D 盘已有 2,251 / 14,912 块（9,441,378,304 B，15.1%），两个硬件启动区及 FAT 启动分区已核对。**缺大部分根分区与尾 GPT，禁止整盘恢复**。重启后从 0 重读，仅复用本轮读数匹配的缓存块。详见 [docs/45](docs/45-r14-emmc-backup-and-root-review.md)。
- 【主机验证】`be2721d` 的工作站 `make -j6 check` 通过。完整 21H461 OS 与 SystemOS 双窗口镜像（8,948 MiB）已通过真实驱动解析器和摘要检查。未上板，尚未验证独立救援路径、离线缩容或完整系统启动。

## 2026-12-29 Run #12（`r13c-smp`）：LubanCat-4 V1 全部 8/8 核 SMP 实机上线

- 【实机验证】复用 `r13b` 内核（未重编），仅更新 `unixnu.toml`（`33fe7131…4efe`，移除 `cpus=1`，设 `sheng-smp=1 armcpu-self-ipi=1 armcpu-mmio-sgi=0 cat-wdt-kick=45`；旧 `unixnu-r13b-v2.toml` 已备份至板端 `~/cat-backup-r13a/`）。完整日志 `logs/uart-r13c-smp-20261229-214030-984.log`（`462,292` B，`6,578` 行，`bc63b5dd…87e9`）：
  - **全部 8/8 物理核心上线**：引导核 `cpu 4`（`0x000` A55）+ 7 个从核 `smpWatch` 全部 `running`（A76：`cpu 0/1` `1812 MHz`、`cpu 2/3` `1820 MHz`；A55：`cpu 5/6/7` `1851 MHz`）；日志出现 `[0]ml_processor_register>... cpu_number 5`，证实跨核调度已生效。
  - **稳定运行**：`cat-wdt` `9/9` 喂狗（`45 s`）、`IOMobileFramebufferLegacy` `stage 10`（2 个 user client、5 次调用）、`MAIN:[0x040E] enable_usb`（`11:55:07.0334-GMT`，较单核早约 `1 s`），全程无 panic，于 `t=141 s` 预期 DW WDT 复位。详见 [docs/44](docs/44-r13c-8core-smp-live-verification.md)。
- 【尚未确认】当前 8 核均报告 `cluster_id 0` / `type 0`（未启 `sched-slowcpus=240` 与 `Rk3588Dvfs`）；GPU（Mali-G610）未接入、NPU 无 XNU 驱动；面板目视确认仍待现场进行。

## 2026-12-29 `r13` 三轮实机突破：受限 DW WDT 保活（150 s/60 s）、`IOMobileFramebufferLegacy` 上线与支撑项审计

- 【实机验证】完成 Run #9–#11 实机 `COM7` 串口验证（详见 [docs/43](docs/43-r13-wdt-keeper-display-and-storage-plan.md)，未改 `boot.scr`/GPT/分区/原版 `uefi-launcher.img`，未推送 GitHub；板端 `~/cat-backup-r13a/` 已备份 `r13a`）：
  - **Run #9（`r13a-wdt-vc`）**：`kernel-r13a.macho`（`51,036,160` B，`a7c0043d…674`）定位 `cat-wdt-kick` 未运行根因为 `bsd_init.c:1053` 对 `rd=md0` 跳过 `native_emmc_root_trusted()`，于 `~93 s` 复位。
  - **Run #10（`r13b-display`）**：在隔离树 `experiments/r13b-display` 的 `bsd_autoconf()` 无条件调用 `cat_wdt_keeper_start_once()`，补齐 7 个弱桩编译 `kernel-r13b.macho`（`51,175,424` B，`3bd688d7…110d`，`UNDEF=0`，`193/193` `IOMobileFramebufferLegacy` 绑定字节匹配，DarwinBoot C 与 `15/15` `MEMMAP` 通过）。实机完成 `cat-wdt` **`30/30` 喂狗（`150 s`）**，到期停喂后于 `t=246 s` 触发预期硬件复位，全程无 panic、无 `AMFI: No PMGR?`；因漏传 `offline-mobile-graphics-load=1`，显示探针停在 `stage 0`。
  - **Run #11（`r13b-v2-display`）**：仅更新 `unixnu.toml`（`51172279…62ff`）补 `offline-mobile-graphics-load=1`、`cat-wdt-kick=60`；实机 **`12/12` 喂狗（`60 s`）**、`t=156 s` 预期复位，且 **`IOMobileFramebufferLegacy` 达 `stage 10`**（`meta 0 init 1 size 0x2ef8 parent 1 probe 1 start 1 dt 1`、`IOSurface kext 0 found 1`、`0xee480000+0x258000` `1024×600`），`unable to get display list/framebuffer` 消失，`restored_external[6]` 打开 2 个 `IOMobileFramebufferUserClient`（仅报 `sel 12` `e00002c7` 与 `sel 28` `e00002f0`）。
- 【主机验证】主线收紧：`board/lubancat4/configs/lubancat4_defconfig` 切换 `CONFIG_XNU_SOURCE_MOCKFS=n`、`board.toml` 移除 `build-mockfs-fixture.py`（仍 `example = true`、`dram_size = "0x0"`）、新增 [CatWdtKeeper.c](board/lubancat4/package/CatWdtKeeper.c)、[append_restore_trustcache.py](scripts/remote/append_restore_trustcache.py) 及单元测试（Windows 核心测试 `56/56` 通过）。
- 【源码确认 / 主机验证】支撑项审阅：`Rk3588Xhci` 仅支持 hub/HID（不含 USB MSC）；`GT911` V1 实机 DT 引脚为 `GPIO0_PC5`（IRQ，`phandle 156`）/`GPIO1_PA0`（RST，`phandle 312`）/`0x5d`/`flipx=1 flipy=1`；`0002-armcpu-cat-timer-irq-93a5030.patch` `-p3 --dry-run` 通过；`ApplePMGRNub`（`0x740`/`0x88`）留作完整 iPadOS root 预置；`6/7` 版本 pin 不一致维持隔离树兼容组合。
- 【实机验证】Run #11 复位后已正常回到 Ubuntu，SSH 在线且 `uefi-launcher.img`/`uefi-launcher-dsi0.img`/`unixnu.toml`/`kernel.macho` SHA-256 核对无误。【尚未确认】远程操作无法目视 MIPI 面板，亮度与物理成像仍待现场确认。
- 【下一步】现场目视 DSI0；验 `cat-timer-irq=1` 与 `sheng-smp=1`；补 `sel 12`/`sel 28` 与 `ApplePMGRNub`；经独立确认与全盘备份后评估缩容 Ubuntu `p2` 复用 `Rk3588Emmc` 挂载完整 iPadOS root，并行适配 `GT911` V1 与 `Rk3588Xhci` HID。

## 2026-12-29 `r11`/`r12` 四轮实机突破：DSI0 GOP、3 模块 TrustCache、APFS `md0s1` 与 `launchd`/`restored_external` 原生用户态

- 【实机验证】完成 Run #5–#8 实机 `COM7` 串口验证（详见 [docs/42](docs/42-r11-r12-dsi0-trustcache-apfs-launchd.md)，未改 `boot.scr`/GPT/分区/原版 `uefi-launcher.img`，未推送 GitHub）：
  - **Run #5（`uefi-launcher-dsi0.img`）**：`MIPI0` `vp2` `1024×600p60`、`344460 Kbps×4`（相对 Linux `dmesg` `344453` 偏差 `0.002%`）、`[DSI0] Panel power/reset/backlight enabled` 与 `UniXNU` `1024×600` 菜单成功，键 `3` 正常重启回 Ubuntu。因远程操作，面板肉眼可见亮度/画面仍为【尚未确认】。
  - **Run #6（`pkg-tc-only`）**：GOP 交接 `base=0xEE480000`、`1024×600`、`row=4096`、`32bpp`；真实 `21H461` 外部 TrustCache `2/2` 加载成功；无根盘按预期止于 `IOKitBSDInit.cpp:984`。
  - **Run #7（`pkg-ramroot-serial`）**：`176 MiB` `RestoreRamDisk.apfs.img` 挂载 `md0` 后于 `/sbin/launchd` 报 `errno 8`（`ENOEXEC`）`@kern_exec.c:8264`；【主机验证 + 源码确认】排除架构与 `decmpfs`（`268` 个资源叉 Mach-O 均为普通 `arm64`，`/sbin/launchd` `561,856` B 位于 `StaticTrustCache`，仅 `228/268` 需 `RestoreTrustCache`），根因为 `r10` 内核开启了 `CONFIG_XNU_SOURCE_MOCKFS=y` 抢占 `apfs` 并把 `/sbin/launchd` 映射到 `md0` 偏移 `0` 的 APFS 头。
  - **Run #8（`r12-nomockfs-tc3`）**：在隔离目录 `experiments/r12-nomockfs/` 以 `XNU_SOURCE_MOCKFS=0` 重建并预链接 `kernel-nomockfs.macho`（`51,015,680` B，`b28406ac…8d17`，`_mockfs_*` 全移除），追加 Apple 签名 `RestoreTrustCache.bin`（267 项无损 v1→v2 容器封装，零伪造哈希，`ValidTrustCaches(67792)=1`）形成 `21H461-trustcache-with-restore.bundle`（`67,792` B，`abff642e…ecfa`）。实机在**不传 `amfi_get_out_of_my_way=1` 或 `amfi_allow_any_signature=1`** 下完成：`3/3` TrustCache 加载 → `apfs_vfsop_mountroot` 挂载 `md0s1` → `/sbin/launchd`（`libignition-56~62436`）→ `xpcproxy[3]` → `restored_external[3]/[6]`（监听 `[::]:5000`/`[::]:62078`）→ `MAIN:[0x040E] enable_usb`；**全程无 kernel panic**，稳定运行满 `89.5 s` 后由 DW WDT 复位回 Ubuntu 启动流程（`diagnose_xnu_serial.py`：`highest_stage='XNU userspace'`、`F07_WATCHDOG_RESET`）。实测印证显示缺口：`unable to get display list` / `unable to get framebuffer`。
- 【尚未确认】Run #8 末尾 Ubuntu 已引导至 `[4.386704]`，但后续两次 SSH 在 banner exchange 超时，板端在线状态待用户侧复查；板端 `~/cat-backup-r11-ramroot/` 已备份 `r11` 文件，`r12-nomockfs-tc3` 不影响默认 Ubuntu 启动。
- 【下一步】独立受限 DW WDT keeper（消除 `89.5 s` 复位）、`GopFramebuffer`/`NativeLegacyDisplay` 显示注册（接管 `0xEE480000` `1024×600`）、独立确认后的非破坏 eMMC 存储方案（`< 4 GiB` ADMA2）、输入（`GT911`/USB HID）与主线 `lubancat4_defconfig` 是否切换 `CONFIG_XNU_SOURCE_MOCKFS=n`。

## 2026-12-29 `r11` 整晚主机闭环：DSI0 启动器、真实 `21H461` TrustCache/RAMDisk 载荷与支撑项审阅

- 【主机验证】完成两项纯软件重大交付（未连接开发板、未占 COM7、未改 `boot.scr`/GPT/分区/eMMC、未推送 GitHub；工作站总占用 `16G / 100 GB`）：
  - **独立 MIPI DSI0 UEFI 启动器**：基于开发板只读导出的 `EBF410173V1RQ` / `H7001B40-V4` 真实参数（`1024×600@60.0000 Hz`、`OscFreq=51669`、`4-lane`、`flags=0xA03`、43 B `init-seq`、`GPIO1_PD2` 供电、`GPIO1_PA1` 复位、`PWM2/GPIO0_PC4 func 3` 40 kHz `200/255` 背光），隔离编译 `uefi-launcher-dsi0.img`（`5,251,560` B，`36571d14…bbdf`），`346/346` PE32+ 模块通过、`NorFlashDxe` 剔除、`RK3588Dxe.efi` 含 `EBF410173V1RQ` 与精确 43 B 序列，原版 `uefi-launcher.img`（`d612c243…974f`）未改动。详见 [docs/40](docs/40-dsi0-panel-and-uefi-launcher.md)。
  - **真实 `21H461` 固件、TrustCache 与最小 RAMDisk**：工作站 `opencode`（固定 `ses_d401d9bf8ffee0c47jhKtP3PfF` / `vercel/deepseek/deepseek-v4.1-flash-1214#max`）完成完整 `iPadOS 17.7.11 (21H461)` IPSW（`6,835,124,840` B，`c84ad24b…a1451`）下载校验，提取打包官方 `21H461-trustcache.bundle`（`61,356` B，`7416ca4f…23a7`，2,478+76 项）及解包原始 APFS `RestoreRamDisk.apfs.img`（`184,549,376` B = `176 MiB`，`aadb59ed…fc05`，卷名 `ramdisk`），实测编译执行 `DarwinBoot.c` 原函数通过 `ValidTrustCaches(61356)=1` 与 `RamdiskLayout(184549376)=1`。
  - **三份 `r11` 候选载荷验收**（保存于 `output/r11-packages-20261229/`）：`pkg-tc-only`（`used=67,354,624` B）、`pkg-ramroot-serial`（`rd=md0`，`used=251,904,000` B）、`pkg-display-dsi0`（`rd=md0 -progress`）全部通过 `test-kernel-parser.py`、`test-adt-window.py` 与 15/15 实机 `MEMMAP` 回放（`[0x4027c000, 0xc027c000)`，`< 4 GiB`）。
  - **工具与测试扩展**：扩展 `build_diag_payload.py`、`verify_darwinboot_payload.py`、`diagnose_xnu_serial.py` 支持可选 `TrustCache`/`RAMDisk`/`PackedRAMDisk` 与 `display_and_gop`/`root_and_userspace`/`input_devices` 分层诊断；10 个本地测试模块 `80/80` 通过（`skipped=2`）。
- 【源码确认】**苹果标与显示真实边界**：`DarwinBoot` 仅画 `24×24` 绿块，`xnu/pexpert/AppleBoot.h` 未引用，`-progress` 仅开 `GearImage.h` 齿轮动画，核心 XNU 无 `-v` 解析；`SpringBoard`/`backboardd` 需完整 iPadOS root（`OS 5,796 MiB` + `SystemOS 3,150 MiB`）与显示驱动移植，本轮候选载荷诚实定位于 `DSI0` GOP 点亮 + `TrustCache` 真实加载 + `RestoreRamDisk` 冲刺 `/sbin/launchd`。
- 【主机验证】完成 `Rk3588Emmc` 两项官方 host test（本板 `p1`/`p2` 已占满，禁止套用 EVB10 布局）、DW WDT 独立 C keeper 主机模型（`0xFEAF0000`，`CRR=0x76`）、两份 `CAT_TIMER_IRQ` 补丁（`3c8744fc`/`93a5030`）与 `6/7` 版本 pin 差异核对。详见 [docs/41](docs/41-r11-overnight-ramroot-display-audit.md)。
- 【尚未确认】明早需用户独立确认后，按 [docs/41](docs/41-r11-overnight-ramroot-display-audit.md) §5 分步旁路部署验收 `uefi-launcher-dsi0.img` → `pkg-tc-only` → `pkg-ramroot-serial` → `pkg-display-dsi0`；`RestoreTrustCache`（legacy v1）未并入 bundle，profile 第二 pin `8900d6a9…` 仍待确认；触摸 `GT911` 与 USB HID 待后续接入。

## 2026-12-29 `r10-adt` 第四次实机启动：越过 `AppleImage4`/`AMFI`/`PE_lockdown_iokit` 到达 `bsd_init` 与等待根盘

- 【实机验证】按用户批准将 `r10-adt` 的 `kernel.macho.adt`（`13,696` B，`3edbbf3e…9f35`）与 `unixnu.toml`（`831` B，`afbf0c83…649b`）部署至 `/boot/firmware/EFI/UniXNU/`（保留既有 `kernel.macho` `01e51df2…36ab`），`orig-242` `242/242`、`SHA256SUMS` `3/3`、`TOTAL=247` 全部通过；完整捕获 `logs/uart-xnu-diag-20261229-172850-069.log`（`426,434` B，`5,859` 行）：
  - **全部安全扩展加载注册**：`corecrypto`（19/19 `FIPSPOST_KEXT`，`69 ms`）→ `AppleImage4 v6.3.0`（`crypto-hash-method` panic 消失）→ `AMFI`（`queried model name from device tree: iPad7,1`、`Booted in a VM`、`Enabling developer mode`）→ `Sandbox`（Seatbelt）。
  - **全部 `trust_cache_init` 后置检查点通过**：`no external trust caches found (segment length is zero)` → `OSKextRemoveKextBootstrap` → `machine_lockdown`（`kernel_do_post - done`）→ `PE_lockdown_iokit` → `bsd_init`。
  - **进入完整 BSD 内核初始化**：`CoreAnalyticsHub`、`MAC Framework`、`mbinit [64 MB]`、`DLIL` SUM16、`Skywalk` 18/18 自检、`lo0` 线程调度、`AppleFSCompressionTypeZlib`、`com.apple.filesystems.apfs v2236.140.6`、`IOSurfaceRoot::installMemoryRegions()`；`ArmCpu` 注册单核 `cpu_number 0`（印证旧 `interrupt-controller` 提示不影响 `/arm-io/intc`）。
  - **抵达预期无根盘终点**：`Couldn't alloc class "NativeEmmc"` → `Waiting on <IOMedia / Apple_HFS>` → `Still waiting for root device`（`Boot: 0x6b324e1a` → `Calendar: 0x6b324e56`，精确等待 `60 s`）→ `panic(cpu 0 caller 0xfffffff00797c5b0): Failed to mount root device @IOKitBSDInit.cpp:984`；随后 `t=64s` 立即复位回原 Ubuntu（SSH 在线，`TOTAL=247`）。
- 【主机验证】修正 [diagnose_xnu_serial.py](scripts/remote/diagnose_xnu_serial.py) `F10_NO_ROOT_DEVICE` 大小写匹配（`Still waiting for root device`），回放命中 `['F08_EARLY_PANIC', 'F10_NO_ROOT_DEVICE']`、`highest_state='PE_lockdown_iokit_passed'`、`static_cache_status='missing_zero_length'`；60 s 超时与线程调度【技术推测】暗示 PPI 27 工作，但未加 `CAT_TIMER_IRQ` 探针前保持 `first_timer_irq_observed=false`。详见 [docs/39](docs/39-r10-adt-bsd-init-and-root-wait.md)。
- 【策略更新】已在 [AGENTS.md](AGENTS.md) 记录开发板合理范围内 `root`/`sudo` 授权，但未写入明文密码（遵守不落盘约定，仅在当前会话内存管道使用）。
- 【尚未确认】下一步聚焦：RAM 根盘与静态 TrustCache（或审阅 `Rk3588Emmc` `< 4 GiB` 非破坏方案）、独立受限 DW WDT keeper（`89.5 s` 窗口）、以及后续多核 `sheng-smp=1` 验证。

## 2026-12-29 `r10` 首次实机启动（原版 corecrypto 69 ms + AppleImage4 加载）与 OS-ADT 修复

- 【实机验证】按用户批准将 `r10` 候选载荷（`51,007,488` B `kernel.macho` `01e51df2…36ab` + `kernel.macho.adt` `2f91e7aa…1734` + `unixnu.toml` `7dc46cf7…e752`）部署至板端 `/boot/firmware/EFI/UniXNU/`，`orig-242` 242/242 与 `SHA256SUMS` 3/3 全部通过、`TOTAL=247`；捕获 `logs/uart-xnu-diag-20261229-171911-449.log`（`422,289` B）：
  - `DarwinBoot` 实机分配与主机模型一致：`va=0xFFFFFFF00427C000 pa=0x4027C000 args=0x442A0000 entry=0x434145B8 owned=0x80000000`；`KernelCache UUID: 99EE66BB3B1EC962CE0D71B8144C5FBA`、`Kernel UUID: 8064089A-D747-39AD-8AE5-9F633A266F25`。
  - **原版 Apple `com.apple.kec.corecrypto` 通过全部 19 项 `FIPSPOST_KEXT` v14.0 自检（`69 ms`，快于 `r9` 纯 C 版 `217 ms`）**。
  - **原版 Apple `com.apple.security.AppleImage4`（`Darwin Image4 Validator Version 6.3.0`）加载并执行 `mpo_policy_init`、注册 `AppleImage4 hooks`**，打印 `magazine[pdmg..c1ep]: failed to read nonce slot data: 2`，在 `trust_cache_init` 前停于 `panic(cpu 0 caller 0xfffffff004a982d4): panic: non-sensical crypto hash method: `，`t=27s` 自动重启回原 Ubuntu（SSH 在线）。
- 【主机验证 / 源码确认】根因为 `build_diag_payload.py` 此前未合并 `ipados-17.7.11-21H461/profile.toml` 的 `[adt]` 表，缺失 `/chosen/crypto-hash-method="sha2-384"` 与 `AMFI` 所需 `/chosen/amfi-only-platform-code=1`、`certificate-*`、`/device-tree/model="iPad7,1"` 等字段。已为 [build_diag_payload.py](scripts/remote/build_diag_payload.py) 增加 `--merge-os-adt` / `--require-os-adt` 及 [test_diag_payload.py](tests/test_diag_payload.py) 回归测试（保持 `board/lubancat4/board.toml` 草稿不变）。
- 【主机验证】生成并验收 `r10-adt` 载荷（Git 忽略目录 `output/diag-payload-r10-adt-20261229/`）：`kernel.macho` SHA-256 不变，`kernel.macho.adt` `13,696` B（`3edbbf3e…9f35`，`22` 节点），`unixnu.toml` `831` B（`afbf0c83…649b`）；通过上游 DarwinBoot C 测试台（29 项拒绝用例）与 15/15 `MEMMAP` 回放（`[0x4027c000, 0xc027c000)`）及本地 `--verify-only --require-os-adt`。详见[docs/38](docs/38-r10-first-prelinked-boot-and-os-adt.md)。
- 【尚未确认】`r10-adt` 尚未上板部署，需用户单独批准替换 `.adt` 与 `unixnu.toml` 后进行第 4 次单核采集，核验是否推进至 `AMFI`、`trust_cache_init` 与 `OSKextRemoveKextBootstrap`。

## 2026-12-29 第 10 轮收尾：真实 21H461 预链接验收、`r10` 候选载荷与 `docs/37` 核对

- 【主机验证】收尾 Codex 中断的第 10 轮复核（未操作开发板、未下载 6.8 GB 整包、未推送 GitHub）：获准分段读取的 `21H461` arm64 `kernelcache.decompressed`（`46,415,872` B，SHA-256 `f18b4df8…969de7`）通过修正后的 `prelink_inputs.py`（`input_ready`）、`audit_r2_prelinked.py`（`10/10`）与 `analyze_prelink.py`（`9/9`，`real_prelink_executed=true`），修复 `tests/test_r10_prelink.py` 3 处旧版本号硬编码；内存重算候选与 `experiments/r10-review/upstream/kernel/kernel.macho` 一致（`51,007,488` B，SHA-256 `01e51df2…36ab`），`69,294` 条指针绑定逐条回读通过，`early_security_init`（`AppleMobileFileIntegrity` `0xfffffff005ab4ae0 -> 0xfffffff004ab4ae0`）、`AppleImage4`/`AMFI`/`corecrypto` 4 条注册/加密绑定全部到位。
- 【主机验证】确认 `SoftwareAES` 22 项 recorded 绑定为滑移后（`slide=-0x1000000`）地址，22/22 落入候选 `com.apple.iokit.IOCryptoAcceleratorFamily`（21 项 `__TEXT_EXEC`、1 项 `gMetaClass` `__DATA`；`0xfffffff004a80038` 为 ARM64 函数序言）。
- 【主机验证】生成并复核 `r10` 候选单核诊断载荷（Git 忽略目录 `output/diag-payload-r10-20261229/`，保持 `cpus=1 sheng-smp=0 startup_debug=1 kt_fixed_zones=120`、无 `.trustcache` 附件且无占位、`timeout=-1`、`default="exit"`）：`kernel.macho` VA `0xfffffff00427c000..0xfffffff00829e000`（跨度 `0x4022000`、偏移 `0x27c000`），通过工作站上游 DarwinBoot C `ParseKernel`/`AdtNode`（29 项拒绝用例）/`PlaceImage` 与 15/15 实机 `MEMMAP` 回放（唯一候选 **`[0x4027c000, 0xc027c000)`**，`boot_args_pa=0x442a0000`、`device_tree_pa=0x442a4000`、`top_of_kernel_data_pa=0x442a8000`），Windows 本地复核 `build_diag_payload.py --verify-only` 与 15/15 原始日志回放均通过。
- 【源码确认】工作站实码核对：`ArmCpu.cpp` 使用虚拟定时器 **PPI 27**（`kSgiPpiEnable = 0xffffU | (1U << 27)`、`cntv_ctl_el0`），`armcpu-diagnostics=1` 仅开 panic 检查；`pe_identify_machine.c:212–215` 在 `gPicBase == 0` 时提前 `return 0`。已将单核诊断文档顺延至 [docs/37](docs/37-single-core-diagnostics-and-timer-observation.md) 消除与 [docs/36](docs/36-r10-offline-prelink.md) 的重号。
- 【尚未确认】`XnuPrelink` 产物标注 `runtime_qualified=false`、`loadable=false`；尚未上板部署验证。`r9` 封装版（`7be9db50…88f0`）保留作回退。

## 2026-12-29 单核诊断分层、TrustCache 占位一致性与定时器观测方案

- 【主机验证】未连接串口、开发板或工作站，未上传日志，未重复修改 `ee8c094` 的折行与复位逻辑，保持 `cpus=1 sheng-smp=0`。基于本地 `r2`/`r9` `kernel.macho` 精确字符串补齐 [diagnose_xnu_serial.py](scripts/remote/diagnose_xnu_serial.py) 的 `details.trustcache`、`details.post_trustcache_checkpoints` 与 `details.interrupt_and_timer`：区分 Image4/AMFI 接口缺失、`amfi interface is stale: %u`、静态接口不支持、空段缺失、`memory-map` 缺失、加载失败、仅跳过工程模块、已加载模块，并严格区分进入与无间隔 panic 越过 `trust_cache_init`、`OSKextRemoveKextBootstrap`、`machine_lockdown`、`PE_lockdown_iokit`（保留两份实机日志均仅命中 `F08_EARLY_PANIC`）。
- 【主机验证】更新 [build_diag_payload.py](scripts/remote/build_diag_payload.py) 与 [verify_darwinboot_payload.py](scripts/remote/verify_darwinboot_payload.py)：校验有无 `kernel.macho.trustcache` 时 `/chosen/memory-map/TrustCache` 16 字节全零占位、`1..16 MiB` 边界、`SHA256SUMS` 文件集合及槽位对齐/无重叠；两份本地载荷目录均通过 `--verify-only`（`trustcache=absent files=3`）。
- 【实机验证 / 主机验证】回读本地 `r9` ADT 与 Mach-O 确认旧 `pe_arm_map_interrupt_controller: failed to find the interrupt-controller.` 属 Apple 节点名提示，而 `ArmCpu` 匹配 `/arm-io/intc`（`interrupt-controller` 为空布尔属性）；`clock_init` 与 `FIPSPOST_KEXT` tick 递增不能证明定时器中断到达（`first_timer_irq_observed=false`），已给出单核一次性探针 `CAT_TIMER_IRQ` 观测方案。详见[docs/37](docs/37-single-core-diagnostics-and-timer-observation.md)。
- 【主机验证】Windows 本地 10 个测试模块共 75 项（73 通过，2 项因无 `dtc` 跳过，0 失败）。【尚未确认】未重跑工作站 Linux C `DarwinBoot` 测试台，未读取工作站上的 `ArmCpu.cpp` 与 `pe_identify_machine.c`。

## 2026-12-29 两轮实机复盘与第 10 轮准备

- 【实机验证 / 主机验证】回放下列两份 UART2 日志，r2 止于 `zalloc`，r9 在 19 项 FIPSPOST 通过后止于 `trust_cache_init`。`LC_UUID` 和 r9 panic 日志一致。两轮同时更换内核和参数，尚未单独验证 `kt_fixed_zones=120` 的效果。两次均见 `MACH Reboot` 后重新出现 DDR，复位来源未确认。
- 【主机验证】修正 UEFI 第 100 列折行及日志开头 Linux 重启掩盖后续复位的问题。Windows 串口相关 18 项测试通过。两份实机日志均恢复 `owned=0x80000000` 和完整参数，`details.post_handoff_resets` 各记录一次复位，均只命中 F08。
- 【源码确认 / 主机验证】用 UniXNU `profiles.load` 离线验证本板完整继承 `21H461` 的 31 个预链接根组件和 AMFI 初始化设置。XnuPrelink 检查 r2、r9 的两个预链接 ABI 标记均为版本 1。优先在独立树用 r2 的 `prelinked` 配置做候选，r9 封装版留作对照。
- 【当前受阻】本地仓库和工作站项目区按文件名未发现匹配的原版 kernelcache，尚未执行真实预链接。详见[第 10 轮分工与验收条件](docs/35-r10-prelink-plan.md)。本轮未接触板子、未下载固件、未推送 GitHub。

## 2026-12-29 第二次实机验证：`r9` 封装版 `source` 内核通过全部 19 项 FIPSPOST（217 ms），精确停于预期 `image4 interface not available`

- 【实机验证】按用户批准将 `r9` 封装版 `source` 载荷（`artifacts/mach.development.bcm2837.unstripped` `18,468,296` B `7be9db50...88f0` + `kernel.macho.adt` `0ee15bf2...f4fa` + `unixnu.toml` `7189c893...ce96`［含 `kt_fixed_zones=120`］）替换写入 `/boot/firmware/EFI/UniXNU/`；部署后 `3/3` 新文件、原有 **`242/242`** 文件全部一致、`TOTAL=247`。
- 【实机验证】`COM7` 完整捕获 `logs/uart-xnu-diag-20261229-162035-611.log`（`421,360` B，`5,770` 行）：
  - `DarwinBoot` 交接：`va=0xFFFFFFF007004000 pa=0x41004000 args=0x42278000 entry=0x414285B8 owned=0x80000000`，`CurrentEL 1`、`ID_AA64MMFR0_EL1=0x101122`。
  - **`kt_fixed_zones=120` 彻底跨过 `kalloc.c:1779`**：依次通过阶段 `4 → 5 → 6 → 7 → 12 → 13 → 14 → 15 → 16`（含 `zalloc`、`PMAP_ACTIVATE_KERNEL`、`machine_init`、`clock_init`、`task_init`/`thread_init`、`kdp_init`、`sysctl`、`PE_init_iokit`、`IONVRAM` 8,192 B proxy、`early_boot`、`lockdown_mode: off`、`mac_policy_initmach`、`vnguard_policy_init`、`dtrace_early_init`）。
  - **`corecrypto_kext_start` 与全部 19 项 `FIPSPOST_KEXT` v14.0 自检在 RK3588S 实机全部 `PASSED`（合计 `217 ms`）**：`hmac`、`integrity`（124 ms）、`indicator`、`aes_ecb`、`aes_cbc`、`rsa_sig`（14 ms）、`ecdsa`（33 ms）、`ecdh`（1 ms）、`aes_ccm`、`aes_cmac`、`hkdf`、`pbkdf`（29 ms）、`drbg_hmac`、`kdf_ctr`、`kdf_ctr_cmac`、`aes_gcm`、`aes_xts`、`tdes_ecb`、`drbg_ctr`，最后打印 `corecrypto_kext_start completed successfully`。
  - **精确命中 `r9` 静态审计预测的首个确定性阻断**：`kernel_bootstrap: trust_cache_init` → `panic(cpu 0 caller 0xfffffff0077683a0): image4 interface not available @kern_trustcache.c:472`，输出完整 Paniclog v14（`Kernel UUID: 16FC56D1-E658-3F10-8030-8AA6B0B7E95E`、Zone info、`backtrace`），随后 `MACH Reboot` 并在约 `t=26s` 重新进入 `DDR`/`SPL`/`BL31` 自动启动回原 Ubuntu。
- 【技术推测】`r2` 在 `zalloc` panic 后等满约 89 s 由 DW WDT 复位，而 `r9` 在 `t=26s`（panic 后约 23 s，或含串口刷写延迟后立即）重启，疑似已过 `PE_init_iokit` 注册了 `PE_halt_restart` / PSCI reset 路径（尚未逐符号核实）。
- 【当前受阻】当前唯一明确阻断推进至 `bsd_init` / 用户态的是 **TrustCache 缺少真实 Image4/AMFI 接口提供者**（`kern_trustcache.c:472`），同时无 `Rk3588Emmc`/RAM 根盘与独立看门狗 keeper。

## 2026-12-29 首次 LubanCat-4 V1 原生 XNU 23.6.0 实机启动（到达 `zalloc` 阶段）

- 【实机验证】按用户批准向 `/boot/firmware/EFI/UniXNU/` 新增 3 个文件（`unixnu.toml`、`Payloads/kernel.macho`［`r2` 裸 `prelinked` `17cbdaee...73d0310`］、`Payloads/kernel.macho.adt`［`d638d65c...f0`］）；部署后 `/boot/firmware` 共 `247` 文件，新增 `3/3`、`uefi-launcher.img`/`CatintoshProbe.efi` 及原有 **`242/242`** 文件 SHA-256 全部通过，零覆盖。
- 【实机验证】`COM7`（`1500000 8N1`）完整捕获 `logs/uart-xnu-diag-20261229-154800-036.log`（`139,569` B，`2,368` 行）：
  - U-Boot 2017.09 实测 `fdt_blob=0xeb9f9978`，`fatload`/`booti` 启动 `UniXNULubanCat4`；`UniXNU` 自动加载 `\EFI\UniXNU\unixnu.toml`（`default 0 'exit', timeout -1 ms, input yes`），人工选 `2`（`xnu-diag`）并 `Enter` 确认成功进入 `DarwinBoot`。
  - **`DarwinBoot` 实机分配与主机模型逐字节一致**：`va=0xFFFFFFF007004000 pa=0x41004000 args=0x41E90000 entry=0x414145B8 owned=0x80000000`（`[0x41004000, 0xC1004000)`，2048 MiB），`CurrentEL 1`、`SCTLR_EL1=0x30D0180D`、`ID_AA64MMFR0_EL1=0x101122`、`video=0xEDEF0000 1920x1080 32bpp`；`ExitBootServices` 前 `UniXNUBootWdt` 最后一次喂狗（窗口约 89 s）。
  - **首次在 LubanCat-4 V1 观察到原生 XNU 23.6.0 执行**：依次打印 `reached phase 4`、`kprintf initialized`、`Serial mode specified: 00000003`、`initialize_screen`、`Darwin Kernel Version 23.6.0`、`kernel_bootstrap: vm_mem_bootstrap`、`pmap_steal`、`reached phase 5`、`pmap_startup() 45936 microsec`、`vm_page_bootstrap: 512480 free pages, 11808 wired pages`、`kmem`、`reached phase 6`、`vm_compressor_mode is 8`、`zalloc`、`VM bootstrap done: 39 maps, 112 entries and 115 holes left`。
  - **首个实机停点（在 `EARLY_BOOT` / `prng_random` / `trust_cache_runtime_init` 之前）**：`kernel_startup_initialize_upto[7, rank 2]: 0xfffffff0079d3db8(0)` → `panic(cpu 0 caller 0xfffffff0079d12c0): kalloc.c:1779 Assertion failed: n_zones_sig + n_zones_type + 1 <= 32` → `MACH Reboot`（约 t=90 s 由 `UniXNUBootWdt` 硬件看门狗复位回到原 Ubuntu `Linux 6.1.118`，当前 SSH 在线）。
  - 另实测记录：`pe_arm_map_interrupt_controller: failed to find the interrupt-controller.` 与 `pe_arm_init_debug: failed to find cpu-debug-interface`（待核对是否为 ArmCpu 接管 GICv3 前的预期提示）。
- 【源码确认 / 技术推测】`osfmk/kern/kalloc.c:450,1506–1546,1763–1780` 显示 `kt_fixed_zones` 为 `TUNABLE` 启动参数；精简裸内核缺少大量 kext `kalloc_type` 大小类，怀疑默认 `kt_fixed_zones` 预算集中分配导致某单一尺寸类 `n_zones_sig + n_zones_type + 1 > 32`（`kt_zones_for_size[32]` 栈数组上界）。待 OpenCode 完成 `source` 内核后结合 `KT_OPTIONS_DEBUG` / `kt_fixed_zones` 核查；并记录 `parse_serial_log.py` / `diagnose_xnu_serial.py` 对串口折行（`owned=0x80000\n000`）与 ` DDR ` 前导空格的待修细节。

## 2026-12-29 最小单核 XNU 诊断启动载荷准备与离线复核

- 【源码确认】完成 `UniXNU` / `DarwinBoot` / `uefi-orangepi5` 介质发现与加载机制审计：现有 `uefi-launcher.img`（`189a9d3-unixnu`）已内建 `UniXNU.efi`/`UniXNUDxe.efi`/`DarwinBoot.efi`，无需重编固件或额外 EFI 程序；`UniXNU` 枚举 FAT 卷读取 `\EFI\UniXNU\unixnu.toml`（不校验卷标），`path = "Payloads/kernel.macho"` 自动配对同名 `.adt`，无 IPSW/RAMDisk/TrustCache/GpuAddon/vroot 时最小组合为 `unixnu.toml + kernel.macho + kernel.macho.adt`；`Toml.c` 支持负整数，`timeout = -1` + `default = "exit"` 阻止自动启动并保留退出至 UEFI Shell。
- 【主机验证】新增可替换内核打包与独立回读校验脚本 [scripts/remote/build_diag_payload.py](scripts/remote/build_diag_payload.py)、最终载荷 DarwinBoot C 复核脚本 [scripts/remote/verify_darwinboot_payload.py](scripts/remote/verify_darwinboot_payload.py)、U-Boot 2017.09 非持久化脚本工具 [scripts/remote/uboot_diag_script.py](scripts/remote/uboot_diag_script.py)、14 阶段/5 里程碑离线串口诊断器 [scripts/remote/diagnose_xnu_serial.py](scripts/remote/diagnose_xnu_serial.py) 及对应回归测试（`tests/test_diag_payload.py`、`tests/test_uboot_script.py`、`tests/test_xnu_serial_diag.py`），文档见 [docs/29](docs/29-minimal-xnu-diag-payload.md)。`board/lubancat4/board.toml` 仍保持 `example=true`、`dram_size="0x0"`、无 `[userdata]`。
- 【主机验证】在隔离工作区 `experiments/boot-payload/` 以 `r2` 裸 `prelinked` 内核（`14,390,864` B，`17cbdaee...73d0310`，明确标注 `prelinked-host-only` / `runtime_ready=false`）产出并回传至 `output/diag-payload-20261229/`：`kernel.macho.adt`（`12,844` B，`d638d65c...f0`）、`unixnu.toml`（`806` B，`9237b493...dd`）、离线 64 MiB `diag-esp.fat.img`（`855955c6...96`）、两版 `boot-diag.scr`（`table_end=0`/`0xffffffff`）与完整 `SHA256SUMS`。上游真实 `DarwinBoot` C `ParseKernel`/`AdtNode`/`PlaceImage` 及 4 份实机日志 15/15 `MEMMAP` 块（唯一候选 `[0x41004000, 0xc1004000)`，主机模型候选，未实机分配/EBS/执行）全部通过。Linux 28 项单元测试（27 ok、1 因未上传含设备身份原始日志跳过）通过。
- 【当前受阻】待 OpenCode 交付 `source` 加密版内核与核实 `trust_cache_runtime_init`（Image4/AMFI），并用同一工具链重打包复核；现有内核无 `wdt-kick`（约 89 s 复位风险）。本轮未操作开发板、串口或 `experiments/r2/`/`experiments/r9/`，部署须用户单独批准。

## 2026-12-29 第 9 轮：独立 source 模式内核、TrustCache/串口/看门狗与版本治理审计

- 【主机验证】在独立工作区 `experiments/r9/tree-lubancat4/` 删除 `build/`、`.cache/fakeroot` 与两个 `*-work` 克隆后，以固定工具链、`MAKEFLAGS` 覆盖、`clang-24` 和 P0 source 配置（`XNU_CRYPTO_BOOTSTRAP=source`、`XNU_SOURCE_CORECRYPTO14=1`、`XNU_NATIVE_AES=0`，保留 `XNU_ARMCPU/ARM_DT_PLATFORM/SOURCE_PTHREAD/SOURCE_MOCKFS/NATIVE_ARCH_TIMER/NATIVE_PAN/TRUST_CACHE_RUNTIME` 等为 1）完成两次干净构建：1,010 个对象全部来自 r9 树、0 编译器错误；bootstrap 链接停在 5 个真实缺口（首项 `_source_corecrypto14_bootstrap in prng_random.o` 引用 `_corecrypto_kext_start`），补齐归档后 `XNU_BOOTSTRAP=0` 链接与 `seal-source-crypto-kernel.py` 封装退出码 0、0 未定义符号。最终 sealed 内核 `mach.development.bcm2837.unstripped` 18,468,296 B，SHA-256 `7be9db507f78bc188437ebf96b5aff05cc8468659d7bc9d70ab810ce303a88f0`；POST HMAC（`fbee36bc…11703a5a`）与 `__TEXT_EXEC,__text` 重算一致；strip 版 `6d6fbcc9…c2297bb3`、`.noctf` `973fb85b…cfd9550a` 为封装前中间产物；r2 树/内核未变。两次干净构建四类产物哈希逐项相同（固定 `KERNEL_BUILD_DATE`/`KERNEL_BUILD_OBJROOT`；builder 仍为 `whoami`，跨账号未验证）。
- 【主机验证 / 源码确认 / 当前受阻】Image4/AMFI/TrustCache 审计：`trust_cache_runtime_init` 编译为默认分支（非 TXM/PPL monitor），含 `img4if==NULL`/`amfi==NULL`/`amfi->TrustCache.version<2` 三条 panic guard；1,010 对象与全部 7 个链接归档对 `_img4_interface_register`/`_amfi_interface_register` 的未定义引用为 0，源码无调用点/提供者实现，`_img4if`/`_amfi` 初始为 NULL。若执行到达 `trust_cache_init`，预期 panic `image4 interface not available`；本轮未削弱/关闭检查、未提供假接口，真实 Image4/AMFI 提供者仍缺失。
- 【源码确认 / 主机验证】早期串口与首个故障点：`serial=3=OUTPUT|INPUT`；`debug=0x10014e` 置 `DB_NMI/DB_KPRT/DB_ARP/DB_REBOOT_ALWAYS`（0x2/0x100 废弃，未置 `DB_HALT`）；`-enable_kprintf_spam` 仅 DEVELOPMENT 清 `disable_kprintf_output`；`startup_debug=1` 在 KPRINTF 后打印阶段/startup entry；`cpus=1` 与 `cpumask` 互斥且保留 boot CPU；`sheng-smp=0` 关闭 ArmCpu 从核；`-v` 在 XNU 核心源码中无解析点。首条 XNU UART 证据为 `kprintf initialized`，随后 `Serial mode specified: 00000003`；`__start`→早期静默阶段→串口→`kernel_bootstrap`→EARLY_BOOT source corecrypto POST→`trust_cache_init`（当前预期阻断）已逐步核对；最终 sealed/strip 内核通过主机 DarwinBoot `ParseKernel` 与临时 ADT 窗口检查（候选 `[0x41004000,0xc1004000)`），未执行内核。
- 【主机验证 / 技术推测】看门狗：launcher 预置 DW WDT `0xFEAF0000`（CR=0x9、TORR=0xF），UEFI 驱动每 5 s 喂至 EBS 最后喂一次；按实机测得约 24,000,700 Hz，窗口 `0x7FFFFFFF/24,000,700 = 89.4758756 s`（UEFI 显示 89 s）。当前 source 内核未链接 `Rk3588Emmc`/NativeEmmc，XNU 无 DW WDT 驱动，`wdt-kick` 无效；`wdt=-1` 只是 SCHED_HYGIENE 调试参数。独立受限 keeper 方案仅完成主机模型（300 s 示例 60 次 kick、停止后复位；迟到/漏喂均超时）与源码常量审计，未实现/未编入内核。
- 【主机验证 / 源码确认】版本治理：manifest 与 catalog 共同 7 项中 6 项不一致（`AppleKeyStoreState/ArmCpu/ArmDTPlatform/DarwinBoot/GopFramebuffer/XnuPrelink`）；隔离树采用 `ArmCpu 93a5030 + 4 补丁`、`AppleKeyStoreState 8c70daf`、`ArmDTPlatform 8491e986`，未改 `manifests/upstream.tsv`、`third_party/` 或 `check-profile.py`；`SoftwareAES`（XNU_NATIVE_AES=0）与 `XnuPrelink` 未用于本轮 source 内核。新增 `build-xnu-source-kernel.sh`、`verify_xnu_source_kernel.py`、`audit_image4_amfi_trustcache.py`、`audit_early_boot.py`、`watchdog_model.py`、`audit_version_governance.py`、`manifests/r9-source-build.tsv`、`tests/test_source_build.py`（12 项）与 docs/30–34；全部审计脚本报告保存在 `experiments/r9/artifacts/`（含 `SHA256SUMS`）并标注非执行/未上板。【主机验证】干净环境中 `env -u CAT_ROOT -u OUT -u LD_LIBRARY_PATH -u MAKEFLAGS make check` 退出码 0：`Ran 73 tests in 1.174s ... OK`，最终 `PASS Catintosh host checks`。
- 本轮未连接开发板、未下载 Apple 固件/IPSW、未 prelink/打包/payload、未使用 `sudo`、未修改板级草稿（`example=true`、`dram_size=0x0`、无 `[userdata]`）、未推送 GitHub。链接/封装成功不等于可启动；TrustCache 提供者为当前明确阻断项。
- 【复核补充】实测对比确认 `r9` 的 stripped 副本（`6d6fbcc9...`）`__fips_hmacs` 仍为未封装旧值，**部署必须使用 `artifacts/mach.development.bcm2837.unstripped`（`7be9db50...`，`fbee36bc...3a5a`）**；且 `r9` 与 `r2` 的 `kalloc.c` 完全一致（`ZSECURITY_CONFIG_KT_BUDGET=260`），须传 `kt_fixed_zones=120` 跨过实测 `kalloc.c:1779` panic。因 `main` 已占用 `docs/29-minimal-xnu-diag-payload.md`，合并时将 `r9` 的五篇文档顺延为 `docs/30–34`。

## 2026-12-29 首次 XNU 串口实验的验收点

- 【主机验证】复查工作站 `experiments/r2`，现有精简内核 SHA-256 仍为 `17cbdaee…73d0310`，`.crypto-bootstrap-mode` 为 `prelinked`，在 `experiments/` 未见新 `kernel.macho` 或配套 ADT。精简内核中可找到 `kprintf initialized`、`Serial mode specified: %08X` 和 `kernel_bootstrap: %s` 字符串。
- 【源码确认】当前补丁树 `osfmk/arm/arm_init.c:535–556` 在 `arm_vm_init` 返回、串口初始化和 `STARTUP_SUB_KPRINTF` 后打印前两条。`osfmk/kern/startup.h:61–96` 中 KPRINTF 早于 EARLY_BOOT，`osfmk/prng/prng_random.c:453` 的源码提供者在 EARLY_BOOT 注册，Trust Cache 初始化更晚。`startup_debug=1` 可按 `osfmk/kern/startup.c:220–241` 请求详细阶段日志。不要为此打开依赖 UFS 的 `XNU_BOOT_PROGRESS`。
- 【技术推测】下一步先在隔离目录备齐单核诊断载荷（内核、同名 `.adt`、手动菜单项、哈希），按 [docs/28](docs/28-native-handoff-review.md) 对最终文件复测。可并行准备 `source` 构建。第一次串口验收关注 XNU 自身的 `kprintf initialized` 或 `Serial mode specified: 00000003`，仅有 DarwinBoot 交接提示不足以验收。无输出也不能单独判定未进入内核。部署需另行确认，本轮未操作板子。

## 2026-12-29 启动前复核与主机检查（工具提交 `0d9b4ac`）

- 【主机验证】`make -j6 check` 通过 61 项 Python 和 5 项存储模型测试，已回传并校验 5 份结果。新探针增加 `CLIDR_EL1`，仅做主机模拟和交叉编译。旧探针的 18 项实测数据仍有效。
- 【实机验证 / 主机验证】首次启动留下的 4 份日志共 15 个内存图均通过解析。Shell 阶段低地址连续段最短，为 `[0x40000000,0xed1e0000)`。按真实内核对齐，15 次首选均为 `[0x41004000,0xc1004000)`。临时 DTS 描述第一段 DRAM，长度 `0xefe00000`，另设内核窗口 `0x80000000`。正式板级草稿不变。
- 【主机验证】`scripts/remote/check_native_handoff.py` 调用锁定版 DarwinBoot 主机测试，两份完整内核通过 `ParseKernel`。12,844 B 临时 ADT 通过窗口解析及 UART2、GICv3、PSCI、CPU 和时钟复核。实际 `AllocatePages`、EBS、XNU 执行均未验证。详见 [docs/28](docs/28-native-handoff-review.md)。
- 【源码确认 / 当前受阻】Linux 有效 IDC 模拟可解释 A55 的 bit 28 差异，尚待 CLIDR 验证。裸内核下一步在隔离树构建 `source` 版本并保留完整 POST，单独查明 Image4/AMFI 注册。当前 `startup.o` 会初始化 Trust Cache，未在对象及归档中发现两个注册函数的直接外部引用。现有内核未链接承载 `wdt-kick` 的 eMMC 驱动，须考虑交接后约 89 秒的复位风险。先验单核串口，再测 GIC 与定时器、SMP。
- 本轮未操作开发板或介质，未改上游缓存，未推送 GitHub。以下为各阶段历史记录，板上当前运行态未重新确认。

## 2026-12-29 首次实机串口、UniXNULubanCat4 UEFI 启动与 EL1 探针实测

- 【实机验证】`COM7`（`1500000 8N1`）完整捕获 DDR/SPL/BL31/U-Boot 2017.09 到 Ubuntu 登录日志（`21,843` B）及 U-Boot 控制台只读探测：无 `loady`/`loadb`/`loadx`；支持 `usb`/`fatload`/`booti`/`ums`/`rockusb`/`fastboot`；`Net: No ethernet found.`；**`fdtcontroladdr` 环境变量为空**（实际 `fdt_blob=0xeb9f9978`）；U-Boot 下 eMMC 为 `TWSC` `58.3 GiB` `HS200`。
- 【实机验证 / 主机验证】曾试启 `ums 0 mmc 0`（`0.81 MB/s`，>20h），立即中止；改回 Ubuntu 完成必要备份校验至 `D:\Catintosh-Backup\`（`boot-firmware-20261229.tar.zst` 242 文件、`mmcblk0-head32M.img`、`mmcblk0boot0.img`、`mmcblk0boot1.img` 全部 SHA-256 一致）；槽内 TF 卡（`mmcblk1p1`，已用 22 GiB）已安全关机后物理拔出隔离；仅向 `/boot/firmware` 新增 `uefi-launcher.img`（`5,251,560` B）与 `CatintoshProbe.efi`（`3,584` B），原有 `242/242` 文件零变更。
- 【实机验证】U-Boot `fatload mmc 0:1 0x0a000000 uefi-launcher.img` + `booti 0x0a000000 - 0xeb9f9978` **首次成功点亮 `UniXNULubanCat4` UEFI 与 `UniXNU 0.1.0`**（`151,096` B 串口日志）：EL2→EL1 正常、`8192 MB RAM`、`UniXNUBootWdt` `89s` 看门狗每 5 s 喂狗、**eMMC `Switch to HS400 Success`**、`RTL8211F` PHY 识别、XHCI/EHCI 全部启动、无 HDMI 回落 `1920x1080` GOP；`memmap_model.py` 解析真实 113 描述符 `MEMMAP:` 得 `< 4 GiB` 最大连续空闲区 `0x40000000..0xEE716000`（`2,791 MiB`，进菜单后 `2,774 MiB`），可容纳 `2 GiB` 无 bounce ADMA2 窗口，`>= 4 GiB` 为 `4,096 MiB`。
- 【特权级验证】在 UEFI Shell 执行 `fs0:\CatintoshProbe.efi`（物理核 0 Cortex-A55 `r2p0`，EL1），取得全部 **18 项**无过滤硬件寄存器原值（`parse_serial_log.py` 0 重复/0 畸形/0 panic）：**确认无 PAC/BTI/SVE/MTE**（`ISAR1=0x100001`、`ISAR2=0x0`、`PFR1=0x10`）、**Stage 1 & 2 原生支持 4K/16K/64K**（`MMFR0=0x101122`）、`PAN=2`/`VH=1`/`UAO=1`/`LSE`/`GIC=1`/`24 MHz Timer`/`64 B Cache Line`。发现待查差异：EL1 `CTR_EL0=0x84448004`（`IDC=0`）而 Linux EL0 为 `0x94448004`（`IDC=1`）。详见 [docs/27](docs/27-first-real-uefi-and-probe.md)。
- 【尚未确认】板子当前停在 UEFI `Shell>`（随时可 `reset` 回 Ubuntu）；尚未启动 XNU 内核，尚未在 UEFI 多核下直读 A76 大核寄存器。`board/lubancat4/board.toml` 仍保持 `example=true`、`dram_size=0x0`、无 `[userdata]`，待下一步审核后回填内存窗口并推进最小 XNU 启动测试。

## 2026-12-29 完整 XNU 内核链接成功（原生 arm64 MH_EXECUTE）

- 【主机验证】在独立实验树补齐归档输入并完成 `XNU_BOOTSTRAP=0` 完整链接（退出码 0）：
  - 为无 eMMC 驱动补上 `LinkStubs.c` weak“无驱动拒绝”定义（返回 0，不伪造 root 已验证）+ `build-link-stubs.py`，补入 `build-mockfs-fixture.py`（此前板级 archive 计划遗漏），均加入 `board/lubancat4/board.toml`/`lubancat4_defconfig`；
  - 获取并重建 `libpthread-519.120.4 @ c0e60fb5`、`corecrypto-2023 @ 11fba65b`（codeload 多次超时，改按 GitHub API tree 逐文件校验 Git blob SHA 并重建精确 commit 树/提交对象），编译 `corecrypto_kext` 529 个 C 源 0 失败，命名空间归档与内核重复符号 0、缺失内核名 0；
  - 编译 `ArmDTPlatform`、兼容版 `ArmCpu @ 93a5030`（4 个 SoC 补丁全应用）、兼容版 `AppleKeyStoreState @ 8c70daf`、`SoftwareAES` + bindings、`libpthread_kernel.a`、`libmockfs_fixture.a`、`libLinkStubs.a` 全部通过对象审计；
  - 真实链接产物：`mach.development.bcm2837.unstripped.noctf` **18,165,728 B**，SHA-256 `b49c423302cb30d1f0f3d7ec770d1b138fc22ebc1797b8ac4a8e1cac5f5ce576`（arm64 MH_EXECUTE，flags `NOUNDEFS|PIE`，`__TEXT` vmaddr `0xfffffff007004000`，全局定义符号 22,599）；strip 版 `mach.development.bcm2837` 14,390,864 B，SHA-256 `17cbdaee8e652521aee6b95f0afb50769adb05d7ed734cd280fb74fdb73d0310`；日志 0 未定义符号/0 编译器链接器错误；`verify-xnu-kernel-link.py` 全部检查通过。
- 【主机验证 / 源码确认】完整链接过程发现组件版本 pin 不一致：`ArmCpu` manifest `3c8744fc` 与 UniXNU catalog `42c850d5` 均不兼容 SoC `10df4ce8` 的 4 个补丁（需 `93a5030`）；`AppleKeyStoreState` 新 revision 使用 XNU 10063 不存在的 `VNODE_LOOKUP_NOFOLLOW_ANY`（实验用 `8c70daf`）；`ArmDTPlatform` manifest/catalog 不同但现有源码可编译。实验树采用兼容版本，未改 `manifests/upstream.tsv`/`third_party` 缓存，待后续统一修复依赖锁定（详 `docs/26`）。
- 【尚未确认】该内核衍生物尚未 prelink（需要 Apple IPSW kernelcache/trustcache）、未生成 ADT/payload、未做 QEMU/实机启动；`board/lubancat4` 仍保持 `example=true`、`dram_size=0x0`、无 `[userdata]`。下一步为只读外部 TF 卡 UEFI 启动采集真实 `MEMMAP:`/探针数据，并统一修复上述组件版本 pin。

## 2026-12-29 第 3–8 轮：主机侧启动链、内存/存储模型、自动化、探针与差异分析

- 【主机验证】第 3 轮：核对 U-Boot `boot.scr`→launcher→UEFI→DarwinBoot→XNU 启动链与 `boot_args` 0x480 字节 ABI（`docs/20`）；新增 `scripts/remote/check_boot_artifacts.py`，对远端 launcher 产物实际 PASS：`boot.scr`/`boot-std.scr` 双 CRC 与 `0xffffffff`/`0` 终止词/`0xa000000`/`booti` 交接、无写盘命令、`uefi-launcher.img` ARM64 头与内嵌 `0x500000` FV 逐字节一致、5 个必需 PE32+/AArch64 模块及 workspace 346 个 EFI、无 `NorFlashDxe.efi`、`SHA256SUMS.txt` 9 项均通过；`tests/test_boot_artifacts.py` 5 项正向/反例测试通过。
- 【主机验证】第 4 轮：新增 `scripts/remote/memmap_model.py`（校验 `MEMMAP:` 块、移植 DarwinBoot `DarwinWindowStart`/`Exclusions`/`DynamicHighWindowSize`、Rk3588Emmc ADMA2 32-bit `<4 GiB` DMA 可达性模型）与 8 项回归测试；保持 `board.toml` `example=true`/`dram_size=0x0` 且运行前后字节不变（`docs/21`）。
- 【主机验证】第 5 轮：新增只读 `scripts/remote/emmc_gpt_model.py`（保护性 MBR、主/备 GPT 头与条目 CRC、分区重叠/边界、容量模型、`SHNGROOT` 只读窗口表）；`ReadOnlyImage` 仅 `rb` 模式、无任何写盘命令；7 项测试通过；实测容量模型复算 `62,545,461,248` B = `122,159,104` LBA，不写 `[userdata]`（`docs/22`）。
- 【主机验证】第 6 轮：`Makefile` 默认检查自包含化（默认 `CAT_ROOT`/`OUT`、自动 PATH/LD_LIBRARY_PATH/OUT 目录），确认 `check-board.py` 在默认检查中；加固 `check-resources.sh` 身份/ cgroup/项目预算数值校验与错误传播，限制 `build-xnu-llvm.sh` 的 `LLVM_WORK` 只能在 `$CAT_ROOT/build/` 内且非符号链接；新增 7 项自动化/反例测试（`docs/23`）。
- 【主机验证】第 7 轮：新增 `scripts/remote/audit_uefi_probe.py` 对 `src/uefi_probe.c` 只读性静态审计（2 个 `mrs` 汇编站点、21 个寄存器、EL2 条件保护）及 EL1/EL2 主机模拟报告（标记 `hardware_executed=false`）；新增 `scripts/remote/parse_serial_log.py` 解析探针/DarwinBoot/MEMMAP/panic/boot refused/EBS FAIL；8 项探针/合成日志测试通过（`docs/24`）。
- 【主机验证】第 8 轮：新增 `scripts/remote/compare_board_features.py`（内置 FDT 解析 + 配置/DTS/archive/参数对比）与 6 项离线测试；实际矩阵确认 LubanCat-4 在显示/GPU/USB/网络四类均无启用 DTS 节点、无对应 archive/启动参数、显示 defconfig 开关全为 `n`，而 EVB10/Orange Pi 5/Orange Pi 5 Plus 各有对应驱动配置差异；仅源码/配置差异，未做硬件验证（`docs/25`）。
- 【主机验证】干净环境中 `env -u CAT_ROOT -u OUT -u LD_LIBRARY_PATH -u MAKEFLAGS make check` 退出码 `0`：`Ran 50 tests in 1.015s ... OK`，资源、18 个上游仓库/4 个 DTS、Orange Pi 5 参考配置、LubanCat-4 TOML/DTS/ADT/71 项补丁解析、C++ eMMC/NVMe 模型及 ARM64 对象格式检查全部 `PASS`，最终 `PASS Catintosh host checks`。

## 2026-12-29 第 2 轮：独立 XNU 树 Bootstrap 真实编译

- 【主机验证】核对 `experiments/r2/deps/libdispatch` 克隆已完整（无遗留进程，HEAD `30fe6a7d945340ce69cef121132f049e810089a5`、工作区干净，未复用半成品），`refer/{libplatform,libdispatch,AvailabilityVersions}` 三者均匹配锁定提交；在 `experiments/r2/tree-lubancat4/` 建立独立编译树，复制 UniXNU/SoC/板级脚本，`refer/*` 从本地依赖克隆，`.cache/xnu-work` 检出 `d8b80295118ef25ac3a784134bcf95cd8e88109f` 并按真实顺序应用全部 71 项补丁（76 项改动：74 修改 + 2 新增）。
- 【主机验证】`prepare-xnu-source.py` 联网从旧 tag 恢复 26 个缺失头文件（`xnu-10063.121.3` 21 个、`xnu-8796.101.5` 5 个），Git blob 哈希全部校验通过（约 `1m34s`）；`installhdrs` 安装 fakeroot 内核头文件（`kern/clock.h` 等，共 3,331 个文件/链接）；`build-firehose.sh` 生成 arm64 `libfirehose_kernel.a`（41,320 B）；`prepare-xnu.py libs` 生成 `libcc_kext.a`（19,664 B，6 个 profile 对象）；`availability.pl` 生成成功。
- 【主机验证】以 `XNU_BOOTSTRAP=1` 运行 `scripts/build-xnu-4k-baseline.sh`：真实编译出 **1,010 个 XNU 内核对象**（887 个 `.o` + 123 个 `.cpo`，全部 arm64 Mach-O，合计 `123,899,400` B），1,010 份编译记录齐全，编译器为定制 `clang-24`，**0 个编译器错误**；`link.filelist` 1,006 条与对象集合一致（4 个根对象单独传入）。逐对象清单见 `manifests/xnu-bootstrap-objects.tsv`，报告见 `docs/19`。
- 【主机验证】链接停在 `mach.development.bcm2837.unstripped.noctf`，4 个未定义符号：`_mockfs_mountroot`/`_mockfs_vfsops`/`_mockfs_vnodeop_opv_desc`（`vfs_conf.o`，`XNU_SOURCE_MOCKFS=1`，等待尚未构建的 `libmockfs_fixture.a`，属 bootstrap 预期缺口）与 `_native_emmc_root_trusted`（`bsd_init.o`，来自 `rk3588-root-trust.patch` 的无条件调用，仅 `Rk3588Emmc/NativeEmmc.cpp` 定义，而本板 archive 计划不含 `Rk3588Emmc` 且 `CONFIG_XNU_EXTRA_LD_ARCHIVES=""`，是**完整构建的真实配置/补丁不一致**，不得用桩绕过）。
- 【主机验证】无 `sudo` 工具链适配：`MakeInc.cmd` 硬编码 `/usr/bin/{xcrun,codesign,plutil}`，通过 `MAKEFLAGS` 覆盖为项目工具链路径；`doconf` 的 `#!/bin/csh -f` 在实验 `.cache/xnu-work` 中仅适配为 `#!/usr/bin/env -S tcsh -f`（`toolchain/local-extra/bin` 提供 `tcsh`）；`prepare-xnu.py libs` 因 GitHub Git 协议超时改用精确版本源码预填充 `.cache/linux`（`llvm-project @ 58c46bae...` 来自已校验 tar，`Libc @ 899a3b2d...` 来自 codeload 精确提交归档）。
- 【尚未确认】完整内核链接未完成：仍缺 `refer/libpthread`、`refer/corecrypto-2023`（以及按需的 `refer/IOStorageFamily`）和各 `archive builder` 输入；未生成可启动内核镜像，未启动 QEMU/实机。

## 2026-12-29 第 2 轮中断交接（未完成真实编译）

- 【主机验证 / 源码确认】已确认第 1 轮提交 `0112b19` 已同步到远端快照 `snapshots/0112b19fffefc785ab018972a9f31a11dc56a3e0`；本地工作区干净。
- 【源码确认】已核对本板解析配置：`CONFIG_XNU_BUILD_ARCHIVES=y`、`CONFIG_XNU_SOURCE_CORECRYPTO14=y`、`CONFIG_XNU_SOURCE_PTHREAD=y`、`CONFIG_XNU_ARM_DT_PLATFORM=y`、`CONFIG_XNU_ARMCPU=y`、`CONFIG_XNU_NATIVE_AES=y`、`CONFIG_XNU_NATIVE_ARCH_TIMER=y`、`CONFIG_XNU_NATIVE_PAN=y`、`CONFIG_XNU_TRUST_CACHE_RUNTIME=y`、`CONFIG_XNU_SOURCE_MOCKFS=y`、`CONFIG_XNU_NATIVE_CS_HASH_CACHE=y`、`CONFIG_XNU_CRYPTO_BOOTSTRAP="prelinked"`。完整配置在远端 `experiments/r1/verify-script-test2/resolve/lubancat4/UniXNU/out/lubancat4/ipados-17.7.11-21H461/lubancat4/.config`。
- 【主机验证】已确认定制 Clang 路径 `toolchain/unixnu-linux/CommandLineTools/usr/bin/clang` 是包装脚本，必须设置 `CROSS_CLANG=$CAT_ROOT/toolchain/unixnu-linux/llvm/bin/clang`（当前裸调会回落到不存在的 `/opt/unixnu-linux/llvm/bin/clang`）；`unifdef` 来自 `toolchain/local-extra/usr/bin`，`mig`/`iig`/`xcrun` 在 `toolchain/unixnu-linux` 下。尚未实际编译任何 XNU 对象。
- 【主机验证】远端 `experiments/r2/deps` 已浅克隆：`libplatform` HEAD `a00a4cc36da2110578bcf3b8eeeeb93dcc7f4e11`（1.3M，匹配 lock）、`AvailabilityVersions` HEAD `933f9360f1b70dfbda5548386a3d65e0358b4f7d`（964K，匹配 lock）；`libdispatch` 浅克隆进行中/超时（目录 760K，无提交），不完整，不得当作可用依赖。尚未创建第 2 轮编译用 staging 树、`.cache/xnu-work`、`refer/*`、fakeroot 或运行 `build-xnu-4k-baseline.sh`；未验证 `prepare-xnu-source.py` 的 DriverKit 头文件联网恢复。
- 下一步第一条可执行动作：等待/重新获取 `libdispatch` 锁定 tag；为新构建树准备 `.cache/xnu-work`（已打 71 项补丁）、`refer/{libplatform,libdispatch,AvailabilityVersions}`、fakeroot 与工具链环境，运行 `XNU_BOOTSTRAP=1` 的 `scripts/build-xnu-4k-baseline.sh` 到最远编译步骤并保存首个编译/链接错误日志。

## 2026-12-29 第 1 轮：XNU 完整工作树与 71 项补丁逐项验证

- 【主机验证】在未改动现有稀疏 `third_party/xnu-ipados` 的前提下，从 `incoming/xnu-d8b80295118ef25ac3a784134bcf95cd8e88109f.bundle`（`18,117,880` B，SHA-256 `56ba2e52...b2657d1`）在独立新目录恢复锁定 `xnu-10063.141.1`（`d8b8029...`）完整跟踪树：`5,178` 个文件、`73,743,277` B，树 ID `4a516c20160a996d0fc79a9d039c4c41450032b1`，起始干净、`git fsck --full --strict` rc=0、逐文件 blob 校验 0 不一致。历史为浅克隆边界（bundle 缺父提交），不影响完整树/blob。
- 【主机验证】用 UniXNU 真实解析器复算：LubanCat-4 71 项（`arch=56 / soc=12 / os=3 / device=0`），Orange Pi 5 78 项（`device=7`）；前 71 项路径/层/SHA-256 逐项一致，参考板追加 7 个设备补丁（非独立：共同修改 7 个文件，其中 `kern_exec.c` 被 2 个补丁先后修改）。
- 【主机验证】新增 [scripts/remote/verify-xnu-patches.py](scripts/remote/verify-xnu-patches.py)，在干净树上按真实顺序 `git apply`：**71/71 实际成功**，首个失败无，未运行 0，fuzz 0，50 个 hunk 偏移（23 个补丁，最大 800 行），无 `.rej`/`.orig`/意外文件/不相关路径变更；两次独立重放完整工作树哈希与 `git diff --binary` 摘要一致（`268f41a1...7566b83802`）；参考板 78/78 亦成功。逐项清单见 [manifests/xnu-patches-lubancat4.tsv](manifests/xnu-patches-lubancat4.tsv)，报告见 [docs/18](docs/18-xnu-patch-verification.md)。仅证明补丁可应用/内容可重复，尚未证明可构建或可启动。

## 2026-12-29 后续任务交接

- 【尚未确认】已为本机下一轮协作整理 8 轮纯软件任务，任务书位于 Git 忽略目录 `output/gemini-handoff-6913435.md`。首要目标为在独立完整 XNU 树重放实际补丁序列，再验证真实内核对象编译。本次只准备交接材料，未执行这些任务或访问开发板。

## 2026-12-29 ARM64 CPU 特性、MMU 页粒度与 ARM64e 硬件可行性深度核查

- 【实机验证 / 源码确认】结合 Linux `v6.1` `arch/arm64/kernel/{cpufeature.c,cpuinfo.c}` 与板上只读接口（普通用户，未用 `root`、未加载模块、未重启或改配置），完整查明 EL0 `MRS` 过滤机制：
  - `MIDR_EL1` 返回当前核标识。Linux EL0 的 `CTR_EL0` 为 A55 `0x94448004`、A76 `0x9444c004`，硬件直通假设已由 [docs/28](docs/28-native-handoff-review.md) 修正。全量采集保存在本机忽略目录 `output/cpuid-full-20261229-094001/`。
  - `ID_AA64MMFR0_EL1` 在 EL0 返回 `0x00000111ff000000`、`MMFR1=0x0`、`MMFR2=0x0` 系 `FTR_HIDDEN` 字段填入 `safe_val` 所致，**绝不能据 EL0 读数误判页粒度支持**。
  - `/proc/config.gz` 已开 `CONFIG_ARM64_PTR_AUTH=y`、`CONFIG_ARM64_BTI=y`、`CONFIG_ARM64_SVE=y`、`CONFIG_ARM64_MTE=y`（对应字段均为 `FTR_VISIBLE` 且 `FTR_STRICT`），`dmesg` 0 条 `SANITY CHECK` 告警且 `/proc/sys/kernel/tainted=4096`（仅 `TAINT_OOT_MODULE`，**`TAINT_CPU_OUT_OF_SPEC=0`**），证明 8 核在 EL2 启动期读取的 `FTR_STRICT` 字段不存在“大核支持、小核不支持”的异构差异；Linux `6.1` 标准只读接口即使在 `root` 下亦不导出原始 `ID_AA64*`。
- 【ARM 官方资料确认】核对 Cortex-A55 TRM（`100442`，`r2p0`）与 Cortex-A76 TRM（`100798`，`r4p0`）：
  - **不支持 `FEAT_PAuth`（`PACA=0, PACG=0`）与 `FEAT_BTI`（`BT=0`）**，亦无 `SVE`/`MTE`：**物理硅片硬阻断原生 `arm64e`（`iPadOS 27` 与现代 `macOS 27.3`）**；**`iPadOS 17.7.11`（`21H461`，`arm64`）无任何 CPU 架构阻碍**。
  - **两簇 MMU 硬件复位值均为 `ID_AA64MMFR0_EL1 = 0x0000000000101122`**（同系参考板 EVB10 EL1 实机日志亦记录 `0x101122`）：**Stage 1 与 Stage 2 均原生支持 4 KiB（`TGran4=0x0`）、16 KiB（`TGran16=0x1`）、64 KiB（`TGran64=0x0`）页粒度**，`PARange=40-bit`（1 TiB），`VARange=48-bit`，`ASID=16-bit`（板上 `dmesg` 确认 `65536` entries）。工程主线继续锁定已由参考板验证的 **4 KiB 页模式**（`CONFIG_XNU_NATIVE_CS_HASH_CACHE=y`）。
  - 同时确认板上 **LSE、PAN、UAO、VHE（进入 XNU 前由固件/从核桩降级至 EL1）、24 MHz Generic Timer、64 B Cache Line、GICv3 系统寄存器接口** 全部具备。详析见 [docs/15](docs/15-arm64-cpu-feature-audit.md)、[docs/16](docs/16-mmu-granule-analysis.md)、[docs/17](docs/17-arm64e-hardware-feasibility.md)。
- 【主机验证】扩充只读 UEFI 诊断探针 [src/uefi_probe.c](src/uefi_probe.c)（涵盖 `MPIDR`/`MIDR`/`REVIDR`/`PFR0-1`/`ISAR0-2`/`MMFR0-2`/`DFR0`/`CTR`/`DCZID`/`CNTFRQ`/`SCTLR`/`TCR` 及 `CurrentEL==2` 条件读取 `EL2` 寄存器，零写入、零文件操作），远端 AArch64 ELF、`CatintoshProbe.efi`（`3,584` B，SHA-256 `bd6dbfa2...`）与 Mach-O 目标格式校验全部通过；本板 UEFI 特权级直读留待后续外部介质启动阶段执行。

## 2026-12-29 PACA、PACG、BTI 自测

- 【实机验证】Linux 6.1.118 下，CPU 0–7 逐核绑定后执行用户态 MRS 查询。MIDR 与各核 sysfs 一致，AES 阳性对照通过。Linux 提供的 APA、API、GPA、GPI、APA3、GPA3、BT 均为 0，和 getauxval 结果一致。当前 Linux 用户态不可用这三项能力。记录见[勘测报告](docs/14-board-baseline.md)，脚本和原始输出仅在本机 `output/cpuid-20261229-093042/`。
- 【尚未确认】Linux 可对用户态寄存器读数做系统级汇总和过滤。未在 EL1/EL2 直接读取每核原始值，未执行认证或分支强制行为测试。保留普通 arm64 路线。本次只在内存中执行查询，无需重启，未改板上配置。

## 2026-12-29 首次 Ubuntu 实机勘测

- 【实机验证】按用户通知通过开发板 SSH 别名只读采集。运行树和启动配置均指向 LubanCat-4 V1。当前 Linux 使用 4 KiB 页，不公布 PACA/PACG/BTI。调试输出走 UART2 M0、1,500,000 波特，显示为 DSI0 1024×600p60，HDMI 未连接，Panthor 识别 Mali-G610。详见 [首次只读勘测](docs/14-board-baseline.md)。
- 【实机验证】eMMC 用户区 62,545,461,248 字节，逻辑及物理扇区 512 字节，HS400 Enhanced Strobe。eMMC 承载 Ubuntu，TF 卡上另有已挂载的 ext4 分区。两者均须保留。启动分区 boot.scr 的终止词为 0，尚未确认引导器版本、实际介质扫描顺序或 UEFI 内存图。
- 【主机验证】EVB10 布局的理论余量约 8.015 MiB，与当前根分区重叠。采集脚本补充 memory、FIQ、Panthor 和 DSI 节点，已在板上只读复测，5 项本地测试通过。脱敏运行树、筛选日志、容量分析和校验清单保存在本机忽略目录 `output/board-20261229-091337/`。
- 【尚未确认】未重启、未刷写、未更改板端配置。没有验证 UEFI、XNU 或 HDMI 出图。下一步是只收不发的串口采集准备，另行确认后再进行正常启动和外部介质实验。保留板级内存及分区占位。

## 2026-12-29 复核（以本地 5566abd 为准）

- 【主机验证】远端基础版及链式启动器版的 SHA-256 清单通过。启动器内嵌 FV 与独立文件逐字节相同，两个 U-Boot 脚本的头部和数据 CRC32 均通过。启动器构建目录的 346 个 EFI 文件均为 AArch64 PE32+，按内容去重后为 115 种。计数包含编译中间副本，无法据此判断板上功能。
- 【主机验证】定制 clang-24 的 SHA-256 与 docs/12 一致，arm64-apple-ios17.0 下三个 XNU 内建函数的语法探测通过。二进制为 156,031,544 字节，原记录的 165 MiB 指安装目录。当前 Codex 终端可运行 PowerShell 7.7.0。
- 【主机验证】third_party/xnu-ipados 仍为稀疏检出，5,178 个索引条目中 4,981 个标为跳过工作树。已取回的源码保持原状。9ffc01c 的日志显示板级配置解析和 DTS 检查通过，未验证 71 项补丁实际应用、XNU 编译或本板启动。
- 【源码确认】Makefile 的 check 尚未调用 board/lubancat4/scripts/check-board.py。远端构建入口未传递 CAT_CGROUP_*，缺省时资源脚本只显示各项限制值。重跑前应核查 build-xnu-llvm.sh 对可配置 LLVM_WORK 目录的清理范围。
- 【主机验证】Git 引用日志显示 main 历史已重建，archive/pre-sanitize-main 仍在本地。复核时 GitHub 公开分支 main 指向 6eebb9e，该版本 PROJECT_STATUS.md 和提交元数据仍含个人邮箱。5566abd 已有远端构建快照，尚未出现在 GitHub main。本次仅核验已有成果，未推送、未重编固件、未连接开发板。

## 2026-12-28 原交接记录

2026-12-28（北京时间），完成纯软件双线里程碑：**无 `sudo` 编通 `UniXNULubanCat4` `-L` 链式启动器版 UEFI（已剔除 `NorFlashDxe`，产出 `uefi-launcher.img`、`boot.scr`、`boot-std.scr`，`346/346` PE32+ 模块校验通过）**、**无 `sudo` 编通带 `llvm-xnu-builtin-type.patch` 的定制 `clang-24`（`AArch64`，`165 MB`），UniXNU Linux XNU 工具链除 GPU 阶段 `rustc`/`cargo` 外已全部就绪**、**`dt-bindings` 两份头文件完成上游核对**。本阶段全程未连接、未操作、未烧录任何开发板，未下载大型 Apple IPSW。

## 已验证（主机验证 / 源码确认）

- 【主机验证】Windows 主工作区 `<LOCAL_ROOT>`（`main`）与远端 `<REMOTE_HOST>`（`<REMOTE_USER>`, UID `<UID>`, GID `<GID>`）免密 SSH 联通，cgroup v2 限制全部核验一致（CPU `24-31`, `cpu.max=800000 100000`, `memory.high=12 GiB`, `memory.max=16 GiB`, `memory.swap.max=2 GiB`, `io.weight=50`）。远端项目总占用 **`4,044,868,847` B（约 3.77 GiB / 预算 100 GB）**。
- 【主机验证】`manifests/upstream.tsv` 18 个 Git 仓库、`manifests/lubancat-dts.tsv` 4 个野火 DTS、`manifests/ubuntu-noble.sha256` 12 个基础工具包全部校验通过；新增 `manifests/ubuntu-noble-extra.sha256` 锁定 14 个免 `sudo` 补充包（含 `uuid-dev`, `libbsd-dev`, `libmd-dev`, `libffi-dev`, `python3-pyelftools`, `tcsh`, `unifdef`, `mtools`, `gperf`, `libtool`, `libtool-bin`, `llvm-18`, `llvm-18-dev`, `libclang-18-dev`）。
- 【主机验证】`third_party/xnu-ipados` 完整保留、干净无锁（HEAD `d8b80295118ef25ac3a784134bcf95cd8e88109f`），未做重置或删除。
- 【源码确认】完成 `LemonFan-maker/edk2-rk3588-lubancat4`（HEAD `189a9d32a2e29d39d939eaa5d3ebc01200ca7453`，含 `amp-wifi` Mali-G610 预初始化分支调研）深度分析，核对 I2C/PMIC/eMMC/SD/USB/HDMI 与野火 DTS 一致性及双 DTB 差异（注意 vendor DTB 中 `uart2` 为 `disabled`，且刷入该固件后 `rkdeveloptool rd 3` 会失效），详见 `docs/10-lubancat-edk2-research.md`。
- 【主机验证】`scripts/remote/build-edk2-lubancat4.sh --build --release DEBUG --toolchain GCC --jobs 6` 退出码 `0`（耗时 32 秒），产出 `RK3588_NOR_FLASH.img`（`8,323,072` B / `0x7F0000`，SHA-256 `d43376d4...`）、`lbc-4_EFI.itb`（`5,985,792` B `< 0x6C0000`）、`idblock.bin`、`BL33_AP_UEFI.Fv`（`5 MiB`, 33% Full）、`NOR_FLASH_IMAGE.fd`；`VolInfo`、`fdtget` 与 `339/339` PE32+ AArch64 EFI 模块校验全部通过。详情与 `dt-bindings` 来源差异见 `docs/11-edk2-build.md`。
- 【主机验证】新增 `board/lubancat4/uefi/UniXNULubanCat4/` 与 `scripts/remote/build-edk2-unixnu-lubancat4.sh`，无 `sudo` 编译通过 `-L` 链式启动器版（`RK_NOR_FLASH_ENABLE=FALSE`，已断言无 `NorFlashDxe.efi`），产出 `uefi-launcher.img`（`5,251,560` B，SHA-256 `d612c243...`）、`BL33_AP_UEFI-lubancat4-launcher.Fv`（`34% Full`）、`boot.scr`/`boot-std.scr`（CRC32 通过），`346/346` PE32+ AArch64 模块及 `Guid.xref`（含 `UniXNU`/`UniXNUDxe`/`DarwinBoot`/`UniXNUBootWdtDxe`/`UniXNUMemMapDxe`）校验通过。详情见 `docs/11-edk2-build.md`。
- 【主机验证】完成 `dt-bindings` 上游核对（`devicetree-rebasing @ 0449e8973a`）：`rockchip,rk3588-cru.h` 逐字节一致，`rk3588-power.h` 仅第 1 行 SPDX 大小写差异（`or`/`OR`），全部宏定义一致。
- 【主机验证】无 `sudo` 在 `toolchain/unixnu-linux/` 下集齐全部 XNU Linux 工具链：除 `lzfse`、`iig-port`、`swift-corelibs-libdispatch`、`cctools-port 1030.6.3-ld64-956.6`、`bootstrap_cmds-138`、`xnu-host-cc` 与垫片外，已通过 `scripts/remote/build-xnu-llvm.sh` 编通带 `llvm-xnu-builtin-type.patch` 的定制 `clang-24`（`24.0.0git`，`165 MB`，`15m31s`，SHA-256 `2e30548b...`），通过 `__builtin_xnu_type_{summary,signature,compatible}` 探测及 `arm64-apple-ios17.0` 编译 + `ld64-956.6` 静态链接验证；`check-xnu-linux-toolchain.sh` 仅 `rustc`/`cargo`（GPU 阶段）未装。详见 `docs/12-xnu-linux-toolchain.md`。
- 【主机验证】建立 `board/lubancat4/`（`UniXNU` schema v2，`example = true`，未知内存 `memory@0` 与 `dram_size` 保持 `0x0`，未伪造 `[userdata]` LBA，保留原 `console.dts`），通过 `board/lubancat4/scripts/check-board.py` 的 TOML 不变量、DTS 拓扑编译检查与 `UniXNU` 离线解析（`arm64` / `4096` / `ipados-17.7.11-21H461` / 71 项公共补丁）。详见 `docs/13-lubancat-board-port.md`。
- 【主机验证】补齐 `docs/01` 至 `docs/13` 全部中文技术文档并更新 `README.md`、`ROADMAP.md`、`CHANGELOG.md`。
- 【主机验证】完成 GitHub 推送前脱敏与配置参数化（`scripts/local/connection.ps1` 支持 `connection.local.ps1` / 环境变量，`scripts/remote/check-resources.sh` 支持 `CAT_EXPECTED_*` / `CAT_CGROUP_*` 环境变量），本地与远端 Git 提交身份均已统一为 `X-code-code <2462791291@qq.com>`；参数化后的 `check-resources.sh` 已在远端核验通过，远端身份核验结果一致。

## 当前受阻与未完成项

- 【尚未确认】Windows 本机仅装 PowerShell 5.1，`scripts/local/*.ps1` 要求 PowerShell 7；当前同步与校验通过原生 `ssh`/`scp`/`git bundle` 等价执行。
- 【尚未确认】**零实机验证**：UEFI 内存图（`MEMMAP:`）、LubanCat-4 V1 上 UEFI/内核特权级寄存器实测、外部 TF 启动验证均待后续硬件阶段；eMMC 容量/扇区已由 Ubuntu 只读勘测确认（见 `docs/14`）。
- 【尚未确认】XNU 71 项补丁与 1,010 个对象已验证；完整 `XNU_BOOTSTRAP=0` 原生内核链接已于 2026-12-29 在独立实验树成功（`mach.development.bcm2837.unstripped.noctf` 18,165,728 B，详见 `docs/26`），但尚未 prelink/打包/启动；依赖版本 pin 不一致待统一修复。

## 早期建议（历史记录，当前安排见文首）

1. 统一修复依赖锁定：对照 UniXNU catalog/SoC 补丁/参考板记录核对 `ArmCpu`、`AppleKeyStoreState`、`ArmDTPlatform` 等 revision，更新 `manifests/upstream.tsv`、`third_party/` 缓存与检查脚本（`check-profile.py`），使完整链接脱离实验树临时兼容版本；保留 `LinkStubs.c` 的 weak 拒绝语义直到招入审计后的 `Rk3588Emmc`。
2. 审阅 `Rk3588Emmc` ADMA2 `< 4 GiB` DMA 限制与 `UniXNU` 内存窗口配置；如获授权，在外部 TF 卡上只读启动 `uefi-launcher.img` 并采集串口 `CatintoshProbe`/`MEMMAP:`；之后才回填 `board/lubancat4/` 内存与存储参数并进入 prelink/payload（当前不下载大型 IPSW）。
3. 严禁向板载 eMMC 刷写 `RK3588_NOR_FLASH.img` / `lbc-4_EFI.itb`（会导致原引导被覆盖且 `rkdeveloptool rd 3` 失效）。
