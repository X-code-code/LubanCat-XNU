# 41 · `r11` 整晚闭环：苹果标与显示机制审计、真实 `21H461` IPSW/TrustCache/RAMDisk 载荷及支撑项审阅

2026-12-29。记录工作站 `opencode`（固定会话、隔离目录 `experiments/r11-overnight/`）与本机主线协同完成的 `r11` 全链路闭环及三份已通过 `DarwinBoot` C 校验的待部署候选载荷。本轮**未连接开发板、未占用 COM7、未修改 `boot.scr`/GPT/分区/eMMC、未推送 GitHub**。

> [!IMPORTANT]
> 本轮指令开头提及“今晚刷机验收”，第 6 节与 [AGENTS.md](../AGENTS.md) 明确要求“今晚严禁连接开发板、严禁改 `boot.scr`/GPT/分区/eMMC”。按安全优先级执行纯主机与工作站闭环，停在明早经用户确认后手动旁路上板验收之前。

## 1. 苹果标、进度条与显示链路真实机制【源码确认】

- **当前 XNU / DarwinBoot 不会绘制 Apple 标**：
  - `DarwinBoot.c:514-561` 仅含 `DiagDraw()` 诊断文字绘制；`Entry.S:27-70` 在关 MMU 前于帧缓冲右下角画 `24×24` BGRA 绿色方块（`0xFF00FF00`）作为交接标记。
  - `xnu/pexpert/pexpert/AppleBoot.h:28-42` 的 `128×128` `gAppleBootPict[]` 在当前树无任何引用；默认进度图实际为 `GearImage.h:1-5` 的 `32×32×6` 帧、24 FPS 齿轮。
  - `pe_init.c:296-308` 在非 macOS 目标默认 `show_progress = FALSE`，仅显式传 `-progress` 才初始化齿轮进度；进度条 meter 位于 `XNU_TARGET_OS_OSX` 分支内。
  - `AppleLogo.im4p`（`21,591` B，SHA-256 `de55e7b7…ff1fba`，`EmbeddedImages-155.120.1.0.1 / iBootIm`）已从 IPSW 只读提取评估，属 iBoot 阶段资产，当前 UEFI/DarwinBoot/XNU 链路不消费该文件。
- **`-v`、`vc_mirror` 与 `evb10-shot`**：
  - 核心 XNU 无 `-v` 解析；参考板的 `-v` 文本模式与 `vc_mirror` 来自 `UniXNU-evb10/patches/xnu/evb10-vc-mirror.patch`，本板 `r10` 内核未应用且未启用 `GopFramebuffer` / `NativeLegacyDisplay`。
  - 【当前受阻】`evb10-shot-img` 所需的 `shot2png.py` 本地缺失；当前串口日志尚未具备帧缓冲回读能力。
- **用户态 Apple 标 / `SpringBoard` 差距**：
  - 参考板 `EVB10` 实测 `backboardd` 于 `69.405 s`、`SpringBoard` 于 `96.055 s` 打开 GPU/显示资源；完整 iPadOS root 需 `OS` `5,796 MiB` + `Cryptex1,SystemOS` `3,150 MiB`，无法装入 `2 GiB`/`3 GiB` 内存窗口，必须依赖后续 `Rk3588Emmc` 持久根卷与显示驱动移植。
- **RAM 根盘真实路径**：
  - `bsd_init.c:447-466` 仅在精确传入 `rd=md0` 时使 `bsd_rooted_ramdisk()` 为真并跳过 `FSIOC_KERNEL_ROOTAUTH`（`rootdev=md0` 不满足）。

## 2. `iPadOS 17.7.11 (21H461)` IPSW、TrustCache 与最小 RAMDisk【主机验证】

- **完整 IPSW**（仅保存于工作站隔离 `tmp/`，严禁进 Git 或对外分发）：
  - 版本：`iPad7,1` / `j120ap` / `Erase` / `17.7.11 (21H461)` / `ApChipID=0x8011` / `ApBoardID=0x0c`
  - 大小：`6,835,124,840` B
  - SHA-256：`c84ad24b6981a859eec499b1802be9ac593acfd3dc0a185a76d06e4d767a1451`（与 Apple CDN `x-amz-meta-digest-sha256` 响应头一致）
  - 成员 `BuildManifest.plist`：`749,588` B，`199fb5de41c26d86c080b4e8e402c40309c5f42e7bda18c210451b09bcb49bf7`
