# 48 · R16-C 独立救援路径调研、合成 ext4 缩容演练与现场操作前检查清单

日期：2026-12-30
目标板：Embedfire LubanCat-4 V1（RK3588S，8 GiB，64 GB eMMC 用户区 `62,545,461,248` B）
范围：纯本机研究与合成文件演练。未连接开发板、串口或工作站；未读写外部真实备份盘；未访问物理块设备；未安装系统组件或提权；未修改引导、分区表或项目主控文档。

---

## 1. 三条独立救援路径对比（LubanCat-4 V1）

### 1.1 已证实的启动优先级与引导事实

- 【官方文档记录】野火官方《快速使用手册》规定 LubanCat-RK3588（含 LubanCat-4）默认优先从 TF 卡（MicroSD）启动；TF 卡无合法镜像或未插卡时，回退至板载 eMMC；两者均无镜像则无法启动（<https://doc.embedfire.com/linux/rk3588/quick_start/zh/latest/index.html>）。
- 【实机验证】据 [docs/27](27-first-real-uefi-and-probe.md) 第 1 节，`U-Boot SPL 2017.09` 实际先扫描 `MMC2`（TF 卡 `mmc@fe2c0000`，U-Boot 下 `mmc 1`），再扫描 `MMC1`（eMMC `mmc@fe2e0000`，U-Boot 下 `mmc 0`），并从 `0x4000` 扇区加载 FIT。
- 【实机验证】U-Boot 环境变量 `boot_targets=mmc1 mmc0 mtd2 mtd1 mtd0 usb0 pxe dhcp`，已编译 `usb`、`fatload`、`fatls`、`ext4load`、`booti`、`ums`、`rockusb`、`fastboot`，但默认无串口传输命令（无 `loady`/`loadb`/`loadx`/`loads`）。

### 1.2 三条路径能力矩阵

| 维度 | 路线 A：TF 卡独立 Linux（推荐首选） | 路线 B：U-Boot 临时加载救援系统（USB/TF，备选） | 路线 C：Rockusb / MaskRom（兜底救砖） |
| --- | --- | --- | --- |
| **本质分类** | **可启动完整独立 Linux** | **可启动独立 Linux（取决于介质）** | **仅底层块设备/固件读写，不可启动 Linux** |
| 启动优先级 | 最高（SPL 与 U-Boot `boot_targets` 均为 TF 优先）【官方文档记录 + 实机验证】 | 经串口中断 U-Boot 手动选 `usb0` 或 `mmc 1`【实机验证 + 技术推测】 | 硬件引脚拉低强制优先，跳过存储介质【官方文档记录】 |
| 是否仍依赖 eMMC 引导 | **否**（TF 卡自带完整 SPL/BL31/U-Boot/内核/根盘）【官方文档记录 + 技术推测】 | **是**（依赖 eMMC 上的 SPL/BL31/U-Boot 完好）【实机验证】 | **否**（片上 BootROM 直接等待 USB OTG 下载 Loader）【官方文档记录】 |
| 是否需现场按键 | 否（断电插卡上电即可；前提是卡内引导有效）【官方文档记录】 | 否（需串口在 2 s 内发 `Ctrl+C` 中断启动）【实机验证】 | **是**：断电后按住 `MR`（MaskRom）键或短接 MR 孔再上电；常规 `REC`（Recovery）进 Loader【官方文档记录】 |
| 根盘来源确认 | `findmnt -no SOURCE /`、`cat /proc/cmdline`、`lsblk -o NAME,PATH,TRAN,RO,MOUNTPOINT,FSTYPE,PARTLABEL,SIZE` 确认 `/` 位于 `mmcblk1p*` 而非 `mmcblk0p*`【官方文档记录】 | 同左，确认 `/` 位于 `/dev/sd*` 或 `tmpfs`/`initramfs`，绝非 `mmcblk0p*`【技术推测】 | PC 端 `RKDevTool` / `rkdeveloptool` 仅显示 `MASKROM` 或 `LOADER` 设备，无 Linux 根盘概念【官方文档记录】 |
| 避免自动挂载 eMMC | 选用无桌面 server/minimal 救援镜像；若含 `udisks2`，启动前预设 `/etc/udisks2/udisks2.conf` `AutoMount=false` 或 `systemctl mask udisks2.service`，或用 udev `ENV{UDISKS_IGNORE}="1"` 规则【官方文档记录】 | 同左；优先 initramfs 救援镜像（不加载桌面挂载器）【技术推测】 | 默认不挂载文件系统，但须防 Windows 对已识别磁盘弹格式化/初始化【官方文档记录】 |
| 恢复原 Ubuntu 方式 | 在 eMMC 未挂载下 `zstd -dc` 流式校验写回恢复镜像（或仅回写对应 `p1`/`p2`），再 `sha256sum` 全量回读与主备 GPT 校验【技术推测】 | 同左（若 USB 读取带宽充足）【技术推测】 | 通过 OTG `RKDevTool`（Windows）或 `rkdeveloptool`（Linux）写入 Loader 后回写原始整盘或修复镜像；注意刷入第三方 UEFI 后 `rkdeveloptool rd 3` 可能失效，须按键进 MaskRom（见 [docs/10](10-lubancat-edk2-research.md)）【官方文档记录】 |
| 已知局限 | 现有槽内曾有一张已用 76% 的旧 TF 卡（已拔出隔离），须**使用另一张干净专用 TF 卡**并先离线验证启动【实机验证】 | 本板未实测 U-Boot `usb0` 启动；此前 U-Boot `ums 0 mmc 0` 吞吐仅 `0.81 MB/s`（> 20 h），不适合 58 GiB 整盘传输【实机验证】 | 不可直接跑 `e2fsck`/`resize2fs`；若仅做块级回写须核对真实字节数与 USB 传输速率【尚未确认】 |

### 1.3 首选、备选、停止条件与未确认项

- **首选路线**：**路线 A（干净专用 TF 卡独立 minimal/server Linux）**。唯一完全不依赖 eMMC 引导区、可在现场离线运行 `e2fsprogs`、且避免 `aic8800_fdrv` 无线驱动干扰的独立 Linux 方案。
- **备选路线**：
  - 仅在 eMMC 引导完好且 TF 卡槽故障时，评估 **路线 B（U-Boot 手动从 USB 启动 minimal Linux / initramfs）**；
  - 仅在板卡无法从 TF/eMMC 引导（救砖）时，启用 **路线 C（`MR` 按键 MaskRom + OTG `RKDevTool`/`rkdeveloptool`）**。
- **硬停止条件（满足任一立即终止，严禁继续写入）**：
  1. 无法在串口或终端证实 `/` 不在 `mmcblk0*`；
  2. `findmnt` / `/proc/mounts` / `lsblk` 显示 `mmcblk0p1` 或 `mmcblk0p2` 仍有任意挂载（含 `ro` 挂载、swap 或桌面自动挂载）；
  3. 目标块设备真实字节容量与预期 `62,545,461,248` B 不一致；
  4. 离线冷备或修复镜像 SHA-256 校验失败，或无法从独立环境验证读取备份介质；
  5. 供电/散热/串口不稳定或发生任何 `mmcblk0` / USB I/O 错误（严禁在 `aic8800_fdrv` 断流后反复读取无线统计，见 [docs/45](45-r14-emmc-backup-and-root-review.md)）。
- **未确认项（【尚未确认】）**：
  - LubanCat-4 V1 本板实际从新制作 TF 卡冷启动至 Linux 且完全忽略 eMMC 的串口全流程；
  - 现场 `MR` 与 `REC` 按键在当前外壳/支架下触发 `MASKROM`/`LOADER` 的实机识别与 OTG 回写吞吐；
  - 独立救援 Linux 下停用 `udisks2` 后是否仍有其他服务（如 `systemd-mount`/自定义脚本）挂载 `mmcblk0`；
  - U-Boot `usb0` 启动兼容性与速度；
  - 实板整盘从 `Ubuntu-recovery.img.zst` 还原后正常开机。

### 1.4 资料出处

- 野火 LubanCat-RK3588 快速使用手册（启动顺序、TF/eMMC、MaskRom/Recovery）：<https://doc.embedfire.com/linux/rk3588/quick_start/zh/latest/index.html>
- Rockchip Linux 官方 `rkdeveloptool`：<https://github.com/rockchip-linux/rkdeveloptool>
- 本地实机证据：[docs/10](10-lubancat-edk2-research.md)、[docs/27](27-first-real-uefi-and-probe.md)、[docs/45](45-r14-emmc-backup-and-root-review.md)、[docs/47](47-run13-r15p-emmc-read.md)
- `udisks2` / `systemd` 禁自动挂载机制：通过 `AutoMount=false`（`/etc/udisks2/udisks2.conf`）、`systemctl mask udisks2.service` 与 udev `ENV{UDISKS_IGNORE}="1"` 组合阻断【官方文档记录】。