- **真实 TrustCache bundle**：
  - 输入：`StaticTrustCache.bin`（`59,519` B，`4563bdbf…97c7c`，2,478 项）+ `Cryptex1_SystemTrustCache.bin`（`1,871` B，`9742f3d5…d097`，76 项），经官方 `UniXNU/scripts/bundle-ipsw-trust.py` 原样打包。
  - 输出：`21H461-trustcache.bundle`（`61,356` B，`7416ca4f8377146626bb284e2133c76bee6cb4e3ee0af5d648b186235a7323a7`）。
  - 【尚未确认】profile 第二项 `8900d6a9…` 在本 IPSW 中无匹配成员，保持记录不修改 profile；`RestoreTrustCache.bin`（`5,921` B，legacy v1、22 B/项、267 项）不兼容 DarwinBoot v2（24 B/项），未并入 bundle。
- **真实最小 RAMDisk 候选**：
  - `RestoreRamDisk.bin`（IM4P `rdsk`，`184,549,403` B，`5292e460…a42b`）解包得到原始 APFS 容器 `RestoreRamDisk.apfs.img`（`184,549,376` B = `176 MiB`，`aadb59ed21a8f0218a348f070913ab5a7679805c58408534d811170871f1fc05`，`NXSB` 4 KiB × 45,056 块，卷名 `ramdisk`）。
  - 主机元数据字符串观察到 `launchd`、`launchd.plist`、`LaunchDaemons`、`restored_external`、`fsck_apfs` 等（无主机 APFS 挂载工具，未做完整 B-tree 遍历）；**不是**完整 iPadOS SpringBoard UI root，也不能直接传入 IM4P 包装。
- **DarwinBoot 原生 C 校验**：
  - 抽取并编译 `DarwinBoot.c` / `PackedRamdisk.h` 原函数对真实产物实测：`ValidTrustCaches(61356)=1`、`RamdiskLayout(184549376)=1`（`expanded=184549376, packed=0`）。

## 3. 三份已通过主机与 `DarwinBoot` C 验收的 `r11` 候选载荷【主机验证】

均复用 `r10` 实机已抵达 `bsd_init` 的 `kernel.macho`（`51,007,488` B，`01e51df2…36ab`）、`--merge-os-adt`、`cpus=1 sheng-smp=0 startup_debug=1 kt_fixed_zones=120`、`timeout=-1`、`default="exit"`；已全部通过 `test-kernel-parser.py`、`test-adt-window.py`（29 项拒绝用例）与 15/15 实机 `MEMMAP` 回放（唯一候选 `[0x4027c000, 0xc027c000)`，`< 4 GiB`）；`board/lubancat4/board.toml` 保持草稿安全状态。本地保存在 Git 忽略目录 `output/r11-packages-20261229/`。

| 候选包 | 启动参数增量 | 附件与总占用（`used`） | ADT SHA-256 | `unixnu.toml` SHA-256 | 目标 |
| --- | --- | --- | --- | --- | --- |
| `pkg-tc-only` | 无 | TrustCache `61,356` B（`0x442a8000`），`used=67,354,624` B（`0x403c000`） | `dc758cde…a290e`（`13,748` B） | `13db7c3f…45cca`（`832` B） | 先行快速验证 `trust_cache_init` 真实加载 `2` 个外部模块 |
| `pkg-ramroot-serial` | `rd=md0` | RAMDisk `176 MiB`（`0x442a8000`）+ TrustCache `61,356` B（`0x4f2a8000`），`used=251,904,000` B（`0xf03c000`） | `8d57ed0c…d4b56`（`13,840` B） | `fa752019…d6cc9`（`876` B） | 主攻 `rd=md0` APFS 根盘挂载与 `/sbin/launchd` 串口验证 |
| `pkg-display-dsi0` | `rd=md0 -progress` | 同 `pkg-ramroot-serial`，`top_of_kernel_data=0x4f2b8000` | `f033e1c0…9439`（`13,840` B） | `857a62e3…bdea1`（`883` B） | 搭配 `uefi-launcher-dsi0.img` 实测 `1024×600` GOP + 交接绿块 + XNU 内建齿轮动画（**非苹果标**） |

> [!NOTE]
> `3 GiB` 窗口仅可落在高 bank `[0x10027c000, 0x1c027c000)`（低 bank 保守上限约 `2,766 MiB`）；而 `Rk3588Emmc` ADMA2 bounce 缓冲要求 `< 4 GiB`，因此当前优先保持 `2 GiB` 低 bank 窗口。

## 4. 并行支撑项审阅结果【主机验证 / 源码确认】