---

## 2. 本机工具探测与合成 ext4 离线缩容实跑演练

### 2.1 本机环境探测（【主机验证】）

- Windows 宿主自带 `mke2fs.exe`（Android SDK），缺少 `e2fsck`/`resize2fs`/`dumpe2fs`/`debugfs`；
- **本机已有 WSL `Ubuntu-22.04`（原为 Stopped 状态）自带完整非特权 `e2fsprogs 1.46.5`（30-Dec-2021）与 `Python 3.10.12`**（`/sbin/mke2fs`、`/sbin/e2fsck`、`/sbin/resize2fs`、`/sbin/dumpe2fs`、`/sbin/debugfs`、`/usr/bin/truncate`）；
- 全程以普通用户 `uid=1000` 运行，**未安装任何软件、未提权、未挂载、未使用 `loop` 或 `/dev` 设备**。

### 2.2 `tools/rescue_rehearsal/` 设计边界

新增只读安全隔离工具包（Python 3.10+ 纯标准库）：

- `tools/rescue_rehearsal/__init__.py`
- `tools/rescue_rehearsal/core.py`
- `tools/rescue_rehearsal/cli.py`
- `tests/test_rescue_rehearsal.py`

硬安全约束（【源码确认】）：

- **不接受任何外部镜像或块设备参数**：CLI 仅允许 `--work-dir`（必须新建或为空目录）、`--orig-mib`（限定 `128..512`）、`--target-mib`（严格 `< orig-mib`）、`--block-size`（`1024/2048/4096`）与 `--report-out`；
- **禁止路径逃逸与符号链接替换**：`safe_resolve_under()` 拒绝 `..`、绝对路径与任一符号链接组件；写入与截断使用 `O_NOFOLLOW` + `lstat` `S_ISREG` 检查；
- **严格区分 `e2fsck` 位掩码**：`decode_e2fsck_rc()` 独立解码 `1/2/4/8/16/32/128` 组合位，仅 `rc == 0` 视为可安全缩小（`1` 位代表发生修改，不可等同于 `0` 直接继续）；
- **`resize2fs -P` 仅作参考，禁止直接用作截断依据**：`TruncationPreconditions` 强制校验 `truncate_source == "dumpe2fs_actual_block_count"`、`fsck_pre_clean`、`resize_rc_zero`、`block_size_verified`、`post_blocks_verified` 与 `target_is_regular_non_symlink`，缺一即拒绝截断。

### 2.3 实跑结果（WSL `Ubuntu-22.04` + `e2fsprogs 1.46.5`，【主机验证】）

报告输出：`output/r16-rescue/rehearsal-report.json`（Git 忽略目录，共记录 `45` 条工具命令）。演练范围 `256 MiB → 128 MiB`，`block_size = 4096 B`；合成目录含 `8` 个目录、`6` 个代表性文件（UTF-8 配置、空文件、脚本、`128 KiB` 全零、`256 KiB` 与 `1 MiB` 固定种子伪随机数据）以及 `3` 个符号链接（含 1 个长度 `> 60 B` 的慢速符号链接）。

| 步骤 | 命令 / 检查 | 返回码 / 结果 | 关键数值 |
| --- | --- | --- | --- |
| 空间检查 | `shutil.disk_usage`（要求 `≥ 3.5 × orig_mib`） | PASS | 可用空间充足 |
| 制作原件 | `mke2fs -q -t ext4 -b 4096 -d seed_root orig.ext4 65536` | `rc = 0`，设 `0444` 只读 | `268,435,456` B，SHA-256 `b70784b2…ee1959` |
| 复制工作副本 | `O_NOFOLLOW` 写入 `work-copy.ext4` 并校验摘要 | PASS | 与原件 SHA-256 一致 |
| 缩小前检查 | `e2fsck -f -n work-copy.ext4` | `rc = 0`（`no_errors`） | `clean=true`、`safe_to_shrink=true` |
| 缩小前几何 | `dumpe2fs -h work-copy.ext4` | `rc = 0` | `65,536` 块 / `4096` B / 空闲 `56,937` 块 |
| 最小估算 | `resize2fs -P work-copy.ext4` | `rc = 0` | 仅参考值 **`8,627` 块**（`~33.7 MiB`） |
| 离线缩小 | `resize2fs work-copy.ext4 32768` | `rc = 0` | 目标 `128 MiB` > 参考下界 |
| 缩小后回读 | `dumpe2fs -h work-copy.ext4` | `rc = 0` | 实测 **`32,768` 块 / `4096` B** / 空闲 `26,252` 块 |
| 前置门控截断 | `os.ftruncate`（依据 `dumpe2fs` 实际块数，**非** `-P` 估算） | PASS | `134,217,728` B（`estimate_used_for_truncate=false`） |
| 截断后复检 | `e2fsck -f -n work-copy.ext4` | `rc = 0`（`no_errors`） | `clean=true` |
| 缩小副本内容核对 | `debugfs` 只读 `stat`/`dump`/`cat` | PASS | `8` 目录、`6` 文件、`3` 符号链接全部一致；SHA-256 `9cdc91ad…41cb7` |
| 原件完整性复核 | 重算 `orig.ext4` SHA-256 | PASS | `b70784b2…ee1959`（未变） |
| 回退恢复验证 | 从原件复制 `restored.ext4` → `e2fsck -fn` → `debugfs` 核对 | `rc = 0` / PASS | SHA-256 `b70784b2…ee1959`；`8` 目录、`6` 文件、`3` 符号链接全部一致 |

### 2.4 自动测试与故障注入结果（【主机验证】）

- **Windows Python**：`python3 -m unittest tests.test_rescue_rehearsal -v` → **`Ran 15 tests in 8.800s — OK (skipped=2)`**（跳过项：`e2fsprogs` 不可用及非提权符号链接创建；故障注入测试在 fake runner 内模拟符号链接条目以完整验证路径）。
- **WSL `Ubuntu-22.04`（Python `3.10.12` + `e2fsprogs 1.46.5`）**：`python3 -B -m unittest discover -s tests -p "test_rescue_rehearsal.py" -v` → **`Ran 15 tests in 6.024s — OK`（`0` 跳过）**。

已覆盖故障案例：
1. 空间不足（`insufficient free space`）；
2. 参数越界（`orig_mib` 不在 `128..512`、`target_mib >= orig_mib`、非法 `block_size`）；
3. 目标过小（`target_blocks <= resize2fs -P` 估算值）；
4. `e2fsck` 预检失败及全位掩码解码（`0, 1, 2, 4, 5, 8, 16, 32, 128`，含组合位 `1 | 4`）；
5. `resize2fs` 返回非零失败；
6. 缩小后 `dumpe2fs` 块大小不匹配（`1024 != 4096`）；
7. 截断前置条件缺失，且显式拦截 `truncate_source="resize2fs_estimate"`；
8. 路径逃逸（`../escape.ext4`、`/dev/mmcblk0`）与符号链接替换（WSL 真实符号链接实测）；
9. 文件内容摘要不符与符号链接目标篡改；
10. 回退前原件被篡改检测；
11. CLI 拒绝 `--image` / `--device` 等外部目标参数及非空工作目录。

### 2.5 可复跑命令

```bash
# WSL / Linux 下执行完整测试（含真实 e2fsprogs 端到端与符号链接替换）
PATH="/usr/sbin:/sbin:$PATH" python3 -B -m unittest discover -s tests -p "test_rescue_rehearsal.py" -v

# WSL / Linux 下独立复跑合成 256 MiB -> 128 MiB 演练
W=$(mktemp -d /tmp/cat-r16-run-XXXXXX) && rmdir "$W"
PATH="/usr/sbin:/sbin:$PATH" python3 -B -m tools.rescue_rehearsal.cli \
  --work-dir "$W" --orig-mib 256 --target-mib 128 --block-size 4096 \
  --report-out output/r16-rescue/rehearsal-report.json
rm -rf "$W"
```

---

## 3. 现场操作前检查清单（严禁跳过任一步）

> 本清单仅指导人工核查，**不提供一键刷机或实盘写入脚本**。实际写入 eMMC / 缩容 / 修改 GPT 前必须获独立确认。