- **`Rk3588Emmc` 与非破坏分区**：
  - 官方 `test-emmc-host.cpp` 与 `test-root-manifest.cpp` 编译运行全部通过；唯一写入路径为 `enableWrites(windowFirst, userdataLast)`（需 `emmc-data-persist=1` + `emmc=4` + DMA），ADMA2 bounce 必须 `< 4 GiB`。
  - 【实机验证】本板 eMMC 用户区 `122,159,104` 扇区（`62,545,461,248` B），`p1`（`32,768..1,081,343`）与 `p2`（`1,081,344..122,159,070`）已占满用户区，仅余尾部 33 个 GPT 扇区；EVB10 参考布局完全落在 `p2` 内，**禁止套用**。任何持久化写盘均须另获独立批准、完整备份与缩分区方案。
- **DW WDT 独立 keeper（`0xFEAF0000`，`89.4758756 s`）**：
  - 独立 C 主机模型验证通过：仅写 `CRR=0x76`；`CR.EN=0`、映射失败或超过 `1800 s` 时不写；`5 s` 周期（`300 s` 共 `60` 次）；停止后不再 MMIO 且挂死仍按窗口复位。尚未编入 XNU。
- **`CAT_TIMER_IRQ` 一次性探针补丁**：
  - 已生成并经 `patch -p1` 试应用验证：`0001-armcpu-cat-timer-irq-3c8744fc.patch`（`3,197` B，`55d5474a…b944`）与 `0002-armcpu-cat-timer-irq-93a5030.patch`（`3,206` B，`7c17a292…d9c5`），由 `cat-timer-irq=1` 控制，未编入内核。
- **版本 pin 核对**：
  - `manifests/upstream.tsv`（18 项）与 `UniXNU/components.toml`（32 项）共同 7 项中 6 项不一致（`ArmCpu`、`ArmDTPlatform`、`DarwinBoot`、`AppleKeyStoreState`、`GopFramebuffer`、`XnuPrelink`），仅 `SoftwareAES` 一致；`third_party/` 当前 18 个仓库 HEAD 全部匹配 manifest 且工作区干净。本轮未修改 pin。

## 5. 明早上板「一步一验」操作与回滚清单

1. **前置核对**：保持板端原 `boot.scr` 与 `uefi-launcher.img`（`d612c243…974f`）不动；确认 `/boot/firmware/` 可用空间（`pkg-ramroot-serial` 复用现有 `kernel.macho` 仅需额外约 `176.1 MiB`，总占用约 `235.6 MiB`，远小于此前 `440 MiB` 余量）。
2. **先验 DSI0 屏幕点亮（最低风险）**：仅向 `/boot/firmware/` 新增 `uefi-launcher-dsi0.img`（`36571d14…bbdf`，见 [docs/40](40-dsi0-panel-and-uefi-launcher.md)），校验 `orig-242` 与新文件 SHA-256；重启进 U-Boot 读取当次 `fdt_blob` 后手动 `fatload mmc 0:1 0x0a000000 uefi-launcher-dsi0.img; booti 0x0a000000 - <fdt_blob>`，观察 MIPI 屏是否点亮 `UniXNU` 菜单与 `1024×600` GOP 日志（黑屏或异常直接复位回原版 `uefi-launcher.img`）。
3. **再验 TrustCache 真实加载（`pkg-tc-only`）**：部署 `pkg-tc-only` 的 `.adt`、`.trustcache`、`unixnu.toml` 并保留 `kernel.macho`，COM7 抓日志，验收是否出现 `loaded external trust cache module: 0` / `1` 及 `completed loading external trust cache modules`。
4. **冲刺 APFS RAM 根盘与 `/sbin/launchd`（`pkg-ramroot-serial`）**：上传 `scratch-data.img`（`RestoreRamDisk.apfs.img`，`aadb59ed…fc05`）与 `pkg-ramroot-serial` 的 `.adt`/`unixnu.toml`，验收 `BSD root: md0` 与 `/sbin/launchd`；若在 `restored_external` 出现 CDHash 拒签，说明 legacy v1 `RestoreTrustCache` 缺失影响启动，据此制定下一步方案。
5. **加开 `-progress` 观察（`pkg-display-dsi0`）**：在步骤 2、4 通过后替换 `unixnu.toml` 与 `.adt`（仅增 `-progress`），确认屏幕右下角 `24×24` 交接绿块及是否出现 XNU 齿轮进度图（**不预期出现苹果标或 SpringBoard**）。
6. **回滚基线**：保留 `D:\Catintosh-Backup\`、`uefi-launcher.img`（`d612c243…974f`）及 `output/diag-payload-r10-adt-20261229/` 随时回退；严禁覆盖 `boot.scr` 或分区表。
7. **交互后续**：本轮仍未启用触摸 `GT911`（`i2c@fead0000 0x5d`，V1 `reset=GPIO1_PA0`、`irq=GPIO0_PC5`）与 USB HID（`Rk3588Xhci`），需在到达稳定用户空间与 DW WDT 保活后再分步接入。