1. **准备干净独立救援 TF 卡**：使用新专用 TF 卡（禁止复用旧数据卡），镜像尽量采用无桌面 minimal server Linux；在卡内预先禁用 `udisks2` 自动挂载（`/etc/udisks2/udisks2.conf` 设 `AutoMount=false`，并准备 `udev` 规则过滤 eMMC 挂载）。
2. **独立启动验证**：断电拔除多余 USB 存储设备，插好 `COM7` 串口与救援 TF 卡后上电；确认进入 TF 卡 Linux 而非 eMMC Ubuntu。
3. **确认根盘来源与 eMMC 零挂载**：
   - 检查 `cat /proc/cmdline`、`findmnt -no SOURCE /` 确认为 `mmcblk1p*`；
   - 检查 `lsblk -o NAME,PATH,TRAN,RO,MOUNTPOINT,FSTYPE,PARTLABEL,SIZE` 与 `/proc/mounts`、`/proc/swaps`，确认 `mmcblk0`、`mmcblk0p1`、`mmcblk0p2` **无任何挂载、无 swap、无进程打开**。
4. **确认目标容量与既有布局**：确认 `mmcblk0` 字节数精确等于 `62,545,461,248` B（122,159,104 扇区 × 512 B），前 16 MiB 与主备 GPT 同离线记录一致。
5. **离线冷备（静止态）**：在 eMMC 完全未挂载状态完成整盘冷备（含用户区与 `boot0`/`boot1`），保存逐块校验清单与全盘 SHA-256 至独立离线存储，核对剩余磁盘空间充足。
6. **验证恢复能力**：在另一块离线环境完整校验冷备与既有修复镜像的可读性与摘要；明确若现场中途断电/出错时的 MaskRom（`MR` 按键 + OTG）与 `RKDevTool`/`rkdeveloptool` 退路。
7. **仅在独立确认后先缩文件系统、再缩分区**：
   - 先执行只读 `e2fsck -fn`（确认位掩码为 `0`；若非零先仅在副本上评估修复原因）；
   - 记录 `dumpe2fs -h`（块大小、块数）与 `resize2fs -P`（仅作最小下界参考，留足安全裕量）；
   - 仅当文件系统已完全离线缩小、`dumpe2fs -h` 回读实际块数与块大小确认严格 `<=` 目标分区容量且 `e2fsck -fn` 再次通过（`rc = 0`）后，才按字节精确对齐的新终点调整分区表（同时保证主备 GPT CRC 与保留区完好）。
8. **变更后双系统复验**：先重查 `e2fsck -fn`、`fsck.fat -n` 与 GPT 校验，再拔出救援 TF 卡冷启动原 Ubuntu，核对核心服务、SSH 与原启动文件完整无损。

---

## 4. 下一次上板前最大的三个风险

1. **独立救援 TF 卡冷启动与实机整盘还原均未验证（最高风险）**：目前只有在线备份与主机解压/结构复检，一旦实盘缩容或 GPT 修改失败，在未提前验证 TF 卡独立启动和 MaskRom 恢复链之前，板卡可能无法自行回到可用状态。【尚未确认】
2. **Linux 在线采集不能保证应用层强一致性，且 `aic8800_fdrv` 存在 panic 隐患**：Run #14 已在在线读取期间触发过无线断流后的内核 panic（[docs/45](45-r14-emmc-backup-and-root-review.md)）；任何分区调整必须基于独立救援环境下的静止态离线冷备，不能拿在线快照当最终无损保证。【实机验证】
3. **文件系统缩容与分区边界失配或 `e2fsck` 非零返回码被误判**：直接用 `resize2fs -P` 估算值截断分区、忽略 `4096 B` 块对齐、或把 `e2fsck` 返回码 `1` 当作无错继续操作，均会直接损坏 `mmcblk0p2` 尾端元数据与用户数据；此外现有板载 `p1+p2` 已占满全盘（无空闲分区），须同时防范 XNU 早期驱动（如未合入主线的实验分支或误用旧 `r15` `7f665cbe`）发生误派发。【源码确认 + 主机验证】

---

## 5. 2026-12-30 策略更新：无 TF 卡读卡器，切换为 MaskRom/OTG 主路径

- 【用户决策】用户明确说明**没有 TF 卡读卡器**，且已拥有板端整套系统的已校验备份（D 盘原始在线备份 `62,545,461,248` B + 两个 4 MiB 启动区，以及完整解压校验通过的 `Ubuntu-recovery.img.zst` `13,173,270,589` B，见 [docs/47](47-run13-r15p-emmc-read.md)），**不再将「制作 TF 卡独立 Linux」作为后续缩容与恢复的前置阻塞项**，也不再要求重新反复做整套备份。
- 【技术方案调整】后续涉及 `p2` 缩容与 `userdata` 布局时，优先采用无需 TF 卡读卡器的路径：
  1. 先验证一次 **MaskRom / Loader + OTG** 在 Windows 主机上的设备识别与真实读取速度（零写入、不擦盘），确认退路可用且吞吐可接受（对比此前 U-Boot `ums` 仅 `0.81 MB/s`）。
  2. 在电脑/WSL 上基于 `Ubuntu-recovery.img.zst` 独立工作副本（保留原件不动）离线执行 `p2` 缩小、`e2fsck -fn` 复检、修改副本 GPT 并预装校验 `userdata`。
  3. 仅在用户针对具体刷写文件与目标做独立确认后，再通过 OTG 写回 eMMC；也可按需评估 U-Boot 内存 `initramfs` 救援路径。
- 【实机验证】**2026-12-30 Rockusb 只读识别与读速实测**（经 U-Boot `2017.09` `rockusb 0 mmc 0`，未写持久启动标志、未写入 eMMC、未擦盘；工具位于 Git 忽略目录 `output/r16-loader-test/`）：
  - **Windows 识别通过**：枚举为 `Rockusb Device`（`USB\VID_2207&PID_350B`，状态 `OK`，绑定 `rockusb.sys 5.13.0.0`），`PIPE01` OUT / `PIPE00` IN 打开成功。
  - **只读命令通过**：`TEST_UNIT_READY (0x00)` 返回 `rc=0`；`READ_FLASH_INFO (0x1A)` 报告 `122,159,104` 扇区 = `62,545,461,248` B；`READ_LBA (0x14)` 读取 `LBA 0..1` 得到 MBR `55aa` 与 GPT 签名 `'EFI PART'`。
  - **U-Boot `rockusb` 读速瓶颈实测**（从 `LBA 32768` 起纯只读）：
    - `64 KiB` 块（`32 MiB`）：`38.9369 s` → **`0.86 MB/s`**（`0.82 MiB/s`）
    - `512 KiB` 块（`16 MiB`）：`19.2438 s` → **`0.87 MB/s`**（`0.83 MiB/s`）
    - `1024 KiB` 块（`16 MiB`）：`19.1791 s` → **`0.87 MB/s`**（`0.83 MiB/s`）
  - **与历史 MaskRom/Loader 实写日志对比**（`E:\RK3588\RKDevTool_v3.15_for_window\...\Log2026-10-19.txt`）：该 PC 曾用 `RKDevTool v3.15.0` 在 `13:27:50.996`–`14:19:18.317` 完成 `lubancat4-emmc-repaired` 写回（耗时 `51 分 27 秒` = `3,087.3 s`；若为整盘 `62,545,461,248` B，均速约 **`20.26 MB/s` / `19.32 MiB/s`**）。
  - **工程结论**：U-Boot `2017.09` 的 `ums`（`0.81 MB/s`）与 `rockusb`（`0.86–0.87 MB/s`）均卡在同一上限（【技术推测】疑似 USB Full-Speed 12 Mbps 上限或 U-Boot 控制器/MMC 模式限制，增大块尺寸无改善），**不适合传输 58 GiB 整盘**；真正需要高速写回整盘或刷写缩容镜像副本时，应使用 **MaskRom + `rk3588_MiniLoaderAll.bin` + `RKDevTool v3.15`**（约 `20 MB/s`，~51 分钟整盘）。
- 【尚未确认】`ext4` 仍不支持在 Ubuntu 挂载态在线缩容；本次仅验证了 U-Boot `rockusb` 识别与只读吞吐，**未**实际触发硬件 `MR` 键 MaskRom 或重新执行 `MiniLoaderAll` 下载测速。既有 D 盘快照系在线采集副本（结构检查通过，非静止态离线冷备），用户已知悉并决定按现有备份推进。
